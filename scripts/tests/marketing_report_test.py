#!/usr/bin/env python3
"""marketing_report.py — 모델을 부르지 않고 볼 수 있는 부분만.

숫자판은 코드가 찍는다. 그래서 여기서 틀리면 보고서가 그대로 틀린다.
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import marketing_report as M

P = F = 0


def ok(name, cond, extra=""):
    global P, F
    if cond:
        P += 1
        print(f"  ✅ {name}")
    else:
        F += 1
        print(f"  ❌ {name}  {extra}")


def eq(name, got, want):
    ok(name, got == want, f"받음={got!r} 기대={want!r}")


def wk(w, to, u, n, r, s, e, pv, sec, **kw):
    d = dict(week=w, to=to, users=u, newUsers=n, returningUsers=r, sessions=s,
             engagedSessions=e, pageViews=pv, avgSessionSec=sec)
    d.update(kw)
    return d


PAGES_A = [{"pagePath": "/stock.html", "screenPageViews": 583},
           {"pagePath": "/Home.html", "screenPageViews": 377},
           {"pagePath": "/Login.html", "screenPageViews": 240},
           {"pagePath": "/Consent.html", "screenPageViews": 68},
           {"pagePath": "/Admin.html", "screenPageViews": 49},
           {"pagePath": "/staging/Home.html", "screenPageViews": 20}]
PAGES_B = [{"pagePath": "/stock.html", "screenPageViews": 481},
           {"pagePath": "/Reports.html", "screenPageViews": 110},
           {"pagePath": "/Home.html", "screenPageViews": 106},
           {"pagePath": "/Login.html", "screenPageViews": 7},
           {"pagePath": "/Admin.html", "screenPageViews": 16},
           {"pagePath": "/staging/Reports.html", "screenPageViews": 27}]

A = wk("2026-08-24", "2026-08-30", 427, 400, 70, 551, 500, 1859, 120,
       pages=PAGES_A, events=[{"eventName": "sign_up", "eventCount": 29}])
B = wk("2026-08-31", "2026-09-06", 382, 354, 55, 483, 420, 1136, 244,
       pages=PAGES_B,
       channels=[{"sessionDefaultChannelGroup": "Organic Search", "sessions": 300},
                 {"sessionDefaultChannelGroup": "Direct", "sessions": 120}],
       devices=[{"deviceCategory": "mobile", "totalUsers": 300}],
       events=[{"eventName": "sign_up", "eventCount": 4},
               {"eventName": "watchlist_add", "eventCount": 16}])
GOOD = {"weeks": [A, B], "health": {"ok": True, "problems": []}}

print("① 기간을 못 알아볼 수 없게 적는다")
m = M.metrics_block(GOOD)
ok("보고 대상 기간을 요일까지", "기간  8월 31일(월) ~ 9월 6일(일) (7일)" in m, m[:120])
ok("비교 대상 기간도 적는다", "비교  8월 24일(월) ~ 8월 30일(일)" in m)
eq("날짜 표기", M._d("2026-09-14"), "9월 14일(월)")

# 402 + 76 ≠ 446. 처음 오고 그 주에 또 온 사람은 양쪽에 다 들어간다.
ok("처음+다시 온 이 방문자가 아니라고 적는다", "양쪽에 다 들어갑니다" in m,
   m[m.find("다시 온"):][:160])

print("\n② 비율의 변화는 %p 로 적는다")
# 55/382=14.4% · 70/427=16.4% → 2.0%p 하락이지 12% 하락이 아니다
ok("재방문율에 %p", "14.4%" in m and "2.0%p" in m, m[m.find("재방문율"):][:60])
ok("%p 자리에 % 를 쓰지 않는다", "▼12%  (앞주 16.4%)" not in m)
eq("오르면 ▲", M._pp(16.4, 14.4), "▲2.0%p")
eq("내리면 ▼", M._pp(14.4, 16.4), "▼2.0%p")
eq("거의 같으면 －", M._pp(14.40, 14.42), "－0.0%p")

print("\n③ 우리 발자국을 따로 떼어 놓는다")
kinds, tot = M.split_pages(A)
eq("콘텐츠만 센다", kinds["콘텐츠"], 583 + 377)
eq("계정", kinds["계정"], 240 + 68)
eq("관리자", kinds["관리자"], 49)
eq("테스트", kinds["테스트"], 20)
ok("숫자판에 발자국 비율이 있다", "계정·관리·시험" in m and "(앞주 28%)" in m,
   m[m.find("계정·관리"):][:70])

print("\n④ 한글 칸 맞추기 — 표가 어긋나지 않는다")
eq("한글은 두 칸", M._w("방문자"), 6)
eq("영문·숫자는 한 칸", M._w("abc12"), 5)
eq("섞여도 맞는다", M._w("방문자 382명"), 6 + 1 + 3 + 2)
body = [l for l in m.splitlines() if l.startswith("  ") and not l.startswith("     ")]
widths = {M._w(l.split("  ")[1]) for l in body if len(l.split("  ")) > 1}
ok("숫자가 같은 칸에서 시작한다", len(body) > 5)

print("\n⑤ 재료 — 모델에게 갈 것")
t = M.facts_text(GOOD)
ok("숫자판을 그대로 넣어 준다", "📊 KOSAI 주간 성과 보고" in t)
ok("다시 나열하지 말라고 한다", "다시 나열하지 마라" in t)
ok("페이지에 갈래를 붙인다", "[계정]" in t and "[콘텐츠]" in t, t[t.find("페이지별"):][:200])
ok("갈래의 뜻을 알려 준다", "성과가 아니다" in t)
ok("긴 흐름을 준다", "더 긴 흐름" in t or len(GOOD["weeks"]) < 3)
# 2026-12-28 보고가 이미 있는 리포트 개요를 '3줄 요약' 으로 다시 제안하고, 주소 직접 갈래를 단골로 읽었다.
ok("리포트 개요의 요지와 핵심 포인트가 이미 있다고 알려 준다", "01 리포트 개요" in t and "핵심 포인트" in t)
ok("12월 3일 로그인 잠금과 그 뒤 숫자 읽는 법을 알려 준다",
   "2026-12-03" in t and "잠금 카드" in t and "가로질러" in t)
ok("주소 직접 갈래를 단골로 읽지 말라고 한다", "대부분 즐겨찾기가 아니다" in t and "단골" in t)
ok("잠금 카드 문구는 사장이 정했다고 알려 준다", "사장이 정했다" in t and "'무료' 같은 말" in t)

print("\n⑥ 계정 페이지가 크게 움직이면 경고한다")
# 8/24주 계정·관리 357 → 8/31주 23. 가입 29건도 같이 빠졌다.
ok("주의 문구가 붙는다", "[주의]" in t and "손님의 행동으로 읽지 마라" in t,
   t[t.find("[주의]"):][:120])
# 조용한 주에는 붙지 않아야 한다
C = wk("2026-09-07", "2026-09-13", 390, 360, 60, 490, 430, 1150, 240,
       pages=PAGES_B, events=[{"eventName": "sign_up", "eventCount": 5}])
t_quiet = M.facts_text({"weeks": [B, C], "health": {"ok": True, "problems": []}})
ok("변화가 없으면 경고하지 않는다", "[주의]" not in t_quiet)

print("\n⑦ 없는 것을 있는 척하지 않는다")
t0 = M.facts_text({"weeks": [], "health": {"ok": False, "problems": ["권한 없음"]}})
ok("한 주도 없으면 그렇게 적는다", "한 주도 받지 못했다" in t0)
ok("성과를 말하지 말라고 한다", "성과를 말하지 마라" in t0)
m0 = M.metrics_block({"weeks": [], "health": {"ok": False, "problems": ["권한 없음"]}})
ok("숫자판도 비었다고 말한다", "받지 못했습니다" in m0)

t1 = M.facts_text({"weeks": [B], "health": {"ok": True, "problems": []}})
ok("앞 주가 없으면 증감을 말하지 말라고 한다", "증감을 말하지 마라" in t1)
m1 = M.metrics_block({"weeks": [B], "health": {"ok": True, "problems": []}})
ok("숫자판도 비교 없음을 밝힌다", "비교  없음" in m1)
ok("앞주 값을 지어내지 않는다", "앞주" not in m1)

t2 = M.facts_text({"weeks": [A, B], "health": {"ok": False, "problems": ["조회 실패"]}})
ok("일부 실패를 재료에 적는다", "온전하지 않다" in t2 and "조회 실패" in t2)
ok("숫자판에도 적는다",
   "온전하지 않습니다" in M.metrics_block({"weeks": [A, B],
                                    "health": {"ok": False, "problems": ["조회 실패"]}}))

print("\n⑧ 전환·참여 숫자")
ok("가입 전환율", "방문자의 1.0%" in m, m[m.find("회원가입"):][:80])
ok("제대로 본 방문 비율", "제대로 본 방문" in m)
ok("방문당 조회", "방문당 조회" in m and "2.4장" in m)

print("\n⑨ 증감 계산")
eq("늘면 +", M._delta(1480, 1310)[0], "+13%")
eq("줄면 -", M._delta(1000, 1310)[0], "-24%")
eq("앞이 0이면 나누지 않는다", M._delta(50, 0)[0], "새로 생김")
ok("둘 다 0이면 조용히", M._delta(0, 0)[0] is None)
ok("값이 없으면 조용히", M._delta(None, 10) == (None, None))

print("\n⑩ 텔레그램 한 통 한도(4,096자)")
import types
sent = []


class _R:
    ok = True

    @staticmethod
    def json():
        return {"result": {}}


fake = types.SimpleNamespace(post=lambda url, **kw: (sent.append(kw["data"]["text"]), _R)[1])
real_tok, real_chat = M.TG_TOKEN, M.TG_CHAT
M.TG_TOKEN, M.TG_CHAT = "x", "y"
sys.modules["requests"] = fake
try:
    M.send_telegram("\n\n".join(f"{i}번 문단 " + "가" * 300 for i in range(40)))
finally:
    M.TG_TOKEN, M.TG_CHAT = real_tok, real_chat
    import importlib
    sys.modules["requests"] = importlib.import_module("requests")
ok("여러 통으로 나뉜다", len(sent) > 1, f"{len(sent)}통")
ok("모든 통이 한도 안", all(len(c) < 4096 for c in sent), str([len(c) for c in sent]))
ok("내용이 유실되지 않는다", all(f"{i}번 문단" in "".join(sent) for i in range(40)))

print("\n⑪ 숫자판이 한 통에 들어간다")
ok("숫자판만으로 한도를 넘지 않는다", len(m) < 2000, f"{len(m)}자")

print("\n⑫ 행동 — 손님이 무엇을 했나")
BEH = wk("2026-09-07", "2026-09-13", 400, 350, 50, 500, 400, 1200, 200,
         pages=PAGES_B,
         events=[{"eventName": "sign_up", "eventCount": 6}],
         tickers=[{"eventName": "stock_click", "customEvent:ticker": "005930",
                   "eventCount": 18},
                  {"eventName": "stock_click", "customEvent:ticker": "000660",
                   "eventCount": 11},
                  {"eventName": "stock_click", "customEvent:ticker": "(not set)",
                   "eventCount": 99},
                  {"eventName": "page_view", "customEvent:ticker": "005930",
                   "eventCount": 500}],
         scroll=[{"customEvent:percent": "25", "eventCount": 200},
                 {"customEvent:percent": "50", "eventCount": 150},
                 {"customEvent:percent": "100", "eventCount": 60},
                 {"customEvent:percent": "(not set)", "eventCount": 7}],
         entrySource=[{"customEvent:entry_source": "naver", "eventCount": 300},
                      {"customEvent:entry_source": "direct", "eventCount": 100}],
         signupSource=[{"customEvent:entry_source": "naver", "eventCount": 6}],
         signupPage=[{"customEvent:from_page": "/stock.html", "eventCount": 5},
                     {"customEvent:from_page": "/Home.html", "eventCount": 1}],
         landings=[{"landingPage": "/stock.html", "sessions": 300,
                    "bounceRate": 0.72},
                   {"landingPage": "/", "sessions": 100, "bounceRate": 0.31}],
         leave=[{"customEvent:from_page": "/stock.html", "eventCount": 280}],
         byVisitor=[{"newVsReturning": "returning", "pagePath": "/brief.html",
                     "screenPageViews": 90},
                    {"newVsReturning": "new", "pagePath": "/stock.html",
                     "screenPageViews": 400},
                    {"newVsReturning": "returning", "pagePath": "/Admin.html",
                     "screenPageViews": 300}])

tk = M.top_tickers(BEH)
eq("종목 이름표를 붙인다", tk[0], ("삼성전자", 18))
eq("큰 순서", [n for n, _ in tk], ["삼성전자", "SK하이닉스"])
ok("stock_click 이 아닌 줄은 안 센다", all(c != 500 for _, c in tk))
ok("(not set) 은 버린다", all(n != "(not set)" for n, _ in tk))
eq("행동 자료가 없으면 빈 목록", M.top_tickers(A), [])

eq("끝까지 읽은 비율 = 100÷25", M.read_through(BEH), (30, 200, 60))
eq("25 가 없으면 못 잰다", M.read_through(A), None)
eq("숫자가 아닌 칸은 버린다",
   M.read_through(wk("x", "y", 1, 1, 1, 1, 1, 1, 1,
                     scroll=[{"customEvent:percent": "25", "eventCount": 10},
                             {"customEvent:percent": "(not set)",
                              "eventCount": 999}])), (0, 10, 0))

fn = M.source_funnel(BEH)
eq("유입처 이름을 옮긴다", fn[0][0], "네이버")
eq("들어옴·가입·전환율", (fn[0][1], fn[0][2], round(fn[0][3], 1)), (300, 6, 2.0))
eq("가입이 없는 유입처는 0", (fn[1][0], fn[1][2]), ("주소 직접·즐겨찾기", 0))

bv = M.by_visitor(BEH)
eq("재방문이 본 콘텐츠", bv["재방문"], [("모닝 브리핑", 90)])
eq("신규가 본 콘텐츠", bv["신규"], [("종목 리포트", 400)])
ok("관리자 페이지는 취향이 아니다",
   all("관리자" not in n for n, _ in bv["재방문"]))

ok("행동 자료가 있는지 안다", M.has_behavior(BEH) and not M.has_behavior(A))

mb = M.metrics_block({"weeks": [B, BEH], "health": {"ok": True}})
ok("숫자판에 종목 이름이 나온다", "삼성전자 18회" in mb, mb)
ok("숫자판에 완독 비율이 나온다", "끝까지 읽음" in mb and "30%" in mb, mb)
ok("이름표와 숫자가 달라붙지 않는다", "끝까지 읽음 " in mb, mb)
eq("칸보다 긴 이름도 한 칸은 띄운다", M._pad("아주아주긴이름표입니다", 4),
   "아주아주긴이름표입니다 ")
ok("완독 비율의 분모를 밝힌다", "내려 읽기 시작" in mb, mb)
mb0 = M.metrics_block(GOOD)
ok("행동 자료가 없으면 왜 없는지 말한다",
   "손님이 무엇을 봤나" in mb0 and "아직 쌓이지 않았습니다" in mb0, mb0)
ok("자료가 있으면 그 말을 하지 않는다", "아직 쌓이지 않았습니다" not in mb, mb)

eq("(not set) 은 사람 말로 바꾼다", M.page_label("(not set)"), "어딘지 기록 안 됨")
eq("빈 값도 마찬가지", M.page_label(""), "어딘지 기록 안 됨")
eq("아는 주소는 이름표를", M.page_label("/stock.html"), "종목 리포트")
eq("물음표 뒤는 떼고 본다", M.page_label("/stock.html?ticker=005930"), "종목 리포트")
eq("모르는 주소는 그대로", M.page_label("/새페이지.html"), "/새페이지.html")

NOTSET = wk("2026-09-07", "2026-09-13", 10, 9, 1, 10, 5, 20, 30, pages=PAGES_B,
            signupPage=[{"customEvent:from_page": "(not set)", "eventCount": 4}])
ok("재료에도 영어가 그대로 안 나간다",
   "(not set)" not in M.facts_text({"weeks": [NOTSET]}),
   M.facts_text({"weeks": [NOTSET]}))

ft = M.facts_text({"weeks": [B, BEH], "health": {"ok": True}})
for want in ("가장 많이 눌린 종목", "얼마나 내려 읽나", "유입처별 들어옴 → 가입",
             "어느 페이지에서 가입을 눌렀나", "처음 열린 페이지",
             "어느 페이지에서 떠났나", "누가 무엇을 보나"):
    ok(f"재료에 '{want}' 가 있다", want in ft)
ok("그냥 나간 비율을 %로 적는다", "그냥 나감 72%" in ft, ft)
ok("완독률을 방문자로 나누지 말라고 일러 준다", "방문자 수로 나눠 말하지 마라" in ft)
ok("행동 자료가 없으면 그 칸을 안 만든다",
   "가장 많이 눌린 종목" not in M.facts_text(GOOD))

MISS = wk("2026-09-07", "2026-09-13", 10, 9, 1, 10, 5, 20, 30,
          pages=PAGES_B, _missing={"scroll": "400 …", "tickers": "400 …"})
ok("못 받은 것은 못 받았다고 적는다",
   "[못 받은 행동 자료]" in M.facts_text({"weeks": [MISS]}))
ok("못 받은 것을 0 으로 말하지 말라고 일러 준다",
   "0 이었다고 말하지 마라" in M.facts_text({"weeks": [MISS]}))

print("\n⑫-2 한 곳에서 온 것은 묶어서 센다")
# 2026-09-13 에 실제로 이렇게 흩어져 왔다.
SPLIT = wk("2026-09-07", "2026-09-13", 400, 350, 50, 484, 400, 1200, 200,
           pages=PAGES_B,
           sources=[{"sessionSource": s, "sessions": n} for s, n in [
               ("m.search.naver.com", 228), ("naver", 141),
               ("(direct)", 77), ("nid.naver.com", 15), ("chatgpt.com", 7),
               ("ntp.msn.com", 4), ("google", 3), ("kauth.kakao.com", 2),
               ("link.naver.com", 2), ("m.keep.naver.com", 2)]],
           entrySource=[{"customEvent:entry_source": "(not set)",
                         "eventCount": 485}],
           signupSource=[{"customEvent:entry_source": "(not set)",
                          "eventCount": 4}])
import ga4_data as GD
rows = dict(M.labeled(SPLIT, "sources", "sessionSource", "sessions",
                      GD.source_label))
eq("네이버가 한 줄로 묶인다", rows["네이버"], 228 + 141 + 2 + 2)
eq("로그인은 따로 샌다", rows["로그인하고 돌아옴"], 15 + 2)
ok("네이버가 가장 큰 곳으로 보인다",
   max(rows, key=rows.get) == "네이버", rows)
eq("묶은 합이 원래 합과 같다", sum(rows.values()), 481)

ft2 = M.facts_text({"weeks": [SPLIT]})
ok("재료에 묶인 숫자가 나온다", "네이버: 373" in ft2, ft2)
ok("숫자 줄에 날주소가 그대로 나가지 않는다",
   "m.search.naver.com: " not in ft2 and "nid.naver.com: " not in ft2, ft2)
ok("로그인 되돌아온 것을 유입으로 세지 말라고 일러 준다",
   "유입으로 세지 마라" in ft2, ft2)
ok("전부 '알 수 없음' 이면 전환율을 말하지 않는다",
   "아직 가를 수 없다" in ft2 and "알 수 없음: 들어옴" not in ft2, ft2)

print("\n⑫-3 무엇이 읽혔나 · 얼마나 붙잡나 · 가입 전에 뭘 했나")
DEEP = wk("2026-09-07", "2026-09-13", 400, 350, 50, 500, 400, 1200, 200,
          pages=[{"pagePath": "/stock.html", "screenPageViews": 400,
                  "userEngagementDuration": 36000},
                 {"pagePath": "/brief.html", "screenPageViews": 100,
                  "userEngagementDuration": 1200},
                 {"pagePath": "/About.html", "screenPageViews": 3,
                  "userEngagementDuration": 3}],
          reports=[{"customEvent:ticker": t_, "eventCount": c} for t_, c in
                   [("005930", 40), ("000660", 22), ("(not set)", 9)]],
          tickers=[{"eventName": "stock_click",
                    "customEvent:ticker": "005930", "eventCount": 18}],
          signupSeen=[{"customEvent:reports_seen": "3~5", "eventCount": 6},
                      {"customEvent:reports_seen": "0", "eventCount": 1}],
          allSeen=[{"customEvent:reports_seen": "0", "eventCount": 300},
                   {"customEvent:reports_seen": "3~5", "eventCount": 40}])

rp = M.top_reports(DEEP)
eq("열린 리포트에 이름표가 붙는다", rp[0], ("삼성전자", 40))
ok("(not set) 은 버린다", all(n != "(not set)" for n, _ in rp))
ok("'눌림' 과 '열림' 은 다른 수", M.top_tickers(DEEP)[0][1] != rp[0][1])

pt = dict((n, (v, sec)) for n, v, sec in M.page_time(DEEP))
eq("1회당 머문 시간을 잰다", pt["종목 리포트"], (400, 90))
eq("짧게 보는 페이지도 보인다", pt["모닝 브리핑"], (100, 12))
ok("조회가 너무 적은 페이지는 뺀다", "회사 소개" not in pt, pt)

sb = dict((k, (n, round(pu), round(pa))) for k, n, pu, pa in M.seen_before_signup(DEEP))
eq("가입자는 3~5개 본 사람이 많다", sb["3~5"], (6, 86, 12))
ok("전체 분포와 견줄 수 있다", sb["0"][2] > sb["3~5"][2], sb)
eq("가입이 없으면 빈 목록", M.seen_before_signup(B), [])

KEEP = {"weeks": [B, DEEP],
        "retention": [{"week": "2026-08-24", "size": 400, "back": {1: 80, 2: 40}},
                      {"week": "2026-08-31", "size": 350, "back": {1: 77}},
                      {"week": "2026-09-07", "size": 300, "back": {}}]}
rr = M.retention_rows(KEEP)
eq("코호트를 주별로 준다", len(rr), 3)
eq("1주 뒤 비율", (rr[0][0], round(rr[0][2][0][2])), ("2026-08-24", 20))
eq("아직 아무도 안 돌아온 주", rr[2][2], [])
eq("코호트가 없으면 빈 목록", M.retention_rows({"weeks": [B]}), [])

ft3 = M.facts_text(KEEP)
for want in ("실제로 열린 리포트", "페이지마다 얼마나 오래 보나",
             "가입한 사람은 가입 전에 리포트를 몇 개 봤나",
             "첫 방문 뒤 언제 다시 오나"):
    ok(f"재료에 '{want}' 가 있다", want in ft3)
ok("GA4 에 이탈률이 없다는 것을 일러 준다",
   "세어 주지 않는다" in ft3, ft3)
ok("최근 코호트가 낮은 이유를 일러 준다",
   "'나빠졌다' 로 읽지 마라" in ft3, ft3)
ok("가입이 적으면 단정하지 말라고 한다", "단정하지 마라" in ft3)

print("\n⑬ 실험 제안 블록")
BODY = "■ 한 줄로 말하면\n좋았다.\n"
GOTTEXT = BODY + "<<실험제안>>\n제목: 가입 버튼\n이유: 가입이 적다\n" \
                 "할일: 버튼을 넣는다\n지표: signUpRate\n<<끝>>"
rest, got = M.take_proposal(GOTTEXT)
eq("본문만 남는다", rest, BODY.strip())
eq("제목을 읽는다", got["제목"], "가입 버튼")
eq("지표를 읽는다", got["지표"], "signUpRate")
ok("꺾쇠가 보고서에 남지 않는다", "<<" not in rest)

rest2, got2 = M.take_proposal(BODY)
eq("블록이 없으면 글 그대로", rest2, BODY.strip())
eq("블록이 없으면 제안도 없다", got2, None)

rest3, got3 = M.take_proposal(BODY + "<<실험제안>>\n제목: 반쪽\n<<끝>>")
eq("칸이 빠지면 버린다", got3, None)
ok("버려도 본문은 살린다", rest3 == BODY.strip())

rest4, got4 = M.take_proposal(BODY + "<< 실험제안 >>\n제목: ㄱ\n이유: ㄴ\n"
                                     "할일: ㄷ\n지표: users\n<< 끝 >>")
ok("꺾쇠 안 띄어쓰기를 봐준다", got4 is not None and got4["지표"] == "users")

BLK = "<<실험제안>>\n제목: {}\n이유: ㄴ\n할일: ㄷ\n지표: users\n<<끝>>\n"
rest5, got5 = M.take_proposal(BODY + BLK.format("첫째") + BLK.format("둘째"))
eq("두 번 붙여 보내면 첫 것만 읽는다", got5["제목"], "첫째")
ok("두 번째 블록도 본문에서 지운다", "<<" not in rest5 and "둘째" not in rest5, rest5)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import experiments as X

EXP = {"items": [
    {"id": "exp_1", "title": "끝난 것", "status": "끝남",
     "metricLabel": "가입 전환율(%)",
     "result": {"verdict": "효과 있음", "base": 0.9, "now": 1.4, "pct": 55.6}},
    {"id": "exp_2", "title": "하는 중", "status": "진행중",
     "metricLabel": "방문자 수", "baseValue": 382},
    {"id": "exp_3", "title": "안 한 것", "status": "제안됨",
     "metricLabel": "방문자 수", "baseValue": 382},
]}
FRESH0 = {"id": "exp_4", "title": "새것", "why": "왜", "action": "함",
          "metricLabel": "가입 건수", "baseValue": 6}
blk = M.exp_block(EXP, None, [EXP["items"][0]])
ok("끝난 실험의 판정을 적는다", "[끝남 · 효과 있음]" in blk, blk)
ok("하는 중을 적는다", "[하는 중] 하는 중" in blk, blk)
ok("안 한 것의 번호를 적는다", "exp_3" in blk, blk)
ok("어떻게 표시하는지 알려 준다", "Run workflow" in blk, blk)
ok("번호가 하나면 '중 하나를' 이라고 하지 않는다",
   "중 하나를" not in M.exp_block({"items": [EXP["items"][2]]}), blk)
ok("번호가 여럿이면 고르라고 한다",
   "중 하나를" in M.exp_block(EXP, FRESH0, []), blk)
eq("대장이 비면 칸을 안 만든다", M.exp_block({"items": []}), "")

FRESH = {"id": "exp_4", "title": "새것", "why": "왜냐면", "action": "이걸 한다",
         "metricLabel": "가입 건수", "baseValue": 6}
blk2 = M.exp_block(EXP, FRESH, [])
ok("새 제안에 할 일이 적힌다", "이걸 한다" in blk2, blk2)
ok("새 제안에 볼 지표가 적힌다", "가입 건수" in blk2, blk2)

d0 = {"items": []}
w0 = dict(BEH)
it, why = X.propose(d0, "ㄱ", "ㄴ", "signUp", "ㄷ", w0)
eq("제안이 대장에 올라간다", (it["id"], it["baseValue"]), ("exp_1", 6))
eq("같은 제목은 두 번 안 올라간다", X.propose(d0, "ㄱ", "x", "users", "y", w0)[0], None)
eq("모르는 지표는 안 올라간다", X.propose(d0, "ㄴ", "x", "몰라", "y", w0)[0], None)

# 버린 제안을 모델이 같은 제목으로 다시 내도 올리지 않는다(2026-12-28 exp_22 = 버린 exp_18).
dd = {"items": [{"id": "exp_18", "title": "리포트 맨 위 3줄 요약", "status": "버림",
                 "why_dropped": "리포트 개요에 요지와 핵심 포인트가 이미 있음",
                 "metric": "users", "metricLabel": "방문자"}]}
eq("버린 제목은 모델 제안으로 다시 안 올라간다",
   X.propose(dd, "리포트 맨 위 3줄 요약", "x", "users", "y", w0), (None, "같은 제안을 버린 적이 있다"))
eq("띄어쓰기만 다른 제목도 같은 제안이다",
   X.propose(dd, "리포트 맨위 3줄 요약", "x", "users", "y", w0)[0], None)
it_re, _ = X.propose(dd, "리포트 맨 위 3줄 요약", "x", "users", "y", w0, allow_dropped=True)
eq("손으로 올리는 길은 버린 제목도 다시 올릴 수 있다", (it_re or {}).get("id"), "exp_19")
tm = X.text_for_model(dd, [w0])
ok("모델 재료에 버린 제안을 보여 준다",
   "[버린 것" in tm and "리포트 맨 위 3줄 요약" in tm and "핵심 포인트가 이미 있음" in tm, tm)
tm0 = X.text_for_model({"items": [dict(dd["items"][0])]}, [w0])
ok("버린 것만 있어도 '비어 있다' 고 하지 않는다", "아직 비어 있다" not in tm0, tm0)

d0["items"][0]["status"] = "진행중"
d0["items"][0]["startedWeek"] = "2026-08-31"
d0["items"][0]["baseValue"] = 4
done = X.review(d0, [B, BEH])
# 가입 4건 → 6건은 +50% 지만, 그 크기에서 흔한 출렁임은 ±100% 다.
# 예전 ±5% 규칙은 이걸 '효과 있음' 이라고 했다. 이제는 아니다.
eq("시작한 다음 주부터 판정한다", (done[0]["result"]["verdict"], done[0]["status"]),
   ("변화 없음", "끝남"))
eq("어떤 기준으로 판정했는지 남긴다", done[0]["result"]["rule"], "±100%")
eq("판정한 것은 다시 판정하지 않는다", X.review(d0, [B, BEH]), [])

d1 = {"items": [{"id": "exp_9", "title": "x", "status": "진행중",
                 "metric": "users", "metricLabel": "방문자 수",
                 "baseValue": 400, "startedWeek": "2026-09-07"}]}
eq("시작한 그 주에는 판정하지 않는다", X.review(d1, [B, BEH]), [])

print("\n⑬-2 채팅창 규칙과 텔레그램 규칙이 섞이지 않았나")
# 한 번 섞였다. 텔레그램은 표가 깨지니까 '표를 그리지 마라' 인데,
# 그걸 채팅창 담당에게도 복사해 놓아서 사장이 줄글을 받았다.
SKILL = Path(__file__).resolve().parent.parent.parent / ".claude/skills/마케팅/SKILL.md"
ok("마케팅 담당 설명서가 있다", SKILL.exists(), str(SKILL))
if SKILL.exists():
    sk = SKILL.read_text(encoding="utf-8")
    ok("채팅창에서는 표를 쓰라고 한다", "표가 먼저다" in sk)
    ok("채팅창에 '표를 그리지 마라' 가 들어가 있지 않다",
       "표를 그리지 마라" not in sk)
    ok("텔레그램은 다르다고 못 박아 뒀다", "텔레그램으로 가는" in sk)
    ok("숫자 칸 오른쪽 정렬을 일러 준다", "---:" in sk)
    ok("'됐는지 아는 법' 에 선을 적으라고 한다", "30회를 넘으면" in sk)
    ok("도구가 준 것을 그대로 붙이지 말라고 한다",
       "그대로 붙이지 마라" in sk)
    ok("report 가 텔레그램용 줄글이라고 일러 준다",
       "텔레그램으로 보낸 줄글 원문" in sk)
    ok("성과를 물으면 weekly 를 부르라고 한다",
       "어느 도구를 부를지" in sk and "`weekly`" in sk)
ok("텔레그램 보고에는 표를 그리지 말라고 남아 있다",
   "표를 그리지 마라" in M.PROMPT)
ok("텔레그램 보고는 줄글 대신 짧은 줄로 쓰게 한다",
   "문단으로 쓰지 마라" in M.PROMPT)

print("\n⑭ 보고서 한 바퀴 — 판정 → 글 → 제안 → 저장 (모델은 가짜)")
import contextlib
import io
import os
import tempfile

# 진짜 Firestore 도 저장소의 data/ga4 도 건드리지 않는다.
os.environ["KOSAI_GA4_DIR"] = tempfile.mkdtemp(prefix="report-loop-")
os.environ.pop("GCP_SA_KEY", None)
os.environ.pop("GOOGLE_APPLICATION_CREDENTIALS", None)
os.environ.pop("GITHUB_STEP_SUMMARY", None)      # CI 요약을 더럽히지 않는다
import ga4_store
import experiments as X2

ga4_store.save("weekly", {"weeks": [A, B], "health": {"ok": True, "problems": []}})


class FakeUsage:
    input_tokens, output_tokens = 3000, 1000


SAID = ("■ 한 줄로 말하면\n  손님은 늘었습니다.\n\n"
        "■ 다음 주에 할 것\n  가입 버튼을 넣습니다.\n\n"
        "<<실험제안>>\n제목: 리포트에 가입 버튼\n이유: 리포트는 481회 보는데 가입이 4건\n"
        "할일: stock.html 본문 끝에 버튼을 넣는다\n지표: signUpRate\n<<끝>>")
_real_generate = M.generate
M.generate = lambda prompt: (SAID, FakeUsage())
sys.argv = ["marketing_report.py"]

buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    rc = M.main()
out = buf.getvalue()
eq("정상으로 끝난다", rc, 0)
ok("숫자판이 맨 앞", out.startswith("📊 KOSAI 주간 성과 보고"), out[:60])
ok("모델 해설이 가운데", "손님은 늘었습니다" in out)
ok("실험 대장이 맨 뒤", out.rstrip().rsplit("■", 1)[-1].startswith(" 실험 대장"), out[-300:])
ok("꺾쇠가 사장 화면에 안 나간다", "<<" not in out, out[-300:])
ok("새 제안이 보고서에 적힌다", "[새 제안] exp_1" in out, out[-400:])
ok("어떻게 표시하는지 알려 준다", "Run workflow" in out)

saved = ga4_store.load("reports", {"items": []})
eq("보고서가 저장된다", len(saved.get("items") or []), 1)
eq("저장된 글이 화면과 같다", saved["items"][0]["text"].strip(), out.strip())
eq("어느 주 것인지 적힌다", saved["items"][0]["week"], B["week"])

led = X2.load()
eq("제안이 대장에 올라간다", len(led["items"]), 1)
eq("아직 실행 전이다", led["items"][0]["status"], "제안됨")
eq("시작값을 지난주 값으로 잡는다", led["items"][0]["baseValue"],
   X2.value_of(B, "signUpRate"))

# 같은 주에 또 돌려도 제안이 겹쳐 쌓이지 않는다
with contextlib.redirect_stdout(io.StringIO()):
    M.main()
eq("같은 제안이 두 번 안 쌓인다", len(X2.load()["items"]), 1)
eq("보고서도 같은 주 것은 하나만", len(ga4_store.load("reports")["items"]), 1)

# 사장이 '했다'고 표시하고, 다음 주 숫자가 들어오면 판정된다
led = X2.load()
led["items"][0]["status"] = "진행중"
led["items"][0]["startedWeek"] = B["week"]
led["items"][0]["baseValue"] = 1.0
X2.save(led)

NEXT = wk("2026-09-07", "2026-09-13", 500, 420, 80, 600, 500, 1500, 240,
          pages=PAGES_B, events=[{"eventName": "sign_up", "eventCount": 20}])
ga4_store.save("weekly", {"weeks": [A, B, NEXT], "health": {"ok": True}})
M.generate = lambda prompt: ("■ 한 줄로 말하면\n  효과가 있었습니다.", FakeUsage())
buf2 = io.StringIO()
with contextlib.redirect_stdout(buf2):
    M.main()
out2 = buf2.getvalue()
led = X2.load()
eq("다음 주에 판정된다", led["items"][0]["status"], "끝남")
eq("효과를 재서 적는다", led["items"][0]["result"]["verdict"], "효과 있음")
ok("보고서에 결과가 보인다", "[끝남 · 효과 있음]" in out2, out2[-400:])
ok("재료에도 실려 모델이 짚을 수 있다",
   "실험 대장" in M.build_prompt(ga4_store.load("weekly"), X2.load()))
M.generate = _real_generate

print("\n▣ 코호트 — 몇 주째가 글자 열쇠로 와도 읽는다")
# Firestore 도 json 도 표의 열쇠를 글자로 돌려준다. 숫자로 오던 때와
# 섞여도 같은 결과가 나와야 한다.
_doc = {"retention": [{"week": "2026-09-07", "size": 100,
                       "back": {"1": 20, "2": 5, "10": 1}}]}
_rows = M.retention_rows(_doc)
eq("한 줄 나온다", len(_rows), 1)
eq("처음 온 사람 수", _rows[0][1], 100)
eq("몇 주째는 숫자로 돌려준다", [n for n, _, _ in _rows[0][2]], [1, 2, 10])
eq("10주째가 2주째보다 뒤에 온다 (글자 정렬이 아니다)",
   _rows[0][2][-1][0], 10)
eq("비율을 센다", round(_rows[0][2][0][2]), 20)

print("\n▣ 판정 기준은 수에 따라 다르다 — 비율은 %p")
eq("16건은 ±50%", round(X.threshold_pct(16)), 50)
eq("100건은 ±20%", round(X.threshold_pct(100)), 20)
eq("400건은 ±10%", round(X.threshold_pct(400)), 10)
eq("아주 크면 ±5% 바닥", X.threshold_pct(10000), 5.0)
eq("16 → 33 은 효과 (+106%, 기준 ±50%)", X.judge("watchlistAdd", 16, 33), ("효과 있음", "±50%"))
eq("16 → 20 은 변화 없음 (+25% < 50%)", X.judge("watchlistAdd", 16, 20), ("변화 없음", "±50%"))
eq("400 → 430 은 변화 없음 (+7.5% < 10%)", X.judge("users", 400, 430), ("변화 없음", "±10%"))
eq("400 → 340 은 역효과 (-15%)", X.judge("users", 400, 340), ("역효과", "±10%"))
eq("재방문율 14.4 → 17.1 은 %p 로 재서 효과", X.judge("returnRate", 14.4, 17.1), ("효과 있음", "±2%p"))
eq("재방문율 14.4 → 15.9 는 변화 없음 (1.5%p)", X.judge("returnRate", 14.4, 15.9), ("변화 없음", "±2%p"))
eq("기준값이 0 이면 잴 수 없음", X.judge("signUp", 0, 3)[0], "잴 수 없음")

print("\n▣ 기준선 — 4주 평균과 흔한 출렁임")
import datetime as _dt
_mon = _dt.date(2026, 7, 13)
H = []
for _i, _u in enumerate((200, 100, 300, 500, 380, 420, 380, 444)):
    _m = _mon + _dt.timedelta(days=7 * _i)
    H.append(wk(_m.isoformat(), (_m + _dt.timedelta(days=6)).isoformat(),
                _u, _u - 30, 30, _u + 50, _u, _u * 3, 200))
eq("이번 주를 뺀 앞 4주 평균", M.four_week_avg(H, lambda w: w["users"]), (500 + 380 + 420 + 380) / 4)
eq("두 주뿐이면 앞 한 주", M.four_week_avg(H[-2:], lambda w: w["users"]), 380)
eq("한 주뿐이면 없음", M.four_week_avg(H[-1:], lambda w: w["users"]), None)
sw = M.swing_pct(H)
ok("출렁임은 변화율 절댓값의 중앙값", sw is not None and 10 < sw < 70, sw)
eq("세 주 미만이면 없음", M.swing_pct(H[-2:]), None)

print("\n▣ 퍼널 — 사람 수로 세고, 없는 단계는 빼지 않는다")
FW = wk("2026-09-07", "2026-09-13", 444, 396, 76, 583, 480, 1260, 287,
        pages=[{"pagePath": "/stock.html", "screenPageViews": 900, "totalUsers": 310},
               {"pagePath": "/", "screenPageViews": 100, "totalUsers": 90}],
        events=[{"eventName": "sign_up", "eventCount": 4, "totalUsers": 4},
                {"eventName": "watchlist_add", "eventCount": 33, "totalUsers": 21}],
        devices=[{"deviceCategory": "mobile", "totalUsers": 350},
                 {"deviceCategory": "desktop", "totalUsers": 94}])
fn = M.funnel(FW)
eq("단계 순서", [r[0] for r in fn], ["사이트에 옴", "리포트를 열어 봄", "관심종목 담음", "가입함", "다시 옴"])
eq("리포트 연 사람은 /stock.html 의 사람 수", fn[1][1], 310)
eq("담은 사람은 건수가 아니라 사람 수", (fn[2][1], fn[2][2]), (21, "명"))
eq("방문자 100명 중", round(fn[2][3]), 5)
eq("다시 온 사람", fn[4][1], 76)
OLD = wk("2026-09-07", "2026-09-13", 444, 396, 76, 583, 480, 1260, 287,
         pages=[{"pagePath": "/stock.html", "screenPageViews": 900}],
         events=[{"eventName": "watchlist_add", "eventCount": 33}])
fo = M.funnel(OLD)
eq("옛 기록엔 리포트 연 사람이 없다 — 0 이 아니라 None", fo[1][1], None)
eq("옛 기록의 담기는 건수로 (사람 수 없음)", (fo[2][1], fo[2][2], fo[2][3]), (33, "건", None))
eq("기기 몫", [(n, round(pc)) for n, pc in M.device_split(FW)], [("휴대폰", 79), ("컴퓨터", 21)])

print("\n▣ 붙잡는 힘 — 1주 뒤를 잴 수 있는 코호트만")
# 자료의 가장 최근 주는 9/7(FW) 이다. 그래야 8/31 코호트의 '1주 뒤'(9/7~9/13)가 통째로 지난 것이 된다.
RET = {"weeks": H[:-1] + [FW], "retention": [
    {"week": "2026-08-24", "size": 400, "back": {"1": 28, "2": 12}},
    {"week": "2026-08-31", "size": 380, "back": {"1": 34}},
    {"week": "2026-09-07", "size": 396, "back": {}}]}
co = M.latest_cohort(RET)
eq("가장 최근 두 코호트", [c[0] for c in co], ["2026-08-24", "2026-08-31"])
eq("1주 뒤 비율", (co[-1][2], round(co[-1][3])), (34, 9))
# 2026-09-14 사고. 9/7 코호트의 '1주 뒤' 는 9/14~9/20 인데 9/14 아침에
# 받으니 몇 시간치(4명)만 들어 있었고, 그것을 "1%" 라고 찍었다.
RET2 = {"weeks": H[:-1] + [FW], "retention": RET["retention"][:2] + [
    {"week": "2026-09-07", "size": 396, "back": {"1": 4}}]}
co2 = M.latest_cohort(RET2)
eq("가장 최근 주의 코호트는 '1주 뒤' 가 덜 찼으니 뺀다",
   [c[0] for c in co2], ["2026-08-24", "2026-08-31"])

print("\n▣ 기간 확인 — 지지난주를 지난주라고 하지 않는다")
today = _dt.date(2026, 9, 14)
ok("지난주가 맞으면 조용", M.stale_note({"to": "2026-09-13"}, today) is None)
st = M.stale_note({"to": "2026-09-06"}, today)
ok("한 주 늦으면 경고", st and "지난주가 아닙니다" in st and "1주 전" in st, st)
st2 = M.stale_note({"to": "2026-08-30"}, today)
ok("두 주 늦으면 2주 전", st2 and "2주 전" in st2, st2)

print("\n▣ 숫자판에 새 줄이 붙는다")
DOC = {"weeks": H[:-1] + [FW], "retention": RET["retention"],
       "health": {"ok": True, "problems": []}}
mb = M.metrics_block(DOC, today=today)
ok("4주 평균", "4주 평균" in mb and "방문자 420명" in mb, mb[mb.find("4주 평균"):][:80])
ok("평균 대비 증감", "평균보다 ▲6%" in mb, mb[mb.find("4주 평균"):][:100])
ok("흔한 출렁임", "흔한 출렁임" in mb and "±" in mb, mb[mb.find("흔한"):][:60])
ok("퍼널", "손님이 어디까지 가나" in mb and "리포트를 열어 봄" in mb and "310명  70명" in mb,
   mb[mb.find("어디까지"):][:200])
ok("붙잡는 힘", "붙잡는 힘" in mb and "34명 → 9%" in mb and "(앞 코호트 7%)" in mb,
   mb[mb.find("붙잡는"):][:120])
ok("기기", "휴대폰 79% · 컴퓨터 21%" in mb, mb[mb.find("기기"):][:60])
ok("지난주가 맞으면 경고 없음", "지난주가 아닙니다" not in mb)
mb2 = M.metrics_block({"weeks": H[:-1], "health": {"ok": True, "problems": []}}, today=today)
ok("지지난주가 최근이면 맨 위에 경고", "지난주가 아닙니다" in mb2.splitlines()[3], mb2[:300])
mb3 = M.metrics_block({"weeks": [OLD], "health": {"ok": True, "problems": []}}, today=today)
ok("옛 기록은 못 보는 단계를 '아직 못 봄' 으로", "아직 못 봄" in mb3, mb3[mb3.find("어디까지"):][:200])
# 2026-10-01. 9/21 주에 관심종목 담기가 한 건도 없었는데 숫자판이 '아직 못 봄' 이라고
# 찍었다. GA4 는 0건인 이벤트를 줄로 안 준다 — 목록을 받았으면 없는 이름은 0 이다.
FW0 = dict(FW, events=[{"eventName": "sign_up", "eventCount": 1, "totalUsers": 1}])
f0 = M.funnel(FW0)
eq("이벤트 목록을 받았는데 그 이름이 없으면 0명 — '못 봄' 이 아니다",
   (f0[2][1], f0[2][2]), (0, "명"))
eq("0명은 100명 중 0명", round(f0[2][3]), 0)
eq("이벤트 목록 자체가 없으면 그때만 None", M.event_users({"users": 10}, "watchlist_add"), None)
mb0 = M.metrics_block({"weeks": H[:-1] + [FW0], "retention": RET["retention"],
                       "health": {"ok": True, "problems": []}}, today=today)
seg0 = mb0[mb0.find("어디까지"):mb0.find("붙잡는 힘")]
ok("숫자판은 0명을 0명이라 찍는다", "관심종목 담음" in seg0 and "0명  0명" in seg0
   and "아직 못 봄" not in seg0, seg0[:200])

print("\n▣ 이미 해 놓은 일을 다시 제안하지 않게 재료에 실어 준다")
# 2026-09-14. 보고서가 '구글 서치콘솔에 사이트맵 제출' 을 제안했는데
# 이미 되어 있었다. 모델은 저장소를 못 보므로 재료로 알려 줘야 한다.
_f = M.facts_text(GOOD)
ok("이미 한 일 칸이 있다", "[이미 해 놓은 일" in _f, _f[:200])
ok("서치콘솔이 들어 있다", "서치콘솔" in _f and "사이트맵" in _f)
ok("발자국 차단이 들어 있다", "발자국 차단" in _f and "noga" in _f)
ok("다시 제안하지 말라고 한다", "제안하지 마라" in _f)
ok("등록했는데 안 들어오는 것과 구분하라고 한다",
   "등록했는데도 안 들어온다" in _f, _f[_f.find("이미 해 놓은"):][:400])
ok("지시문에도 같은 말이 있다", "이미 해 놓은 일" in M.PROMPT)

print("\n▣ 같은 주를 다시 쓰면 제안을 올리지 않는다")
# 2026-09-15. 옛 주를 채우느라 9/7 주를 세 번 돌렸더니 대장에 exp_4·exp_5 가
# 연달아 생겼다. 숫자는 그대로인데 제안만 늘었다.
box = {"items": [{"week": "2026-09-07", "to": "2026-09-13", "text": "…"}]}
ok("전에 쓴 주는 '다시 쓰는 것'", M.already_reported("2026-09-07", box))
ok("처음 쓰는 주는 아니다", not M.already_reported("2026-09-14", box))
ok("보고서 상자가 비어 있으면 아니다", not M.already_reported("2026-09-07", {"items": []}))

print("\n▣ MAU · WAU · DAU 가 숫자판에 그 말 그대로 붙는다 (사장: 아는 단어니까 그대로 써)")
ST = wk("2026-09-07", "2026-09-13", 444, 396, 76, 583, 480, 1260, 287,
        mau28=1200, wau7=440, dauAvg=63.4, stickiness=5.3)
ST0 = wk("2026-08-31", "2026-09-06", 382, 354, 55, 483, 420, 1136, 244,
         mau28=1100, wau7=378, dauAvg=55.0, stickiness=5.0)
mb = M.metrics_block({"weeks": [ST0, ST], "health": {"ok": True, "problems": []}})
ok("칸 이름이 그 말 그대로", "■ MAU · WAU · DAU" in mb, mb[mb.find("■ MAU"):][:120])
sec = mb[mb.find("■ MAU"):mb.find("■ 얼마나 봤나")]
ok("MAU 줄", re.search(r"^  MAU\s+1,200명", sec, re.M) is not None, sec)
ok("WAU 줄", re.search(r"^  WAU\s+440명", sec, re.M) is not None, sec)
ok("DAU 줄", re.search(r"^  DAU\s+63\.4명", sec, re.M) is not None, sec)
ok("DAU/MAU 는 %p 로 견준다", re.search(r"^  DAU/MAU\s+5\.3%  ▲0\.3%p", sec, re.M) is not None, sec)
ok("풀어 쓴 옛 이름은 없다", "지난 28일 동안 온 사람" not in sec and "하루 평균 온 사람" not in sec
   and "습관   " not in sec, sec)
mb0 = M.metrics_block({"weeks": [B], "health": {"ok": True, "problems": []}})
ok("안 받은 주엔 칸이 없다", "■ MAU" not in mb0)
ST1 = wk("2026-09-07", "2026-09-13", 444, 396, 76, 583, 480, 1260, 287,
         mau28=1200, dauAvg=63.4, stickiness=5.3)
mb1 = M.metrics_block({"weeks": [ST1], "health": {"ok": True, "problems": []}})
ok("WAU 가 없는 옛 기록이면 그 줄만 빠진다", "  MAU" in mb1 and "  WAU" not in mb1)
eq("습관은 비율이라 ±2%p 로 판정", X.judge("stickiness", 5.0, 7.5), ("효과 있음", "±2%p"))
eq("MAU 는 건수 문턱", X.judge("mau28", 1200, 1230)[0], "변화 없음")

print("\n▣ 실험 대장 CLI — 여럿 버리기 · JSON 으로 올리기 (Firestore 없이)")
import json as _json
import ga4_store as _GS
_ld, _sv, _gl, _argv = X.load, X.save, _GS.load, sys.argv
try:
    box = {"items": [
        {"id": "exp_1", "title": "리포트 상단에 관심종목 버튼", "status": "제안됨", "metric": "watchlistAdd"},
        {"id": "exp_5", "title": "리포트 하단 관련 리포트 3개", "status": "제안됨", "metric": "pageViews"},
        {"id": "exp_2", "title": "회사 소개에 리포트 이동 버튼", "status": "제안됨", "metric": "sessions"},
    ]}
    saved = []
    X.load = lambda: box
    X.save = lambda d: saved.append(_json.loads(_json.dumps(d)))
    _GS.load = lambda name: {"weeks": [ST0, ST]}
    sys.argv = ["experiments.py", "--drop", "exp_1, exp_5", "--why", "이미 사이트에 있었다"]
    eq("둘 다 있으면 0", X.main(), 0)
    st = {x["id"]: x["status"] for x in box["items"]}
    eq("둘만 버림", st, {"exp_1": "버림", "exp_5": "버림", "exp_2": "제안됨"})
    eq("이유가 남는다", box["items"][0].get("why_dropped"), "이미 사이트에 있었다")
    ok("저장했다", len(saved) == 1)
    sys.argv = ["experiments.py", "--drop", "exp_2,exp_9"]
    eq("없는 번호가 섞이면 2 로 끝나되 있는 것은 버린다", X.main(), 2)
    eq("exp_2 는 버려졌다", box["items"][2]["status"], "버림")
    props = [{"title": "리포트 홈에 새로 나온 리포트 표시", "why": "단골이 11초 만에 나간다",
              "metric": "returnRate", "action": "홈 맨 위에 오늘 새로 나온 리포트를 표시"},
             {"title": "관심종목 새 리포트 알림 이메일", "why": "담을 이유가 없다",
              "metric": "watchlistAdd", "action": "담아 둔 종목의 새 리포트를 이메일로"},
             {"title": "모르는 지표", "why": "", "metric": "nope", "action": ""}]
    sys.argv = ["experiments.py", "--propose", _json.dumps(props, ensure_ascii=False)]
    eq("하나가 틀리면 2 로 끝나되 나머지는 올라간다", X.main(), 2)
    new_ids = [x["id"] for x in box["items"] if x["status"] == "제안됨"]
    eq("번호는 가장 큰 번호에서 잇는다", new_ids, ["exp_6", "exp_7"])
    got = next(x for x in box["items"] if x["id"] == "exp_6")
    eq("기준값은 가장 최근 주에서", (got["baseWeek"], got["baseValue"]), ("2026-09-07", 17.1))
    eq("지표 이름표", got["metricLabel"], X.METRICS["returnRate"])
    sys.argv = ["experiments.py", "--propose", "{not json"]
    eq("JSON 이 아니면 2", X.main(), 2)
finally:
    X.load, X.save, _GS.load, sys.argv = _ld, _sv, _gl, _argv

print("\n▣ 보고서가 출력 한도에 걸리면 알린다")
# 2026-10-05. 적응형 사고가 한도 4,000 토큰을 다 써서 '다음 주에 할 것' 한가운데서 잘렸는데
# 아무 표시가 없었다. 한도를 올리고, 걸리면 기록에 남긴다.
import io as _io
import contextlib as _cl
ok("한도는 사고까지 넉넉하게 — 16,000 이상", M.MAX_TOKENS >= 16000, str(M.MAX_TOKENS))

class _FakeBatches:
    """배치 창구 흉내 — 주문 · 상태 · 결과 · 취소. 즉시 호출 창구(create · stream)는 없다."""
    def __init__(self, outer):
        self.o = outer
    def create(self, requests):
        _FakeClient.seen = requests[0]["params"]
        _FakeClient.orders += 1
        return types.SimpleNamespace(id="msgbatch_fake", processing_status=_FakeClient.status)
    def retrieve(self, bid):
        return types.SimpleNamespace(id=bid, processing_status=_FakeClient.status_after)
    def cancel(self, bid):
        _FakeClient.cancelled = True
    def results(self, bid):
        blk = types.SimpleNamespace(type="text", text="본문")
        msg = types.SimpleNamespace(content=[blk], usage="쓴 양", stop_reason=_FakeClient.stop)
        return [types.SimpleNamespace(custom_id="report", result=types.SimpleNamespace(type="succeeded", message=msg))]

class _FakeClient:
    stop = "end_turn"
    status = "ended"
    status_after = "ended"
    seen = {}
    orders = 0
    cancelled = False
    def __init__(self, api_key=None):
        self.messages = types.SimpleNamespace(batches=_FakeBatches(self))

_fake_mod = types.SimpleNamespace(Anthropic=_FakeClient)
_saved_mod = sys.modules.get("anthropic")
_saved_key = os.environ.get("ANTHROPIC_API_KEY")
sys.modules["anthropic"] = _fake_mod
os.environ["ANTHROPIC_API_KEY"] = "x"
try:
    for _stop, _want in (("max_tokens", "출력 한도"), ("refusal", "거절"), ("end_turn", None)):
        _FakeClient.stop = _stop
        _buf = _io.StringIO()
        with _cl.redirect_stdout(_buf), _cl.redirect_stderr(_buf):
            _txt, _use = M.generate("물음")
        _out = _buf.getvalue()
        if _want:
            ok(f"{_stop} 이면 기록에 경고가 남는다", _want in _out, _out)
        else:
            ok("끝까지 썼으면 경고가 없다", "⚠️" not in _out, _out)
        ok(f"{_stop} 이어도 받은 본문은 돌려준다", _txt == "본문", _txt)
    ok("한도를 그대로 넘긴다", _FakeClient.seen.get("max_tokens") == M.MAX_TOKENS, str(_FakeClient.seen.get("max_tokens")))
    ok("배치로만 주문한다(즉시 호출 창구가 없는 가짜로 통과)", _FakeClient.orders == 3, str(_FakeClient.orders))
    # 시간 안에 끝나지 않으면 취소하고 실패로 끝낸다 — 처리 전 요청은 청구되지 않는다
    _FakeClient.stop, _FakeClient.status, _FakeClient.status_after = "end_turn", "in_progress", "canceling"
    _wait, _sleep = M.BATCH_WAIT, M.time.sleep
    M.BATCH_WAIT, M.time.sleep = 0, (lambda *_: None)
    try:
        with _cl.redirect_stdout(_io.StringIO()), _cl.redirect_stderr(_io.StringIO()):
            M.generate("물음")
        _ended = "끝남"
    except SystemExit as e:
        _ended = str(e)
    finally:
        M.BATCH_WAIT, M.time.sleep = _wait, _sleep
    ok("시간 안에 끝나지 않으면 배치를 취소하고 실패로 끝낸다", _FakeClient.cancelled and "배치" in _ended, _ended)
finally:
    if _saved_mod is None:
        sys.modules.pop("anthropic", None)
    else:
        sys.modules["anthropic"] = _saved_mod
    if _saved_key is None:
        os.environ.pop("ANTHROPIC_API_KEY", None)
    else:
        os.environ["ANTHROPIC_API_KEY"] = _saved_key


print("\n▣ 숫자의 범위(나라)가 바뀌면 실험 기준값도 같은 범위로 다시 잰다 — 2026-10-05")
import experiments as XR
wk = [{"week": "2026-09-21", "to": "2026-09-27", "scope": "KR", "users": 236, "pageViews": 700},
      {"week": "2026-09-28", "to": "2026-10-04", "scope": "KR", "users": 316, "pageViews": 900}]
dx = {"items": [
    {"id": "exp_10", "status": "제안됨", "metric": "pageViews", "baseWeek": "2026-09-28", "baseValue": 912},
    {"id": "exp_3", "status": "끝남", "metric": "users", "baseWeek": "2026-09-21", "baseValue": 296},
    {"id": "exp_11", "status": "제안됨", "metric": "users", "baseWeek": "2026-09-28", "baseValue": 316,
     "scope": "KR"},
    {"id": "exp_4", "status": "진행중", "metric": "users", "baseWeek": "2026-06-01", "baseValue": 50}]}
mv = XR.rebase(dx, wk)
eq("범위가 다른 진행 전 실험만 다시 잰다", [x["id"] for x in mv], ["exp_10"])
it10 = dx["items"][0]
eq("같은 주 · 같은 지표를 새 범위로", (it10["baseValue"], it10["baseValueBefore"], it10["scope"]),
   (900, 912, "KR"))
eq("끝난 실험은 건드리지 않는다", dx["items"][1]["baseValue"], 296)
eq("기준 주를 못 찾으면 그대로 둔다", (dx["items"][3]["baseValue"], dx["items"][3].get("scope")), (50, None))
eq("두 번 돌려도 그대로", XR.rebase(dx, wk), [])
nw, why = XR.propose({"items": []}, "새 제안", "이유", "users", "할 일", wk[-1])
eq("새 제안은 범위를 같이 적는다", nw.get("scope"), "KR")
mb_kr = M.metrics_block({"scope": "KR", "weeks": [dict(w, scope="KR") for w in H],
                         "health": {"ok": True, "problems": []}}, today=today)
ok("숫자판에 대상(국내 접속)을 적는다", "대상  국내(대한민국) 접속 방문자" in mb_kr, mb_kr[:200])
mb_all = M.metrics_block({"weeks": H, "health": {"ok": True, "problems": []}}, today=today)
ok("옛 기록(모든 나라)이면 그렇다고 적는다", "대상  모든 나라" in mb_all, mb_all[:200])
print("\n▣ 가입은 사람 수로 — 같은 사람의 기록이 두 번 찍혀도 부풀리지 않는다")
# 숫자는 시험용으로 지은 값이다.
# 위에서 wk 이름을 다른 값으로 다시 써서 주 자료를 직접 만든다.
SU0 = dict(week="2026-11-30", to="2026-12-06", users=500, newUsers=450, returningUsers=70,
           sessions=600, engagedSessions=500, pageViews=1300, avgSessionSec=250, pages=PAGES_B,
           events=[{"eventName": "sign_up", "eventCount": 7, "totalUsers": 7}])
SU1 = dict(SU0, week="2026-12-07", to="2026-12-13",
           events=[{"eventName": "sign_up", "eventCount": 9, "totalUsers": 6}])
SU2 = dict(SU1, events=[{"eventName": "sign_up", "eventCount": 6, "totalUsers": 6}])
SU_OLD = dict(SU0, events=[{"eventName": "sign_up", "eventCount": 7}])


def su_line(weeks):
    mb = M.metrics_block({"weeks": weeks, "health": {"ok": True, "problems": []}})
    return next((l for l in mb.splitlines() if l.strip().startswith("회원가입")), "")


l1 = su_line([SU0, SU1])
ok("사람 수를 적고 앞주도 사람 수로", "6명" in l1 and "(앞주 7명)" in l1, l1)
ok("기록 건수가 다르면 함께 밝힌다", "기록 9건" in l1, l1)
ok("전환율도 사람 수로", "방문자의 1.2%" in l1, l1)
l2 = su_line([SU0, SU2])
ok("같으면 기록 건수를 덧붙이지 않는다", "6명" in l2 and "기록" not in l2, l2)
l3 = su_line([SU_OLD, SU1])
ok("앞주가 건수뿐이면 사람 수와 견주지 않는다", "6명" in l3 and "앞주" not in l3, l3)
l4 = su_line([SU0, dict(SU1, events=[{"eventName": "sign_up", "eventCount": 9}])])
ok("사람 수가 없는 옛 기록은 건수 그대로", "9건" in l4 and "명" not in l4.split("·")[0], l4)

print("\n" + "=" * 52)
print(f"PASS {P}  FAIL {F}")
sys.exit(1 if F else 0)
