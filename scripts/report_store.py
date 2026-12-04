#!/usr/bin/env python3
"""리포트의 회원 전용 구간(실적 분석 ~ 종합 의견)을 공개 파일에서 빼고 암호로 봉인해 둔다 — 2026-12-03 사장 "숨겨야지".

왜 있나
  12월 3일부터 그 구간은 로그인한 회원에게만 보인다(CLAUDE.md '리포트 열람 방법 변경'). 그런데 글이 공개 파일
  (data/reports_v2/{종목}.json)에 그대로 있어, 브라우저가 받는 파일과 공개 저장소에서 누구나 읽을 수 있었다 —
  화면에서만 가리고 있었다. 이제 세 곳에 나눠 둔다.
    · 공개 파일 data/reports_v2/{종목}.json        무료 칸 + teaser(미리보기 · 화면이 그리는 첫 절의 앞 문단과 절마다 글자 수,
                                                   잠금 카드 목록의 강세 · 약세 요인 제목과 리스크 분류 — 2026-12-04 사장 2안)
                                                   + gated(봉인한 글의 지문) + hasPaid
    · 봉인 파일 data/reports_v2_sealed/{종목}.bin  나머지 칸 — zlib 으로 줄여 AES-256-GCM 으로 잠근다(같은 글이면 같은 바이트)
    · 서버     Firestore reports_paid/{종목}       회원에게 보내는 사본 — publish 가 올리고 함수 getReport 가 준다
  옛 형식 리포트(data/reports — 공시 재무가 없는 기본 형식)는 잠그지 않으므로 그대로다.

열쇠
  32바이트 무작위 값. Firestore opsSecrets/reports 에 있다(서비스 계정만 읽는다 — firestore.rules 에 없는 경로는 막힌다).
  작업 파일은 '🔑 리포트 열쇠 받기' 단계(key-env)로 받아 REPORTS_KEY(실행 기록에서 가림)로 쓴다. 클로드 세션은
  Actions → 🔑 리포트 열쇠(reports_key.yml · seal)를 marketing_seal 의 공개 열쇠로 돌려 key-open 으로 ~/.kosai/reports-key 에 둔다.
  열쇠가 없으면 공개 칸만 읽힌다 — 잠긴 칸이 필요한 곳(load)은 그 자리에서 멈춘다(KeyMissing).

쓰는 법
  import report_store as RS
  rep = RS.load(tk)                 # 공개 + 봉인을 합친 전체 리포트(옛 꼴 — 아직 봉인하지 않은 파일이면 그대로)
  RS.save(tk, rep)                  # 나눠서 쓴다. 잠긴 칸을 쓰는 길은 이것뿐이어야 한다(push_main.sh 의 guard 가 막는다)
  RS.load_public(tk)                # 공개 칸만 — 열쇠 없이

  python3 scripts/report_store.py check            # 새는 글 · 봉인 누락 · 지문 어긋남(열쇠가 있으면 미리보기까지)
  python3 scripts/report_store.py strip [종목 …]    # 아직 봉인하지 않은 공개 파일을 봉인한다(열쇠)
  python3 scripts/report_store.py fix              # 지문 · 미리보기가 봉인과 어긋난 공개 파일을 고친다(열쇠)
  python3 scripts/report_store.py guard --since REF  # REF 뒤에 바뀐 공개 파일에 잠긴 칸이 있으면 1 (열쇠 없이)
  python3 scripts/report_store.py publish          # 서버 사본을 봉인 파일에 맞춘다(열쇠 · GCP_SA_KEY)
  python3 scripts/report_store.py key-env          # 작업 파일: Firestore 의 열쇠를 GITHUB_ENV 로(가림)
  python3 scripts/report_store.py key-open --job N # 클로드 세션: 잠긴 실행 기록에서 열쇠를 받아 둔다(찍지 않는다)
"""
import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import subprocess
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PUB_DIR = ROOT / "data" / "reports_v2"
SEAL_DIR = ROOT / "data" / "reports_v2_sealed"
TICKER = re.compile(r"[0-9A-Z]{6}")
KEY_FILE = Path(os.environ.get("REPORTS_KEY_FILE") or (Path.home() / ".kosai" / "reports-key"))
FS_KEY_DOC = "opsSecrets/reports"          # 열쇠
FS_COLL = "reports_paid"                   # 회원에게 보내는 사본(functions getReport)
FS_MANIFEST = "reportsPaidMeta/manifest"   # 올린 사본의 지문 목록 — 바뀐 것만 올리려고

