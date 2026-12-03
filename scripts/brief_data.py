#!/usr/bin/env python3
"""아침 브리핑이 쓸 '사실'만 모은다 — 여기엔 AI가 없다.

브리핑을 한 스크립트에서 다 처리하면 문장이 이상할 때 원인이 둘로 갈린다.
숫자를 잘못 모은 건지, 모델이 잘못 쓴 건지. 그래서 사실 수집을 떼어냈다.
이 파일은 혼자 돌려서 눈으로 검증할 수 있어야 한다.

  python3 scripts/brief_data.py           # 사람이 읽는 요약
  python3 scripts/brief_data.py --json    # generate_brief.py 가 먹는 형태

무엇을 모으나
  · 지수        yfinance (market_data.py)
  · 수급        네이버 금융 (flows.py) — KRX 는 Actions 아이피를 막는다
  · 등락        data/stocks.js 의 change/trading_value
  · 섹터        시총가중 등락률
  · 공시        DART 정기보고서 신규 접수 (check_filings.py 와 같은 방식)
  · 체크포인트  공시 낸 종목의 리포트에 적어 둔 '다음에 볼 것'

마지막 항목이 이 브리핑의 존재 이유다. 연합뉴스도 등락률은 쓴다.
"석 달 전 리포트에서 이걸 보라고 했는데 오늘 그게 나왔다"는 우리만 쓴다.

⚠️ checkpoints 는 회원 전용 구간이다(report_store.GATED_KEYS — 공개 파일에 없고 봉인돼 있다 · 2026-12-03). 원문을 브리핑에
   그대로 실으면 돈 받고 파는 걸 무료로 뿌리는 셈이 된다. 여기서는 모델에게
   '맥락'으로만 넘기고, 생성 쪽에서 한 구절 요약 + 리포트 링크로만 쓰게 한다.
"""
import argparse
import datetime
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import number_spacing  # noqa: E402  시가총액 표기 — 1조 미만은 억(0.0조 → 500억)

ROOT = Path(__file__).resolve().parent.parent
STOCKS_JS = ROOT / "data" / "stocks.js"
REPORTS_INDEX = ROOT / "data" / "reports-index.js"
REPORTS_V2 = ROOT / "data" / "reports_v2"
REPORTS_V1 = ROOT / "data" / "reports"
# 같은 날 여러 번 돌 때 DART 를 다시 부르지 않기 위한 캐시.
CACHE_DIR = ROOT / "data" / "brief_cache"

# 등락 상위를 뽑을 때의 시총 하한(조원). 이게 없으면 매일 잡주 상한가만 올라온다.
MIN_MCAP = float(os.getenv("BRIEF_MIN_MCAP", "0.3"))     # 3,000억원
TOP_MOVERS = int(os.getenv("BRIEF_TOP_MOVERS", "6"))     # 상승/하락 각각
TOP_ACTIVES = int(os.getenv("BRIEF_TOP_ACTIVES", "6"))
TOP_SECTORS = int(os.getenv("BRIEF_TOP_SECTORS", "5"))
# '시장 대비 선전/부진'을 판단할 대형주 모집단. 여기 안에서 상대 등락을 본다.
BIG_CAP_N = int(os.getenv("BRIEF_BIG_CAP_N", "60"))
# 섹터 집계에서 종목 수가 너무 적은 섹터는 뺀다 — 한 종목이 섹터를 대표할 수 없다.
MIN_SECTOR_N = int(os.getenv("BRIEF_MIN_SECTOR_N", "3"))
# 공시가 하루 2,000건 넘게 나오는 날(정기보고서 마감일)이 있다. 전부 열면
# 5분이 걸리고, 브리핑에 쓸 수 있는 건 어차피 몇 개뿐이다.
MAX_FILINGS = int(os.getenv("BRIEF_MAX_FILINGS", "40"))

KST = datetime.timezone(datetime.timedelta(hours=9))
FILING_KINDS = ("분기보고서", "반기보고서", "사업보고서")


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def _blob(path):
    """data/*.js 는 'window.X = {...}' 형태다. 중괄호만 떼어 읽는다."""
    raw = path.read_text(encoding="utf-8")
    return json.loads(raw[raw.find("{"): raw.rfind("}") + 1])


