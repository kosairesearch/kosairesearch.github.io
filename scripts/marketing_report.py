#!/usr/bin/env python3
"""주 1회 성과 보고 — GA4 숫자를 사람 말로 옮긴다.

왜 모델에게 맡기나
------------------
숫자를 나열하는 것은 표가 더 잘한다. 사람이 알고 싶은 건 "그래서 뭐가
달라졌고 뭘 해야 하나"다. 그건 숫자 사이의 관계를 봐야 나오는 말이라
모델이 낫다.

대신 산수는 모델에게 시키지 않는다. 증감·비율은 여기서 파이썬으로
계산해서 넘긴다 — 모델이 숫자를 다시 세다가 틀리면 보고서 전체를
믿을 수 없게 된다. 모델은 이미 맞는 숫자를 읽고 해석만 한다.

    python3 scripts/marketing_report.py --dry     # 재료만 보고 끝 (공짜)
    python3 scripts/marketing_report.py           # 보고서 생성
    python3 scripts/marketing_report.py --send    # 생성 + 텔레그램
"""
import argparse
import datetime
import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "ga4" / "weekly.json"
OUTDIR = ROOT / "data" / "ga4" / "reports"
KST = datetime.timezone(datetime.timedelta(hours=9))

MODEL = os.getenv("MARKETING_MODEL", "claude-opus-5")
# 적응형 사고의 토큰도 이 한도 안에서 센다. 4,000 이던 때 2026-10-05 보고서가 사고에
# 한도를 다 쓰고 '다음 주에 할 것' 한가운데서 잘렸다(출력 4,000 토큰 · 본문 2,591자).
# 한도는 상한일 뿐이라 쓴 만큼만 낸다. 배치라 큰 값이어도 시간 초과가 없다.
MAX_TOKENS = 16000
# 배치를 기다리는 최대 시간. 넘기면 취소한다 — 처리되지 않은 요청은 청구되지 않는다.
BATCH_WAIT = int(os.getenv("MARKETING_BATCH_WAIT_SEC", "3000"))
# 100만 토큰당 달러 (입력, 출력). generate_brief.py 와 같은 표다.
PRICES = {
    "claude-opus-5": (5.0, 25.0),
    "claude-sonnet-5": (3.0, 15.0),
    "claude-haiku-4-5": (1.0, 5.0),
}
USD_KRW = float(os.getenv("BRIEF_USD_KRW", "1400"))
TG_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TG_CHAT = os.getenv("TELEGRAM_CHAT_ID", "")

SYSTEM = """너는 KOSAI 라는 한국 주식 리포트 사이트의 마케팅 담당이다.
사장에게 지난주 성과를 보고한다.

사장은 개발자가 아니다. 어려운 말을 쓰면 읽지 않는다.
'세션', '이탈률', '전환', '오가닉', '트래픽', 'CTR', 'UV' 같은 말을 쓰지 마라.
꼭 써야 하면 괄호로 쉬운 말을 붙여라. 예: 세션(방문 횟수).

보고서는 짧다. 2,000자 안쪽이다. 읽는 데 2분이면 끝나야 한다."""


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def _n(x):
    return f"{x:,}" if isinstance(x, (int, float)) else "?"


def _delta(now, before):
    """(변화량 문구, 증감률). 비교할 게 없으면 (None, None)."""
    if not isinstance(now, (int, float)) or not isinstance(before, (int, float)):
        return None, None
    if before == 0:
        return ("새로 생김" if now else None), None
    pct = (now - before) / before * 100
    sign = "+" if pct >= 0 else ""
    return f"{sign}{pct:.0f}%", pct


WEEK_KO = ["월", "화", "수", "목", "금", "토", "일"]


def _d(iso):
    """'2026-09-07' → '9월 7일(월)'"""
    y, m, d = (int(x) for x in iso.split("-"))
    return f"{m}월 {d}일({WEEK_KO[datetime.date(y, m, d).weekday()]})"


def _arrow(pct):
    if pct is None:
        return ""
    if pct > 0.5:
        return "▲"
    if pct < -0.5:
        return "▼"
    return "－"


def _pp(now, before):
    """비율끼리의 차이는 %p 로 적는다. 14.4% 와 16.3% 의 차이는
    '1.9%p 하락' 이지 '11% 하락' 이 아니다. 이걸 섞어 쓰면 보고서를
    믿을 수 없게 된다."""
    if now is None or before is None:
        return ""
    diff = now - before
    mark = "▲" if diff > 0.05 else ("▼" if diff < -0.05 else "－")
    return f"{mark}{abs(diff):.1f}%p"


def _rate(a, b):
    return (a / b * 100) if b else None


def _w(t):
    """화면에서 차지하는 칸 수. 한글·한자는 한 글자가 두 칸이다.
    len() 으로 맞추면 표가 어긋나 보고서가 지저분해진다."""
    import unicodedata
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in str(t))


def _pad(t, width):
    """이름표 뒤를 칸에 맞춘다. 이름이 칸보다 길어도 최소 한 칸은 띄운다 —
    안 그러면 '끝까지 읽은 비율30%' 처럼 이름과 숫자가 달라붙는다."""
    return str(t) + " " * max(1, width - _w(t))


def _line(label, now, before, unit="", pad=16):
    """'방문자   382명  ▼11% (앞주 427명)' 한 줄."""
    d, pct = _delta(now, before)
    tail = f"  {_arrow(pct)}{d.lstrip('+-') if d else ''}" if d else ""
    prev = f"  (앞주 {_n(before)}{unit})" if isinstance(before, (int, float)) else ""
    return f"  {_pad(label, pad)}{_n(now)}{unit}{tail}{prev}"


def split_pages(week):
    """페이지를 콘텐츠·계정·관리자·테스트로 갈라 합계를 낸다."""
    import ga4_data
    out = {"콘텐츠": 0, "계정": 0, "관리자": 0, "테스트": 0}
    rows = week.get("pages") or []
    for r in rows:
        out[ga4_data.page_kind(r.get("pagePath"))] += r.get("screenPageViews") or 0
    return out, sum(out.values())


# ── 행동 자료 ────────────────────────────────────────────────────────
# GA4 가 주는 날것은 "eventName=stock_click, customEvent:ticker=005930,
# eventCount=18" 같은 줄이다. 사람이 읽을 수 있는 모양으로 바꾸는 일을
# 여기서 한 번만 하고, 숫자판과 모델 재료가 같은 함수를 쓴다. 두 군데서
# 따로 계산하면 숫자판과 해설이 서로 다른 말을 하게 된다.

def page_label(path):
    """페이지 주소를 사람이 읽는 이름으로.

    GA4 는 맞춤 측정기준을 켜기 전의 기록을 '(not set)' 으로 준다.
    그대로 내보내면 사장 화면에 영어가 나가고, 무슨 뜻인지 알 수 없다."""
    import ga4_data
    p = (path or "").strip()
    if not p or p in ("(not set)", "(none)"):
        return "어딘지 기록 안 됨"
    return ga4_data.PAGE_NAMES.get(p, ga4_data.PAGE_NAMES.get(p.split("?")[0], p))


def _pairs(week, key, dim, met="eventCount"):
    """[(차원값, 숫자)] 로 꺼내 큰 순서로 정렬한다. 없으면 빈 목록."""
    out = []
    for r in (week or {}).get(key) or []:
        v, n = r.get(dim), r.get(met)
        if v is None or n is None:
            continue
        out.append((str(v), n))
    out.sort(key=lambda x: x[1], reverse=True)
    return out


def labeled(week, key, dim, met, labeler):
    """같은 이름이 되는 줄끼리 더한다.

    GA4 는 네이버 하나를 m.search.naver.com · naver · link.naver.com 으로
    흩어서 준다. 묶지 않으면 '네이버에서 141회' 라고 답하게 되는데 실제로는
    369회다. 가장 큰 유입처를 두 배 넘게 틀리면 그 위에 세운 판단이 전부
    헛것이 된다."""
    agg = {}
    for v, n in _pairs(week, key, dim, met):
        name = labeler(v)
        agg[name] = agg.get(name, 0) + n
    return sorted(agg.items(), key=lambda x: x[1], reverse=True)


def top_tickers(week, top=6):
    """가장 많이 눌린 종목. [(이름, 횟수)]

    tickers 는 eventName 과 ticker 를 함께 물어본 결과라 stock_click 이
    아닌 줄도 섞여 온다. 그것까지 세면 '눌린 횟수' 가 아니게 된다."""
    import ga4_data
    agg = {}
    for r in week.get("tickers") or []:
        if r.get("eventName") != "stock_click":
            continue
        t = (r.get("customEvent:ticker") or "").strip()
        if not t or t == "(not set)":
            continue
        agg[t] = agg.get(t, 0) + (r.get("eventCount") or 0)
    rows = sorted(agg.items(), key=lambda x: x[1], reverse=True)
    return [(ga4_data.ticker_name(t), n) for t, n in rows[:top]]