# 잠긴 칸 — functions/index.js GATED_KEYS · 화면 TZ_KEYS 와 같아야 한다(functions/tests/free-report.test ⑥).
# 화면 04~12 절. 밸류에이션의 지표 여섯 칸은 quant 라 무료다.
GATED_KEYS = (
    "earnings",
    "industry",
    "outlook",
    "valuation_comment",
    "bull",
    "bear",
    "risks",
    "checkpoints",
    "verdict",
)
# 공개 칸 — 이 밖의 칸은 모두 봉인한다(모르는 칸이 새로 생겨도 새지 않게 — report_split 과 같은 원칙).
PUBLIC_KEYS = (
    "title", "lead", "keypoints", "business", "quant", "sources",
    "ticker", "name", "name_en", "sector", "categories", "market",
    "reportDate", "reportTs", "dataDate", "model", "v",
    "textRules", "riskSplit",
)
DERIVED = ("hasPaid", "teaser", "gated")   # 공개 파일에만 — save 가 봉인한 글에서 다시 만든다
ORDER = ("title", "lead", "keypoints", "business") + GATED_KEYS + (
    "sources", "v", "model", "ticker", "name", "name_en", "sector", "categories", "market",
    "reportDate", "reportTs", "dataDate", "quant", "textRules", "riskSplit")
PREFIX = b"KSR1"


# 깨진 글의 둘레를 공개 실행 기록에 찍을 때 — 글자는 가리고 JSON 의 꼴만 남긴다(2026-12-03). 생성기는 모양 검증에서 떨어진 글의 사정을
# 남기는데(깨진 자리의 앞뒤 160자), 그 글은 회원 전용 구간과 같은 글이고 실행 기록은 공개다. 따옴표 · 괄호 · 쉼표 · 쌍점과 리포트의 칸
# 이름만 두면 '문자열 끝에 덧붙은 ","' · '닫는 } 누락' 같은 사정은 그대로 읽힌다.
_SKEL_NAMES = sorted(set(ORDER + DERIVED + ("ko", "en", "cat", "body", "when", "what", "desc", "recent", "items", "head", "hash")),
                     key=len, reverse=True)
_SKEL_KEY = re.compile('"(?:' + "|".join(map(re.escape, _SKEL_NAMES)) + ')"')
_SKEL_MASK = re.compile(r'[^\s"{}\[\]:,\\⏎]')


def skeleton(text):
    """글자는 '·' 로 가리고 JSON 의 꼴(따옴표 · 괄호 · 쉼표 · 쌍점 · 줄바꿈 표시 ⏎)과 리포트 칸 이름만 남긴다(길이는 그대로)."""
    t = str(text or "")
    out, last = [], 0
    for m in _SKEL_KEY.finditer(t):
        out.append(_SKEL_MASK.sub("·", t[last:m.start()]))
        out.append(m.group(0))
        last = m.end()
    out.append(_SKEL_MASK.sub("·", t[last:]))
    return "".join(out)


class KeyMissing(RuntimeError):
    pass


class SealError(RuntimeError):
    pass


def log(*a):
    print(*a, file=sys.stderr, flush=True)


# ── 열쇠 ─────────────────────────────────────────────────────────────────────
def key(required=True):
    """32바이트 열쇠 — REPORTS_KEY(64자리 16진) 또는 ~/.kosai/reports-key. 없으면 KeyMissing(required) 또는 None."""
    v = os.environ.get("REPORTS_KEY", "").strip()
    if not v and KEY_FILE.exists():
        v = KEY_FILE.read_text(encoding="utf-8").strip()
    if not v:
        if required:
            raise KeyMissing("리포트 열쇠가 없다(REPORTS_KEY · ~/.kosai/reports-key) — 작업 파일은 '🔑 리포트 열쇠 받기' 단계, "
                             "클로드 세션은 Actions → 🔑 리포트 열쇠(reports_key.yml · seal) 뒤 report_store.py key-open")
        return None
    if not re.fullmatch(r"[0-9a-f]{64}", v):
        raise KeyMissing("리포트 열쇠의 꼴이 틀렸다(64자리 16진이어야 한다)")
    return bytes.fromhex(v)


def has_key():
    try:
        return key(required=False) is not None
    except KeyMissing:
        return False


