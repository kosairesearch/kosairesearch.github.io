#!/usr/bin/env python3
"""리포트 주문 · 사용량 기록 회귀 검사 — DART · Anthropic 없이 가짜로 돌린다.

  python3 scripts/tests/report_orders_test.py

무엇을 고정해 두나 (전부 2026-10-03 에 확인한 일이다)
  ① 공시 트리거   목록 색인(reports-index.js)만 보고 대상을 골라, 08:57 에 회수한 9개 종목을 09:38 에
                  같은 공시로 다시 주문했다($2.65 · 계산값). 색인은 워치독 동기화 때만 고쳐진다 —
                  리포트 파일의 날짜도 본다.
  ② 신규 상장     같은 원인. 색인에 아직 없는 리포트 파일도 '있음'으로 친다.
  ③ 사용량 기록   옛 생성기 · 신규 상장용 배치 생성기는 사용량을 남기지 않았다. 잘려 버린 시도까지 센다.
  ④ 재시도 한도   옛 생성기가 실패 한 번에 '1회 최대 생성 수'를 1로 덮어썼다(REPORT_LIMIT 2 → 1개만).
  ⑤ 못 받은 배치  신규 상장용 배치가 80분을 넘기면 그대로 버려졌다(2026-09-24). 다음 실행이 먼저 받는다.
  ⑥ 정정 공시     정정 공시만 나온 종목을 따로 알린다(생성기가 숫자를 견준다). 숫자가 같았던 정정 공시는
                  다시 고르지 않는다(2026-10-07 같은 숫자로 14개를 다시 써 $3.97).
  ⑦ 옛 형식 갱신  새 형식을 만들 수 없는 종목(코넥스 · 리츠 · 외국 기업 · 사업보고서 전 신규 상장)은 공시가 나와도
                  옛 형식 리포트가 그대로였다 — 6월 옛 형식 110편(2026-10-27). 공시 트리거가 옛 형식 생성기(배치)로
                  넘기고, 세 번 저장하지 못한 종목은 14일 동안 다시 주문하지 않는다.
"""
import io
import json
import os
import sys
import tempfile
import types
from contextlib import redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import _reports_state as S            # noqa: E402
import check_filings as CF            # noqa: E402
import new_listings as NL             # noqa: E402
import generate_reports as G          # noqa: E402
import generate_reports_batch as GB   # noqa: E402
_GB_SUBMIT = GB.submit                # ⑤ 가 가짜로 바꾸기 전의 진짜 주문 함수(⑦ 이 쓴다)

passed = failed = 0