def read_through(week):
    """내려 읽기 시작한 사람 중 끝까지 간 비율. (비율%, 시작 수, 끝까지 수)

    scroll_depth 는 25·50·75·100 에서 한 번씩 올라온다. 25 에 한 번도
    닿지 않은 사람은 애초에 세어지지 않으므로, 이 비율은 '방문자 중
    완독률' 이 아니라 '읽기 시작한 사람 중 완독률' 이다. 둘을 헷갈리면
    숫자를 두 배 부풀려 말하게 된다."""
    b = {}
    for v, n in _pairs(week, "scroll", "customEvent:percent"):
        if v.isdigit():
            b[int(v)] = b.get(int(v), 0) + n
    start = b.get(25)
    if not start:
        return None
    return round((b.get(100, 0)) / start * 100), start, b.get(100, 0)


def source_funnel(week, top=8):
    """유입처별 '들어옴 → 가입'. [(이름, 방문 시작, 가입, 전환율%)]"""
    import ga4_data
    starts = dict(_pairs(week, "entrySource", "customEvent:entry_source"))
    ups = dict(_pairs(week, "signupSource", "customEvent:entry_source"))
    keys = sorted(set(starts) | set(ups),
                  key=lambda k: (starts.get(k, 0), ups.get(k, 0)), reverse=True)
    out = []
    for k in keys[:top]:
        v, su = starts.get(k, 0), ups.get(k, 0)
        out.append((ga4_data.ENTRY_NAMES.get(k, k), v, su,
                    (su / v * 100) if v else None))
    return out


def by_visitor(week, top=6):
    """신규·재방문이 각각 뭘 봤나. {'재방문': [(페이지, 조회)], '신규': [...]}"""
    import ga4_data
    box = {"재방문": {}, "신규": {}}
    for r in week.get("byVisitor") or []:
        who = r.get("newVsReturning")
        key = "재방문" if who == "returning" else ("신규" if who == "new" else None)
        if not key:
            continue
        p = r.get("pagePath") or ""
        if ga4_data.page_kind(p) != "콘텐츠":
            continue            # 로그인·관리자는 손님 취향이 아니다
        box[key][p] = box[key].get(p, 0) + (r.get("screenPageViews") or 0)
    out = {}
    for k, d in box.items():
        rows = sorted(d.items(), key=lambda x: x[1], reverse=True)[:top]
        out[k] = [(ga4_data.PAGE_NAMES.get(p, p), n) for p, n in rows]
    return out


def top_reports(week, top=8):
    """실제로 열린 리포트. [(이름, 횟수)]

    top_tickers 와 다르다 — 저건 '링크를 눌렀다', 이건 '페이지를 열었다'.
    눌러 놓고 안 읽는 사람도 있고, 즐겨찾기나 검색으로 링크를 안 거치고
    바로 오는 사람도 있다. 무엇이 읽히는지는 이쪽이 맞다."""
    import ga4_data
    agg = {}
    for t, n in _pairs(week, "reports", "customEvent:ticker"):
        t = t.strip()
        if not t or t == "(not set)":
            continue
        agg[t] = agg.get(t, 0) + n
    rows = sorted(agg.items(), key=lambda x: x[1], reverse=True)
    return [(ga4_data.ticker_name(t), n) for t, n in rows[:top]]


def page_time(week, top=10):
    """페이지마다 얼마나 오래 보나. [(이름, 조회, 1회당 초)]

    '페이지별 이탈률' 을 이걸로 대신한다. GA4 는 '이 페이지에서 나갔다'
    를 세어 주지 않는다(옛 애널리틱스의 exit rate 는 GA4 에 없다).
    억지로 만들면 page_leave ÷ 조회 가 되는데, 페이지를 떠날 때마다
    뜨는 것이라 어느 페이지든 100%가 나온다 — 아무 말도 아니다.
    대신 '얼마나 오래 붙잡았나' 를 본다. 이건 실제로 있는 숫자다."""
    import ga4_data
    out = []
    for r in week.get("pages") or []:
        v = r.get("screenPageViews") or 0
        d = r.get("userEngagementDuration") or 0
        if v < 5:
            continue                 # 5회 미만은 평균이 널뛴다
        out.append((ga4_data.PAGE_NAMES.get(r.get("pagePath"), r.get("pagePath")),
                    v, round(d / v)))
    out.sort(key=lambda x: x[1], reverse=True)
    return out[:top]


SEEN_ORDER = ["0", "1", "2", "3~5", "6~10", "11+"]


def seen_before_signup(week):
    """가입한 사람은 가입 전에 리포트를 몇 개 봤나.
    [(묶음, 가입 수, 가입 몫%, 전체 몫%)] — 전체와 견줘야 뜻이 생긴다."""
    up = dict(_pairs(week, "signupSeen", "customEvent:reports_seen"))
    allv = dict(_pairs(week, "allSeen", "customEvent:reports_seen"))
    tu, ta = sum(up.values()), sum(allv.values())
    if not tu:
        return []
    out = []
    for k in [k for k in SEEN_ORDER if k in up or k in allv]:
        out.append((k, up.get(k, 0),
                    up.get(k, 0) / tu * 100,
                    (allv.get(k, 0) / ta * 100) if ta else None))
    return out


def retention_rows(doc, weeks=6):
    """첫 방문 뒤 몇 주째에 다시 오나. [(주, 처음 온 사람, [(n주째, 명, %)])]"""
    out = []
    for c in (doc.get("retention") or [])[-weeks:]:
        size = c.get("size") or 0
        if not size:
            continue
        back = [(int(k), v, v / size * 100)
                for k, v in sorted((c.get("back") or {}).items(),
                                   key=lambda x: int(x[0]))]
        out.append((c.get("week"), size, back))
    return out


def has_behavior(week):
    """행동 자료가 한 가지라도 들어왔나."""
    return any((week or {}).get(k) for k in
               ("tickers", "scroll", "signupSource", "entrySource",
                "landings", "leave", "byVisitor"))


# ── 기준선 · 퍼널 · 붙잡는 힘 ────────────────────────────────────────
# 앞주와만 견주면 400명대에서 흔한 ±15% 출렁임을 성과로 읽게 된다.
# 2026-09-14 보고가 "8주 중 가장 좋은 주" 라고 했는데 방문자는 8/10 이
# 더 많았다. 그래서 4주 평균과 '흔한 출렁임 폭' 을 숫자판에 박는다.

def four_week_avg(weeks, key):
    """이번 주를 뺀 앞 4주 평균. key 는 값을 꺼내는 함수. 없으면 None."""
    prior = [key(w) for w in (weeks or [])[:-1][-4:]]
    prior = [v for v in prior if isinstance(v, (int, float))]
    return sum(prior) / len(prior) if prior else None