# ────────────────────────────── 커버리지 ──────────────────────────────

def coverage():
    """리포트가 있는 종목 집합. 브리핑은 우리가 다루는 종목만 이야기한다.

    커버리지 밖 종목까지 쓰기 시작하면 그냥 시황 뉴스가 되고, 그 싸움은
    연합뉴스·이데일리를 이길 수 없다.
    """
    out = set()
    if REPORTS_INDEX.exists():
        try:
            out |= set((_blob(REPORTS_INDEX).get("reports") or {}).keys())
        except Exception as e:
            log(f"⚠️ reports-index.js 파싱 실패: {e}")
    for d in (REPORTS_V2, REPORTS_V1):          # 인덱스가 밀렸을 때의 보정
        if d.exists():
            out |= {f.stem for f in d.glob("*.json") if f.stem != "index"}
    return out


def load_report(ticker):
    """v2 우선, 없으면 v1. 없으면 None. 새 형식의 회원 전용 구간(체크포인트 · 강세 · 약세)은 봉인돼 있다(2026-12-03) —
    열쇠(REPORTS_KEY)가 있으면 풀어서 합치고, 없으면 공개 칸만 쓴다(브리핑은 이 재료 없이도 나간다)."""
    import report_store
    for d in (REPORTS_V2, REPORTS_V1):
        f = d / f"{ticker}.json"
        if f.exists():
            try:
                r = report_store.read(f, required=False)
                if isinstance(r, dict):
                    return r
            except Exception:
                pass
    return None


def ko(v):
    """이중언어 필드에서 한국어를 꺼낸다."""
    if isinstance(v, dict):
        return (v.get("ko") or v.get("en") or "").strip()
    return v.strip() if isinstance(v, str) else ""


# ────────────────────────────── 시세 ──────────────────────────────

def load_stocks():
    o = _blob(STOCKS_JS)
    return o.get("stocks") or [], str(o.get("dataDate") or ""), str(o.get("lastUpdated") or "")


def breadth(stocks):
    """장 전체의 폭 — 오른 종목이 몇 개고 시장이 통째로 얼마나 움직였나.

    이게 없으면 모델이 개별 등락을 정반대로 읽는다. 시장이 +3% 오른 날의
    '+0.2%'는 상승이 아니라 부진이다. 절대 등락률만 넘기면 그걸 구분 못 한다.
    """
    ch = [(s.get("change"), s.get("mcap") or 0) for s in stocks
          if isinstance(s.get("change"), (int, float))]
    if not ch:
        return {"weighted": 0.0, "median": 0.0, "advancers": 0, "decliners": 0,
                "unchanged": 0, "total": 0}
    w = sum(m for _, m in ch) or 1.0
    vals = sorted(c for c, _ in ch)
    mid = len(vals) // 2
    return {
        "weighted": round(sum(c * m for c, m in ch) / w, 2),   # 시총가중 = 지수에 가장 가까움
        "median": round(vals[mid] if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / 2, 2),
        "advancers": sum(1 for c, _ in ch if c > 0),
        "decliners": sum(1 for c, _ in ch if c < 0),
        "unchanged": sum(1 for c, _ in ch if c == 0),
        "total": len(ch),
    }


def _row(s, base=0.0):
    ch = s.get("change")
    return {
        "ticker": s["ticker"],
        "name": s.get("name") or s["ticker"],
        "sector": s.get("sector") or "",
        "market": s.get("market") or "",
        "price": s.get("price"),
        "change": ch,
        # 시장(시총가중) 대비 초과 등락. 브리핑에서 '선전/부진'의 근거는 이 값이다.
        "rel": round(ch - base, 2) if isinstance(ch, (int, float)) else None,
        "mcap": round(s.get("mcap") or 0, 3),                    # 조원
        "tradingValue": round((s.get("trading_value") or 0) / 1e8),  # 억원
    }


