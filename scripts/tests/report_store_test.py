#!/usr/bin/env python3
"""회원 전용 구간 봉인(scripts/report_store.py) — 2026-12-03 사장 "숨겨야지".

리포트의 실적 분석 ~ 종합 의견은 로그인한 회원에게만 보인다. 그 글을 공개 파일(data/reports_v2 — 브라우저가 받는 파일 ·
공개 저장소)에서 빼고 봉인 파일(data/reports_v2_sealed)에 암호로 둔다. 이 시험이 지키는 것

  ① 봉인 — 같은 글이면 같은 바이트 · 다른 열쇠 · 다른 종목 이름으로는 풀리지 않는다 · 압축해 담는다
  ② 나누기 — 잠긴 칸 · 모르는 칸은 봉인으로, 무료 칸 · 미리보기 · 지문만 공개 파일로 · 합치면 원래 리포트(칸 순서까지) ·
     미리보기에 요인 제목 · 리스크 분류 · 본문 · 체크포인트 글이 없다(잠금 카드는 항목 수만 · 2026-12-05 사장 1안)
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
# 잠금 카드는 항목 수만 보인다 — 요인 제목 · 리스크 분류도 봉인한다(2026-12-05 사장 "스포일러처럼 다 알려주는 것 같은데" → 1안)
keys = {k for lang in ("ko", "en") for t in pub["teaser"][lang] for k in t}
ok(keys <= {"k", "t", "paras", "items", "lead"}, "미리보기의 칸은 k · t · paras · items · lead 뿐(요인 제목 · 리스크 분류 칸 없음)", keys)
items = {lang: {t["k"]: len(t["items"]) for t in pub["teaser"][lang] if t["items"]} for lang in ("ko", "en")}
ok(items["ko"] == items["en"] == {"bull": 1, "bear": 1, "risks": 1, "checkpoints": 1}, "미리보기에 항목 수(잠금 카드의 건수)는 있다 — 말마다", items)
tzs = json.dumps(pub["teaser"], ensure_ascii=False)
ok(not any(w in tzs for w in ("강세", "약세", "규제", "리스크 본문", "사업보고서", "Bull", "Bear", "Rules", "Risk body", "Annual report")),
   "미리보기에 요인 제목 · 리스크 분류 · 본문과 체크포인트 글은 없다", tzs[:200])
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

print("⑧ 공개 실행 기록 · 첨부에 본문을 싣지 않는다(수동 시험 작업 · 버린 글의 사정 — 2026-12-03)")
# 이 저장소는 공개라 실행 기록 · 첨부를 누구나 본다. 리포트 본문(회원 전용 구간과 같은 글)을 그대로 찍던 수동 시험 작업 넷과
# 자동 회수의 '깨진 자리' 기록을 고쳤다 — 글은 key(세션의 공개 열쇠)를 넣은 실행만 잠가 찍고, 자동 작업은 글자를 가린 꼴만 찍는다.
import subprocess  # noqa: E402
import yaml  # noqa: E402
sk = RS.skeleton('매출은 2025년 3조원이다.","},"industry":{"ko":"반도체 업황 in 2025')
ok(sk == '··· ····· ······","},"industry":{"ko":"··· ·· ·· ····' and len(sk) == len('매출은 2025년 3조원이다.","},"industry":{"ko":"반도체 업황 in 2025'),
   "skeleton — 글자는 가리고 따옴표 · 괄호 · 쉼표 · 쌍점 · 칸 이름만 남긴다(길이 그대로)", sk)
ok(RS.skeleton(None) == "" and RS.skeleton('{"verdict":{"body":{"en":"Overall"}}}') == '{"verdict":{"body":{"en":"·······"}}}',
   "skeleton — 영어 글도 가리고 칸 이름은 둔다")
for name in ("report_trial.yml", "review_replay.yml"):
    t = (W / name).read_text(encoding="utf-8")
    ok("actions/upload-artifact" not in t and "marketing_seal.py seal" in t and "key:" in t,
       f"{name} — 첨부로 올리지 않고, 글은 key 를 넣은 실행만 잠가 찍는다")
rr = yaml.safe_load((W / "review_replay.yml").read_text(encoding="utf-8"))
rrun = next(x["run"] for x in rr["jobs"]["replay"]["steps"] if "review_replay.py" in (x.get("run") or ""))
ok("| tee" not in rrun and rrun.count('> "$out"') == 3, "검토 시험 — 출력을 기록에 흘리지 않고 파일로만 받는다")
# 실제 출력 꼴로 걸러 본다 — 그대로 찍는 줄(grep)에 옛 글 · 새 글이 하나도 없어야 한다
pat = re.search(r"grep -E '([^']+)' \"\$out\"", rrun).group(1)
sample = "\n".join([
    "## 저장 전 검토 시험 — reports 2편 · claude-sonnet-5-5 배치 · 요청 2건",
    "", "### 005930 삼성전자 — 고침 1곳 · 버림 1곳",
    "  · [earnings.ko] 수치 오기",
    "      - 2025년 영업이익은 32조 7,260억원으로 전년 대비 늘었다.",
    "      + 2025년 영업이익은 32조 7,206억원으로 전년 대비 늘었다.",
    'PATCH\t{"doc": "005930", "path": "earnings", "old": "옛 글", "new": "새 글"}',
    "  ✗ 버림: 새 글에 재료에 없던 수치 — '9.9억원'",
    "  ! 고친 뒤에도 남는 위반 1건: style",
    "", "■ 합계 — 고침 1곳 · 버림 1곳 · 답 없음 0편 · 입력 10 · 출력 20 토큰 → 약 $0.01(배치 추정)"])
got = subprocess.run(["grep", "-E", pat], input=sample, capture_output=True, text=True).stdout
ok("영업이익" not in got and "옛 글" not in got and "9.9억원" not in got and "## 저장 전 검토 시험" in got and "■ 합계" in got
   and "### 005930" in got, "검토 시험 — 그대로 찍는 줄은 머리 · 종목별 고침 수 · 합계뿐이다", got.replace("\n", " ⏎ ")[:160])
sr = yaml.safe_load((W / "split_risks.yml").read_text(encoding="utf-8"))
srun = next(x["run"] for x in sr["jobs"]["split"]["steps"] if "split_risks_batch.py apply" in (x.get("run") or ""))
pat2 = re.search(r"grep -E '([^']+)' \"\$out\"", srun).group(1)
sample2 = "\n".join([
    "", "### split_005930 삼성전자",
    "- 리스크 1 → 약세 2 · 같은 환율 사안",
    "- 리스크 1 전: [환율] 원화 강세가 이어지면 수출 채산성이 낮아진다.",
    "  리스크 1 후: [규제] 수출 규제가 강화되면 출하가 늦어질 수 있다.",
    "  영어: [Rules] Tighter export rules could delay shipments.",
    "  · 건너뜀 split_000660 — 리포트에 없는 수치(ko) 12%",
    "", "## 리스크 나누기 — 저장하지 않음(시험) · 통과 1편(리스크를 바꾼 글 1편 · 1항목) · 건너뜀 1편 {}",
    "- 판단 — 리스크 항목 3개 중 약세 요인과 같은 사안 1개",
    "- 사용량 입력 1 · 캐시 쓰기 0 · 캐시 읽기 0 · 출력 1 · 배치 단가 약 0.00달러(콘솔이 기준)"])
got2 = subprocess.run(["grep", "-E", pat2], input=sample2, capture_output=True, text=True).stdout
ok("원화" not in got2 and "수출" not in got2 and "Tighter" not in got2 and "환율" not in got2 and "## 리스크 나누기" in got2
   and "- 판단 —" in got2 and "- 사용량" in got2, "리스크 나누기 시험 — 그대로 찍는 줄은 통과 · 판단 · 사용량뿐이다",
   got2.replace("\n", " ⏎ ")[:160])
v2src = (ROOT / "scripts" / "generate_reports_v2.py").read_text(encoding="utf-8")
ok("['sentence'][:" not in v2src and "report_store.skeleton(d['near'])" in v2src,
   "리포트 v2 회수 기록 — 걸린 문장 대신 걸린 말만, 깨진 자리는 꼴만 찍는다(자동 작업 · 공개 기록)")

print("⑨ 실제 경로 점검 작업(report_access_probe.yml) — 수동 · 글을 찍지 않는다")
pr = yaml.safe_load((W / "report_access_probe.yml").read_text(encoding="utf-8"))
pr_on = pr.get(True) or pr.get("on")
ok(list(pr_on) == ["workflow_dispatch"] and pr.get("permissions") == {"contents": "read"},
   "수동 실행만 · 읽기 권한(예약 없음 · 커밋 없음)")
ok(any("scripts/probe_report_access.cjs" in (x.get("run") or "") for x in pr["jobs"]["probe"]["steps"]), "점검 스크립트를 돌린다")
ps = (ROOT / "scripts" / "probe_report_access.cjs").read_text(encoding="utf-8")
ok(json.loads(re.search(r"const GATED = (\[[^\]]*\]);", ps).group(1)) == sorted(RS.GATED_KEYS),
   "점검 스크립트의 잠긴 칸 = report_store.py GATED_KEYS")
ok("JSON.stringify(paid" not in ps and "${paid" not in ps and "deleteUser(UID)" in ps and "finally" in ps,
   "받은 글을 기록에 찍지 않고(글자 수 · 지문만) 점검용 회원을 끝에 지운다")

print(f"\n통과 {PASS} · 실패 {FAIL}")
sys.exit(1 if FAIL else 0)