def swing_pct(weeks, n=8):
    """지난 n 주 동안 방문자가 주마다 얼마나 흔들렸나 — 변화율 절댓값의
    중앙값. '이 안의 움직임은 우연일 수 있다' 의 그 폭이다. 3주 미만이면 None."""
    us = [w.get("users") for w in (weeks or [])[-n:]]
    us = [u for u in us if isinstance(u, (int, float))]
    if len(us) < 3:
        return None
    moves = sorted(abs(b / a - 1) * 100 for a, b in zip(us, us[1:]) if a)
    return moves[len(moves) // 2] if moves else None


def report_readers(week):
    """종목 리포트(/stock.html)를 한 번이라도 연 사람 수. 옛 기록엔 없다."""
    for r in (week or {}).get("pages") or []:
        if (r.get("pagePath") or "").split("?")[0] == "/stock.html":
            return r.get("totalUsers")
    return None


def event_users(week, name):
    """그 일을 한 사람 수. 기록에 사람 수가 없으면(옛 기록) 건수를 (n, "건")
    으로, 있으면 (n, "명") 으로 돌려준다.

    이벤트 목록 자체가 없으면(얕게 받은 옛 주) None — 숫자판에 '아직 못 봄'.
    목록은 받았는데 그 이름이 없으면 (0, "명") — 그 주에 아무도 안 한 것이다.
    GA4 는 한 건도 없는 이벤트를 줄로 주지 않아서, 둘을 섞으면 9/21 주처럼
    '한 건도 없다' 가 '못 잰다' 로 찍힌다. 0 은 0 이라고 말해야 한다."""
    evs = (week or {}).get("events")
    if not isinstance(evs, list):
        return None
    for e in evs:
        if e.get("eventName") == name:
            if isinstance(e.get("totalUsers"), (int, float)):
                return e["totalUsers"], "명"
            if isinstance(e.get("eventCount"), (int, float)):
                return e["eventCount"], "건"
    return 0, "명"


def funnel(week):
    """손님이 어디까지 가나. [(단계, 값, 단위, 방문자 대비 %)]
    값이 없는 단계는 값 None 으로 두고 빼지 않는다 — 빈칸은 0 으로 읽힌다."""
    users = (week or {}).get("users") or 0
    def pct(v):
        return (v / users * 100) if (users and isinstance(v, (int, float))) else None
    rows = [("사이트에 옴", users, "명", 100.0 if users else None)]
    rd = report_readers(week)
    rows.append(("리포트를 열어 봄", rd, "명", pct(rd)))
    for label, ev in (("관심종목 담음", "watchlist_add"), ("가입함", "sign_up")):
        got = event_users(week, ev)
        if got:
            v, unit = got
            rows.append((label, v, unit, pct(v) if unit == "명" else None))
        else:
            rows.append((label, None, "명", None))
    ret = (week or {}).get("returningUsers")
    rows.append(("다시 옴", ret, "명", pct(ret)))
    return rows


def latest_cohort(doc):
    """1주 뒤 재방문을 잴 수 있는 가장 최근 코호트와 그 앞 것.
    [(주, 처음 온 수, 1주 뒤 돌아온 수, 비율%)] 최근 것이 뒤. 없으면 [].

    가장 최근 주의 코호트는 뺀다. GA4 는 다음 주가 시작되자마자 '1주 뒤'
    칸을 채우기 시작하므로, 월요일에 받으면 그 칸에 몇 시간치만 들어 있다.
    2026-09-14 에 9/7 코호트가 "396명 중 4명 → 1%" 로 찍혔다 — 하루도 안
    지난 숫자였다. '1주 뒤' 창이 통째로 지난 코호트만 센다."""
    weeks = doc.get("weeks") or []
    latest = (weeks[-1] or {}).get("week") if weeks else None
    out = []
    for wk, size, back in retention_rows(doc, 12):
        if latest and wk >= latest:
            continue
        one = [(v, r) for n, v, r in back if n == 1]
        if one:
            out.append((wk, size, one[0][0], one[0][1]))
    return out[-2:]


def device_split(week):
    """[(이름, 몫%)] 큰 순서."""
    import ga4_data
    rows = [(ga4_data.DEVICE_NAMES.get(r.get("deviceCategory"), r.get("deviceCategory")),
             r.get("totalUsers") or 0) for r in (week or {}).get("devices") or []]
    tot = sum(n for _, n in rows)
    return [(name, n / tot * 100) for name, n in sorted(rows, key=lambda x: -x[1])] if tot else []


def stale_note(cur, today=None):
    """보고 기간이 '지난주' 가 아니면 그 말을 맨 위에 박는다.

    2026-09-14 에 저장이 깨져 지지난주가 제일 최근 주로 남았고, 보고가
    그것을 '지난주' 라고 적어 나갔다. 숫자판이 스스로 알아채야 한다."""
    import ga4_data
    today = today or datetime.datetime.now(ga4_data.KST).date()
    mon, sun = ga4_data.week_bounds(today, 1)[0]
    to = (cur or {}).get("to")
    if not to or to >= sun.isoformat():
        return None
    gap = (sun - datetime.date.fromisoformat(to)).days // 7
    return (f"⚠️ 이건 지난주가 아닙니다 — {_d(to)} 에 끝난 주, {gap}주 전 숫자입니다."
            f" 지난주({_d(mon.isoformat())}~{_d(sun.isoformat())}) 숫자가 아직 안 들어왔습니다.")


def metrics_block(doc, today=None):
    """사람이 그대로 읽는 숫자판. 모델을 거치지 않는다.

    모델이 숫자를 옮겨 적다가 한 자리 틀리면 보고서 전체를 못 믿는다.
    그래서 숫자는 코드가 찍고, 모델은 그 아래에 해석만 쓴다.
    """
    weeks = doc.get("weeks") or []
    if not weeks:
        return "📊 KOSAI 주간 성과\n\n숫자를 받지 못했습니다."
    cur = weeks[-1]
    prev = weeks[-2] if len(weeks) >= 2 else None
    L = []
    L.append("📊 KOSAI 주간 성과 보고")
    L.append(f"기간  {_d(cur['week'])} ~ {_d(cur['to'])} (7일)")
    if prev:
        L.append(f"비교  {_d(prev['week'])} ~ {_d(prev['to'])}")
    else:
        L.append("비교  없음 (앞 주 기록이 아직 없습니다)")
    st = stale_note(cur, today)
    if st:
        L.append(st)
    # 2026-10-05 사장 지시 — 사장에게 주는 숫자는 국내 접속 방문자만(ga4_data.HOME_COUNTRY).
    # 지난주가 아니라는 경고가 맨 위에 와야 해서 그 아래에 둔다.
    L.append("대상  국내(대한민국) 접속 방문자" if doc.get("scope") == "KR"
             else "대상  모든 나라 (해외 접속 포함 — 국내 접속만으로 다시 받아야 합니다)")
    L.append("")

    L.append("■ 얼마나 왔나")
    L.append(_line("방문자", cur.get("users"), (prev or {}).get("users"), "명"))
    L.append(_line("├ 처음", cur.get("newUsers"), (prev or {}).get("newUsers"), "명"))
    L.append(_line("└ 다시 온", cur.get("returningUsers"),
                   (prev or {}).get("returningUsers"), "명"))
    # 처음 + 다시 온 ≠ 방문자. 같은 주에 처음 오고 또 온 사람은 GA4 가
    # 양쪽에 다 넣는다. 2026-09-15 에 사장이 "402+76 인데 왜 446이냐" 고
    # 물었다 — ├ └ 모양이 둘을 더하면 방문자가 된다고 말하고 있었다.
    L.append("     └ 처음 온 사람이 그 주에 또 오면 양쪽에 다 들어갑니다."
             " 둘을 더하면 방문자보다 큽니다.")
    r_now = _rate(cur.get("returningUsers"), cur.get("users"))
    r_bef = _rate((prev or {}).get("returningUsers"), (prev or {}).get("users")) if prev else None
    if r_now is not None:
        tail = f"  {_pp(r_now, r_bef)}" if r_bef is not None else ""
        prevs = f"  (앞주 {r_bef:.1f}%)" if r_bef is not None else ""
        L.append(f"  {_pad('재방문율', 16)}{r_now:.1f}%{tail}{prevs}")
        L.append("     └ 다시 온 사람 ÷ 전체 방문자. 붙잡고 있는지를 보는 숫자입니다.")
    avg_u = four_week_avg(weeks, lambda w: w.get("users"))
    avg_r = four_week_avg(weeks, lambda w: _rate(w.get("returningUsers"), w.get("users")))
    if avg_u:
        d, pct = _delta(cur.get("users"), avg_u)
        tail = f"  이번 주는 평균보다 {_arrow(pct)}{d.lstrip('+-')}" if d else ""
        L.append(f"  {_pad('4주 평균', 16)}방문자 {avg_u:,.0f}명"
                 + (f" · 재방문율 {avg_r:.1f}%" if avg_r is not None else "") + tail)
    sw = swing_pct(weeks)
    if sw is not None:
        L.append(f"  {_pad('흔한 출렁임', 16)}±{sw:.0f}%  (지난 8주 기준)")
        L.append("     └ 이 폭 안의 움직임은 우연일 수 있습니다. 밖으로 나간 것만 뜻이 있습니다.")
    L.append("")

    # 업계 표준 — 크기(MAU·WAU·DAU)와 습관(DAU÷MAU). 사장이 "DAU·MAU 가 뭐냐" 고
    # 물었고(2026-09-15), 이어서 "내가 아는 단어니까 단어 그대로 써" 라고 했다.
    # 그래서 이 넷은 풀어 쓰지 않는다. 마케팅 회사·투자자가 제일 먼저 묻는 숫자다.
    if cur.get("mau28") is not None:
        L.append("■ MAU · WAU · DAU (지난 28일 · 지난 7일 · 하루 평균에 온 사람)")
        L.append(_line("MAU", cur.get("mau28"), (prev or {}).get("mau28"), "명"))
        if cur.get("wau7") is not None:
            L.append(_line("WAU", cur.get("wau7"), (prev or {}).get("wau7"), "명"))
            L.append("     └ 방문자와 거의 같습니다. 활동한 사람만 세서 몇 명 적습니다.")
        L.append(_line("DAU", cur.get("dauAvg"), (prev or {}).get("dauAvg"), "명"))
        st, stb = cur.get("stickiness"), (prev or {}).get("stickiness")
        if st is not None:
            tail = f"  {_pp(st, stb)}  (앞주 {stb:.1f}%)" if stb is not None else ""
            L.append(f"  {_pad('DAU/MAU', 16)}{st:.1f}%{tail}")
            L.append("     └ 한 달에 온 사람이 하루에 몇 % 오나. 10%면 한 달에 3일쯤 온다는 뜻입니다.")
        L.append("")

    L.append("■ 얼마나 봤나")
    L.append(_line("방문 횟수", cur.get("sessions"), (prev or {}).get("sessions"), "회"))
    L.append(_line("페이지 조회", cur.get("pageViews"), (prev or {}).get("pageViews"), "회"))
    pv_now = (cur.get("pageViews") or 0) / cur["sessions"] if cur.get("sessions") else None
    pv_bef = ((prev or {}).get("pageViews") or 0) / prev["sessions"] if prev and prev.get("sessions") else None
    if pv_now:
        prevs = f"  (앞주 {pv_bef:.1f}장)" if pv_bef else ""
        L.append(f"  {_pad('방문당 조회', 16)}{pv_now:.1f}장{prevs}")
    e_now = _rate(cur.get("engagedSessions"), cur.get("sessions"))
    e_bef = _rate((prev or {}).get("engagedSessions"), (prev or {}).get("sessions")) if prev else None
    if e_now is not None:
        tail = f"  {_pp(e_now, e_bef)}" if e_bef is not None else ""
        L.append(f"  {_pad('제대로 본 방문', 16)}{e_now:.0f}%{tail}")
        L.append("     └ 10초 넘게 머물거나 2장 이상 본 방문의 비율입니다.")
    sec = cur.get("avgSessionSec") or 0
    L.append(f"  {_pad('머문 시간', 16)}{sec // 60}분 {sec % 60}초")
    dv = device_split(cur)
    if dv:
        L.append(f"  {_pad('기기', 16)}" + " · ".join(f"{n} {p:.0f}%" for n, p in dv[:3]))
    L.append("")

    # 내부 발자국. 이걸 따로 떼어 놓지 않으면 성장 숫자가 허구가 된다.
    kinds, tot = split_pages(cur)
    pk, ptot = split_pages(prev) if prev else ({}, 0)
    inner = kinds["계정"] + kinds["관리자"] + kinds["테스트"]
    pinner = (pk.get("계정", 0) + pk.get("관리자", 0) + pk.get("테스트", 0)) if prev else None
    if tot:
        L.append("■ 이 중 우리 발자국 (상위 페이지 기준)")
        L.append(f"  {_pad('콘텐츠', 16)}{_n(kinds['콘텐츠'])}회")
        L.append(f"  {_pad('계정·관리·시험', 16)}{_n(inner)}회  ({inner / tot * 100:.0f}%)"
                 + (f"  (앞주 {pinner / ptot * 100:.0f}%)" if pinner is not None and ptot else ""))
        L.append("     └ 로그인·가입·관리자·staging 은 대개 우리가 본 것입니다.")
        L.append("        늘거나 줄어도 성과 변화로 읽으면 안 됩니다.")
        L.append("")

    evs = {e.get("eventName"): e.get("eventCount") for e in (cur.get("events") or [])}
    pevs = {e.get("eventName"): e.get("eventCount") for e in ((prev or {}).get("events") or [])}
    if evs.get("sign_up") is not None or evs.get("watchlist_add") is not None:
        L.append("■ 무엇을 했나")
        su = evs.get("sign_up")
        if su is not None:
            # 가입은 사람 수로 센다. 구글 · 카카오 가입에서 같은 사람의 가입 기록이
            # 같은 분에 두 번 찍히는 일이 있어(마케팅 SKILL 규칙 ⑰ 12/7 줄) 건수는
            # 부풀 수 있다. 사람 수가 없는 옛 기록만 건수로 적는다.
            sp = event_users(cur, "sign_up")
            if sp and sp[1] == "명":
                pp = event_users(prev, "sign_up") if prev else None
                before = pp[0] if (pp and pp[1] == "명") else None
                cv = _rate(sp[0], cur.get("users"))
                L.append(_line("회원가입", sp[0], before, "명")
                         + (f"  · 방문자의 {cv:.1f}%" if cv is not None else "")
                         + (f"  · 기록 {_n(su)}건" if su != sp[0] else ""))
            else:
                cv = _rate(su, cur.get("users"))
                L.append(_line("회원가입", su, pevs.get("sign_up"), "건")
                         + (f"  · 방문자의 {cv:.1f}%" if cv is not None else ""))
        wl = evs.get("watchlist_add")
        if wl is not None:
            L.append(_line("관심종목 담기", wl, pevs.get("watchlist_add"), "건"))
        L.append("")

    # 어디서 새는지. 방문자·가입을 따로따로 보면 "가입이 적다" 까지만
    # 알고, 리포트를 연 사람이 적어서인지 열고도 안 담아서인지는 모른다.
    fn = funnel(cur)
    if any(v is not None for _, v, _, _ in fn[1:]):
        L.append("■ 손님이 어디까지 가나 (방문자 100명 중)")
        for label, v, unit, pc in fn:
            if v is None:
                L.append(f"  {_pad(label, 16)}아직 못 봄")
            else:
                pcs = f"  {pc:.0f}명" if pc is not None else ""
                L.append(f"  {_pad(label, 16)}{_n(v)}{unit}{pcs}")
        L.append("     └ 어느 단계에서 가장 많이 빠지는지가 다음에 손볼 자리입니다.")
        L.append("")

    # 붙잡는 힘. 재방문율은 '이번 주 온 사람 중 다시 온 사람' 이라 뜨내기가
    # 많은 주에 저절로 내려간다. 코호트는 그렇지 않다 — 같은 주에 처음 온
    # 사람들이 1주 뒤 몇 명 돌아왔는지라, 사이트가 붙잡는 힘 그 자체다.
    co = latest_cohort(doc)
    if co:
        L.append("■ 붙잡는 힘 — 처음 온 사람이 1주 뒤 돌아온 비율")
        wk, size, back1, r1 = co[-1]
        prevs = f"  (앞 코호트 {co[-2][3]:.0f}%)" if len(co) >= 2 else ""
        L.append(f"  {_d(wk)} 주에 처음 온 {_n(size)}명 중 {_n(back1)}명 → {r1:.0f}%{prevs}")
        L.append("     └ 이 비율이 주마다 오르면 사이트가 붙잡는 힘이 세진 것입니다.")
        L.append("")

    # 손님이 실제로 뭘 했나. 숫자판에는 두 줄만 — 나머지는 해설이 맡는다.
    # 여기에 다 쏟아 놓으면 사장이 숫자판을 안 읽는다.
    tk = top_tickers(cur, 3)
    rt = read_through(cur)
    if tk or rt:
        L.append("■ 손님이 무엇을 봤나")
        if tk:
            L.append(f"  {_pad('많이 열린 종목', 16)}"
                     + " · ".join(f"{n} {c}회" for n, c in tk))
        if rt:
            pct, start, end = rt
            L.append(f"  {_pad('끝까지 읽음', 16)}{pct}%"
                     f"  (내려 읽기 시작 {_n(start)}회 중 {_n(end)}회)")
        L.append("")
    else:
        # 빈 칸을 그냥 없애면 "원래 없는 것" 인지 "아직 안 쌓인 것" 인지
        # 알 수 없다. 기록을 켠 다음 주부터는 이 줄이 저절로 사라진다.
        L.append("■ 손님이 무엇을 봤나")
        L.append("  아직 쌓이지 않았습니다 — 종목 클릭·읽은 길이는 기록을 켠"
                 " 뒤부터 모입니다.")
        L.append("")

    hl = doc.get("health") or {}
    if not hl.get("ok", True):
        L.append("⚠️ 이 숫자는 온전하지 않습니다 — " + " / ".join(hl.get("problems") or []))
        L.append("")
    return "\n".join(L).rstrip()


# 이미 해 놓은 일. 모델은 저장소를 못 보므로, 안 알려 주면 이미 되어 있는
# 것을 "하세요" 라고 제안한다. 2026-09-14 에 실제로 그랬다 — 구글·네이버
# 서치콘솔 등록과 내부 트래픽 제외를 둘 다 제안했는데 둘 다 되어 있었고,
# 사장이 "어제 했는데 까먹냐" 고 했다.
#
# 새로 무엇을 해 놓으면 여기에 한 줄 추가한다. 여기 없는 것은 모델이
# 아직 안 된 것으로 보고 제안한다.
DONE = [
    ("네이버 서치어드바이저 등록", "index.html 에 인증 메타가 있다"),
    ("구글 서치콘솔 등록", "사장이 등록해 두었다"),
    ("사이트맵 제출", "sitemap.xml 이 있고 robots.txt 가 가리킨다"),
    ("우리 발자국 차단", "2026-09-13 부터 /staging/·/Admin.html·?noga=1 은"
                        " 아예 안 보낸다. IP 필터보다 나은 방식이다"),
    # 2026-09-15·09-21·09-28 에 보고서가 아래 셋을 새 실험이라고 냈다
    # (exp_1·exp_5·exp_8·exp_9). 코드를 열어 보니 이미 있었다. 다시 내지 않게 여기 적어 둔다.
    ("리포트 상단 관심종목 버튼", "종목 이름 옆에 '관심종목 추가' 버튼이 이미 있다"
                             " (stock.html #watchBtn)"),
    # 리포트 하단 '같은 업종 종목 12개' 카드(renderPeers)는 2026-10-03 실사이트를 새 디자인으로 옮기며 없어졌다가
    # 2026-10-06 '같은 업종의 다른 리포트' 5편으로 돌아왔다(사장 지시 · 아래 줄). 다시 새 실험으로 내지 않게 적어 둔다.
    ("리포트 끝 같은 업종의 다른 리포트", "2026-10-06 부터 리포트 맨 끝에 같은 업종에서 시가총액이 가까운"
                                    " 리포트 5편과 업종 분석 링크가 있다. 누르면 stock_click 으로 잡힌다"),
    ("업종 분석 페이지의 종목 리포트 링크", "업종 페이지(industry.html)마다 그 업종 종목"
                                     " 20개 표가 있고 줄을 누르면 종목 리포트로 간다."
                                     " 안 눌리는 것이 문제지 없는 것이 아니다"),
    # 보고서가 '리포트 맨 위 3줄 요약' 을 두 번 냈다(exp_18, 버린 뒤 2026-12-28 exp_22). 리포트 첫 절에 이미 있다.
    ("리포트 맨 위 요약", "종목 리포트 첫 절 '01 리포트 개요' 에 제목, 요지 한 문장, 핵심 포인트(보통 다섯 줄)가"
                       " 이미 있다"),
    ("리포트의 회원가입 권유", "2026-12-03 부터 리포트의 실적 분석부터 종합 의견까지는 로그인한 회원에게만"
                           " 보인다. 비회원에게는 실적 분석 앞에서 글이 흐려지고 '이어지는 내용은 로그인 후"
                           " 확인하실 수 있습니다' 카드와 회원가입, 로그인 단추가 나온다. 카드의 문구와 모양은"
                           " 사장이 정했다(2026-12-04~05) — '무료' 같은 말을 카드에 넣자고 제안하지 마라."
                           " 사장이 직접 뺀 문구다"),
    ("랜딩페이지", "첫 화면(/, index.html)이 랜딩페이지다. 리포트 홈(/Home.html)은 따로 있다"),
    ("모닝 브리핑", "매일 아침 brief.html 에 새 글이 나온다. 안 알려진 것이 문제다"),
    ("대시보드", "사장이 Looker Studio 대시보드와 GA4 대시보드를 2026-09-15~16 에 만들었다"),
]


def facts_text(doc):
    """모델이 읽을 재료. 산수는 여기서 끝낸다."""
    import ga4_data
    weeks = doc.get("weeks") or []
    hl = doc.get("health") or {}
    L = []
    if not weeks:
        L.append("[숫자] 한 주도 받지 못했다.")
        L.append("  ⚠️ 숫자가 없으므로 성과를 말하지 마라. 받지 못했다고만 적어라.")
        return "\n".join(L)

    cur = weeks[-1]
    prev = weeks[-2] if len(weeks) >= 2 else None

    L.append("[사람이 이미 보고 있는 숫자판 — 여기 있는 숫자를 다시 나열하지 마라]")
    L.append(metrics_block(doc))
    L.append("")
    if not prev:
        L.append("[비교 대상] 없다 — 앞 주 기록이 아직 없다. 증감을 말하지 마라.")

    if len(weeks) >= 3:
        L.append("\n[더 긴 흐름 — 주 / 방문자 / 재방문 / 재방문율]")
        for w in weeks[-8:]:
            r = (w.get("returningUsers", 0) / w["users"] * 100) if w.get("users") else 0
            L.append(f"  {w['week']}  {_n(w.get('users')):>6}  "
                     f"{_n(w.get('returningUsers')):>5}  {r:>5.1f}%")

    def block(title, key, dim, met, top=8, namer=None, kinder=None):
        rows = cur.get(key) or []
        if not rows:
            L.append(f"\n[{title}] 받지 못했다 — 이 항목은 말하지 마라.")
            return
        L.append(f"\n[{title}]")
        before = {r.get(dim): r.get(met) for r in ((prev or {}).get(key) or [])}
        rows = sorted(rows, key=lambda r: r.get(met) or 0, reverse=True)
        for r in rows[:top]:
            raw = r.get(dim, "")
            name = namer(raw) if namer else raw
            kind = f" [{kinder(raw)}]" if kinder else ""
            line = f"  {name}{kind}: {_n(r.get(met))}"
            if raw in before:
                d, _p = _delta(r.get(met), before[raw])
                if d:
                    line += f" (앞주 {_n(before[raw])} · {d})"
            L.append(line)

    block("어디로 들어왔나(유입 경로) · 방문 횟수", "channels",
          "sessionDefaultChannelGroup", "sessions",
          namer=lambda x: ga4_data.CHANNEL_NAMES.get(x, x))
    src = labeled(cur, "sources", "sessionSource", "sessions",
                  ga4_data.source_label)
    if src:
        bef = dict(labeled(prev, "sources", "sessionSource", "sessions",
                           ga4_data.source_label)) if prev else {}
        L.append("\n[어느 사이트에서 왔나 · 방문 횟수]")
        for name, n in src[:10]:
            line = f"  {name}: {_n(n)}"
            if name in bef:
                d, _p = _delta(n, bef[name])
                if d:
                    line += f" (앞주 {_n(bef[name])} · {d})"
            L.append(line)
        L.append("  · 한 곳에서 온 것은 이미 묶여 있다(m.search.naver.com 과"
                 " naver 는 둘 다 네이버다).")
        L.append("  · '로그인하고 돌아옴' 은 새로 온 손님이 아니다."
                 " 우리 사이트에서 네이버·카카오 로그인을 누르고 되돌아온"
                 " 것이다. 유입으로 세지 마라.")
    block("페이지별 조회", "pages", "pagePath", "screenPageViews", top=12,
          namer=lambda p: ga4_data.PAGE_NAMES.get(p, p),
          kinder=ga4_data.page_kind)
    block("기기", "devices", "deviceCategory", "totalUsers", top=4,
          namer=lambda x: ga4_data.DEVICE_NAMES.get(x, x))

    # ── 손님이 실제로 뭘 했나 ─────────────────────────────────────
    # 방문자 수는 "왔다"까지만 말해 준다. 뭘 보고 어디서 멈췄는지를 알아야
    # 다음 주에 뭘 고칠지가 나온다. 아래는 그걸 보려고 심어 둔 것들이다.
    tk = top_tickers(cur, 8)
    if tk:
        L.append("\n[가장 많이 눌린 종목 · 누른 횟수]")
        for name, c in tk:
            L.append(f"  {name}: {_n(c)}")
        L.append("  · 손님이 무엇을 궁금해하는지다. 여기 자주 나오는 종목의 리포트를"
                 " 먼저 손보는 것이 아무 리포트나 늘리는 것보다 낫다.")

    rp = top_reports(cur)
    if rp:
        L.append("\n[실제로 열린 리포트 · 연 횟수]")
        for name, c in rp:
            L.append(f"  {name}: {_n(c)}")
        L.append("  · 위의 '눌린 종목' 과 다르다. 저건 링크를 눌렀다는 것이고"
                 " 이건 페이지를 열었다는 것이다. 무엇이 읽히는지는 이쪽이 맞다.")

    pt = page_time(cur)
    if pt:
        L.append("\n[페이지마다 얼마나 오래 보나 · 조회 · 1회당 머문 시간]")
        for name, v, sec in pt:
            L.append(f"  {name}: {_n(v)}회 · {sec // 60}분 {sec % 60}초")
        L.append("  · GA4 는 '이 페이지에서 나갔다' 를 세어 주지 않는다."
                 " 그래서 페이지별 이탈률 대신 이걸 본다. 조회는 많은데"
                 " 머문 시간이 유난히 짧은 페이지가 손님을 놓치는 자리다.")

    sb = seen_before_signup(cur)
    if sb:
        L.append("\n[가입한 사람은 가입 전에 리포트를 몇 개 봤나]")
        L.append("  묶음 · 가입 수 · 가입자 중 몫 · (견줄 값) 전체 방문 중 몫")
        for k, n, pu, pa in sb:
            tail = f" · 전체는 {pa:.0f}%" if pa is not None else ""
            L.append(f"  {k}개: {_n(n)}건 · {pu:.0f}%{tail}")
        L.append("  · 전체와 견줘서 유난히 높은 묶음이 있으면, 그 수만큼 본"
                 " 사람에게 가입을 권하는 것이 말이 된다.")
        L.append("  · 가입 수가 10건 아래면 우연일 수 있다. 단정하지 마라.")

    rt = read_through(cur)
    if rt:
        pct, start, end = rt
        L.append(f"\n[얼마나 내려 읽나] 25%까지 {_n(start)}회 · 끝까지 {_n(end)}회"
                 f" → 읽기 시작한 것 중 {pct}%가 끝까지 갔다.")
        L.append("  · '방문자 중 완독률' 이 아니다. 내려 읽기 시작한 것 중 비율이다."
                 " 방문자 수로 나눠 말하지 마라.")

    fn = source_funnel(cur)
    if fn and all(name == "알 수 없음" for name, *_ in fn):
        # 맞춤 측정기준을 켜기 전 기록은 유입처가 전부 비어 있다. 그걸
        # 한 덩어리로 묶어 '알 수 없음 0.8%' 라고 내놓으면 마치 어떤
        # 유입처의 전환율인 것처럼 읽힌다. 아예 말하지 않는 편이 낫다.
        L.append("\n[유입처별 들어옴 → 가입] 아직 가를 수 없다 — 이 주의 기록에는"
                 " 유입처가 안 붙어 있다. 다음 주부터 나온다.")
    elif fn:
        L.append("\n[유입처별 들어옴 → 가입]")
        for name, v, su, r in fn:
            rr = f" · 가입 {r:.1f}%" if r is not None else ""
            L.append(f"  {name}: 들어옴 {_n(v)} / 가입 {_n(su)}{rr}")
        L.append("  · 수가 적으면 비율이 널뛴다. 들어옴이 30 미만인 줄은 비율을 말하지 마라.")

    sp = _pairs(cur, "signupPage", "customEvent:from_page")
    if sp:
        L.append("\n[어느 페이지에서 가입을 눌렀나]")
        for pth, n in sp[:8]:
            L.append(f"  {page_label(pth)}: {_n(n)}")

    lp = _pairs(cur, "landings", "landingPage", "sessions")
    if lp:
        bounce = {r.get("landingPage"): r.get("bounceRate")
                  for r in (cur.get("landings") or [])}
        L.append("\n[처음 열린 페이지 · 방문 횟수 · 그냥 나간 비율]")
        for pth, n in lp[:8]:
            b = bounce.get(pth)
            bs = f" · 그냥 나감 {b * 100:.0f}%" if isinstance(b, (int, float)) else ""
            L.append(f"  {page_label(pth)}: {_n(n)}{bs}")
        L.append("  · '그냥 나감' 은 한 장만 보고 떠난 비율이다. 여기가 높은 페이지가"
                 " 손님을 가장 많이 잃고 있는 자리다.")

    lv = _pairs(cur, "leave", "customEvent:from_page")
    if lv:
        L.append("\n[어느 페이지에서 떠났나]")
        for pth, n in lv[:8]:
            L.append(f"  {page_label(pth)}: {_n(n)}")
        L.append("  · 모든 페이지에서 언젠가는 떠난다. 조회 수에 견줘 유난히"
                 " 큰 곳만 뜻이 있다.")

    bv = by_visitor(cur)
    if bv.get("재방문") or bv.get("신규"):
        L.append("\n[누가 무엇을 보나 (콘텐츠 페이지만)]")
        for who in ("재방문", "신규"):
            rows = bv.get(who) or []
            if rows:
                L.append(f"  {who}: " + " · ".join(f"{n} {c}" for n, c in rows))
        L.append("  · 다시 오는 사람이 보는 페이지가 우리 사이트의 진짜 상품이다."
                 " 신규만 보고 재방문이 안 보는 페이지는 미끼일 뿐이다.")

    miss = cur.get("_missing") or {}
    if miss:
        L.append("\n[못 받은 행동 자료] " + ", ".join(sorted(miss)))
        L.append("  · GA4 '맞춤 측정기준' 등록 전이거나 아직 쌓이지 않은 것이다."
                 " 0 이었다고 말하지 마라.")

    # 가입·관심종목도 우리가 시험하면 올라간다. 계정 페이지가 같이
    # 움직였으면 그 얘기를 먼저 해야 한다 — 8/24 주 가입 29건이
    # 그런 경우였다(같은 주 가입 페이지 33회·동의 68회).
    if prev:
        acc_now = split_pages(cur)[0]["계정"] + split_pages(cur)[0]["관리자"]
        acc_bef = split_pages(prev)[0]["계정"] + split_pages(prev)[0]["관리자"]
        if acc_bef and abs(acc_now - acc_bef) / acc_bef > 0.5:
            L.append(f"\n[주의] 계정·관리자 페이지 조회가 {acc_bef}회에서 {acc_now}회로"
                     " 크게 움직였다. 가입·관심종목 같은 숫자도 우리가 시험하면 같이"
                     " 움직인다. 이 변화를 손님의 행동으로 읽지 마라.")

    rr = retention_rows(doc)
    if rr:
        L.append("\n[첫 방문 뒤 언제 다시 오나]")
        L.append("  처음 온 주 · 그 주에 처음 온 사람 · 1주 뒤 · 2주 뒤 …")
        for wk, size, back in rr:
            tail = " · ".join(f"{n}주 뒤 {v}명({r:.0f}%)" for n, v, r in back[:4])
            L.append(f"  {wk}  {_n(size)}명  " + (tail or "아직 돌아온 사람 없음"))
        L.append("  · 같은 주에 처음 온 사람들을 묶어서, 그 덩어리가 몇 주째에"
                 " 몇 명이나 돌아왔는지다. 최근 주는 아직 시간이 안 지나서"
                 " 낮게 나오는 것이 정상이다 — 그걸 '나빠졌다' 로 읽지 마라.")
        L.append("  · 1주 뒤 비율이 주마다 어떻게 변하는지가 볼 것이다."
                 " 그게 오르면 사이트가 붙잡는 힘이 세진 것이다.")

    sw = swing_pct(weeks)
    L.append("\n[이미 해 놓은 일 — 이것을 '하세요' 라고 제안하지 마라]")
    for what, how in DONE:
        L.append(f"  · {what} — {how}")
    L.append("  · 숫자가 나쁘다고 해서 안 한 것이 아니다. 구글에서 1회만 들어온다는"
             " 것은 '등록을 안 했다' 가 아니라 '등록했는데도 안 들어온다' 이다."
             " 둘은 할 일이 완전히 다르다.")
    L.append("  · 우리 발자국 차단은 2026-09-13(일)에 들어갔다. 그 주까지는 섞여"
             " 있고 9/14 주부터 깨끗하다. 9/14 주에 계정·관리·시험 조회가 확"
             " 줄면 성과 변화가 아니라 이 차단이 걸린 것이다.")

    L.append("\n[읽는 기준]")
    if sw is not None:
        L.append(f"  · 흔한 출렁임 ±{sw:.0f}%. 이 폭 안의 변화는 '늘었다·줄었다' 로"
                 " 단정하지 마라. '평소 출렁임 안' 이라고 말해라.")
    L.append("  · 앞주보다 4주 평균이 기준이다. 앞주가 유난히 높거나 낮았으면"
             " 앞주 대비 증감은 뜻이 없다.")
    L.append("  · 퍼널에서 방문자 대비 비율이 가장 크게 떨어지는 단계가"
             " 다음에 손볼 자리다. 거기를 짚어라.")
    L.append("  · 붙잡는 힘(코호트 1주 뒤)이 재방문율보다 믿을 만하다."
             " 재방문율은 뜨내기가 많은 주에 저절로 내려간다.")
    # 2026-12-28 보고가 이 갈래를 '원래 오던 분들' 로 읽었다(마케팅 설명서 규칙 ⑲와 반대).
    L.append("  · '주소 직접·즐겨찾기' 는 대부분 즐겨찾기가 아니다. 2026-10-21 부터 장이 열리는 평일에"
             " 메신저 같은 곳에 올라온 리포트 링크로 처음 온 사람이 몰린다. 단골, 원래 오던 손님,"
             " 이름을 알고 찾아온 손님으로 읽지 마라. 단골은 '다시 온' 사람과 붙잡는 힘으로만 말한다.")
    # 마케팅 설명서 규칙 ⑰ 의 12/3 줄.
    L.append("  · 2026-12-03 부터 리포트의 실적 분석 ~ 종합 의견은 로그인한 회원에게만 보인다. 비회원"
             " 페이지가 짧아져 '끝까지 읽음' 은 대개 잠금 카드까지 내려간 것이고, 리포트에 머문 시간도"
             " 비회원 몫이 줄어든다. 이 두 숫자로 '본문이 안 읽힌다' 고 말하지 마라. 12/3 을 가로질러"
             " 견주지 마라. 리포트를 연 사람 → 가입이 잠금 카드가 하는 일이다.")

    L.append("\n[페이지 갈래가 뜻하는 것]")
    L.append("  콘텐츠 = 손님이 보러 오는 글. 마케팅이 키워야 할 숫자.")
    L.append("  계정   = 로그인·가입·동의. 손님 것도 있지만 우리가 시험한 것이 많이 섞인다.")
    L.append("  관리자·테스트 = 사실상 전부 우리가 본 것. 성과가 아니다.")

    if not hl.get("ok", True):
        L.append("\n⚠️ 이 숫자는 온전하지 않다 — " + " / ".join(hl.get("problems") or []))
        L.append("  빠진 것을 '0이었다'로 말하지 마라. 못 받았다고 적어라.")
    return "\n".join(L)


PROMPT = """아래는 KOSAI 사이트의 지난주 숫자다. 산수는 이미 끝나 있다.

{facts}

사장이 읽을 주간 보고의 **해석 부분**을 써라. 숫자판은 네 글 위에 이미
붙어 있으니, 거기 있는 숫자를 다시 늘어놓지 마라. 사장이 숫자판을 보고
"그래서 뭐?" 라고 물었을 때의 대답이 네 글이다.

이 모양으로 쓴다. 각 제목은 그대로 쓰고, 내용만 채운다.

■ 한 줄로 말하면
  지난주를 한 문장으로. 판단이 들어가야 한다.
  "방문자가 줄었습니다"는 숫자판이 이미 말했다. 그게 좋은 일인지 나쁜
  일인지, 걱정할 일인지 아닌지를 말해라.

■ 무슨 일이 있었나
  세 줄에서 다섯 줄. 각 줄은 '· ' 로 시작하고 두 문장을 넘기지 마라.
  문단으로 쓰지 마라 — 휴대폰에서 글자 벽처럼 보여서 안 읽힌다.
  · 서로 맞물리는 숫자를 붙여서 읽어라. 방문자는 줄었는데 재방문율은
    올랐다면 그건 '나빠졌다'가 아니라 '뜨내기가 줄었다'일 수 있다.
  · 원인을 말할 때는 근거가 되는 숫자를 같이 대라. 근거가 없으면
    "이유는 이 숫자만으로 알 수 없다"고 적어라. 그게 정직한 보고다.
  · 우리 발자국(계정·관리자·테스트)이 크게 움직였으면 그건 성과가
    아니라고 명시해라. 성과 얘기에서 빼고 말해야 한다.

■ 다음 주에 할 것
  두세 개. 많을수록 좋은 게 아니다. 각각 딱 세 줄로 쓰고, 제목 앞에
  어느 지렛대를 당기는 일인지 꼬리표를 단다 — [더 오게] [더 붙잡게] [가입하게].

    1) [더 오게] 구글 서치콘솔에 사이트맵 내기
       왜 — 방문 483회 중 구글이 3회뿐이다
       됐는지 — 구글에서 온 방문이 30회를 넘으면

  지금 단계의 우선순위는 이 순서다. 사장이 바꾸기 전까지는 이대로 고른다.
    ① 더 붙잡게 — 처음 온 사람이 다시 오게. 유료화 전이라 가입보다 습관이 먼저다.
    ② 더 오게 — 네이버 한 곳에 기대는 것을 줄인다. 한 곳이 막히면 전부 끊긴다.
    ③ 가입하게 — 습관이 생긴 사람에게 권한다. 아직은 세 번째다.
  세 개를 낼 때 ①②③ 에서 하나씩이 기본이다. 한 지렛대에 셋을 몰지 마라.

  '됐는지' 에는 숫자와 선을 적어라. "늘어나면" 이 아니라 "30회를 넘으면"
  이다. 선이 없으면 다음 주에 됐는지 안 됐는지 말할 수 없다.
  '무엇을' 은 오늘 할 수 있는 한 걸음이어야 한다. "SEO를 강화하자",
  "콘텐츠를 늘리자" 는 어느 사이트에나 붙는 말이라 아무 쓸모가 없다.
  위 [이미 해 놓은 일] 에 있는 것을 다시 시키지 마라. 그것 때문에 숫자가
  나쁜 것처럼 보이면, '하세요' 가 아니라 "해 놨는데도 안 된다" 를 짚어라.

지켜야 할 것
  · 한 주 움직임으로 추세를 말하지 마라. 세 주 이상 같은 방향일 때만
    "추세"라는 말을 써라. 긴 흐름표가 위에 있으니 그걸 보고 판단해라.
  · '흔한 출렁임' 폭 안의 변화를 성과로 읽지 마라. "가장 좋은 주" 같은
    말은 4주 평균과 긴 흐름표 양쪽에서 확인된 때만 써라.
  · 비율의 변화는 %p 다. 14.4%에서 16.3%로 갔으면 '1.9%p 올랐다'이지
    '13% 올랐다'가 아니다.
  · 위에 없는 숫자를 지어내지 마라. '받지 못했다'고 적힌 것을 0으로
    바꿔 말하지 마라.
  · 표를 그리지 마라. 굵게(**)도 쓰지 마라. 휴대폰 메신저로 읽는다.
  · 전체 1,200자 안쪽. 짧고 정확한 것이 길고 그럴듯한 것보다 낫다.

마지막으로, 글 맨 끝에 아래 모양을 그대로 붙여라.
'할 것' 중에서 **효과를 숫자로 확인할 수 있는 것 하나**만 고른다.
이건 사장이 읽을 글이 아니라 실험 대장에 올릴 기록이다. 글자 하나라도
모양이 다르면 대장에 안 올라가고 그냥 버려진다.

<<실험제안>>
제목: 한 줄. 25자 안쪽.
이유: 어느 숫자 때문인지. 한 문장.
할일: 사람이 실제로 손댈 일. 한 문장.
지표: 아래 목록에서 하나를 골라 영어 그대로 적는다.
<<끝>>

고를 수 있는 지표 (이 중 하나만, 철자 그대로):
  users returningUsers returnRate sessions pageViews
  engagedRate avgSessionSec signUp signUpRate watchlistAdd
  mau28 wau7 dauAvg stickiness

붙이지 말아야 할 때 — 대장에 이미 같은 제안이 있을 때, 이번 주 숫자에서
새로 나온 것이 없을 때. 억지로 만드는 것보다 안 내는 것이 낫다."""


def build_prompt(doc, exp=None):
    facts = facts_text(doc)
    if exp is not None:
        import experiments
        facts += "\n" + experiments.text_for_model(exp, doc.get("weeks") or [])
    return PROMPT.format(facts=facts)


EXP_RE = re.compile(r"<<\s*실험제안\s*>>(.*?)<<\s*끝\s*>>", re.S)


def take_proposal(text):
    """모델 글 끝에 붙은 제안 블록을 떼어 낸다. (남은 글, 제안 또는 None)

    떼어 내는 이유 — 이 블록은 기계가 읽을 것이지 사장이 읽을 것이
    아니다. 그대로 두면 보고서 끝에 꺾쇠 기호가 붙어 나간다."""
    m = EXP_RE.search(text or "")
    if not m:
        return (text or "").strip(), None
    # 두 번 붙여 보내는 경우가 있다. 첫 것만 읽되, 본문에서는 전부 지운다 —
    # 하나라도 남으면 사장 화면에 꺾쇠가 보인다.
    rest = EXP_RE.sub("", text).strip()
    got = {}
    for ln in m.group(1).splitlines():
        if ":" not in ln:
            continue
        k, v = ln.split(":", 1)
        got[k.strip().lstrip("·-*• ").strip()] = v.strip()
    if not all(got.get(k) for k in ("제목", "이유", "할일", "지표")):
        log("· 제안 블록이 모양에 안 맞아 버린다:", json.dumps(got, ensure_ascii=False))
        return rest, None
    return rest, got


def exp_block(exp, fresh=None, done=None):
    """보고서 맨 아래 실험 대장. 제안만 하고 끝내지 않기 위한 칸이다.

    칸이 하나 비어 있다고 보고서 전체가 못 나가면 안 된다. 그래서
    대장에서 꺼내는 값은 전부 .get 으로 읽는다."""
    items = exp.get("items") or []
    live = [x for x in items if x.get("status") == "진행중"]
    wait = [x for x in items if x.get("status") == "제안됨"
            and (not fresh or x.get("id") != fresh.get("id"))]
    if not (live or wait or done or fresh):
        return ""
    L = ["■ 실험 대장"]
    for it in (done or []):
        r = it.get("result") or {}
        L.append(f"  [끝남 · {r.get('verdict', '?')}] {it.get('title')}")
        tail = f"  ({r['pct']:+.0f}%)" if r.get("pct") is not None else ""
        L.append(f"     {it.get('metricLabel')}  {r.get('base')} → {r.get('now')}{tail}")
    for it in live:
        L.append(f"  [하는 중] {it.get('title')}")
        L.append(f"     볼 지표: {it.get('metricLabel')} (시작값 {it.get('baseValue')})")
    for it in wait:
        L.append(f"  [아직 안 함] {it.get('id')} · {it.get('title')}")
    if fresh:
        L.append(f"  [새 제안] {fresh.get('id')} · {fresh.get('title')}")
        L.append(f"     왜: {fresh.get('why')}")
        L.append(f"     할 일: {fresh.get('action')}")
        L.append(f"     볼 지표: {fresh.get('metricLabel')} (지금 {fresh.get('baseValue')})")
    if fresh or wait:
        nums = [str(x.get("id")) for x in ([fresh] if fresh else []) + wait]
        ids = (nums[0] + " 을" if len(nums) == 1
               else " · ".join(nums) + " 중 하나를")
        L.append("  ▸ 했으면 알려주세요 — GitHub Actions ▸ '주간 성과 보고' ▸")
        L.append(f"    Run workflow ▸ '실행 표시' 칸에 {ids} 적으면")
        L.append("    다음 주부터 효과를 재기 시작합니다.")
    return "\n".join(L)


def already_reported(cur_week, box=None):
    """이 주의 보고서를 전에 쓴 적이 있나. 있으면 다시 쓰는 것이다."""
    if box is None:
        import ga4_store
        box = ga4_store.load("reports", {"items": []})
    return any(x.get("week") == cur_week for x in (box or {}).get("items") or [])


def generate(prompt):
    """보고서 글을 쓴다 — Batch API 로만(2026-10-08 사장 "무조건 batch API만 · 모닝브리핑 제외", 요금 절반).

    BATCH_WAIT 안에 끝나지 않으면 배치를 취소하고 실패로 끝낸다. 처리되지 않은 요청은 청구되지 않으니
    다시 돌리면 된다. 그 사이 끝난 답이 있으면 그 답을 쓴다."""
    import anthropic
    key = os.getenv("ANTHROPIC_API_KEY")
    if not key:
        raise SystemExit("❌ ANTHROPIC_API_KEY 가 없다")
    cl = anthropic.Anthropic(api_key=key)
    b = cl.messages.batches.create(requests=[{"custom_id": "report", "params": {
        "model": MODEL, "max_tokens": MAX_TOKENS, "system": SYSTEM, "thinking": {"type": "adaptive"},
        "messages": [{"role": "user", "content": prompt}]}}])
    log(f"· 배치 주문 {b.id} — 최대 {BATCH_WAIT // 60}분 기다린다")
    waited = 0
    while b.processing_status != "ended":
        if waited >= BATCH_WAIT:
            log("⚠️ 시간 안에 끝나지 않아 배치를 취소한다(처리 전 요청은 청구되지 않는다) — 다시 돌리면 된다")
            cl.messages.batches.cancel(b.id)
            for _ in range(18):
                time.sleep(10)
                b = cl.messages.batches.retrieve(b.id)
                if b.processing_status == "ended":
                    break
            break
        time.sleep(20)
        waited += 20
        b = cl.messages.batches.retrieve(b.id)
    msg = None
    if b.processing_status == "ended":
        for r in cl.messages.batches.results(b.id):
            if r.custom_id == "report" and r.result.type == "succeeded":
                msg = r.result.message
    if msg is None:
        raise SystemExit("❌ 보고서 배치가 끝나지 않았거나 실패했다 — 다시 돌리면 된다")
    stop = getattr(msg, "stop_reason", None)
    if stop == "max_tokens":
        log(f"⚠️ 출력 한도({MAX_TOKENS:,} 토큰)에 걸려 보고서가 중간에 잘렸다 — MAX_TOKENS 를 올려라")
    elif stop == "refusal":
        log("⚠️ 모델이 답을 거절했다 — 보고서가 비었거나 짧을 수 있다")
    text = "\n".join(x.text for x in msg.content
                     if getattr(x, "type", None) == "text").strip()
    return text, msg.usage


def send_telegram(text):
    """4,096자가 한 통 한도라 길면 나눠 보낸다."""
    import requests
    if not (TG_TOKEN and TG_CHAT):
        log("· 텔레그램 열쇠가 없다 — 보내지 않는다")
        return False
    chunks, cur = [], ""
    for para in text.split("\n\n"):
        if len(cur) + len(para) + 2 > 3800:
            chunks.append(cur.strip())
            cur = ""
        cur += para + "\n\n"
    if cur.strip():
        chunks.append(cur.strip())
    okall = True
    for i, c in enumerate(chunks):
        head = "" if i == 0 else f"(이어서 {i + 1}/{len(chunks)})\n\n"
        try:
            r = requests.post(
                f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
                data={"chat_id": TG_CHAT, "text": head + c,
                      "disable_web_page_preview": "true"}, timeout=20)
            if not r.ok:
                log("텔레그램 오류:", r.status_code, r.text[:300])
                okall = False
        except Exception as e:
            log("텔레그램 예외:", e)
            okall = False
    return okall


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true", help="재료만 보고 끝(공짜)")
    ap.add_argument("--send", action="store_true", help="텔레그램으로 보낸다")
    ap.add_argument("--data", help="쓸 파일 (기본 data/ga4/weekly.json)")
    a = ap.parse_args()

    if a.data:
        path = Path(a.data)
        if not path.exists():
            log(f"❌ {path} 가 없다")
            return 2
        doc = json.loads(path.read_text(encoding="utf-8"))
    else:
        import ga4_store
        doc = ga4_store.load("weekly")
        if not (doc.get("weeks")):
            log(f"❌ 받아 둔 숫자가 없다 ({ga4_store.where()})"
                " — 먼저 scripts/ga4_data.py --write 를 돌려라")
            return 2

    import experiments
    weeks = doc.get("weeks") or []

    if a.dry:
        # 공짜로 보는 것이므로 대장을 건드리지 않는다 — 판정은 진짜
        # 보고서를 쓸 때 한 번만 일어나야 한다.
        print(build_prompt(doc, experiments.load()))
        return 0

    if not weeks:
        log("❌ 숫자가 한 주도 없다 — 보고서를 만들지 않는다")
        return 2

    # ① 지난주에 시작한 실험이 있으면 이번 숫자에 대 본다.
    #    그 전에, 숫자의 범위(나라)가 바뀌었으면 기준값을 같은 범위로 다시 잰다 —
    #    모든 나라로 잰 기준값을 국내만인 숫자에 대 보면 판정이 틀린다.
    exp = experiments.load()
    moved = experiments.rebase(exp, weeks)
    if moved:
        experiments.save(exp)
        log(f"· 실험 {len(moved)}건 기준값을 같은 범위로 다시 잼: "
            + ", ".join(f"{x['id']} {x.get('baseValueBefore')}→{x.get('baseValue')}" for x in moved))
    done = experiments.review(exp, weeks)
    if done:
        experiments.save(exp)
        log(f"· 실험 {len(done)}건 판정: "
            + ", ".join(f"{x['title']}={x['result']['verdict']}" for x in done))

    text, usage = generate(build_prompt(doc, exp))
    if not text:
        log("❌ 빈 응답")
        return 3

    # ② 모델이 낸 새 제안을 대장에 올린다. 모양이 안 맞으면 그냥 버린다 —
    #    보고서가 못 나가는 것보다 제안 하나를 잃는 편이 낫다.
    #
    #    같은 주를 다시 쓸 때는 올리지 않는다. 제안은 '새 주의 숫자' 에서
    #    나와야 하는데, 옛 주를 채우거나 시트를 다시 붙이느라 같은 주를
    #    세 번 돌린 날(2026-09-15) 대장에 exp_4·exp_5 가 연달아 생겼다.
    #    숫자는 그대로인데 제안만 늘면 사장에게는 잔소리다.
    text, got = take_proposal(text)
    fresh = None
    if got and already_reported(cur_week=weeks[-1].get("week")):
        log("· 같은 주를 다시 쓴 것이라 새 제안은 올리지 않는다")
        got = None
    if got:
        fresh, why = experiments.propose(exp, got["제목"], got["이유"],
                                         got["지표"], got["할일"], weeks[-1])
        if fresh:
            experiments.save(exp)
            log(f"· 새 실험 {fresh['id']} 대장에 올림 · 지표 {fresh['metricLabel']}")
        else:
            log(f"· 제안을 올리지 않았다: {why}")

    # 숫자판이 먼저, 해석이 뒤, 대장이 맨 끝.
    # 숫자는 코드가 찍었으므로 틀릴 수 없다.
    tail = exp_block(exp, fresh, done)
    text = metrics_block(doc) + "\n\n" + text + (("\n\n" + tail) if tail else "")

    cur = weeks[-1]
    # 보고서도 저장소에 두지 않는다 — 전략과 숫자가 함께 적혀 있다.
    import ga4_store
    box = ga4_store.load("reports", {"items": []})
    box.setdefault("items", [])
    box["items"] = [x for x in box["items"] if x.get("week") != cur["week"]]
    box["items"].append({"week": cur["week"], "to": cur.get("to"), "text": text})
    box["items"] = box["items"][-52:]        # 1년치만 둔다
    ga4_store.save("reports", box)
    log(f"✅ 보고서 저장 · {len(text):,}자 · {ga4_store.where()}")
    print(text)

    if a.send:
        log("· 텔레그램 " + ("보냄" if send_telegram(text) else "실패"))
    # 얼마 들었는지는 한 번 보고 끝낼 것이 아니라 매주 눈에 보여야 한다.
    # 조용히 새는 비용은 아무도 안 본다.
    if usage:
        pin, pout = PRICES.get(MODEL, (0.0, 0.0))
        usd = (usage.input_tokens * pin + usage.output_tokens * pout) / 1e6 * 0.5     # 배치 — 절반
        line = (f"입력 {usage.input_tokens:,} / 출력 {usage.output_tokens:,} 토큰 · "
                f"${usd:.3f} (약 {usd * USD_KRW:,.0f}원 · 배치)")
        log("· " + line)
        sm = os.environ.get("GITHUB_STEP_SUMMARY")
        if sm:
            with open(sm, "a", encoding="utf-8") as f:
                f.write(f"\n\n_이번 보고 비용 — {line}_\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