def movers(stocks, cov, base=0.0):
    """커버리지 종목의 등락 상위. 시총 하한으로 노이즈를 걷는다.

    절대 등락(up/down)만으로는 매일 소형주 급등락만 올라온다. 그래서 시총
    상위 대형주 중 '시장 대비' 두드러진 종목(leaders/laggards)을 따로 뽑는다.
    보통 그날의 진짜 이야기는 이쪽에 있다.
    """
    pool = [s for s in stocks
            if s["ticker"] in cov
            and isinstance(s.get("change"), (int, float))
            and (s.get("mcap") or 0) >= MIN_MCAP]
    up = sorted([s for s in pool if s["change"] > 0], key=lambda s: -s["change"])
    dn = sorted([s for s in pool if s["change"] < 0], key=lambda s: s["change"])
    act = sorted(pool, key=lambda s: -(s.get("trading_value") or 0))

    big = sorted(pool, key=lambda s: -(s.get("mcap") or 0))[:BIG_CAP_N]
    by_rel = sorted(big, key=lambda s: -(s["change"] - base))
    return {
        "up": [_row(s, base) for s in up[:TOP_MOVERS]],
        "down": [_row(s, base) for s in dn[:TOP_MOVERS]],
        "actives": [_row(s, base) for s in act[:TOP_ACTIVES]],
        "leaders": [_row(s, base) for s in by_rel[:TOP_MOVERS]],
        "laggards": [_row(s, base) for s in list(reversed(by_rel))[:TOP_MOVERS]],
        "poolSize": len(pool),
        "bigCapN": len(big),
    }


def sector_moves(stocks, cov, base=0.0):
    """섹터별 시총가중 등락률.

    단순평균을 쓰면 시총 500억짜리와 삼성전자가 같은 무게를 갖는다.
    '반도체가 올랐다'는 말은 삼성전자·SK하이닉스가 올랐다는 뜻이어야 한다.
    """
    agg = {}
    for s in stocks:
        if s["ticker"] not in cov:
            continue
        sec, ch, mc = s.get("sector"), s.get("change"), s.get("mcap") or 0
        if not sec or not isinstance(ch, (int, float)) or mc <= 0:
            continue
        a = agg.setdefault(sec, {"w": 0.0, "wc": 0.0, "n": 0, "mcap": 0.0})
        a["w"] += mc
        a["wc"] += mc * ch
        a["n"] += 1
        a["mcap"] += mc
    rows = [{"sector": k,
             "change": round(v["wc"] / v["w"], 2),
             "rel": round(v["wc"] / v["w"] - base, 2),
             "count": v["n"],
             "mcap": round(v["mcap"], 1)}
            for k, v in agg.items() if v["n"] >= MIN_SECTOR_N and v["w"] > 0]
    rows.sort(key=lambda r: -r["change"])
    return {"up": rows[:TOP_SECTORS], "down": list(reversed(rows[-TOP_SECTORS:]))}


# ────────────────────────────── 개장·휴장 ──────────────────────────────

def market_calendar(today=None):
    """오늘 국내 증시가 열리는지, 직전·다음 거래일이 언제인지.

    판정은 market_data.open_today 가 한다 — holidays 패키지로 대체공휴일까지
    본다. 처음에는 pykrx 로 짰는데, KRX 가 GitHub Actions 아이피를 403 으로
    막아서 못 쓴다(그래서 pykrx 의 지수·수급도 전부 죽었다).

    이건 없으면 넘어가면 안 되는 값이다. 8월 15일 광복절이 토요일이라 17일
    월요일이 대체공휴일인데 그걸 확인하지 않고 '오늘 장을 준비하는 글'을 썼다.
    판정 실패면 open=None 으로 돌려주고 생성 쪽에서 발행을 멈춘다.
    """
    if isinstance(today, str):
        today = datetime.datetime.strptime(today, "%Y%m%d").date()
    today = today or datetime.datetime.now(KST).date()
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from market_data import open_today as _open
    except Exception as e:
        log(f"· market_data 를 불러올 수 없다: {e}")
        return {"today": today.strftime("%Y%m%d"), "open": None, "prev": None, "next": None}

    is_open, around = _open(today)
    if is_open is None:
        return {"today": today.strftime("%Y%m%d"), "open": None, "prev": None, "next": None}

    prev = datetime.date.fromisoformat(around["prev"])
    nxt = datetime.date.fromisoformat(around["next"])
    return {
        "today": today.strftime("%Y%m%d"),
        "open": is_open,
        "prev": prev.strftime("%Y%m%d"),
        "next": nxt.strftime("%Y%m%d"),
        # 직전 거래일과 다음 개장일 사이가 이틀 이상 벌어지면 그 사이 미국 시장이
        # 여러 번 열린다. 그게 그날 브리핑의 핵심이 된다.
        "gapDays": (nxt - prev).days - 1,
    }