def _subkeys(master):
    return (hmac.new(master, b"kosai-reports-enc-v1", hashlib.sha256).digest(),
            hmac.new(master, b"kosai-reports-nonce-v1", hashlib.sha256).digest())


def _aad(tk):
    return b"kosai-reports-v1:" + tk.encode("ascii")


def canon(d):
    """지문 · 봉인에 쓰는 한 가지 꼴 — 칸 순서와 띄어쓰기에 흔들리지 않게."""
    return json.dumps(d, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def digest(d):
    return hashlib.sha256(canon(d)).hexdigest()[:16]


def seal(tk, d, master=None):
    """잠긴 칸 → 봉인 바이트. 같은 글이면 같은 바이트다(nonce 를 글에서 만든다 — 다시 저장해도 저장소가 바뀌지 않게)."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    enc, non = _subkeys(master or key())
    raw = canon(d)
    nonce = hmac.new(non, tk.encode("ascii") + b"\0" + raw, hashlib.sha256).digest()[:12]
    return PREFIX + nonce + AESGCM(enc).encrypt(nonce, zlib.compress(raw, 9), _aad(tk))


def unseal(tk, blob, master=None):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if blob[:4] != PREFIX or len(blob) < 4 + 12 + 16:
        raise SealError(f"{tk}: 봉인 파일의 꼴이 아니다")
    enc, _ = _subkeys(master or key())
    try:
        raw = zlib.decompress(AESGCM(enc).decrypt(blob[4:16], blob[16:], _aad(tk)))
    except Exception as e:                                   # noqa: BLE001
        raise SealError(f"{tk}: 봉인을 풀지 못했다({type(e).__name__}) — 열쇠가 다르거나 파일이 깨졌다") from None
    return json.loads(raw.decode("utf-8"))


# ── 미리보기(teaser) — 화면 스크립트(build_stock_staging.PAGE_JS)의 deriveTeaser · tzLead 를 글자 그대로 옮겼다 ──
# 글이 공개 파일에 없으면 화면이 미리보기를 스스로 만들 수 없다. 그래서 저장할 때 여기서 만들어 공개 파일에 싣는다.
# 화면과 한 글자라도 다르면 미리 그린 페이지(prerender_stock.mjs)가 바뀐다 — staging/tests/teaser-parity.test.mjs 가
# 진짜 화면 스크립트와 견준다. 문단 자르기(chunkPara · splitSentences)는 scripts/content/stock-paragraphs.js 그대로다.
PARA_KO, PARA_EN = 170, 320
_JS_WS = "\t\n\x0b\x0c\r                  　﻿"
_WS = "[" + re.escape(_JS_WS) + "]"
_SEP = "⁣"
_HANGUL = re.compile("[가-힣]")
TZ_PROSE = ("earnings", "industry", "outlook", "valuation_comment")


def jslen(s):
    """자바스크립트 문자열 길이(UTF-16 단위) — 한글은 파이썬 len 과 같고, 그림 문자 같은 글자만 2다."""
    return len(s.encode("utf-16-le")) // 2


def js_trim(s):
    return s.strip(_JS_WS)


def _jsstr(o):
    if o is None:
        return ""
    if isinstance(o, bool):
        return "true" if o else "false"
    if isinstance(o, float) and o.is_integer():
        return str(int(o))
    return str(o)


def pk(o, en):
    """화면의 pk() — 영어 화면이면 en, 비면 ko."""
    if o is None:
        return ""
    if isinstance(o, list):
        return ""
    if isinstance(o, dict):
        return (en and o.get("en")) or o.get("ko") or o.get("en") or ""
    return o or ""


def split_sentences(p):
    m = re.sub("([다요죠음함됨임]\\.)" + _WS + "+", lambda x: x.group(1) + _SEP, _jsstr(p))
    m = re.sub("([.!?])" + _WS + "+(?=[A-Z가-힣\"'(])", lambda x: x.group(1) + _SEP, m)
    return [s for s in (js_trim(x) for x in m.split(_SEP)) if s]


def chunk_para(p):
    s = split_sentences(p)
    if len(s) < 2:
        return [p]
    budget = PARA_KO if _HANGUL.search(p) else PARA_EN
    out, cur = [], ""
    for x in s:
        nx = cur + " " + x if cur else x
        if cur and jslen(nx) > budget:
            out.append(cur)
            cur = x
        else:
            cur = nx
    if cur:
        out.append(cur)
    if len(out) > 1 and jslen(out[-1]) < budget * 0.35:
        last = out.pop()
        out[-1] += " " + last
    return out


def _chunks(txt):
    out = []
    for b in re.split(r"\n\n+", _jsstr(txt)):
        for c in chunk_para(js_trim(b)):
            if c:
                out.append(c)
    return out


def _paras(o, en):
    t = pk(o, en)
    if not t:
        return []
    return [jslen(c) for c in _chunks(t)]


def _items(arr, a, b, split, en):
    out = []
    for x in (arr if isinstance(arr, list) else []):
        xa = x.get(a) if isinstance(x, dict) else None
        xb = x.get(b) if isinstance(x, dict) else None
        out.append([jslen(_jsstr(pk(xa, en))), _paras(xb, en) if split else jslen(_jsstr(pk(xb, en)))])
    return out


def _lead(rep, k, en):
    txt = _jsstr(pk(rep.get(k), en))
    allc = _chunks(txt)
    if len(allc) > 1:
        allc.pop()
    budget = 3 * (PARA_KO if _HANGUL.search(txt) else PARA_EN)
    out, n = [], 0
    for c in allc:
        if n >= budget:
            break
        out.append(c)
        n += jslen(c)
    return out


def _heads(arr, a, en):
    """항목의 머리 글(강세 · 약세 요인 제목, 리스크 분류) — 잠금 카드의 목록에 그대로 보인다(2026-12-04 사장 2안). 본문은 싣지 않는다."""
    return [_jsstr(pk(x.get(a) if isinstance(x, dict) else None, en)) for x in (arr if isinstance(arr, list) else [])]


def teaser_for(rep, en):
    """한 말의 미리보기 — 화면의 deriveTeaser() 결과에, 처음으로 앞 문단이 나오는 산문 절에 lead(자른 문단 목록)를 단다.
    강세 요인 · 약세 요인 · 리스크 요인에는 항목의 머리 글(heads)을 단다 — 로그인하지 않은 사람에게 보이는 잠금 카드의 목록이다
    (2026-12-04 사장 "2안이 좋다" — 그 절의 본문과 체크포인트의 글은 그대로 봉인한다)."""
    out = []

    def add(k, t, v, hd=None):
        if v:
            prose = t in ("prose", "wrapup")
            d = {"k": k, "t": t, "paras": v if prose else None, "items": None if prose else v}
            if hd is not None:
                d["heads"] = hd
            out.append(d)
    add("earnings", "prose", _paras(rep.get("earnings"), en))
    add("industry", "prose", _paras(rep.get("industry"), en))
    add("outlook", "prose", _paras(rep.get("outlook"), en))
    add("valuation_comment", "prose", _paras(rep.get("valuation_comment"), en))
    add("bull", "factors", _items(rep.get("bull"), "title", "body", True, en), _heads(rep.get("bull"), "title", en))
    add("bear", "factors", _items(rep.get("bear"), "title", "body", True, en), _heads(rep.get("bear"), "title", en))
    add("risks", "pairs", _items(rep.get("risks"), "cat", "body", True, en), _heads(rep.get("risks"), "cat", en))
    add("checkpoints", "pairs", _items(rep.get("checkpoints"), "when", "what", False, en))
    v = rep.get("verdict")
    add("verdict", "wrapup", _paras(v.get("body"), en) if isinstance(v, dict) else [])
    by = {t["k"]: t for t in out}
    for k in TZ_PROSE:
        ld = _lead(rep, k, en)
        if ld:
            if k in by:
                by[k]["lead"] = ld
            break
    return out


def teaser(rep):
    return {"ko": teaser_for(rep, False), "en": teaser_for(rep, True)}


# ── 나누기 · 합치기 ──────────────────────────────────────────────────────────
def pub_path(tk):
    return PUB_DIR / f"{tk}.json"


def seal_path(tk):
    return SEAL_DIR / f"{tk}.bin"


def split(rep):
    """전체 리포트 → (공개 칸, 잠긴 칸). 파생 칸(hasPaid · teaser · gated)은 버린다 — 다시 만든다."""
    pub, hid = {}, {}
    for k, v in rep.items():
        if k in DERIVED:
            continue
        (pub if k in PUBLIC_KEYS else hid)[k] = v
    return pub, hid


def leaked(pub):
    """공개 파일에 있으면 안 되는 칸(잠긴 칸 · 모르는 칸) — 봉인한 파일이면 빈 목록이어야 한다."""
    if not isinstance(pub, dict):
        return []
    return [k for k in pub if k not in PUBLIC_KEYS and k not in DERIVED]


def is_sealed(pub):
    return isinstance(pub, dict) and isinstance(pub.get("gated"), dict)


def merge(pub, hid):
    out = {}
    for k in ORDER:
        if k in pub and k not in DERIVED:
            out[k] = pub[k]
        elif k in hid:
            out[k] = hid[k]
    for k, v in pub.items():
        if k not in out and k not in DERIVED:
            out[k] = v
    for k in sorted(hid):
        if k not in out:
            out[k] = hid[k]
    return out


def dumps(pub):
    return json.dumps(pub, ensure_ascii=False, indent=1)


def public_of(tk, rep, master=None):
    """전체 리포트 → (공개 파일에 쓸 dict, 봉인 바이트 또는 None)."""
    pub, hid = split(rep)
    if not hid:
        return pub, None
    pub["hasPaid"] = True
    pub["teaser"] = teaser(rep)
    pub["gated"] = {"v": 1, "hash": digest(hid)}
    return pub, seal(tk, hid, master)


def save(tk, rep, master=None, pub_file=None):
    """전체 리포트를 나눠 쓴다. 봉인 파일은 글이 바뀌었을 때만 다시 쓴다. 공개 파일에 쓴 dict 를 돌려준다.
    pub_file 을 주면 그 자리에 쓰고 봉인 파일은 그 옆 폴더(../reports_v2_sealed)에 둔다 — 시험이 임시 폴더를 쓸 때."""
    if not TICKER.fullmatch(tk):
        raise ValueError(f"종목코드가 아니다: {tk!r}")
    pub, blob = public_of(tk, rep, master)
    pp = Path(pub_file) if pub_file else pub_path(tk)
    sp = pp.parent.parent / "reports_v2_sealed" / f"{tk}.bin"
    if blob is not None:
        sp.parent.mkdir(parents=True, exist_ok=True)
        if not (sp.exists() and sp.read_bytes() == blob):
            sp.write_bytes(blob)
    elif sp.exists():
        sp.unlink()
    pp.parent.mkdir(parents=True, exist_ok=True)
    text = dumps(pub)
    if not (pp.exists() and pp.read_text(encoding="utf-8") == text):
        pp.write_text(text, encoding="utf-8")
    return pub


def save_file(f, rep, master=None):
    """리포트 파일 자리(공개 파일 경로)에 나눠 쓴다 — 고치는 도구(repair_rules_batch · split_risks_batch)가 쓴다."""
    f = Path(f)
    return save(f.stem, rep, master, pub_file=f)


def _tk_of(x):
    p = Path(x)
    return p.stem if p.suffix == ".json" else str(x)


def load_public(x):
    p = Path(x) if str(x).endswith(".json") else pub_path(x)
    return json.loads(p.read_text(encoding="utf-8"))


def load_hidden(tk, master=None):
    sp = seal_path(tk)
    if not sp.exists():
        raise SealError(f"{tk}: 봉인 파일이 없다({sp.relative_to(ROOT)})")
    return unseal(tk, sp.read_bytes(), master)


def load(x, master=None):
    """전체 리포트. x 는 종목코드나 공개 파일 경로. 봉인하지 않은 파일(옛 꼴)이면 그대로 돌려준다."""
    tk = _tk_of(x)
    pub = load_public(x)
    if not is_sealed(pub):
        return pub
    return merge(pub, load_hidden(tk, master))


def loads(text, tk, master=None):
    """공개 파일의 글(이미 읽은 것) → 전체 리포트."""
    pub = json.loads(text)
    if not is_sealed(pub):
        return pub
    return merge(pub, load_hidden(tk, master))


def read(f, master=None, required=True):
    """리포트 파일 하나(경로) → 전체 리포트. data/reports_v2 의 봉인한 파일이면 옆 폴더(reports_v2_sealed)의 봉인을 풀어 합친다 —
    시험이 임시 폴더에 옮긴 사본을 읽어도 그 옆의 봉인 파일을 본다. 옛 형식(data/reports) · 봉인하지 않은 파일은 그대로.
    열쇠가 없을 때 required 가 거짓이면 공개 칸만 돌려준다(모닝브리핑 재료처럼 없어도 되는 곳만 — 검사는 늘 required)."""
    f = Path(f)
    pub = json.loads(f.read_text(encoding="utf-8"))
    if not is_sealed(pub):
        return pub
    if not required and not has_key():
        return pub
    sp = f.parent.parent / "reports_v2_sealed" / f"{f.stem}.bin"
    if not sp.exists():
        raise SealError(f"{f.stem}: 봉인 파일이 없다({sp})")
    return merge(pub, unseal(f.stem, sp.read_bytes(), master))


def tickers():
    return sorted(p.stem for p in PUB_DIR.glob("*.json") if TICKER.fullmatch(p.stem))


# ── 점검 · 고치기 ────────────────────────────────────────────────────────────
def check(full=True):
    """문제 목록 [(종목, 설명)]. full 이면(열쇠가 있을 때) 봉인을 풀어 지문 · 미리보기까지 본다."""
    probs = []
    master = key(required=False) if full else None
    for tk in tickers():
        try:
            pub = load_public(tk)
        except Exception as e:                               # noqa: BLE001
            probs.append((tk, f"공개 파일을 읽지 못함 {type(e).__name__}"))
            continue
        lk = leaked(pub)
        if lk:
            probs.append((tk, "공개 파일에 잠긴 칸이 있다: " + ",".join(lk)))
            continue
        if not is_sealed(pub):
            continue                                         # 잠긴 칸이 없는 리포트
        if not seal_path(tk).exists():
            probs.append((tk, "봉인 파일이 없다"))
            continue
        if master is None:
            continue
        try:
            hid = load_hidden(tk, master)
        except SealError as e:
            probs.append((tk, str(e)))
            continue
        if pub["gated"].get("hash") != digest(hid):
            probs.append((tk, "지문이 봉인과 다르다"))
        elif pub.get("teaser") != teaser(merge(pub, hid)):
            probs.append((tk, "미리보기가 봉인한 글과 다르다"))
    for sp in sorted(SEAL_DIR.glob("*.bin")) if SEAL_DIR.exists() else []:
        if not pub_path(sp.stem).exists():
            probs.append((sp.stem, "공개 파일 없이 봉인 파일만 있다"))
    return probs


def strip(tks=None, master=None):
    """아직 봉인하지 않은 공개 파일(잠긴 칸이 든 것)을 나눠 쓴다. 바꾼 종목 목록."""
    master = master or key()
    done = []
    for tk in (tks or tickers()):
        pub = load_public(tk)
        if not isinstance(pub, dict) or not leaked(pub):
            continue
        full = merge(pub, load_hidden(tk, master)) if is_sealed(pub) and seal_path(tk).exists() else pub
        save(tk, full, master)
        done.append(tk)
    return done


def fix(master=None):
    """지문 · 미리보기가 봉인과 어긋난 공개 파일을 봉인 쪽에 맞춘다(작업 둘이 같은 리포트를 엇갈려 고친 경우)."""
    master = master or key()
    done = []
    for tk in tickers():
        pub = load_public(tk)
        if not is_sealed(pub) or leaked(pub) or not seal_path(tk).exists():
            continue
        hid = load_hidden(tk, master)
        if pub["gated"].get("hash") != digest(hid) or pub.get("teaser") != teaser(merge(pub, hid)):
            save(tk, merge(pub, hid), master)
            done.append(tk)
    return done


def guard(since, repo=None):
    """since 뒤에 바뀐 공개 파일 가운데 잠긴 칸(GATED_KEYS)이 든 것 — 올리기 전에 막는다(열쇠 없이). repo 는 지금 폴더의 저장소
    (push_main.sh 는 작업 파일의 저장소에서 부른다). 범위 안의 커밋마다 본다 — 마지막 판에서 고쳤어도 중간 커밋에 남으면 이력에 실린다."""
    repo = Path(repo or os.getcwd())
    r = subprocess.run(["git", "rev-list", f"{since}..HEAD"], cwd=repo, capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"git rev-list 실패: {r.stderr.strip()[:200]}")
    bad = set()
    for c in r.stdout.split():
        d = subprocess.run(["git", "diff-tree", "--no-commit-id", "--name-only", "-r", "--diff-filter=AM", c, "--", "data/reports_v2/"],
                           cwd=repo, capture_output=True, text=True)
        for f in d.stdout.split():
            p = Path(f)
            if not (TICKER.fullmatch(p.stem) and p.suffix == ".json"):
                continue
            t = subprocess.run(["git", "show", f"{c}:{f}"], cwd=repo, capture_output=True, text=True)
            try:
                pub = json.loads(t.stdout)
            except Exception:                                # noqa: BLE001
                continue
            if isinstance(pub, dict) and any(k in pub for k in GATED_KEYS):
                bad.add(p.stem)
    return sorted(bad)


# ── 서버 사본(Firestore reports_paid) ────────────────────────────────────────
def _fs():
    raw = os.environ.get("GCP_SA_KEY", "").strip()
    if not raw:
        raise SystemExit("GCP_SA_KEY 가 없다 — 작업 파일의 그 단계 env 에 넣는다")
    from google.cloud import firestore
    from google.oauth2 import service_account
    info = json.loads(raw)
    cred = service_account.Credentials.from_service_account_info(info)
    return firestore.Client(project=info.get("project_id"), credentials=cred)


def publish(force=False, master=None, client=None):
    """봉인 파일을 풀어 reports_paid/{종목} 에 맞춘다. 지문 목록(reportsPaidMeta/manifest)과 견주어 바뀐 것만 쓰고,
    공개 파일이 없어진 종목은 지운다. (올림, 지움) 수."""
    master = master or key()
    db = client or _fs()
    mref = db.document(FS_MANIFEST)
    snap = mref.get()
    have = {}
    if snap.exists:
        try:
            have = json.loads((snap.to_dict() or {}).get("data") or "{}")
        except Exception:                                    # noqa: BLE001
            have = {}
    want = {}
    for tk in tickers():
        pub = load_public(tk)
        if is_sealed(pub) and not leaked(pub) and seal_path(tk).exists():
            want[tk] = pub["gated"].get("hash")
    up = [tk for tk in want if force or have.get(tk) != want[tk]]
    gone = [tk for tk in have if tk not in want]
    batch, size, n = db.batch(), 0, 0

    def flush():
        nonlocal batch, size, n
        if n:
            batch.commit()
        batch, size, n = db.batch(), 0, 0
    done = dict((k, v) for k, v in have.items() if k in want)
    for tk in up:
        hid = load_hidden(tk, master)
        if digest(hid) != want[tk]:
            log(f"  · {tk} 지문이 봉인과 달라 건너뜀 — report_store.py fix 뒤에 다시")
            continue
        body = {k: hid[k] for k in GATED_KEYS if k in hid}
        text = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
        batch.set(db.document(f"{FS_COLL}/{tk}"), {"ticker": tk, "hash": want[tk], "body": text,
                                                     "updatedAt": __import__("datetime").datetime.utcnow().isoformat() + "Z"})
        size += len(text.encode("utf-8"))
        n += 1
        done[tk] = want[tk]
        if n >= 100 or size > 4_000_000:
            flush()
    for tk in gone:
        batch.delete(db.document(f"{FS_COLL}/{tk}"))
        n += 1
        if n >= 400:
            flush()
    flush()
    mref.set({"data": json.dumps(done, sort_keys=True, separators=(",", ":")),
              "count": len(done), "updatedAt": __import__("datetime").datetime.utcnow().isoformat() + "Z"})
    return len(up), len(gone)


# ── 열쇠 주고받기 ────────────────────────────────────────────────────────────
def key_init():
    """Firestore 에 열쇠가 없으면 만든다(작업 파일 · 한 번). 이미 있으면 그대로 — 바꾸면 봉인한 글을 못 연다."""
    import secrets
    db = _fs()
    ref = db.document(FS_KEY_DOC)
    if ref.get().exists:
        return False
    ref.set({"key": secrets.token_hex(32), "createdAt": __import__("datetime").datetime.utcnow().isoformat() + "Z"})
    return True


def key_from_fs():
    snap = _fs().document(FS_KEY_DOC).get()
    v = ((snap.to_dict() or {}).get("key") or "").strip() if snap.exists else ""
    if not re.fullmatch(r"[0-9a-f]{64}", v):
        raise SystemExit("Firestore 에 리포트 열쇠가 없다 — Actions → 🔑 리포트 열쇠(init)를 먼저 돌린다")
    return v


def key_env():
    v = key_from_fs()
    print(f"::add-mask::{v}", flush=True)
    envf = os.environ.get("GITHUB_ENV")
    if not envf:
        raise SystemExit("GITHUB_ENV 가 없다 — 작업 파일 안에서만 쓴다")
    with open(envf, "a", encoding="utf-8") as f:
        f.write(f"REPORTS_KEY={v}\n")
    log("· 리포트 열쇠를 받았다(실행 기록에서는 가린다)")


def key_seal(pubkey):
    """REPORTS_KEY 를 클로드 세션의 공개 열쇠로 잠가 찍는다(marketing_seal 과 같은 방식)."""
    import marketing_seal as M
    v = os.environ.get("REPORTS_KEY", "").strip()
    if not re.fullmatch(r"[0-9a-f]{64}", v):
        raise SystemExit("REPORTS_KEY 가 없다")
    for line in M.seal(pubkey, ("KOSAI-REPORTS-KEY " + v).encode("ascii")):
        print(line, flush=True)


def key_open(job=None, file=None):
    """잠긴 실행 기록에서 열쇠를 꺼내 ~/.kosai/reports-key 에 둔다. 열쇠는 화면에 찍지 않는다."""
    import marketing_seal as M
    text = Path(file).read_text(encoding="utf-8", errors="replace") if file else M._fetch_job_log(job)
    raw = M.open_sealed(text).decode("ascii", "replace")
    m = re.search(r"KOSAI-REPORTS-KEY ([0-9a-f]{64})", raw)
    if not m:
        raise SystemExit("잠긴 기록에 리포트 열쇠가 없다")
    KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    old = os.umask(0o077)
    try:
        KEY_FILE.write_text(m.group(1) + "\n", encoding="utf-8")
    finally:
        os.umask(old)
    os.chmod(KEY_FILE, 0o600)
    log(f"· 리포트 열쇠를 {KEY_FILE} 에 두었다(지문 {hashlib.sha256(bytes.fromhex(m.group(1))).hexdigest()[:8]})")


# ── 명령 ─────────────────────────────────────────────────────────────────────
def main(argv=None):
    sys.path.insert(0, str(ROOT / "scripts"))
    ap = argparse.ArgumentParser(description="리포트 회원 전용 구간 봉인")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--no-key", action="store_true", help="열쇠가 있어도 봉인을 풀지 않는다")
    s = sub.add_parser("strip")
    s.add_argument("tickers", nargs="*")
    sub.add_parser("fix")
    g = sub.add_parser("guard")
    g.add_argument("--since", required=True)
    p = sub.add_parser("publish")
    p.add_argument("--force", action="store_true")
    sub.add_parser("key-init")
    sub.add_parser("key-env")
    ks = sub.add_parser("key-seal")
    ks.add_argument("--key", default=os.environ.get("KEY", ""))
    ko = sub.add_parser("key-open")
    ko.add_argument("--job")
    ko.add_argument("--file")
    d = sub.add_parser("dump")
    d.add_argument("ticker")
    a = ap.parse_args(argv)

    if a.cmd == "check":
        probs = check(full=not a.no_key)
        mode = "봉인까지 풀어" if (not a.no_key and has_key()) else "열쇠 없이"
        for tk, why in probs[:50]:
            print(f"  · {tk} {why}")
        print(f"리포트 봉인 점검({mode}) — 문제 {len(probs)}건 · 공개 파일 {len(tickers())}편")
        return 1 if probs else 0
    if a.cmd == "strip":
        done = strip(a.tickers or None)
        print(f"봉인 {len(done)}편")
        return 0
    if a.cmd == "fix":
        done = fix()
        print(f"고침 {len(done)}편" + (": " + ",".join(done[:30]) if done else ""))
        return 0
    if a.cmd == "guard":
        bad = guard(a.since)
        if bad:
            print(f"::error::회원 전용 구간이 공개 파일에 들어간 리포트 {len(bad)}편 — 올리지 않는다: {','.join(bad[:20])}")
            return 1
        print("· 공개 파일에 회원 전용 구간 없음")
        return 0
    if a.cmd == "publish":
        n_up, n_gone = publish(force=a.force)
        print(f"· 서버 사본 맞춤 — 올림 {n_up} · 지움 {n_gone}")
        return 0
    if a.cmd == "key-init":
        print("· 리포트 열쇠를 새로 만들었다" if key_init() else "· 리포트 열쇠가 이미 있다 — 그대로 둔다")
        return 0
    if a.cmd == "key-env":
        key_env()
        return 0
    if a.cmd == "key-seal":
        key_seal(a.key)
        return 0
    if a.cmd == "key-open":
        if not (a.job or a.file):
            raise SystemExit("--job 또는 --file")
        key_open(a.job, a.file)
        return 0
    if a.cmd == "dump":
        print(json.dumps(load(a.ticker), ensure_ascii=False, indent=1))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
