#!/usr/bin/env python3
"""회원 전용 구간 봉인(scripts/report_store.py) — 2026-12-03 사장 "숨겨야지".

리포트의 실적 분석 ~ 종합 의견은 로그인한 회원에게만 보인다. 그 글을 공개 파일(data/reports_v2 — 브라우저가 받는 파일 ·
공개 저장소)에서 빼고 봉인 파일(data/reports_v2_sealed)에 암호로 둔다. 이 시험이 지키는 것

  ① 봉인 — 같은 글이면 같은 바이트 · 다른 열쇠 · 다른 종목 이름으로는 풀리지 않는다 · 압축해 담는다
  ② 나누기 — 잠긴 칸 · 모르는 칸은 봉인으로, 무료 칸 · 미리보기 · 지문만 공개 파일로 · 합치면 원래 리포트(칸 순서까지)
  ③ 저장 — 공개 파일에 잠긴 칸이 없다 · 글이 같으면 봉인 파일을 다시 쓰지 않는다 · 임시 폴더(pub_file)에도 쓴다
  ④ 점검 · 고치기 — 새는 글 · 봉인 누락 · 지문 어긋남을 잡고, strip · fix 가 고친다
  ⑤ 전수 — 저장소의 공개 파일 전부: 잠긴 칸 0 · 봉인 파일 있음(열쇠가 있으면 지문 · 미리보기까지 — 열쇠가 없으면 그 부분만 건너뛰고 알린다)
  ⑥ 작업 파일 — 리포트를 쓰는 작업이 열쇠를 받고, 봉인 폴더를 커밋하고, 올린 뒤 서버 사본을 맞춘다 · 워치독이 봉인 정리 · 서버 사본
  ⑦ 세 곳의 잠긴 칸 목록이 같다(파이썬 · 노드 · 서버 함수)

미리보기(teaser)가 화면 스크립트와 글자 하나까지 같은지는 staging/tests/teaser-parity.test.mjs 가 진짜 화면 함수로 견준다.
"""
import json
import os
import re
import secrets
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE.parent))
import report_store as RS  # noqa: E402

PASS = FAIL = 0