# ────────────────────────────── 지수·수급 ──────────────────────────────

def index_and_flows(trade_date):
    """지수와 투자자별 순매수. 못 받으면 (None, None) — 브리핑은 계속된다.

    원래 pykrx 로 둘 다 받았다. 그런데 KRX 가 GitHub Actions 아이피를 403
    으로 막아서 전부 죽는다. 실패하는 데 40초를 쓰고 로그만 더럽혔다.
    그래서 갈랐다 — 지수는 yfinance(market_data), 수급은 네이버(flows).
    """
    sys.path.insert(0, str(Path(__file__).resolve().parent))

    idx = {}
    try:
        from market_data import fetch as _fetch
        ser = _fetch()
        for key in ("kospi", "kosdaq"):
            v = ser.get(key)
            if v and v.get("close") is not None:
                idx[key] = {"close": v["close"], "change": v.get("change"),
                            "date": v.get("date")}
    except Exception as e:
        log(f"· 지수 조회 실패: {type(e).__name__} {e}")

    flows = {}
    try:
        from flows import collect as _flows
        f = _flows(trade_date)          # 지수·장폭과 같은 날의 수급만 받는다
        for key in ("kospi", "kosdaq"):
            v = f.get(key)
            if v:
                flows[key] = v["values"] | {"_date": v["date"]}
    except Exception as e:
        log(f"· 수급 조회 실패: {type(e).__name__} {e}")

    # 야후가 하루 늦는 날(9/18 · 9/22)은 네이버에서 그날 값을 받는다. 그래도
    # 못 받으면 아래에서 '날짜 불일치' 로 표시하고 지수는 쓰지 않는다 —
    # 다른 날 값을 그날 값인 척 쓰는 것보다 빈 것이 낫다.
    if trade_date:
        want = f"{trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:]}"
        try:
            from market_data import naver_index as _naver
        except Exception:
            _naver = None
        for key, label in (("kospi", "코스피"), ("kosdaq", "코스닥")):
            v = idx.get(key)
            if v and v.get("date") == want:
                continue
            got = _naver(key, want) if _naver else None
            if got:
                log(f"· 지수({key}) 야후 {v.get('date') if v else '없음'} → 네이버 {got['date']} 값으로")
                idx[key] = {"close": got["close"], "change": got["change"], "date": got["date"]}

    # 지수 날짜가 우리 시세 날짜와 다르면 표시해 둔다. 브리핑에서 "8월 14일
    # 코스피"라고 쓰는데 실제로는 다른 날 값이면 안 된다.
    for key, v in idx.items():
        if v.get("date") and trade_date:
            want = f"{trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:]}"
            if v["date"] != want:
                log(f"· 지수({key}) 날짜 불일치: {v['date']} vs 거래일 {want}")
                v["dateMismatch"] = True

    return (idx or None), (flows or None)


# ────────────────────────────── 공시 ──────────────────────────────