def ok(cond, what, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  ✔ {what}{(' — ' + detail) if detail else ''}")
    else:
        failed += 1
        print(f"  ✘ {what}{(' — ' + detail) if detail else ''}")


# ── 상태 파일 · 리포트 폴더를 임시 폴더로 돌린다 ─────────────────────────────
TMP = Path(tempfile.mkdtemp(prefix="kosai_orders_"))
DATA = TMP / "data"
DATA.mkdir()
for attr in ("OUT_DIR", "V1_DIR", "SKIP_DIR", "HOLD_DIR", "FAIL_DIR", "BATCH_DIR", "CHECKED_DIR"):
    setattr(S, attr, DATA / getattr(S, attr).name)
    getattr(S, attr).mkdir(exist_ok=True)
S.LEGACY_STATE = DATA / "batch_state_v2.json"
S.REFRESH_FILE = DATA / "reports_v2_refresh"
S.SKIP_LEGACY = DATA / "reports_v2_skip.txt"
S.STOCKS_JS = DATA / "stocks.js"

A, B, C, D, E = "111111", "222222", "333333", "444444", "555555"
STOCKS = {"stocks": [
    {"ticker": A, "name": "가회사", "mcap": 5.0}, {"ticker": B, "name": "나회사", "mcap": 4.0},
    {"ticker": C, "name": "다회사", "mcap": 3.0}, {"ticker": D, "name": "라회사", "mcap": 2.0},
    {"ticker": E, "name": "마회사", "mcap": 1.0}], "dataDate": "20261002"}
STOCKS_JS = DATA / "stocks.js"
STOCKS_JS.write_text("window.KOS_LIVE_DATA = " + json.dumps(STOCKS, ensure_ascii=False) + ";\n", encoding="utf-8")
INDEX_JS = DATA / "reports-index.js"


def write_index(entries):
    INDEX_JS.write_text("window.KOS_REPORTS = " + json.dumps({"reports": entries}, ensure_ascii=False) + ";\n",
                        encoding="utf-8")


def write_report(folder, tk, date, title=True):
    rep = {"reportDate": date}
    if title:
        rep["title"] = {"ko": f"{tk} 제목", "en": "title"}
    (folder / f"{tk}.json").write_text(json.dumps(rep, ensure_ascii=False), encoding="utf-8")


def gh_out(run):
    """GITHUB_OUTPUT 으로 내보낸 값과 찍힌 글을 돌려준다."""
    path = TMP / "gh_output.txt"
    path.write_text("", encoding="utf-8")
    os.environ["GITHUB_OUTPUT"] = str(path)
    buf = io.StringIO()
    with redirect_stdout(buf):
        run()
    out = {}
    for ln in path.read_text(encoding="utf-8").splitlines():
        if "=" in ln:
            k, v = ln.split("=", 1)
            out[k] = v
    return out, buf.getvalue()


# ═══ ⓪ 리포트 파일의 날짜 ═══════════════════════════════════════════════
print("⓪ 리포트 파일의 날짜 — 색인과 같은 기준(제목이 있는 파일)")
write_report(S.OUT_DIR, A, "2026-10-03")
write_report(S.V1_DIR, A, "2026-09-01")
ok(S.file_report_date(A) == "2026-10-03", "v2 · v1 중 늦은 날짜", str(S.file_report_date(A)))
write_report(S.V1_DIR, C, "2026-10-03")
ok(S.file_report_date(C) == "2026-10-03", "v1 파일만 있어도 날짜를 읽는다")
write_report(S.OUT_DIR, E, "2026-10-03", title=False)
ok(S.file_report_date(E) is None, "제목 없는 파일은 세지 않는다(색인에도 오르지 않는다)")
(S.OUT_DIR / f"{D}.json").write_text("{깨진", encoding="utf-8")
ok(S.file_report_date(D) is None, "깨진 파일은 세지 않는다")
(S.OUT_DIR / f"{D}.json").unlink()
ok(S.file_report_date("999999") is None, "파일이 없으면 None")

# ═══ ① 공시 트리거 ═════════════════════════════════════════════════════
print("① 공시 트리거 — 회수 직후(색인 동기화 전)에 같은 공시로 다시 주문하지 않는다")
# 오늘 그대로: 색인은 9월 5일, 리포트 파일은 10월 3일(08:57 회수), 공시는 10월 2일.
write_index({A: {"reportDate": "2026-09-05"}, B: {"reportDate": "2026-09-05"}, E: {"reportDate": "2026-09-05"}})
write_report(S.OUT_DIR, B, "2026-09-05")           # B — 정말 낡은 리포트 → 다시 만든다
ROWS = [{"stock_code": tk, "report_nm": "[기재정정]반기보고서 (2026.06)", "rcept_dt": "20261002"}
        for tk in (A, B, C, D, E)]
ROWS.append({"stock_code": B, "report_nm": "주요사항보고서", "rcept_dt": "20261003"})   # 정기보고서 아님


class FakeDF:
    def __init__(self, rows):
        self.rows, self.empty = rows, not rows

    def iterrows(self):
        for i, r in enumerate(self.rows):
            yield i, r


class FakeDart:
    def __init__(self, key):
        pass

    def list(self, start=None, end=None, kind=None, final=None):
        return FakeDF(ROWS)


sys.modules["OpenDartReader"] = FakeDart
CF.STOCKS_JS, CF.REPORTS_JS, CF.DART_API_KEY, CF.MAX_PER_RUN = STOCKS_JS, INDEX_JS, "x", 120
out, text = gh_out(CF.main)
got = out.get("new_tickers", "").split(",") if out.get("new_tickers") else []
ok(A not in got, "A — 색인은 9월 5일이지만 파일이 10월 3일 → 뺀다(오늘 중복 주문된 경우)", str(got))
ok(C not in got, "C — 색인에 없어도 v1 파일이 10월 3일 → 뺀다", str(got))
ok(got == [B, D, E], "B(낡은 리포트) · D(리포트 없음) · E(제목 없는 파일) 만 주문, 시총 순", str(got))
ok("색인보다 새 리포트 파일이 있어 뺀 종목 2개" in text, "뺀 이유를 로그에 남긴다",
   next((ln.strip() for ln in text.splitlines() if "색인보다" in ln), "없음"))
ok(f"{B} 나회사 — 공시 20261002 (기존 리포트 20260905)" in text, "기존 리포트 날짜를 같이 찍는다")
ok(out.get("corrections") == f"{B}:20261002,{D}:20261002,{E}:20261002",
   "⑥ 정정 공시만 나온 종목은 접수일과 함께 따로 알린다", str(out.get("corrections")))
ok(CF.is_amendment("[기재정정]반기보고서 (2026.06)") and CF.is_amendment(" [첨부추가]사업보고서 (2025.12)")
   and not CF.is_amendment("반기보고서 (2026.06)"), "⑥ 보고서명 앞 꼬리표로 정정 공시를 가린다")

# ⑥ 처음 내는 보고서가 하나라도 있으면 정정 공시로 치지 않는다(새 기간의 숫자다)
ROWS.append({"stock_code": D, "report_nm": "반기보고서 (2026.06)", "rcept_dt": "20261001"})
out, text = gh_out(CF.main)
ok(out.get("corrections") == f"{B}:20261002,{E}:20261002", "⑥ 원래 보고서가 함께 있는 D 는 정정 목록에서 뺀다",
   str(out.get("corrections")))
ok(out.get("filed") == f"{D}:20261001", "⑥ 원래 보고서의 접수일은 따로 넘긴다(생성기가 새 분기가 들어왔는지 본다)",
   str(out.get("filed")))
ok(f"{B} 나회사 — 공시 20261002 (기존 리포트 20260905) · 정정 공시 — 숫자가 바뀐 경우에만 다시 쓴다" in text,
   "⑥ 정정 공시라는 것을 로그에 남긴다")
ROWS.pop()

# ⑥ 숫자가 같았던 정정 공시는 다시 고르지 않는다 — 그보다 새 공시가 오면 다시 고른다
S.mark_checked(B, "20261002")
out, text = gh_out(CF.main)
got = out.get("new_tickers", "").split(",") if out.get("new_tickers") else []
ok(got == [D, E], "⑥ 숫자가 같았던 B 는 같은 공시로 다시 고르지 않는다", str(got))
ok(f"정정 공시를 견줘 숫자가 같았던 종목 1개는 뺀다: {B}" in text, "⑥ 뺀 이유를 로그에 남긴다")
ROWS.append({"stock_code": B, "report_nm": "[기재정정]반기보고서 (2026.06)", "rcept_dt": "20261005"})
out, text = gh_out(CF.main)
got = out.get("new_tickers", "").split(",") if out.get("new_tickers") else []
ok(got == [B, D, E] and f"{B}:20261005" in out.get("corrections", ""), "⑥ 그 뒤의 새 정정 공시는 다시 고른다",
   f"{got} {out.get('corrections')}")
ok("숫자가 같았던 종목" not in text, "⑥ 다시 고른 종목은 '뺐다'고 적지 않는다")
ROWS.pop()
(S.CHECKED_DIR / B).unlink()

# ⑦ 저장 문턱에 연속으로 걸린 종목은 공시 트리거가 다시 주문하지 않는다(2026-10-10) — 저장하지 못한 리포트는 공시보다
#    낡은 채로 남아 하루 세 번 같은 공시로 다시 주문됐다. 고치기 전 코드면 B 가 계속 주문된다.
for _ in range(S.FAIL_LIMIT):
    S.bump_fail(B)
out, text = gh_out(CF.main)
got = out.get("new_tickers", "").split(",") if out.get("new_tickers") else []
ok(B not in got and got == [D, E], "⑦ 저장 문턱에 3번 연속 걸린 B 는 다시 주문하지 않는다", str(got))
ok(f"저장 문턱에 {S.FAIL_LIMIT}번 연속 걸려 뺀 종목 1개" in text and B in text, "⑦ 뺀 이유를 로그에 남긴다",
   next((ln.strip() for ln in text.splitlines() if "저장 문턱" in ln), "없음"))
S.clear_fail(B)
S.bump_fail(B)
out, text = gh_out(CF.main)
got = out.get("new_tickers", "").split(",") if out.get("new_tickers") else []
ok(got == [B, D, E], "⑦ 한두 번 실패는 그대로 다시 주문한다(일시 장애 · 다음 회차가 다시 만든다)", str(got))
S.clear_fail(B)

# 갱신 기준일(전 종목 다시 쓰기)이 있으면 그보다 낡은 리포트는 워치독 몫 — 판단도 늦은 날짜로
S.REFRESH_FILE.write_text("2026-09-20\n", encoding="utf-8")
out, text = gh_out(CF.main)
got = out.get("new_tickers", "").split(",") if out.get("new_tickers") else []
ok(got == [], "갱신 기준일보다 낡은 B · D · E 는 워치독 몫으로 뺀다", str(got))
S.REFRESH_FILE.unlink()

# ═══ ② 신규 상장 ═══════════════════════════════════════════════════════
print("② 신규 상장 — 색인에 아직 없는 리포트 파일도 '있음'")
known = DATA / "known_tickers.json"
known.write_text(json.dumps([A, B, C, D, E]), encoding="utf-8")   # 신규 진입 없음 — 재시도만 본다
write_index({A: {"reportDate": "2026-09-05"}, B: {"reportDate": "2026-09-05"}})
NL.STOCKS_JS, NL.KNOWN, NL.REPORTS_JS = STOCKS_JS, known, INDEX_JS
out, text = gh_out(NL.main)
got = out.get("new_tickers", "").split(",") if out.get("new_tickers") else []
ok(C not in got, "C — 리포트 파일이 있으니 다시 만들지 않는다", str(got))
ok(got == [D, E], "D(파일 없음) · E(제목 없는 파일) 만 재시도", str(got))
ok("색인 동기화 전 리포트 파일이 있는 종목 1개" in text, "로그에 남긴다")
# 연속 3번 저장하지 못한 종목은 다시 주문하지 않는다(2026-10-09) — 2번까지는 다시 주문한다
NL.FAIL_JS = DATA / "new_listing_fail.json"
NL.FAIL_JS.write_text(json.dumps({D: {"n": 3, "last": "2026-10-09 23:30", "why": "검사 위반(style)"},
                                  E: {"n": 2, "last": "2026-10-09 23:30", "why": "불완전(잘림 의심)"}}), encoding="utf-8")
out, text = gh_out(NL.main)
got = out.get("new_tickers", "").split(",") if out.get("new_tickers") else []
ok(got == [E] and "다시 주문하지 않는다" in text and D in text, "연속 3번 저장하지 못한 D 는 빼고, 2번인 E 는 다시 주문한다", str(got))
NL.FAIL_JS.unlink()
# 색인을 못 읽으면 재시도하지 않는다(폭주 방지 그대로) — 파일로 채운 수가 그 판단을 바꾸지 않는다
INDEX_JS.write_text("깨진 색인", encoding="utf-8")
out, text = gh_out(NL.main)
ok(out.get("new_tickers") == "" and "재시도 대상은 이번에 보지 않는다" in text,
   "색인이 깨지면 파일이 있어도 재시도하지 않는다(폭주 방지 그대로)", repr(out.get("new_tickers")))
for p in S.OUT_DIR.glob("*.json"):
    p.unlink()
for p in S.V1_DIR.glob("*.json"):
    p.unlink()

# ═══ ③ 옛 생성기 사용량 ═════════════════════════════════════════════════
print("③ 옛 생성기 — 사용량 기록(잘려 버린 시도 포함)")
USAGE = types.SimpleNamespace(input_tokens=100_000, cache_creation_input_tokens=2_000, cache_read_input_tokens=8_000,
                              output_tokens=20_000, server_tool_use=types.SimpleNamespace(web_search_requests=5))
u = G.usage_of(types.SimpleNamespace(usage=USAGE))
ok(u == {"in": 100_000, "cache_w": 2_000, "cache_r": 8_000, "out": 20_000, "search": 5}, "응답의 사용량을 읽는다", str(u))
# Sonnet 4.6 정가 $3/$15: (100,000 + 2,000×1.25 + 8,000×0.1)×3/1M + 20,000×15/1M + 5×0.01
ok(abs(G.cost_usd("claude-sonnet-4-6", u) - 0.6599) < 1e-6, "정가 계산", f"{G.cost_usd('claude-sonnet-4-6', u):.4f}")
ok(abs(G.cost_usd("claude-sonnet-4-6", u, batch=True) - 0.35495) < 1e-6, "배치는 토큰 값의 절반 · 검색은 그대로",
   f"{G.cost_usd('claude-sonnet-4-6', u, batch=True):.5f}")
ok(G.usage_of(types.SimpleNamespace()) is None, "사용량이 없는 응답은 None")


class FakeStream:
    def __init__(self, msg):
        self.msg = msg

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get_final_message(self):
        return self.msg


class FakeMsgs:
    def __init__(self, msgs):
        self.msgs, self.calls = list(msgs), 0

    def stream(self, **kw):
        self.calls += 1
        return FakeStream(self.msgs.pop(0))


def msg(text, usage=USAGE, stop="end_turn"):
    return types.SimpleNamespace(content=[types.SimpleNamespace(type="text", text=text, citations=None)],
                                 usage=usage, stop_reason=stop)


G.build_prompt = lambda *a, **k: "프롬프트"
G.log = lambda *a, **k: None
G.MODEL = "claude-sonnet-4-6"
G.SPENT.clear()
cut = msg('===JSON_START==={"business": "x"}===JSON_END===', stop="max_tokens")
try:
    G.generate_one(types.SimpleNamespace(messages=FakeMsgs([cut])), {"ticker": A, "name": "가회사"}, "2026-10-03 02:00")
    ok(False, "잘린 글은 예외여야 한다")
except ValueError:
    pass
sp = G.SPENT.get("claude-sonnet-4-6") or {}
ok(sp.get("n") == 1 and sp.get("out") == 20_000 and abs(sp.get("usd", 0) - 0.6599) < 1e-6,
   "잘려 버린 시도도 사용량을 센다", str(sp))

# ═══ ④ 재시도 한도가 '1회 최대 생성 수'를 덮어쓰지 않는다 ═══════════════
print("④ 옛 생성기 — 한 번 실패해도 1회 최대 생성 수는 그대로")
calls = []


def fake_generate_one(client, st, as_of, dart_block=""):
    calls.append(st["ticker"])
    if calls.count(st["ticker"]) == 1 and st["ticker"] == A:
        raise ValueError("불완전한 리포트(잘림 의심, stop=max_tokens)")
    return {"title": {"ko": "t", "en": "t"}}, 0


written = {}
G.generate_one = fake_generate_one
G.load_stocks = lambda: {"stocks": [{"ticker": A, "name": "가회사"}, {"ticker": B, "name": "나회사"}], "dataDate": "20261002"}
G.load_existing_reports = lambda: {}
G.get_dart_financials = lambda tk: ""
G.write_reports = lambda reports, model, as_of: written.update(reports)
G.time.sleep = lambda *_: None
G.anthropic.Anthropic = lambda **k: object()
os.environ.update({"ANTHROPIC_API_KEY": "x", "REPORT_TICKERS": f"{A},{B}", "REPORT_LIMIT": "2"})
G.main()
ok(sorted(written) == [A, B], "REPORT_LIMIT 2 — A 가 한 번 실패해도 A · B 둘 다 만든다", f"만든 종목 {sorted(written)} · 호출 {calls}")
for k in ("REPORT_TICKERS", "REPORT_LIMIT"):
    os.environ.pop(k, None)

# ═══ ⑤ 신규 상장용 배치 — 사용량 · 못 받은 배치 먼저 회수 ════════════════
print("⑤ 신규 상장용 배치 — 사용량 기록 · 지난 실행이 못 받은 배치를 먼저 회수")
GOOD = {"title": {"ko": "제목", "en": "t"}, "verdict": "종합 의견", "business": "사업",
        "keypoints": ["a", "b", "c"], "risks": [{"x": 1}, {"y": 2}]}


def bres(tk, kind="succeeded", text=None):
    m = msg(text or ("===JSON_START===" + json.dumps(GOOD, ensure_ascii=False) + "===JSON_END==="))
    return types.SimpleNamespace(custom_id=tk, result=types.SimpleNamespace(type=kind, message=m))


class FakeBatches:
    """생성 배치는 받은 결과를, 검토 배치(2026-10-09)는 '고칠 것 없음' 답을 돌려준다."""
    def __init__(self, status, results):
        self.status, self._results, self.retrieved, self.reviews = status, results, [], []

    def create(self, requests):
        self.reviews.append(requests)
        return types.SimpleNamespace(id=f"msgbatch_RV{len(self.reviews)}")

    def retrieve(self, bid):
        self.retrieved.append(bid)
        return types.SimpleNamespace(processing_status="ended" if bid.startswith("msgbatch_RV") else self.status,
                                     request_counts=types.SimpleNamespace(processing=0, succeeded=1, errored=0))

    def results(self, bid):
        if bid.startswith("msgbatch_RV"):
            reqs = self.reviews[int(bid[11:]) - 1]
            out = []
            for r in reqs:
                cid = r["custom_id"]
                if cid.startswith("en_"):          # 영문 채우기(2026-10-27) — 종목별 답, 없으면 오류
                    ans = ENFILLS.get(cid.split("_")[1])
                    out.append(types.SimpleNamespace(custom_id=cid, result=types.SimpleNamespace(
                        type="succeeded" if ans else "errored",
                        message=msg("===JSON_START===" + json.dumps(ans, ensure_ascii=False) + "===JSON_END===") if ans else None)))
                    continue
                if cid.startswith("fx"):           # 교정 요청(2026-10-23) — 종목별 답, 없으면 오류
                    ans = FIXES.get(cid.split("_")[1])
                    out.append(types.SimpleNamespace(custom_id=cid, result=types.SimpleNamespace(
                        type="succeeded" if ans else "errored",
                        message=msg("===JSON_START===" + json.dumps(ans, ensure_ascii=False) + "===JSON_END===") if ans else None)))
                    continue
                out.append(types.SimpleNamespace(custom_id=cid, result=types.SimpleNamespace(
                    type="succeeded", message=msg("===JSON_START===" + json.dumps({"patches": []}) + "===JSON_END==="))))
            return out
        return list(self._results)


FIXES = {}   # 교정 배치의 답 — {종목: 고친 섹션}
ENFILLS = {}   # 영문 채우기 답(2026-10-27) — {종목: {번호: 영어}}


def fake_client(status, results):
    return types.SimpleNamespace(messages=types.SimpleNamespace(batches=FakeBatches(status, results)))


GB.STATE_JS = DATA / "batch_state.json"
GB.FAIL_JS = DATA / "new_listing_fail.json"
GB.load_existing = lambda: ({}, set())
GB.log = lambda *a, **k: None
written.clear()
G.load_stocks = lambda: {"stocks": [{"ticker": D, "name": "라회사"}], "dataDate": "20261002"}

# (a) 표시가 없는 옛 상태 파일 — 이미 받았는지 모르니 건드리지 않는다
GB.STATE_JS.write_text(json.dumps({"batch_id": "msgbatch_OLD", "model": "claude-sonnet-4-6", "count": 1}), encoding="utf-8")
cl = fake_client("ended", [bres(D)])
GB.collect_pending(cl, "2026-10-03 23:30")
ok(cl.messages.batches.retrieved == [] and not written, "표시 없는 옛 상태는 다시 받지 않는다")

# (b) 지난 실행이 80분을 넘겨 못 받은 배치 — 다음 실행이 먼저 받고 사용량을 남긴다
GB.STATE_JS.write_text(json.dumps({"batch_id": "msgbatch_LATE", "model": "claude-sonnet-4-6", "count": 1,
                                   "pending": True}), encoding="utf-8")
cl = fake_client("ended", [bres(D), bres(E, text="===JSON_START==={\"business\": \"x\"}===JSON_END===")])
ok(GB.REVIEW is False, "저장 전 검토는 기본으로 꺼져 있다(2026-10-09 시험에서 틀린 고침 · NEW_LISTING_REVIEW=1 로만 켠다)", str(GB.REVIEW))
GB.REVIEW = True                    # 아래는 검토를 켰을 때의 길 — 검토 요청이 배치 하나로 나가는지 본다
GB.collect_pending(cl, "2026-10-03 23:30")
GB.REVIEW = False
st = json.loads(GB.STATE_JS.read_text(encoding="utf-8"))
ok(D in written and E not in written, "못 받은 배치의 리포트를 저장한다(불완전한 글은 버린다)", str(sorted(written)))
fl = json.loads(GB.FAIL_JS.read_text(encoding="utf-8")) if GB.FAIL_JS.exists() else {}
ok(fl.get(E, {}).get("n") == 1 and D not in fl, "저장하지 못한 E 를 센다(저장한 D 는 세지 않는다)", str(fl))
ok(len(cl.messages.batches.reviews) == 1 and [r["custom_id"][:9] for r in cl.messages.batches.reviews[0]] == ["rv_" + D],
   "저장 전 검토를 배치 하나로 주문한다(완전한 글만)", str([[r["custom_id"] for r in q] for q in cl.messages.batches.reviews]))
ok(not st.get("pending") and st.get("collected") == "2026-10-03 23:30", "회수 표시", str({k: st.get(k) for k in ('pending', 'collected')}))
ua = (st.get("usage") or {}).get("claude-sonnet-4-6") or {}
ok(ua.get("n") == 2 and abs(ua.get("usd", 0) - round(0.35495 * 2, 3)) < 1e-6,
   "버린 결과까지 배치 단가로 사용량을 남긴다", str(ua))

# (c) 지난 배치가 아직 처리 중이면 새로 주문하지 않는다 — 상태 파일을 덮어써 지난 배치를 잃지 않게
GB.STATE_JS.write_text(json.dumps({"batch_id": "msgbatch_SLOW", "model": "claude-sonnet-4-6", "count": 1,
                                   "pending": True}), encoding="utf-8")
submitted = []
GB.submit = lambda cl, as_of: submitted.append(as_of) or "msgbatch_NEW"
GB.client = lambda: fake_client("in_progress", [])
sys.argv = ["generate_reports_batch.py", "auto"]
GB.main()
st = json.loads(GB.STATE_JS.read_text(encoding="utf-8"))
ok(submitted == [] and st.get("batch_id") == "msgbatch_SLOW" and st.get("pending"),
   "처리 중인 지난 배치가 있으면 새 주문을 미룬다", f"submit {len(submitted)}회 · {st.get('batch_id')}")

# (d) 받은 뒤에는 평소대로 주문한다
GB.STATE_JS.write_text(json.dumps({"batch_id": "msgbatch_DONE", "model": "claude-sonnet-4-6", "count": 1,
                                   "collected": "2026-10-02 05:00"}), encoding="utf-8")
GB.poll = lambda cl, bid: False
GB.main()
ok(submitted != [], "받을 배치가 없으면 평소대로 주문한다")

# (e) 검사에 걸린 글 — 버리지 않고 걸린 문장만 교정 배치로 고쳐 저장한다(2026-10-23 모비콘텐츠테크 '주당순이익 669원')
print("⑤-e 신규 상장 — 검사에 걸린 글은 교정 배치로 고쳐 저장한다")
EPS = {"ko": "당기순이익은 4억원이며, 주당순이익은 669원이다.", "en": "Net income was KRW 0.4 billion, and earnings per share were KRW 669."}
FIXED = {"recent": {"ko": "당기순이익은 4억원이다.", "en": "Net income was KRW 0.4 billion."}}
G.load_stocks = lambda: {"stocks": [{"ticker": D, "name": "라회사"}, {"ticker": E, "name": "마회사"}], "dataDate": "20261023"}
written.clear()
GB.FAIL_JS.unlink(missing_ok=True)
FIXES.clear()
FIXES[D] = FIXED                                     # D 는 교정 답이 오고, E 는 교정 배치가 오류로 끝난다
GB.STATE_JS.write_text(json.dumps({"batch_id": "msgbatch_EPS", "model": "claude-sonnet-4-6", "count": 2,
                                   "pending": True}), encoding="utf-8")
_bad = lambda: "===JSON_START===" + json.dumps(dict(GOOD, recent=EPS), ensure_ascii=False) + "===JSON_END==="
cl = fake_client("ended", [bres(D, text=_bad()), bres(E, text=_bad())])
GB.collect_pending(cl, "2026-10-23 23:30")
st = json.loads(GB.STATE_JS.read_text(encoding="utf-8"))
fl = json.loads(GB.FAIL_JS.read_text(encoding="utf-8")) if GB.FAIL_JS.exists() else {}
fx = [r["custom_id"] for q in cl.messages.batches.reviews for r in q]
ok(D in written and "주당순이익" not in json.dumps(written[D], ensure_ascii=False) and "4억원" in json.dumps(written[D], ensure_ascii=False),
   "교정 답이 온 글은 걸린 문장만 고쳐 저장한다", str(written.get(D, {}).get("recent")))
ok(E not in written and fl.get(E, {}).get("n") == 1 and "pershare" in fl.get(E, {}).get("why", "") and D not in fl,
   "교정 답이 없으면 저장하지 않고 실패로 센다(저장한 D 는 세지 않는다)", str(fl))
ok(len(cl.messages.batches.reviews) == 1 and sorted(c.split("_")[1] for c in fx) == sorted([D, E]) and all(c.startswith("fx1_") for c in fx),
   "걸린 글의 교정 요청을 배치 하나로 보낸다(오류로 끝난 E 는 같은 요청을 다시 보내지 않는다)", str(fx))
ok(((st.get("usage_repair") or {}).get(GB.C.REPAIR_MODEL) or {}).get("n") == 1 and (st.get("usage") or {}).get("claude-sonnet-4-6", {}).get("n") == 2,
   "교정 배치 사용량을 생성 배치와 따로 남긴다", str({k: st.get(k) for k in ("usage", "usage_repair")}))
# 교정을 끄면 걸린 글은 전처럼 저장하지 않는다(교정 배치도 없다)
written.clear()
GB.FAIL_JS.unlink(missing_ok=True)
GB.REPAIR = False
GB.STATE_JS.write_text(json.dumps({"batch_id": "msgbatch_EPS2", "model": "claude-sonnet-4-6", "count": 1,
                                   "pending": True}), encoding="utf-8")
cl = fake_client("ended", [bres(D, text=_bad())])
GB.collect_pending(cl, "2026-10-23 23:30")
GB.REPAIR = True
ok(not written and cl.messages.batches.reviews == [], "교정을 끄면(NEW_LISTING_REPAIR=0) 걸린 글은 저장하지 않는다")
ok(GB.REPAIR_ROUNDS == 2 and GB.REPAIR_WAIT == 1800, "교정은 두 회차 · 30분까지 기다린다", f"{GB.REPAIR_ROUNDS} · {GB.REPAIR_WAIT}")

print("⑦ 공시 트리거 — 새 형식을 만들 수 없는 종목의 옛 형식 리포트를 배치로 다시 쓴다(2026-10-27)")
import datetime as _dt   # noqa: E402
_td = _dt.date.today()
_ago = lambda n: (_td - _dt.timedelta(days=n)).isoformat() + " 23:30"
_fails = {A: {"n": 3, "last": _ago(1)}, B: {"n": 3, "last": _ago(20)}, C: {"n": 2, "last": _ago(1)}, D: {"n": 5, "last": ""}}
ok(GB.stuck_tickers(_fails) == {A, D}, "세 번 저장하지 못했고 마지막 실패가 14일 안인 종목만 막는다(날짜를 모르면 막는다)",
   str(sorted(GB.stuck_tickers(_fails))))


class _SubBatches:
    def __init__(self):
        self.reqs = []

    def create(self, requests):
        self.reqs.append(requests)
        return types.SimpleNamespace(id=f"msgbatch_LEG{len(self.reqs)}")


_saved7 = (GB.SKIP_FAILED, G.get_dart_financials, G.build_prompt, G.load_stocks, GB.load_existing, os.environ.get("REPORT_TICKERS"))
try:
    G.load_stocks = lambda: {"stocks": [{"ticker": t, "name": f"회사{t}", "mcap": 1} for t in (A, B, C, D)], "dataDate": "20261027"}
    G.get_dart_financials = lambda tk: None
    G.build_prompt = lambda st, as_of, dart: f"재료 {st['ticker']}"
    GB.load_existing = lambda: ({}, set())
    GB.FAIL_JS.write_text(json.dumps(_fails), encoding="utf-8")
    os.environ["REPORT_TICKERS"] = ",".join([A, B, C, D])
    _sb = _SubBatches()
    _cl7 = types.SimpleNamespace(messages=types.SimpleNamespace(batches=_sb))
    GB.SKIP_FAILED = True
    _GB_SUBMIT(_cl7, "2026-10-27 20:30")
    _st7 = json.loads(GB.STATE_JS.read_text(encoding="utf-8"))
    _got = [r["custom_id"] for r in _sb.reqs[0]]
    ok(_got == [B, C] and _st7.get("tickers") == [B, C] and _st7.get("pending") is True,
       "공시 트리거가 넘긴 종목 — 막힌 종목(A · D)을 빼고 주문하고, 주문한 종목을 상태 파일에 적는다", f"{_got} · {_st7.get('tickers')}")
    _p = _sb.reqs[0][0]["params"]
    ok(_p["model"] == GB.MODEL == "claude-haiku-5-5" and _p["thinking"] == {"type": "adaptive"} and _p["max_tokens"] == 96000
       and _p["tools"][0]["max_uses"] == 2,
       "요청 — Haiku 5.5 · adaptive · 출력 한도 96,000 · 웹 검색 2회", str({k: _p[k] for k in ("model", "thinking", "max_tokens")}))
    GB.SKIP_FAILED = False
    _GB_SUBMIT(_cl7, "2026-10-27 20:31")
    ok([r["custom_id"] for r in _sb.reqs[1]] == [A, B, C, D], "손으로 지정한 실행은 빼지 않는다")
finally:
    GB.SKIP_FAILED, G.get_dart_financials, G.build_prompt, G.load_stocks, GB.load_existing = _saved7[:5]
    if _saved7[5] is None:
        os.environ.pop("REPORT_TICKERS", None)
    else:
        os.environ["REPORT_TICKERS"] = _saved7[5]

_wf = (HERE.parent.parent / ".github" / "workflows" / "filing_reports.yml").read_text(encoding="utf-8")
import yaml   # noqa: E402
_steps = yaml.safe_load(_wf)["jobs"]["trigger"]["steps"]
_v2 = next((i for i, x in enumerate(_steps) if x.get("id") == "v2"), None)
_leg = next((i for i, x in enumerate(_steps) if "generate_reports_batch.py" in (x.get("run") or "")), None)
_e = (_steps[_leg].get("env") or {}) if _leg is not None else {}
ok(_v2 is not None and _leg == _v2 + 1 and _steps[_leg].get("if") == "steps.v2.outputs.legacy != ''"
   and _e.get("REPORT_TICKERS") == "${{ steps.v2.outputs.legacy }}" and _e.get("REPORT_MODEL") == "claude-haiku-5-5"
   and _e.get("REPORT_SKIP_FAILED") == "1" and "generate_reports_batch.py auto" in _steps[_leg]["run"]
   and "generate_reports.py" not in _steps[_leg]["run"].replace("generate_reports_batch.py", ""),
   "공시 트리거 작업 — 새 형식 단계 바로 뒤에서 legacy 종목을 옛 형식 생성기(배치 · Sonnet 5.5)로 다시 쓴다",
   f"새 형식 단계 {_v2} · 옛 형식 단계 {_leg}")

print("⑦-b 저장하지 못한 글의 사정 — 무엇이 빠졌고 JSON 이 어디서 깨졌는가(2026-10-27 · 110편 중 3편이 까닭 없이 버려졌다)")
_broken = ('===JSON_START===' + '{"title": {"ko": "제목", "en": "t"}, "business": {"ko": "회사는 "드론" 사업을 한다", "en": "b"},'
           ' "verdict": "v", "keypoints": ["a", "b", "c"], "risks": [{"x": 1}, {"y": 2}]}' + '===JSON_END===')
_d = GB.diagnose(msg(_broken))
ok(str(_d.get("json")).startswith("Expecting") and "드론" in _d.get("near", "") and _d["markers"] == 1 and _d["closed"],
   "깨진 JSON — 오류 자리와 그 둘레 글을 남긴다", str({k: _d.get(k) for k in ("json", "markers", "closed")}))
_d2 = GB.diagnose(msg("===JSON_START===" + json.dumps(dict(GOOD, risks=[{"x": 1}]), ensure_ascii=False) + "===JSON_END==="))
ok(_d2["json"] == "ok" and _d2["need"] == {"verdict": True, "risks": 1, "keypoints": 3, "business": True},
   "필수 항목 수를 센다(위험 요인 1개면 저장 문턱에 걸린다)", str(_d2.get("need")))
_logs = []
_saved7b = GB.log
GB.log = lambda *a, **k: _logs.append(" ".join(str(x) for x in a))
try:
    GB.STATE_JS.write_text(json.dumps({"batch_id": "msgbatch_DUMP", "model": "claude-sonnet-5-5", "count": 2}), encoding="utf-8")
    GB.FAIL_JS.write_text(json.dumps({D: {"n": 1, "last": "2026-10-27 17:40", "why": "불완전"}}), encoding="utf-8")
    _fb7 = FakeBatches("ended", [bres(D, text=_broken), bres(E)])
    os.environ.pop("DUMP_SHOW_TEXT", None)
    _seen = GB.dump(types.SimpleNamespace(messages=types.SimpleNamespace(batches=_fb7)))
    ok(_seen == {D} and any("Expecting" in x for x in _logs) and not any(f"### {E}" in x for x in _logs) and _fb7.reviews == [],
       "dump — 저장하지 못한 종목만 다시 읽어 사정을 찍는다(모델 호출 · 저장 없음)", str(sorted(_seen)))
    # 리포트 글은 회원 전용 구간이고 실행 기록은 공개다(2026-12-03) — 열쇠 없이 돈 dump 는 글을 찍지 않는다(깨진 자리는 꼴만)
    _txt7 = "\n".join(_logs)
    ok("드론" not in _txt7 and "회사는" not in _txt7 and "끝 400자" not in _txt7 and any("near:" in x and '"business"' in x for x in _logs),
       "dump(열쇠 없음) — 글 끝부분을 찍지 않고 깨진 자리는 글자를 가린 꼴만 찍는다", next((x for x in _logs if "near:" in x), "")[:120])
    _logs.clear()
    os.environ["DUMP_SHOW_TEXT"] = "1"
    try:
        GB.dump(types.SimpleNamespace(messages=types.SimpleNamespace(batches=FakeBatches("ended", [bres(D, text=_broken)]))))
    finally:
        os.environ.pop("DUMP_SHOW_TEXT", None)
    ok(any("끝 400자" in x and "드론" in x for x in _logs) and any("near:" in x and "드론" in x for x in _logs),
       "dump(DUMP_SHOW_TEXT=1 — 작업 파일이 key 를 넣은 실행에서만 켜고 잠근다) — 글까지 찍는다")
    _logs.clear()
    # 회수 때도 버리는 자리에서 사정을 남긴다
    _logs.clear()
    written.clear()
    GB.STATE_JS.write_text(json.dumps({"batch_id": "msgbatch_BRK", "model": "claude-sonnet-5-5", "count": 1, "pending": True}),
                           encoding="utf-8")
    GB.collect_pending(fake_client("ended", [bres(D, text=_broken.replace('"risks": [{"x": 1}, {"y": 2}]', '"risks": []'))]),
                       "2026-10-27 17:40")
    ok(D not in written and any("사정: JSON" in x and "Expecting" in x for x in _logs), "회수 — 버리는 글의 사정을 기록에 남긴다",
       next((x for x in _logs if "사정" in x), "")[:120])
    ok(not any("드론" in x or "회사는" in x for x in _logs) and any("깨진 곳" in x and '"business"' in x for x in _logs),
       "회수 — 깨진 자리는 글자를 가리고 꼴(따옴표 · 괄호 · 칸 이름)만 찍는다(실행 기록은 공개 · 2026-12-03)",
       next((x for x in _logs if "깨진 곳" in x), "")[:120])
finally:
    GB.log = _saved7b
# 지시문 — 그날 3편은 Sonnet 5.5 가 outlook · bull · bear · risks · verdict 를 빈칸으로 닫고 끝냈다(출력 5천~1만 3천 토큰 ·
# 한도 9만 6천). '중간에 끊기지 않도록'만 적힌 지시문을 지나치게 따른 것으로 보고, 한도가 충분하다는 것과 빈칸 · 생략 금지를 적었다.
_src_g = (HERE.parent / "generate_reports.py").read_text(encoding="utf-8")
_src_v2 = (HERE.parent / "generate_reports_v2.py").read_text(encoding="utf-8")
ok('"en":""' not in G.SCHEMA_DESC and '"ko":""' not in G.SCHEMA_DESC
   and all("빈 목록([])" in x and "출력 한도는" in x for x in (_src_g, _src_v2)),
   "지시문 — 틀에 빈 문자열을 보이지 않고, 한도가 충분하니 빈칸 · 생략으로 닫지 말라고 적는다(옛 형식 · 새 형식)")
# 영어가 빈 칸(null) — 같은 칸의 한국어를 옮겨 채운 뒤 저장한다. 답이 없으면 저장하지 않는다(2026-10-27 코스모로보틱스).
_REP_EN = dict(GOOD, verdict={"body": {"ko": "종합 의견 문단이다.", "en": None}},
               lead={"ko": "한 문장 요지다.", "en": "One-line thesis."})
_ok_en = GB.en_gaps(_REP_EN)
ok([p for _c, p in _ok_en] == ["verdict.body"], "영문 빈 칸을 찾는다 — null 도 빈 칸이다", str([p for _c, p in _ok_en]))
_mis = {"verdict": {"body": {"ko": "종합 의견이다."}, "en": "Overall view."}, "lead": {"ko": "요지다.", "en": "Thesis."}}
ok([p for _c, p in GB.en_gaps(_mis)] == ["verdict.body"], "영문을 한 단계 위에 둔 꼴도 빈 칸으로 찾는다(그날 코스모로보틱스 종합 의견)")
_fx = GB.fix_shape(json.loads(json.dumps(_mis)))
ok(_fx["verdict"] == {"body": {"ko": "종합 의견이다.", "en": "Overall view."}} and not GB.en_gaps(_fx),
   "모양 정리(fix_shape)가 그 영문을 제자리로 옮긴다 — 채우기 배치가 필요 없다", str(_fx["verdict"]))
# 위험 요인 둘째 · 셋째 항목에 분류(cat) 대신 제목(title)을 붙인 하이쿠 글 — 화면이 분류 칸을 비웠다(2026-11-27 옛 형식 9편)
_T = lambda s: {"ko": s, "en": s}  # noqa: E731
_lab = {"risks": [{"cat": _T("규제"), "body": _T("가")}, {"title": _T("고객"), "body": _T("나")}, {"category": _T("환율"), "body": _T("다")}],
        "bear": [{"cat": _T("적자"), "body": _T("라")}, {"title": _T("부채"), "body": _T("마")}],
        "bull": [{"heading": _T("수주"), "body": _T("바")}]}
_fl = GB.fix_shape(json.loads(json.dumps(_lab)))
ok([x.get("cat", {}).get("ko") for x in _fl["risks"]] == ["규제", "고객", "환율"] and all("title" not in x for x in _fl["risks"])
   and [x.get("title", {}).get("ko") for x in _fl["bear"] + _fl["bull"]] == ["적자", "부채", "수주"],
   "모양 정리가 위험 요인의 제목 · category 를 분류(cat)로, 강세 · 약세의 cat · heading 을 제목(title)으로 옮긴다(리포트 v2 와 같은 표)",
   str(_fl["risks"]))
_keep = GB.fix_shape({"risks": [{"cat": _T("규제"), "title": _T("다른 말"), "body": _T("가")}]})
ok(_keep["risks"][0]["cat"]["ko"] == "규제", "이미 분류가 있으면 덮지 않는다")
_saved_log = GB.log
try:
    for _ans, _want in (({"0": "This is the overall view."}, True), (None, False)):
        written.clear()
        GB.FAIL_JS.unlink(missing_ok=True)
        ENFILLS[D] = _ans
        GB.STATE_JS.write_text(json.dumps({"batch_id": "msgbatch_ENF", "model": "claude-sonnet-5-5", "count": 1, "pending": True}),
                               encoding="utf-8")
        _cl8 = fake_client("ended", [bres(D, text="===JSON_START===" + json.dumps(_REP_EN, ensure_ascii=False) + "===JSON_END===")])
        GB.collect_pending(_cl8, "2026-10-27 17:40")
        _st8 = json.loads(GB.STATE_JS.read_text(encoding="utf-8"))
        _fl8 = json.loads(GB.FAIL_JS.read_text(encoding="utf-8")) if GB.FAIL_JS.exists() else {}
        _en_reqs = [r["custom_id"] for q in _cl8.messages.batches.reviews for r in q if r["custom_id"].startswith("en_")]
        if _want:
            ok(D in written and ((written[D].get("verdict") or {}).get("body") or {}).get("en") == "This is the overall view."
               and len(_en_reqs) == 1 and (_st8.get("usage_en") or {}).get(GB.C.REPAIR_MODEL, {}).get("n") == 1,
               "영문 빈 칸을 배치로 채워 저장하고 사용량을 따로 남긴다", str(_en_reqs))
        else:
            ok(D not in written and "en_missing" in (_fl8.get(D) or {}).get("why", ""),
               "채우지 못하면 저장하지 않고 실패로 센다", str(_fl8.get(D)))
finally:
    GB.log = _saved_log
    ENFILLS.clear()
_wfb = yaml.safe_load((HERE.parent.parent / ".github" / "workflows" / "generate_reports_batch.yml").read_text(encoding="utf-8"))
_bs = _wfb["jobs"]["batch"]["steps"]
_modes = ((_wfb.get(True) or _wfb.get("on"))["workflow_dispatch"]["inputs"]["mode"]["options"])
ok("dump" in _modes and any("collect_data.py" in (x.get("run") or "") and "'dump'" in str(x.get("if")) for x in _bs)
   and any(("git push" in (x.get("run") or "") or "push_main.sh" in (x.get("run") or ""))
           and "'dump'" in str(x.get("if")) for x in _bs),
   "작업 파일 — dump 는 시세 갱신 · 커밋을 하지 않는다", str(_modes))
_wfb_t = (HERE.parent.parent / ".github" / "workflows" / "generate_reports_batch.yml").read_text(encoding="utf-8")
ok("batch_id" in ((_wfb.get(True) or _wfb.get("on"))["workflow_dispatch"]["inputs"])
   and "DUMP_BATCH_ID: ${{ inputs.batch_id" in _wfb_t,
   "작업 파일 — dump 가 읽을 배치를 고를 수 있다(리포트 v2 배치의 버린 글도 읽는다 · 2026-11-13)")
_run_b = next((x.get("run") or "" for x in _bs if "generate_reports_batch.py" in (x.get("run") or "")), "")
_env_b = next((x.get("env") or {} for x in _bs if "generate_reports_batch.py" in (x.get("run") or "")), {})
ok("key" in ((_wfb.get(True) or _wfb.get("on"))["workflow_dispatch"]["inputs"])
   and _env_b.get("KEY") == "${{ inputs.mode == 'dump' && inputs.key || '' }}"
   and _run_b.count("DUMP_SHOW_TEXT=1") == 1 and "marketing_seal.py seal" in _run_b
   and _run_b.index("DUMP_SHOW_TEXT=1") < _run_b.index("marketing_seal.py seal") and '> "$RUNNER_TEMP/dump.txt"' in _run_b,
   "작업 파일 — dump 의 글은 key 를 넣은 실행만 켜고, 그 출력을 잠가 찍는다(그대로 찍지 않는다)")

print("⑧ 리포트 작업 직후 정리 — 워치독이 목록 · 지표 표 · 첫 화면 숫자 · 종목 페이지를 곧바로 맞춘다(2026-11-16)")
# 30분 예약이 실제로는 4~7시간에 한 번만 돌아 새로 쓴 리포트와 상단 지표 줄 · 첫 화면 숫자가 그동안 달랐다.
# workflow_run 은 작업 이름으로 잇는다 — 이름을 바꾸면 조용히 끊기므로 실제 이름과 견준다.
_WFD = HERE.parent.parent / ".github" / "workflows"
_wd = yaml.safe_load((_WFD / "reports_watchdog.yml").read_text(encoding="utf-8"))
_won = _wd.get(True) or _wd.get("on")
_writers = ["filing_reports.yml", "collect_batch.yml", "generate_reports_v2.yml", "generate_reports_batch.yml",
            "new_listings.yml", "ipo_reports.yml"]   # 상장 전 신규 상장 리포트(2026-11-18)
_names = [yaml.safe_load((_WFD / f).read_text(encoding="utf-8"))["name"] for f in _writers]
_listed = ((_won.get("workflow_run") or {}).get("workflows") or [])
ok(sorted(_listed) == sorted(_names) and (_won.get("workflow_run") or {}).get("types") == ["completed"],
   "워치독 — 리포트를 쓰는 작업 여섯이 끝나면 돈다(작업 이름이 실제 이름과 같다)",
   f"빠짐 {sorted(set(_names) - set(_listed))} · 없는 이름 {sorted(set(_listed) - set(_names))}")
_wj = _wd["jobs"]["watchdog"]
ok("workflow_run.head_branch == 'main'" in str(_wj.get("if")),
   "워치독 — 작업 가지에서 돌린 실행(진단 dump 등)이 끝난 것으로는 돌지 않는다", str(_wj.get("if")))
_sync = [x for x in _wj["steps"] if "_sync_grid.py" in (x.get("run") or "")]
_bf = [x for x in _wj["steps"] if "gh workflow run generate_reports_v2.yml" in (x.get("run") or "")]
ok(len(_sync) == 1 and not _sync[0].get("if") and "stamp_counts.py" in _sync[0]["run"] and "_reindex.py" in _sync[0]["run"],
   "워치독 — 정리 단계(목록 · 첫 화면 숫자 · 지표 표 · 종목 페이지)는 언제나 돈다")
ok(len(_bf) == 1 and "github.event_name != 'workflow_run'" in str(_bf[0].get("if"))
   and "!inputs.sync_only" in str(_bf[0].get("if")),
   "워치독 — 리포트 작업이 끝나서 부른 실행 · 정리만 하라는 손 실행은 백필을 다시 켜지 않는다(되먹임 방지)",
   str(_bf[0].get("if")) if _bf else "백필 단계 없음")
ok(((_won.get("workflow_dispatch") or {}).get("inputs") or {}).get("sync_only", {}).get("type") == "boolean",
   "워치독 — 손 실행에 '정리만' 선택이 있다")
# 리포트가 하나도 없는 상장 종목 — 신규 상장 작업을 다시 부른다(2026-11-17 영광와이케이엠씨 · 그 작업이 공용 실행 순서에서 밀려 취소됐다)
_nl = [x for x in _wj["steps"] if "gh workflow run new_listings.yml" in (x.get("run") or "")]
ok(len(_nl) == 1 and "!inputs.sync_only" in str(_nl[0].get("if")) and "new_listings.py --peek" in _nl[0]["run"]
   and 'select(.status != \\"completed\\")' not in _nl[0]["run"] and "select(.status != \"completed\")" in _nl[0]["run"]
   and "conclusion != \\\"cancelled\\\"" in _nl[0]["run"] and "-6 hours" in _nl[0]["run"]
   and _wj["steps"].index(_nl[0]) < _wj["steps"].index(_bf[0]),
   "워치독 — 리포트 없는 상장 종목이 있으면 신규 상장 작업을 다시 부른다(진행 · 대기 중이거나 6시간 안에 끝난 실행이 있으면 안 부름)",
   str(_nl[0].get("if")) if _nl else "단계 없음")
import hashlib  # noqa: E402
import re  # noqa: E402
import subprocess  # noqa: E402
_KT = HERE.parent.parent / "data" / "known_tickers.json"
_h0 = hashlib.md5(_KT.read_bytes()).hexdigest() if _KT.exists() else None
_pk = subprocess.run([sys.executable, str(HERE.parent / "new_listings.py"), "--peek"], capture_output=True, text=True,
                     env={k: v for k, v in os.environ.items() if k != "GITHUB_OUTPUT"})
_h1 = hashlib.md5(_KT.read_bytes()).hexdigest() if _KT.exists() else None
ok(_pk.returncode == 0 and re.search(r"^missing=\d+$", _pk.stdout, re.M) and _h0 == _h1,
   "신규 상장 --peek — 대상 수만 찍고 아무것도 쓰지 않는다(known_tickers 그대로)", _pk.stdout[-200:] + _pk.stderr[-200:])
# 그 단계를 가짜 gh · python 으로 실제로 돌린다 — 공용 실행 순서(kos-data)의 대기 자리에 다른 실행이 있으면 부르지 않는다(2026-11-17
# 08:51 세계 표준시 — 처음 판이 부른 신규 상장 작업이 대기 중이던 공시 트리거를 취소했다. 깃허브는 묶음마다 대기 실행을 하나만 둔다).
import tempfile  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402
_FAKE_GH = r'''#!/usr/bin/env python3
import json, os, sys
a = sys.argv[1:]
sc = json.load(open(os.environ["FAKE_SC"]))
if a[:2] == ["workflow", "run"]:
    open(os.environ["FAKE_LOG"], "a").write("부름 " + a[2] + "\n"); sys.exit(0)
if a[:2] == ["run", "list"]:
    print(sc["busy"] if a[a.index("--json") + 1] == "status" else sc["recent"]); sys.exit(0)
if a[:1] == ["api"]:
    st = a[1].split("status=")[1].split("&")[0]
    if st in sc.get("fail", []): sys.exit(1)
    for p, c in sc.get("runs", {}).get(st, []): print(p, c)
    sys.exit(0)
sys.exit(2)
'''


def _nl_step(sc, missing=1):
    with tempfile.TemporaryDirectory() as d:
        for name, body in (("gh", _FAKE_GH), ("python", f"#!/bin/sh\necho missing={missing}\n")):
            Path(d, name).write_text(body, encoding="utf-8")
            Path(d, name).chmod(0o755)
        Path(d, "sc.json").write_text(json.dumps(sc), encoding="utf-8")
        env = dict(os.environ, PATH=f"{d}:{os.environ['PATH']}", FAKE_SC=f"{d}/sc.json", FAKE_LOG=f"{d}/log",
                   GITHUB_REPOSITORY="kosairesearch/kosairesearch.github.io")
        r = subprocess.run(["bash", "-e", "-c", _nl[0]["run"]], cwd=HERE.parent.parent, env=env,
                           capture_output=True, text=True)
        log = Path(d, "log").read_text(encoding="utf-8") if Path(d, "log").exists() else ""
        return r.returncode, "부름 new_listings.yml" in log, r.stdout + r.stderr


_now = datetime.now(timezone.utc)
_ago = lambda m: (_now - timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
_FIL, _UPD, _WD = (".github/workflows/filing_reports.yml", ".github/workflows/update_data.yml",
                   ".github/workflows/reports_watchdog.yml")
for _sc, _miss, _want, _why in (
    ({"busy": 0, "recent": 0}, 1, True, "자리가 비었다 → 부른다"),
    ({"busy": 0, "recent": 0, "runs": {"pending": [[_FIL, _ago(1)]]}}, 1, False, "대기 중인 공시 트리거 → 부르지 않는다"),
    ({"busy": 0, "recent": 0, "runs": {"pending": [[_FIL, _ago(600)]]}}, 1, False, "오래 기다린 대기 실행도 대기 자리다"),
    ({"busy": 0, "recent": 0, "runs": {"queued": [[_UPD, _ago(3)]]}}, 1, False, "막 만들어진 시세 갱신 → 부르지 않는다"),
    ({"busy": 0, "recent": 0, "runs": {"queued": [[_UPD, _ago(60 * 24 * 6)]]}}, 1, True, "엿새 전 멈춘 queued 실행은 세지 않는다"),
    ({"busy": 0, "recent": 0, "runs": {"pending": [[_WD, _ago(1)]]}}, 1, True, "다른 실행 순서(워치독)의 대기는 상관없다"),
    ({"busy": 0, "recent": 0, "fail": ["pending"]}, 1, False, "실행 목록을 못 받으면 부르지 않는다"),
    ({"busy": 1, "recent": 0}, 1, False, "신규 상장 작업이 이미 진행 · 대기 중 → 부르지 않는다"),
    ({"busy": 0, "recent": 1}, 1, False, "6시간 안에 끝난 실행이 있다 → 부르지 않는다"),
    ({"busy": 0, "recent": 0}, 0, False, "리포트 없는 종목이 없다 → 부르지 않는다"),
):
    _rc, _called, _out = _nl_step(_sc, _miss)
    _good = _rc == 0 and _called == _want
    ok(_good, f"워치독 신규 상장 재호출 — {_why}", "" if _good else _out[-300:])
# GITHUB_TOKEN 으로 부른 실행(워치독이 켠 백필 청크 · self-chain)은 끝나도 workflow_run 이 생기지 않는다(11/16 확인) — 직접 부른다
# 워치독이 다시 부른 신규 상장 작업도 같다(2026-11-17 영광와이케이엠씨 — 종목 페이지에는 리포트가 나왔으나 목록에 오르지 않았다)
# 배치 회수도 같다(2026-11-18 — 공시 트리거 · 리포트 v2 가 GITHUB_TOKEN 으로 회수를 부른다).
def _perm(wf, job):
    """작업(job) 권한 — 없으면 작업 파일 전체 권한."""
    return (job.get("permissions") or wf.get("permissions") or {})


for _wfn, _what in (("generate_reports_v2.yml", "리포트 v2"), ("new_listings.yml", "신규 상장"),
                    ("collect_batch.yml", "배치 회수")):
    _wf = yaml.safe_load((_WFD / _wfn).read_text(encoding="utf-8"))
    _jobs = _wf["jobs"]
    _hit = [(j, s) for j in _jobs.values() for s in j.get("steps", [])
            if "gh workflow run reports_watchdog.yml -f sync_only=true" in (s.get("run") or "")]
    _job, _ask = _hit[0] if len(_hit) == 1 else ({}, {})
    _st = _job.get("steps", [])
    _iC = next((i for i, s in enumerate(_st) if "push_main.sh" in (s.get("run") or "")), None)
    ok(len(_hit) == 1 and "github-actions[bot]" in str(_ask.get("if")) and "refs/heads/main" in str(_ask.get("if"))
       and "always()" in str(_ask.get("if")) and "data/reports_v2" in _ask["run"]
       and _perm(_wf, _job).get("actions") == "write"
       and _iC is not None and _st.index(_ask) == _iC + 1,
       f"{_what} — GITHUB_TOKEN 으로 불린 실행은 리포트를 썼을 때 커밋 바로 뒤에서 워치독(정리만)을 직접 부른다(작업 권한 actions: write)",
       str(_ask.get("if")) if _ask else "단계 없음")

# 교정 배치 회수가 예약 지연으로 늦지 않게(2026-11-18) — 회수 예약(30분마다)이 실제로는 몇 시간에 한 번만 돌아, 11/17 01:50 에 공시
# 트리거가 맡긴 교정 53편이 몇 시간 동안 저장되지 않았다. 배치를 맡긴 작업이 회수를 곧바로 부르고, 회수는 배치가 끝날 때까지 기다린다.
import wait_batches as WB  # noqa: E402


class _FakeBatches:
    def __init__(self, seq):
        self.seq, self.calls = {k: list(v) if isinstance(v, list) else v for k, v in seq.items()}, []
        self.messages = types.SimpleNamespace(batches=self)

    def retrieve(self, bid):
        self.calls.append(bid)
        s = self.seq[bid]
        if isinstance(s, Exception):
            raise s
        return types.SimpleNamespace(processing_status=s.pop(0) if len(s) > 1 else s[0])


def _clock():
    t = {"now": 0.0}
    return (lambda: t["now"]), (lambda sec: t.__setitem__("now", t["now"] + sec)), t


_pend = [(None, {"batch_id": "B1", "repair": {"batch_id": "R1"}}), (None, {"batch_id": "B2"}),
         (None, {"batch_id": "B3", "repair": {"batch_id": "R1"}})]
ok(WB.targets(_pend) == ["R1", "B2"], "배치 기다리기 — 보정을 기다리는 주문은 보정 배치, 아니면 본 배치(겹침 없이)", str(WB.targets(_pend)))
_now, _sleep, _t = _clock()
_fc = _FakeBatches({"R1": ["in_progress", "in_progress", "ended"], "B2": ["ended"]})
_left = WB.wait(_fc, ["R1", "B2"], 2700, step=60, now=_now, sleep=_sleep, say=lambda *_: None)
ok(_left == [] and _t["now"] == 120 and _fc.calls.count("B2") == 1,
   "배치 기다리기 — 끝난 배치는 다시 보지 않고, 모두 끝나면 곧바로 멈춘다", f"{_left} · {_t['now']}초 · {_fc.calls}")
_now, _sleep, _t = _clock()
_left = WB.wait(_FakeBatches({"R1": ["in_progress"]}), ["R1"], 150, step=60, now=_now, sleep=_sleep, say=lambda *_: None)
ok(_left == ["R1"] and _t["now"] <= 150, "배치 기다리기 — 한도를 넘기지 않고 끝나지 않은 배치를 돌려준다", f"{_left} · {_t['now']}초")
_now, _sleep, _t = _clock()
_left = WB.wait(_FakeBatches({"X": RuntimeError("없음")}), ["X"], 2700, step=60, now=_now, sleep=_sleep, say=lambda *_: None)
ok(_left == [] and _t["now"] == 0, "배치 기다리기 — 상태를 받지 못한 배치는 기다리지 않는다(회수가 판단한다)", f"{_left} · {_t['now']}초")

_cb = yaml.safe_load((_WFD / "collect_batch.yml").read_text(encoding="utf-8"))
_cbon = _cb.get("on") or _cb.get(True) or {}
_cbjob = next(iter(_cb["jobs"].values()))
_cbst = _cbjob["steps"]
_wait = [s for s in _cbst if "wait_batches.py" in (s.get("run") or "")]
ok(((_cbon.get("workflow_dispatch") or {}).get("inputs") or {}).get("wait_min") is not None
   and len(_wait) == 1 and "${{" not in _wait[0]["run"] and "inputs.wait_min" in str((_wait[0].get("env") or {}).get("WAIT_MIN"))
   and "*[!0-9]*" in _wait[0]["run"] and "git reset -q --hard FETCH_HEAD" in _wait[0]["run"]
   and int(_cbjob.get("timeout-minutes", 0)) >= 80
   and _cbst.index(_wait[0]) < next(i for i, s in enumerate(_cbst) if "generate_reports_v2.py pickup" in (s.get("run") or "")),
   "배치 회수 — 손 · 다른 작업이 부른 실행은 배치가 끝날 때까지 기다렸다(입력은 숫자만 · 최대 50분) 최신 저장소에서 받는다",
   str(_wait[0].get("if")) if _wait else "단계 없음")
for _wfn, _what in (("filing_reports.yml", "공시 트리거"), ("generate_reports_v2.yml", "리포트 v2")):
    _wf = yaml.safe_load((_WFD / _wfn).read_text(encoding="utf-8"))
    _hit = [(j, s) for j in _wf["jobs"].values() for s in j.get("steps", [])
            if "gh workflow run collect_batch.yml -f wait_min=45" in (s.get("run") or "")]
    _job, _ask = _hit[0] if len(_hit) == 1 else ({}, {})
    _st = _job.get("steps", [])
    _iC = next((i for i, s in enumerate(_st) if "push_main.sh" in (s.get("run") or "")), None)
    ok(len(_hit) == 1 and "always()" in str(_ask.get("if")) and "refs/heads/main" in str(_ask.get("if"))
       and "pending_batches" in _ask["run"] and _perm(_wf, _job).get("actions") == "write"
       and _iC is not None and _st.index(_ask) > _iC,
       f"{_what} — 커밋 뒤 받을 배치가 있으면 배치 회수를 곧바로 부른다(45분까지 기다림 · main 에서만)",
       str(_ask.get("if")) if _ask else "단계 없음")

# 회수가 다음 교정 회차를 새로 주문했을 때만 자기를 다시 부른다 — 그 단계를 가짜 gh 와 상태 파일로 실제로 돌린다.
_nx = [s for s in _cbst if "gh workflow run collect_batch.yml -f wait_min=45" in (s.get("run") or "")]
ok(len(_nx) == 1 and "steps.gate.outputs.repairs" in str((_nx[0].get("env") or {}).get("BEFORE_REPAIRS")),
   "배치 회수 — 다음 교정 회차 요청 단계가 있고, 실행 전 보정 배치 목록과 견준다", str(_nx[0].get("env")) if _nx else "단계 없음")


def _next_round(states, before):
    with tempfile.TemporaryDirectory() as d:
        Path(d, "scripts").mkdir()
        Path(d, "scripts", "_reports_state.py").write_text((HERE.parent / "_reports_state.py").read_text(encoding="utf-8"),
                                                            encoding="utf-8")
        Path(d, "data", "batches_v2").mkdir(parents=True)
        for name, st in states.items():
            Path(d, "data", "batches_v2", f"{name}.json").write_text(json.dumps(st), encoding="utf-8")
        Path(d, "bin").mkdir()
        Path(d, "bin", "gh").write_text('#!/bin/sh\necho "$@" >> "$FAKE_LOG"\n', encoding="utf-8")
        Path(d, "bin", "gh").chmod(0o755)
        env = dict(os.environ, PATH=f"{d}/bin:{os.environ['PATH']}", FAKE_LOG=f"{d}/log", BEFORE_REPAIRS=before)
        r = subprocess.run(["bash", "-e", "-c", _nx[0]["run"]], cwd=d, env=env, capture_output=True, text=True)
        log = Path(d, "log").read_text(encoding="utf-8") if Path(d, "log").exists() else ""
        return r.returncode, "workflow run collect_batch.yml -f wait_min=45" in log, r.stdout + r.stderr


if _nx:
    _two = {"msgbatch_a": {"batch_id": "msgbatch_a", "repair": {"batch_id": "msgbatch_r2"}},
            "msgbatch_b": {"batch_id": "msgbatch_b", "collected": "2026-11-18 03:00", "repair": {"batch_id": "msgbatch_rX"}}}
    for _before, _want, _why in (("msgbatch_r1", True, "새 교정 회차를 주문했다 → 다시 부른다"),
                                 ("msgbatch_r2", False, "보정 배치가 그대로다(끝나지 않은 배치) → 부르지 않는다"),
                                 ("", True, "처음 맡긴 교정 회차 → 다시 부른다")):
        _rc, _called, _out = _next_round(_two, _before)
        ok(_rc == 0 and _called == _want, f"배치 회수 다음 회차 — {_why}", "" if _rc == 0 and _called == _want else _out[-300:])
    _rc, _called, _out = _next_round({"msgbatch_c": {"batch_id": "msgbatch_c", "collected": "2026-11-18 03:00"}}, "")
    ok(_rc == 0 and not _called, "배치 회수 다음 회차 — 받을 배치가 없으면 부르지 않는다", "" if _rc == 0 and not _called else _out[-300:])

print(f"\n통과 {passed} · 실패 {failed}")
sys.exit(1 if failed else 0)