def ok(cond, name, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ✔ {name}")
    else:
        FAIL += 1
        print(f"  ✘ {name}{(' — ' + str(detail)[:300]) if detail else ''}")


K1, K2 = bytes.fromhex(secrets.token_hex(32)), bytes.fromhex(secrets.token_hex(32))
ORIG_KEY = os.environ.get("REPORTS_KEY")   # 저장소 전수(⑤)는 진짜 열쇠로 본다 — 시험 열쇠를 쓴 뒤 되돌린다


def restore_key():
    if ORIG_KEY is None:
        os.environ.pop("REPORTS_KEY", None)
    else:
        os.environ["REPORTS_KEY"] = ORIG_KEY
REP = {
    "title": {"ko": "제목", "en": "Title"}, "lead": {"ko": "요약", "en": "Lead"},
    "keypoints": [{"ko": "점", "en": "Point"}], "business": {"ko": "사업이다.", "en": "Business."},
    "earnings": {"ko": "실적은 늘었다. 매출은 100억원이다.\n\n영업이익은 10억원이다.", "en": "Earnings rose. Revenue was KRW 10 billion."},
    "industry": {"ko": "산업이다.", "en": "Industry."}, "outlook": {"ko": "전망이다.", "en": "Outlook."},
    "valuation_comment": {"ko": "밸류에이션이다.", "en": "Valuation."},
    "bull": [{"title": {"ko": "강세", "en": "Bull"}, "body": {"ko": "강세 본문이다.", "en": "Bull body."}}],
    "bear": [{"title": {"ko": "약세", "en": "Bear"}, "body": {"ko": "약세 본문이다.", "en": "Bear body."}}],
    "risks": [{"cat": {"ko": "규제", "en": "Rules"}, "body": {"ko": "리스크 본문이다.", "en": "Risk body."}}],
    "checkpoints": [{"when": {"ko": "2027년 3월", "en": "Mar 2027"}, "what": {"ko": "사업보고서", "en": "Annual report"}}],
    "verdict": {"body": {"ko": "종합 의견이다.", "en": "Overall view."}},
    "sources": ["https://dart.fss.or.kr"], "v": 2, "model": "m", "ticker": "123450", "name": "가나", "name_en": "Gana",
    "sector": "기계", "categories": ["기계"], "market": "KOSDAQ", "reportDate": "2026-12-03", "reportTs": "2026-12-03T00:00:00",
    "dataDate": "20261202", "quant": {"asOf": "x", "annual": [], "quarterly": [], "valuation": {}}, "textRules": 4, "riskSplit": 1,
    "title_note": None,
}

print("① 봉인")
hid = {k: REP[k] for k in RS.GATED_KEYS}
b1 = RS.seal("123450", hid, K1)
ok(b1 == RS.seal("123450", hid, K1), "같은 글이면 같은 바이트(다시 저장해도 저장소가 바뀌지 않는다)")
ok(b1 != RS.seal("123450", dict(hid, verdict={"body": {"ko": "다름", "en": "x"}}), K1), "글이 다르면 다른 바이트")
ok(RS.unseal("123450", b1, K1) == hid, "같은 열쇠로 풀면 원래 글")
for name, fn in (("다른 열쇠로는 풀리지 않는다", lambda: RS.unseal("123450", b1, K2)),
                 ("다른 종목 이름으로는 풀리지 않는다(파일을 바꿔 끼워도 안 된다)", lambda: RS.unseal("654320", b1, K1)),
                 ("한 바이트라도 바뀌면 풀리지 않는다", lambda: RS.unseal("123450", b1[:-1] + bytes([b1[-1] ^ 1]), K1))):
    try:
        fn()
        ok(False, name)
    except RS.SealError:
        ok(True, name)
ok(b1[:4] == b"KSR1" and not any(w.encode() in b1 for w in ("실적", "종합 의견", "Earnings")), "봉인 바이트에 글이 보이지 않는다")

print("② 나누기 · 합치기")
pub, blob = RS.public_of("123450", REP, K1)
ok(not RS.leaked(pub) and all(k not in pub for k in RS.GATED_KEYS), "공개 칸에 잠긴 칸이 없다", list(pub))
ok("title_note" not in pub, "모르는 칸은 봉인으로 간다(새 칸이 생겨도 새지 않는다)")
ok(pub.get("hasPaid") is True and pub["gated"]["hash"] == RS.digest(RS.split(REP)[1]) and set(pub["teaser"]) == {"ko", "en"},
   "공개 칸에 hasPaid · 지문 · 말마다의 미리보기")
full = RS.merge(pub, RS.unseal("123450", blob, K1))
ok(full == REP and list(full) == [k for k in RS.ORDER if k in REP] + [k for k in REP if k not in RS.ORDER],
   "합치면 원래 리포트(칸 순서까지)")
tz = pub["teaser"]["ko"]
ok(tz[0]["k"] == "earnings" and tz[0]["lead"] and all("lead" not in t for t in tz[1:]),
   "미리보기의 앞 문단은 처음으로 글이 있는 산문 절에만", json.dumps(tz[0], ensure_ascii=False)[:200])
ok(RS.public_of("123450", {k: v for k, v in REP.items() if k not in RS.GATED_KEYS and k != "title_note"}, K1)[1] is None,
   "잠긴 칸이 없는 리포트는 봉인하지 않는다")

print("③ 저장")
with tempfile.TemporaryDirectory() as td:
    pf = Path(td) / "data" / "reports_v2" / "123450.json"
    os.environ["REPORTS_KEY"] = K1.hex()
    try:
        RS.save_file(pf, REP)
        sp = Path(td) / "data" / "reports_v2_sealed" / "123450.bin"
        text = pf.read_text(encoding="utf-8")
        ok(sp.exists() and not RS.leaked(json.loads(text)) and text == RS.dumps(json.loads(text)),
           "공개 파일 + 옆 폴더의 봉인 파일 · 꼴은 들여쓰기 1 · 끝 줄바꿈 없음")
        ok(not any(w in text for w in ("종합 의견이다", "리스크 본문", "강세 본문", "산업이다")), "공개 파일 글에 잠긴 절의 글이 없다")
        m1 = sp.stat().st_mtime_ns
        RS.save_file(pf, RS.read(pf))
        ok(sp.stat().st_mtime_ns == m1 and pf.read_text(encoding="utf-8") == text, "읽어서 그대로 저장하면 파일이 바뀌지 않는다")
        ok(RS.read(pf) == REP, "읽으면 원래 리포트(read · 옆 폴더의 봉인)")
        os.environ["REPORTS_KEY"] = K2.hex()
        try:
            RS.read(pf)
            ok(False, "다른 열쇠로 읽으면 멈춘다")
        except RS.SealError:
            ok(True, "다른 열쇠로 읽으면 멈춘다")
        os.environ.pop("REPORTS_KEY")
        kf = RS.KEY_FILE
        RS.KEY_FILE = Path(td) / "없음"
        try:
            RS.read(pf)
            ok(False, "열쇠가 없으면 멈춘다(공개 칸만 보고 지나가지 않게)")
        except RS.KeyMissing:
            ok(True, "열쇠가 없으면 멈춘다(공개 칸만 보고 지나가지 않게)")
        ok(RS.read(pf, required=False) == json.loads(text), "required=False 면 공개 칸만(모닝브리핑 재료처럼 없어도 되는 곳)")
        RS.KEY_FILE = kf
    finally:
        restore_key()

print("④ 점검 · 고치기")
with tempfile.TemporaryDirectory() as td:
    saved = (RS.PUB_DIR, RS.SEAL_DIR)
    RS.PUB_DIR, RS.SEAL_DIR = Path(td) / "data" / "reports_v2", Path(td) / "data" / "reports_v2_sealed"
    RS.PUB_DIR.mkdir(parents=True)
    try:
        (RS.PUB_DIR / "123450.json").write_text(json.dumps(REP, ensure_ascii=False, indent=1), encoding="utf-8")
        (RS.PUB_DIR / "index.json").write_text("[]", encoding="utf-8")
        ok([p[0] for p in RS.check(full=False)] == ["123450"], "봉인하지 않은 공개 파일을 잡는다", RS.check(full=False))
        ok(RS.strip(master=K1) == ["123450"] and RS.check(full=False) == [], "strip 이 나눠 쓴다")
        pubx = json.loads((RS.PUB_DIR / "123450.json").read_text(encoding="utf-8"))
        pubx["teaser"]["ko"][0]["paras"] = [1]
        pubx["gated"]["hash"] = "0" * 16
        (RS.PUB_DIR / "123450.json").write_text(RS.dumps(pubx), encoding="utf-8")
        os.environ["REPORTS_KEY"] = K1.hex()
        ok(any("지문" in w for _, w in RS.check()), "지문이 봉인과 어긋난 것을 잡는다(작업 둘이 엇갈려 고친 경우)")
        ok(RS.fix(master=K1) == ["123450"] and RS.check() == [], "fix 가 봉인 쪽에 맞춘다")
        (RS.SEAL_DIR / "123450.bin").unlink()
        ok(any("봉인 파일이 없다" in w for _, w in RS.check()), "봉인 파일이 없는 것을 잡는다")
    finally:
        RS.PUB_DIR, RS.SEAL_DIR = saved
        restore_key()

print("⑤ 전수 — 저장소의 공개 파일")
probs = RS.check(full=False)
n = len(RS.tickers())
ok(not probs, f"공개 파일 {n:,}편 — 회원 전용 구간 0 · 봉인 파일 있음", probs[:5])
if RS.has_key():
    probs2 = RS.check(full=True)
    ok(not probs2, f"봉인을 풀어 지문 · 미리보기까지 — 문제 0", probs2[:5])
else:
    print("  · 열쇠가 없어 봉인을 풀어 보는 점검은 건너뛴다(report_store.py key-open)")
leak_words = []
for f in sorted(RS.PUB_DIR.glob("*.json"))[:3000]:
    t = f.read_text(encoding="utf-8")
    if any(f'"{k}":' in t for k in ("earnings", "industry", "outlook", "valuation_comment", "bull", "bear", "risks", "checkpoints", "verdict")):
        leak_words.append(f.stem)
ok(not leak_words, "공개 파일 글에 잠긴 칸 이름 자체가 없다(teaser 안의 이름표 'k' 는 값이다)", leak_words[:5])

print("⑥ 작업 파일")
W = ROOT / ".github" / "workflows"
for name in ("filing_reports.yml", "generate_reports_v2.yml", "collect_batch.yml", "repair_rules.yml", "split_risks.yml"):
    t = (W / name).read_text(encoding="utf-8")
    ok("report_store.py key-env" in t and "bash scripts/publish_main.sh" in t and "GCP_SA_KEY: ${{ secrets.GCP_SA_KEY }}" in t,
       f"{name} — 열쇠를 받고 올린 뒤 서버 사본을 맞춘다")
    ok("reports_v2_sealed" in t or "git add -A data/" in t, f"{name} — 봉인 폴더를 커밋한다")
for name in ("report_trial.yml", "review_replay.yml"):
    ok("report_store.py key-env" in (W / name).read_text(encoding="utf-8"), f"{name} — 사이트 리포트를 읽으므로 열쇠를 받는다")
mb = (W / "morning_brief.yml").read_text(encoding="utf-8")
ok("report_store.py key-env" in mb and "continue-on-error: true" in mb.split("report_store.py key-env")[0].rsplit("- name:", 1)[1],
   "모닝브리핑 — 열쇠를 받되 못 받아도 브리핑은 나간다")
wd = (W / "reports_watchdog.yml").read_text(encoding="utf-8")
ok(all(x in wd for x in ("report_store.py key-env", "report_store.py strip", "report_store.py fix", "bash scripts/publish_main.sh")),
   "워치독 — 봉인 정리(strip · fix) · 서버 사본 맞추기")
rk = (W / "reports_key.yml").read_text(encoding="utf-8")
ok(all(x in rk for x in ("key-init", "key-seal", "publish", "workflow_dispatch")) and "schedule" not in rk, "열쇠 작업 — 손으로만(만들기 · 건네기 · 맞추기)")
pm = (ROOT / "scripts" / "push_main.sh").read_text(encoding="utf-8")
ok("leak_guard" in pm and "report_store.py\" guard --since origin/main" in pm, "push_main.sh — 올리기 전에 새는 글을 막는다")
req = (ROOT / "requirements.txt").read_text(encoding="utf-8")
ok("cryptography" in req and "google-cloud-firestore" in req, "requirements — 봉인(cryptography) · 서버 사본(firestore)")
# 열쇠를 실행 기록에 찍지 않는다 — key-env 는 가리고(::add-mask::) GITHUB_ENV 로만 넘긴다
src = (ROOT / "scripts" / "report_store.py").read_text(encoding="utf-8")
ke = src[src.index("def key_env"):src.index("def key_seal")]
ok("::add-mask::" in ke and ke.index("::add-mask::") < ke.index("GITHUB_ENV"), "열쇠는 가린 뒤에만 넘긴다(실행 기록에 찍히지 않게)")

print("⑦ 잠긴 칸 목록이 세 곳에서 같다")
mjs = (ROOT / "scripts" / "report_store.mjs").read_text(encoding="utf-8")
fn = (ROOT / "functions" / "index.js").read_text(encoding="utf-8")
lst = lambda t, pat: re.findall(r'"(\w+)"', (re.search(pat, t, re.S) or re.search("x^", "")).group(1)) if re.search(pat, t, re.S) else []
ok(lst(mjs, r"export const GATED_KEYS = \[([^\]]*)\]") == list(RS.GATED_KEYS), "노드(report_store.mjs)")
ok(lst(fn, r"const GATED_KEYS = \[([^\]]*)\]") == list(RS.GATED_KEYS), "서버 함수(functions/index.js)")

print(f"\n통과 {PASS} · 실패 {FAIL}")
sys.exit(1 if FAIL else 0)