def _dart_list(key, trade_date, max_pages=None):
    """DART 정기보고서 목록. 페이지를 병렬로 받는다.

    OpenDartReader 의 list() 는 페이지를 하나씩 순서대로 받는다. 8월 14일은
    반기보고서 마감일이라 정기공시만 수천 건이어서 그것만 5분 넘게 걸렸다.
    브리핑은 07:30 에 나가야 하므로 직접 부른다.

    두 가지로 줄인다.
      · pblntf_ty=A — 정기공시만. 전체 공시를 받을 이유가 없다.
      · 페이지 병렬 — 1페이지로 총 페이지 수를 알아낸 뒤 나머지를 동시에.

    실패하면 None 을 돌려준다. 빈 목록([])과 구분해야 한다 — 빈 목록은
    '그날 공시가 없었다'는 사실이고, None 은 '못 받았다'는 사고다.
    """
    import concurrent.futures as cf

    max_pages = max_pages or int(os.getenv("BRIEF_DART_MAX_PAGES", "40"))
    base = {"crtfc_key": key, "bgn_de": trade_date, "end_de": trade_date,
            "pblntf_ty": "A", "page_count": "100"}

    def page(n):
        import requests
        r = requests.get("https://opendart.fss.or.kr/api/list.json",
                         params={**base, "page_no": str(n)}, timeout=25)
        r.raise_for_status()
        j = r.json()
        if j.get("status") == "013":          # 조회된 데이터가 없습니다
            return 0, []
        if j.get("status") != "000":
            raise RuntimeError(f"DART {j.get('status')} {j.get('message')}")
        return int(j.get("total_page") or 1), (j.get("list") or [])

    try:
        total_pages, first = page(1)
    except Exception as e:
        log(f"· DART 조회 실패: {type(e).__name__} {str(e)[:80]}")
        return None
    if total_pages == 0:
        log("· 그날 정기공시가 없다")
        return []

    got = list(first)
    if total_pages > max_pages:
        log(f"· 정기공시 {total_pages}페이지 중 {max_pages}페이지까지만 본다")
        total_pages = max_pages
    if total_pages > 1:
        with cf.ThreadPoolExecutor(max_workers=6) as ex:
            futs = {ex.submit(page, n): n for n in range(2, total_pages + 1)}
            for f in cf.as_completed(futs):
                try:
                    got += f.result()[1]
                except Exception as e:
                    log(f"· {futs[f]}페이지 실패(건너뜀): {type(e).__name__}")

    return [{"stock_code": str(r.get("stock_code", "")).strip(),
             "report_nm": str(r.get("report_nm", "")),
             "rcept_no": str(r.get("rcept_no", "")).strip()} for r in got]



def filings(trade_date, cov, names, mcaps=None):
    """해당 거래일에 접수된 정기보고서 중 커버리지 종목.

    실적은 대부분 장 마감 뒤에 나온다. 아침 브리핑이 마감 브리핑보다 나은
    이유가 여기 있다 — 마감 시점엔 아직 이게 없다.

    8월 14일은 반기보고서 마감일이라 커버리지 종목만 2,040건이 접수됐다.
    이걸 다 받고 리포트 2,040개를 여는 데 5분이 걸렸다. 브리핑은 07:30 에
    나가야 하므로 그대로 둘 수 없다. 그래서 둘을 손봤다.

      · 캐시 — 날짜별로 목록을 저장한다. 브리핑은 하루 세 번 시도하므로
        두 번째부터는 DART 를 다시 부르지 않는다.
      · 상한 — 시가총액 순으로 정렬해 상위 MAX 개만 남긴다. 2,040개를
        브리핑에 쓸 수도 없고, 큰 회사부터 보는 게 맞다.
    """
    key = os.getenv("DART_API_KEY")
    if not key:
        log("· DART_API_KEY 없음 — 공시 생략")
        return []

    cache = CACHE_DIR / f"filings_{trade_date}.json"
    rows = None
    if cache.exists():
        try:
            rows = json.loads(cache.read_text(encoding="utf-8"))
            log(f"· 공시 목록 캐시 사용 ({len(rows):,}건, {cache.name})")
        except Exception as e:
            log(f"· 캐시 읽기 실패, 다시 받는다: {e}")
            rows = None

    if rows is None:
        rows = _dart_list(key, trade_date)
        if rows is None:
            return []
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
            log(f"· 공시 목록 {len(rows):,}건 받아 캐시에 저장")
        except Exception as e:
            log(f"· 캐시 저장 실패(계속 진행): {e}")

    out, seen = [], set()
    for r in rows:
        sc, nm = r["stock_code"], r["report_nm"]
        if sc not in cov or sc in seen or not any(k in nm for k in FILING_KINDS):
            continue
        seen.add(sc)
        out.append({"ticker": sc, "name": names.get(sc, sc),
                    "report": nm.strip(), "rceptNo": r["rcept_no"],
                    "mcap": round((mcaps or {}).get(sc, 0.0), 3)})
    total = len(out)
    # 큰 회사부터. 2,040개를 브리핑에 쓸 수 없고, 리포트를 다 열면 느리다.
    out.sort(key=lambda x: -(x.get("mcap") or 0))
    if total > MAX_FILINGS:
        log(f"· 공시 {total:,}건 중 시총 상위 {MAX_FILINGS}건만 본다")
        out = out[:MAX_FILINGS]
    for x in out:
        x["totalFilings"] = total
    return out


def with_checkpoints(rows):
    """공시 낸 종목의 리포트에서 '다음에 볼 것'을 끌어온다.

    ⚠️ 유료 구간이다. 원문을 그대로 내보내지 않는다 — 생성 쪽에서 한 구절로
       요약하고 리포트로 보낸다. 여기서는 모델이 판단할 재료로만 넘긴다.
    """
    for row in rows:
        rep = load_report(row["ticker"])
        if not rep:
            continue
        row["reportDate"] = rep.get("reportDate") or ""
        row["reportTitle"] = ko(rep.get("title"))
        cps = []
        for c in (rep.get("checkpoints") or [])[:3]:
            when, what = ko(c.get("when")), ko(c.get("what"))
            if what:
                cps.append({"when": when, "what": what})
        if cps:
            row["checkpoints"] = cps
        # 강세/약세도 한 줄씩 — 공시 결과가 어느 쪽 논리를 지지하는지 판단시킨다.
        for k in ("bull", "bear"):
            items = [ko(x if isinstance(x, str) else (x or {}).get("title") or x)
                     for x in (rep.get(k) or [])[:2]]
            items = [x for x in items if x]
            if items:
                row[k] = items
    return rows


# ────────────────────────────── 조립 ──────────────────────────────

def collect(trade_date=None):
    stocks, data_date, last_updated = load_stocks()
    if not stocks:
        raise SystemExit("❌ data/stocks.js 를 읽지 못했습니다.")
    trade_date = trade_date or data_date
    if not re.fullmatch(r"\d{8}", trade_date or ""):
        raise SystemExit(f"❌ 거래일이 이상합니다: {trade_date!r}")

    cov = coverage()
    names = {s["ticker"]: s.get("name") or s["ticker"] for s in stocks}
    cal = market_calendar()
    idx, flows = index_and_flows(trade_date)
    mcaps = {x["ticker"]: (x.get("mcap") or 0.0) for x in stocks}
    fl = with_checkpoints(filings(trade_date, cov, names, mcaps))

    br = breadth(stocks)
    # 지수를 받았으면 그걸 기준으로, 못 받았으면 시총가중 등락률로 대신한다.
    base = (idx or {}).get("kospi", {}).get("change", br["weighted"])

    d = datetime.datetime.strptime(trade_date, "%Y%m%d").date()
    return {
        "tradeDate": trade_date,
        "tradeDateKo": f"{d.month}월 {d.day}일",
        "calendar": cal,
        "publishDate": datetime.datetime.now(KST).date().isoformat(),
        "dataUpdated": last_updated,
        "coverage": len(cov),
        "index": idx,
        "flows": flows,
        "breadth": br,
        "base": base,
        "movers": movers(stocks, cov, base),
        "sectors": sector_moves(stocks, cov, base),
        "filings": fl,
    }


def summarize(d):
    """사람이 눈으로 검증하는 출력. 여기가 이상하면 브리핑도 이상하다."""
    c = d.get("calendar") or {}
    if c.get("open") is None:
        head = "■ 개장 여부 판정 실패 — 이 상태로는 브리핑을 내면 안 된다"
    elif c["open"]:
        head = f"■ 오늘({c['today']}) 개장 · 직전 거래일 {c['prev']}"
    else:
        gap = c.get("gapDays")
        head = (f"■ 오늘({c['today']}) 휴장 · 직전 {c['prev']} → 다음 개장 {c['next']}"
                + (f" (그 사이 {gap}일)" if gap else ""))
    L = [head,
         f"■ 거래일 {d['tradeDate']} · 발행 {d['publishDate']} · 커버리지 {d['coverage']:,}종목",
         f"  (stocks.js 갱신 {d['dataUpdated']})"]
    if d["index"]:
        for k, v in d["index"].items():
            ch = f"{v['change']:+.2f}%" if v.get("change") is not None else "   —  "
            warn = "  ⚠️날짜불일치" if v.get("dateMismatch") else ""
            L.append(f"  지수 {k.upper():6} {v['close']:>10,.2f}  {ch}  ({v.get('date')}){warn}")
    else:
        L.append("  지수 — 없음(조회 실패)")
    if d["flows"]:
        for k, v in d["flows"].items():
            body = " · ".join(f"{a} {b:+,}억" for a, b in v.items() if not a.startswith("_"))
            L.append(f"  수급 {k.upper():6} {v.get('_date', '')}  {body}")

    b = d["breadth"]
    L.append(f"  장폭  시총가중 {b['weighted']:+.2f}% · 중앙값 {b['median']:+.2f}% · "
             f"상승 {b['advancers']:,} / 하락 {b['decliners']:,} / 보합 {b['unchanged']:,}")
    L.append(f"  기준  {d['base']:+.2f}%  ← 아래 rel 은 이 값 대비")

    m = d["movers"]

    def rows(title, key, fmt):
        L.append(title)
        for s in m[key]:
            L.append("   " + fmt(s))

    rows(f"\n▲ 절대 상승 (대상 {m['poolSize']:,}종목 중)", "up",
         lambda s: f"{s['change']:+6.2f}% (rel {s['rel']:+6.2f}) {s['name']:<14} {s['sector']:<10} {number_spacing.mcap_text(s['mcap'])}")
    rows("▼ 절대 하락", "down",
         lambda s: f"{s['change']:+6.2f}% (rel {s['rel']:+6.2f}) {s['name']:<14} {s['sector']:<10} {number_spacing.mcap_text(s['mcap'])}")
    rows(f"\n★ 대형주 선전 (시총 상위 {m['bigCapN']} 중, 시장 대비)", "leaders",
         lambda s: f"rel {s['rel']:+6.2f}  ({s['change']:+.2f}%) {s['name']:<14} {number_spacing.mcap_text(s['mcap'])}")
    rows("☆ 대형주 부진", "laggards",
         lambda s: f"rel {s['rel']:+6.2f}  ({s['change']:+.2f}%) {s['name']:<14} {number_spacing.mcap_text(s['mcap'])}")
    rows("\n● 거래대금", "actives",
         lambda s: f"{s['tradingValue']:>7,}억  {s['name']:<14} {s['change']:+.2f}% (rel {s['rel']:+.2f})")

    L.append("\n◆ 섹터 (시총가중)")
    for s in d["sectors"]["up"]:
        L.append(f"   {s['change']:+6.2f}% (rel {s['rel']:+6.2f}) {s['sector']:<12} {s['count']}종목")
    L.append("   ---")
    for s in d["sectors"]["down"]:
        L.append(f"   {s['change']:+6.2f}% (rel {s['rel']:+6.2f}) {s['sector']:<12} {s['count']}종목")

    tot = (d["filings"][0].get("totalFilings") if d["filings"] else 0) or len(d["filings"])
    more = f" (전체 {tot:,}건 중 시총 상위)" if tot > len(d["filings"]) else ""
    L.append(f"\n□ 정기보고서 {len(d['filings'])}건{more}")
    for f in d["filings"][:12]:
        cp = f" · 체크포인트 {len(f['checkpoints'])}개" if f.get("checkpoints") else ""
        L.append(f"   {f['name']:<14} {number_spacing.mcap_text(f.get('mcap')):>8}  {f['report']}{cp}")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true", help="JSON 출력(생성 스크립트용)")
    ap.add_argument("--date", help="거래일 YYYYMMDD (기본: stocks.js 의 dataDate)")
    a = ap.parse_args()
    d = collect(a.date)
    print(json.dumps(d, ensure_ascii=False, indent=2) if a.json else summarize(d))


if __name__ == "__main__":
    main()
