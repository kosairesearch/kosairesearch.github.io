#!/usr/bin/env python3
"""
KOSAI 리포트 v2 — '정량 + 정성 분리' 구조 (Message Batches API)

핵심 원칙: 재무 숫자는 AI가 쓰지 않는다.
  - 정량(연간 4개년·분기 5개 분기 실적, 밸류에이션, TTM PER)은 이 스크립트가
    DART(fnlttSinglAcntAll)·KRX(pykrx 로그인)에서 직접 수집해 JSON에 넣는다.
  - AI(batch)는 그 숫자를 '근거'로 받아 해석·서술 섹션만 작성한다.

모드:
  quant    — 정량 데이터만 수집해 검증 로그 출력 (배치 미제출, 검증용)
  patch    — 기존 리포트의 정량 블록만 교체 (API 미호출·무료)
  submit   — 정량 수집 + 배치 제출 → data/batches_v2/<batch_id>.json
  pickup   — 끝난 배치를 전부 회수 → data/reports_v2/{ticker}.json (collect 도 같다)
  auto     — submit 후 잠깐(BATCH_SHORT_WAIT_SEC) 기다려 끝났으면 회수, 아니면 pickup 에 맡긴다
  recover  — 상태 파일이 없는 배치를 ID 로 회수 (RECOVER_BATCH_ID)
  batches  — 최근 배치 목록 (진단)

주문(submit)과 회수(pickup)는 분리돼 있다. 배치는 24시간까지 걸릴 수 있고 잡은
6시간에 잘리므로 주문한 자리에서 기다리지 않는다. 주문마다 상태 파일을 하나
남기고(병렬 run 이 서로 덮어쓰지 않는다) 워크플로가 그 파일을 커밋한다.
collect_batch 워크플로가 30분마다 남은 파일을 보고 회수한다. 상태 파일이 커밋되지
않으면 배치 ID 가 run 과 함께 사라져 돈만 나간다 — 8월 20일 479건이 그랬다.

돈이 나가는 주문 앞에는 빗장이 넷이다.
  · data/reports_paused 가 있으면 주문하지 않는다.
  · 이미 주문이 들어가 있는 종목(진행 중 배치)은 다시 주문하지 않는다.
  · 정량 숫자가 항등식(check_valuation.HARD)에 걸리는 종목은 글을 쓰지 않는다.
    그 종목만 빼고 나머지는 진행한다 — 한 종목의 공시 오류가 전체를 멈추지 않는다.
  · 정정 공시만 새로 나온 종목(REPORT_CORRECTIONS)은 숫자를 새로 받아 저장된 리포트와
    견주고, 공시 재무 숫자가 같으면 주문하지 않는다(settle_corrections).

환경변수: ANTHROPIC_API_KEY, DART_API_KEY, KRX_ID, KRX_PW,
          REPORT_MODEL_TOP/REST/TOP_N, REPORT_TICKERS, REPORT_TOP_N(기본 10),
          REPORT_CORRECTIONS(정정 공시만 나온 종목 '종목:접수일,…' — 공시 트리거가 넘긴다),
          REPORT_NO_REUSE(1 이면 정량을 재사용하지 않고 모두 새로 받는다),
          REPORT_FILL_TO/FROM/SHARDS/SHARD(자동 백필), REPORT_BACKFILL(skip 재시도 run),
          REPORT_ALLOW_INFLIGHT(진행 중인 종목도 다시 주문), BATCH_SHORT_WAIT_SEC
"""

import contextlib
import datetime
import hashlib
import io
import json
import os
import re
import sys
import time
import types
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

import generate_reports as g  # log/extract_text/collect_sources/load_stocks 재사용
import check_report_text     # 생성 직후 금지 표현 검사 + 걸린 문장 교정(프롬프트가 못 막은 것)
import fin_material          # 작성 재료 — 공시 실적을 본문 표기로 · 회사 영문명(2026-10-10)
import number_spacing       # 저장 직전 금액 표기 통일(79조3,187억원 → 79조 3,187억원)
import fix_hanja             # 본문에 섞인 한자를 한글로(모델이 '전년比' 처럼 쓴다)
import check_valuation       # 종목별 항등식 — 숫자가 깨진 종목은 글을 쓰지 않는다
import _reports_state as S   # skip·hold·fail 마커 · 배치 상태 파일 · 갱신 기준일
import report_store          # 회원 전용 구간 봉인 — 저장은 report_store.save_file 로만(2026-12-03)

OUT_DIR = S.OUT_DIR
BATCH_DIR = S.BATCH_DIR
# 있으면 돈이 드는 모드(submit·auto·recover)를 전부 멈춘다. main() 참고.
PAUSE_FILE = S.PAUSE_FILE
# 생성 불가 종목(DART 재무 없음: 인프라펀드·스팩·일부 지주 등) — 백필이 영원히 재시도하지 않도록 기록.
SKIP_DIR = S.SKIP_DIR
load_skip = S.load_skip
add_skip = S.add_skip
# BPS·PBR 을 빈칸으로 둘 종목. 여기 없는 종목은 하나도 달라지지 않는다.
BPS_SUPPRESS = S.load_bps_suppress()

# 종료 코드. 워크플로가 이 값으로 '무엇이 막았는지' 를 가른다.
EXIT_DART_UNAVAILABLE = 3     # DART 한도 초과·점검·키 문제 — 종목 탓이 아니다. skip 을 남기지 않는다.
EXIT_NO_CREDIT = 4            # 모델 계정이 막혔다(잔액·인증) — 역시 종목 탓이 아니다.


class ApiUnavailable(Exception):
    """모델을 부를 수 없다 — 글 내용 탓이 아니다.

    2026-09-05 에 전 종목 갱신이 58% 지점에서 잔액을 다 썼다. 그때 회수가
    계속 돌면서, 영문 채우기가 400(잔액 부족)으로 죽을 때마다 그 종목을
    '스키마 불완전' 으로 세어 실패 마커를 111개 만들었다. 세 번 쌓이면
    자동 백필에서 빠지므로, 결제 문제 하나로 종목이 영영 묻힐 뻔했다.
    DART 한도에서 이미 겪은 것과 같은 결함이다 — 바깥이 막힌 것을 종목 탓으로
    적으면 안 된다."""


_CREDIT_RE = re.compile(r"credit balance is too low|insufficient (?:credit|quota|funds)"
                        r"|billing|payment required", re.I)


def _rel(path):
    """로그에 쓰기 좋은 짧은 경로. 저장소 밖이면 그대로 쓴다 — 로그 한 줄이
    ValueError 를 던져 run 을 죽이면 안 된다(검사에서 실제로 그랬다)."""
    try:
        return path.relative_to(ROOT)
    except ValueError:
        return path


def _api_unavailable(e):
    """이 예외가 '바깥이 막힌 것' 인가 — 잔액·인증·한도·연결·5xx."""
    import anthropic
    if isinstance(e, (anthropic.AuthenticationError, anthropic.PermissionDeniedError,
                      anthropic.RateLimitError, anthropic.APIConnectionError,
                      anthropic.InternalServerError)):
        return True
    if isinstance(e, anthropic.APIStatusError):
        return getattr(e, "status_code", 0) >= 500 or bool(_CREDIT_RE.search(str(e)))
    return False


def _no_credit(e):
    """잔액이 바닥났는가 — 오늘은 다시 시도해 봐야 소용없다."""
    return bool(_CREDIT_RE.search(str(e)))

MODEL = os.getenv("REPORT_MODEL_V2", "claude-haiku-5-5")  # 폴백
# 모델 정책: 2026-11-08 사장 "모든 종목 리포트를 … 다 하이쿠로 · 무조건 batch api" — 시가총액 순위와 관계없이 전 종목을
# Haiku 5.5 로 쓴다(배치 단가 입력 $0.05 · 출력 $0.25 / 100만 토큰 — Sonnet 5.5 의 20분의 1). 상위 · 나머지 갈래(model_for)는
# 남겨 두되 둘 다 같은 모델이다. 사고는 adaptive · 사고 깊이는 적지 않는다(비용 시험 h2 와 같은 설정).
# 지난 이력: 2026-10-08 상위 300 Opus 5 → 5.5 · 2026-10-27 나머지 Sonnet 5 → 5.5.
MODEL_TOP = os.getenv("REPORT_MODEL_TOP", "claude-haiku-5-5")
MODEL_REST = os.getenv("REPORT_MODEL_REST", "claude-haiku-5-5")
MODEL_TOP_N = int(os.getenv("REPORT_MODEL_TOP_N", "300"))
TOP_N = int(os.getenv("REPORT_TOP_N", "10"))
MAX_WAIT = int(os.getenv("BATCH_MAX_WAIT_SEC", "10800"))
# auto 가 주문 직후 기다리는 시간. 짧게 끝나는 배치만 그 자리에서 받고,
# 오래 걸리면 collect_batch 워크플로에 넘긴다(6시간 제한을 무의미하게).
SHORT_WAIT = int(os.getenv("BATCH_SHORT_WAIT_SEC", "1800"))
# 정량 수집 시간 한도(초 · 0 = 없음 · 프로세스 시작부터 잰다). 넘으면 남은 종목은 이번에 주문하지 않고 다음 실행에 맡긴다 —
# 실패 · 생성 불가 기록을 남기지 않으므로 공시 트리거의 백로그에 그대로 남는다(2026-11-17). 11/16 20:45(세계 표준시) 공시 트리거는
# 500종목 중 250종목의 정량만 받은 채 작업 시간 한도(6시간)에 걸려 취소됐다 — 종목당 79초(오후 실행은 24초 · 공시 조회가 한국 시간
# 오전에 느렸다). 주문 전에 잘려 리포트는 한 편도 나오지 않았고, 그 6시간 동안 공용 실행 순서(kos-data)를 잡아 시세 갱신 · 신규 상장
# 작업이 거듭 취소됐다.
QUANT_BUDGET = int(os.getenv("REPORT_QUANT_BUDGET_SEC", "0") or "0")
_T0 = time.monotonic()


def model_for(rank):
    """시총 순위(1=최대)에 따른 모델 선택."""
    return MODEL_TOP if (rank is not None and rank <= MODEL_TOP_N) else MODEL_REST


# 모델마다 사고 깊이(effort)를 적어 둔다. Opus 5.5 는 medium(2026-10-08 사장 승인). 같은 단계에서도 Opus 5.5 가
# Opus 5 보다 더 생각한다 — high 로 둔 브리핑 시험은 출력이 53% 늘어 한 편 값이 Opus 5 보다 9% 높았다. 공식 안내로는
# Opus 5.5 의 medium 이 Opus 5 의 high 보다 품질이 높다. 기본값도 medium 이지만 바뀌어도 그대로 가게 적는다.
# 표에 없는 모델은 적지 않는다(기본값 그대로).
EFFORT = {"claude-opus-5-5": "medium"}


def output_config(model):
    """요청에 붙일 output_config — 없으면 빈 dict(요청 모양을 바꾸지 않는다)."""
    e = EFFORT.get(model)
    return {"output_config": {"effort": e}} if e else {}

# 웹 검색은 최대 2회(2026-11-08 — 하이쿠 전환과 함께. 비용 시험 h2: 편당 평균 0.030달러 · 그중 검색 0.02달러). 하이쿠 5.5 는
# 한 요청의 입력 합계가 10만 토큰을 넘으면 그 요청 전체가 5배 단가인데, 시험 최대치가 검색 2회 7.7만 · 3회 7.1만 토큰이었다.
# 검색을 늘리면 문턱을 넘을 수 있으니 _cost_usd 의 긴 입력 셈과 함께 본다.
TOOLS = [{"type": "web_search_20250305", "name": "web_search", "max_uses": 2,
          "blocked_domains": g.BLOCKED_DOMAINS,
          "user_location": {"type": "approximate", "country": "KR", "timezone": "Asia/Seoul"}}]

log = g.log


class DartUnavailable(RuntimeError):
    """DART 가 지금 응답을 주지 않는다 — 하루 한도 초과(020)·점검(800)·키 문제(01x).
    종목 탓이 아니므로 이 예외가 나면 run 을 통째로 멈추고 skip 을 남기지 않는다."""

    def __init__(self, status, message=""):
        super().__init__(f"DART status {status}: {message}")
        self.status = status
        self.message = message


# DART 응답 코드. 000 정상 · 013 조회 데이터 없음 — 이 둘만 '종목의 사정' 이다.
# 나머지(010/011/012 키 · 020/021 한도 · 800 점검 · 900 오류)는 우리 쪽 사정이다.
_DART_STATUS = re.compile(r"'status':\s*'(\d{3})'(?:,\s*'message':\s*'([^']*)')?")


def _dart_call(fn, *args, **kw):
    """OpenDartReader 함수를 부른다. 라이브러리는 status≠000 이면 예외 대신 그 사실을
    stdout 에 print 하고 빈 DataFrame 을 돌려준다. 그래서 하루 한도를 넘긴 뒤의
    호출은 전부 '재무제표 없음' 과 똑같이 생겼고, 자동 백필은 그 종목들을 생성
    불가로 영구 기록해 버렸다. 여기서 print 를 잡아 코드를 읽는다."""
    buf = io.StringIO()
    err = None
    try:
        with contextlib.redirect_stdout(buf):
            df = fn(*args, **kw)
    except DartUnavailable:
        raise
    except Exception as e:                     # 'could not find corp' 등 — 그 종목의 사정
        df, err = None, f"{type(e).__name__}: {e}"
    out = buf.getvalue()
    for m in _DART_STATUS.finditer(out + (err or "")):
        if m.group(1) not in ("000", "013"):
            raise DartUnavailable(m.group(1), m.group(2) or "")
    for ln in out.splitlines():                # 라이브러리의 진단 출력은 그대로 남긴다(잡음만 뺀다)
        if ln.strip() and not ln.startswith("reprt_code=") and "조회된 데이타가 없습니다" not in ln:
            print(ln)
    return df


import re as _re_src
# 저신뢰 출처(블로그·위키·커뮤니티) 차단 — 신뢰도 하락 방지
LOW_TRUST_SRC = (
    "blog.naver.com", "blog.daum.net", "tistory.com", "brunch.co.kr",
    "velog.io", "medium.com", "blogspot.", "wordpress.com", "postype.com",
    "egloos.com", "steemit.com", "namu.wiki", "wikipedia.org", "fandom.com",
    "wikidocs.net", "dcinside.com", "fmkorea.com", "clien.net", "ruliweb.com",
    "inven.co.kr", "cafe.naver.com", "cafe.daum.net", "ppomppu.co.kr",
)
def _low_trust_src(url):
    try:
        host = _re_src.sub(r"^https?://", "", url or "").split("/")[0].lower()
    except Exception:
        return False
    if host.startswith("blog.") or host.startswith("m.blog."):
        return True
    return any(b in host for b in LOW_TRUST_SRC)


def collect_sources_v2(message):
    """출처 URL을 인용(citations) + 웹검색 결과(web_search_tool_result) 양쪽에서 수집한다.
    모델이 JSON만 출력해 인용 태그가 안 붙어도, 실제 검색이 반환한 URL을 확보한다."""
    cited, searched = [], []
    for block in getattr(message, "content", []) or []:
        # 1) 본문 인용
        for c in (getattr(block, "citations", None) or []):
            u = getattr(c, "url", None)
            if u and u not in cited:
                cited.append(u)
        # 2) 웹검색 도구 결과
        if getattr(block, "type", None) == "web_search_tool_result":
            items = getattr(block, "content", None) or []
            for it in items:
                u = getattr(it, "url", None)
                if u and u not in searched:
                    searched.append(u)
    # 인용된 출처를 앞에, 그 외 검색결과를 뒤에 (중복 제거)
    out = list(cited)
    for u in searched:
        if u not in out:
            out.append(u)
    return [u for u in out if not _low_trust_src(u) and not g._no_use_src(u)]


# ── 정량 1: DART 전체 재무제표 ────────────────────────────────────────
# account_id 우선, 계정명 폴백. 연결(CFS) 기준.
ACC_IDS = {
    "rev":          ("ifrs-full_Revenue", "ifrs_Revenue"),
    "rev_ins":      ("ifrs-full_InsuranceRevenue", "ifrs_InsuranceRevenue"),
    "op":           ("dart_OperatingIncomeLoss", "ifrs-full_ProfitLossFromOperatingActivities",
                     "ifrs_ProfitLossFromOperatingActivities"),
    "np":           ("ifrs-full_ProfitLoss", "ifrs_ProfitLoss"),
    "np_owner":     ("ifrs-full_ProfitLossAttributableToOwnersOfParent",
                     "ifrs_ProfitLossAttributableToOwnersOfParent"),
    "np_nci":       ("ifrs-full_ProfitLossAttributableToNoncontrollingInterests",
                     "ifrs_ProfitLossAttributableToNoncontrollingInterests"),
    "eps_basic":    ("ifrs-full_BasicEarningsLossPerShare", "ifrs_BasicEarningsPerShare"),
    "assets":       ("ifrs-full_Assets", "ifrs_Assets"),
    "liab":         ("ifrs-full_Liabilities", "ifrs_Liabilities"),
    "equity":       ("ifrs-full_Equity", "ifrs_Equity"),
    "equity_owner": ("ifrs-full_EquityAttributableToOwnersOfParent",
                     "ifrs_EquityAttributableToOwnersOfParent"),
    "equity_nci":   ("ifrs-full_NoncontrollingInterests", "ifrs_NoncontrollingInterests"),
    # 자본금 = 액면가 × 발행주식수. 액면가가 그대로면 자본금이 늘었다는 것은
    # 주식수가 그만큼 늘었다는 뜻이다 — 증자를 가리키는, 섞이지 않는 신호다.
    "capital":      ("ifrs-full_IssuedCapital", "ifrs_IssuedCapital"),
    "cfo":          ("ifrs-full_CashFlowsFromUsedInOperatingActivities",
                     "ifrs_CashFlowsFromUsedInOperatingActivities"),
}
ACC_NAMES = {
    "rev":          ("매출액", "수익(매출액)", "영업수익", "매출"),
    "rev_ins":      ("보험수익",),
    "op":           ("영업이익", "영업이익(손실)", "영업손익"),
    "np":           ("당기순이익", "당기순이익(손실)", "분기순이익", "반기순이익"),
    "np_owner":     ("지배기업소유주지분", "지배기업의소유주에게귀속되는당기순이익",
                     "지배기업소유주귀속당기순이익", "지배주주순이익"),
    "np_nci":       ("비지배주주지분", "비지배지분", "비지배주주귀속당기순이익"),
    "eps_basic":    ("기본주당이익", "기본주당순이익", "기본주당이익(손실)", "기본및희석주당이익"),
    "assets":       ("자산총계",),
    "liab":         ("부채총계",),
    "equity":       ("자본총계",),
    "equity_owner": ("지배기업소유주지분", "지배기업의소유주에게귀속되는자본"),
    "equity_nci":   ("비지배지분", "비지배주주지분"),
    "capital":      ("자본금",),
    "cfo":          ("영업활동현금흐름", "영업활동으로인한현금흐름"),
}


# 계정명 접두(로마숫자·번호 + 구분점) 제거용 — "IV.영업이익"→"영업이익", "1.기본주당이익"→"기본주당이익"
_NM_PREFIX = re.compile(r"^[IVXLCDMⅠ-Ⅻ0-9]{1,4}[.)]\s*")
# 계정명 꼬리 — "(손실)"·"(손익)"·"(주1)"·"*" 같은 표기 차이로 같은 계정을 못 알아보는 일이
# 분기 순이익 빈칸 155건·매출 빈칸 177건의 상당수였다.
_NM_SUFFIX = re.compile(r"(\((순)?손실\)|\(손익\)|\(결손\)|\(주\d*\)|\*+|\(단위:[^)]*\))+$")


def _norm_acc(anm):
    """계정명을 비교하기 좋은 꼴로: 접두 번호·꼬리 표기를 떼고 공백 없이."""
    s = _NM_PREFIX.sub("", anm.replace(" ", ""))
    return _NM_SUFFIX.sub("", s)


# 정확한 이름 목록(ACC_NAMES)에 없는 변형을 받는 정규식. sj_ok 로 재무제표 종류가
# 먼저 걸러진 뒤에 쓰인다 — 손익계산서에서 '지배…' 로 시작하는 행은 지배주주 순이익이고,
# 재무상태표에서 같은 접두는 지배지분이다. '포괄' 과 '주당' 이 들어간 행은 뺀다
# (총포괄손익 귀속분·주당이익은 다른 계정이다).
_ACC_RE = {
    "np_owner":     re.compile(r"^지배(?!.*(포괄|주당)).*"),
    "np_nci":       re.compile(r"^비지배(?!.*(포괄|주당)).*"),
    "np":           re.compile(r"^(연결)?(당기|분기|반기)?순(이익|손익)$"),
    "eps_basic":    re.compile(r"^(지배.*?)?(보통주)?기본(및희석)?주당(순)?(이익|손익)$|^주당(순)?(이익|손익)$"),
    "equity_owner": re.compile(r"^지배(?!.*포괄).*"),
    "equity_nci":   re.compile(r"^비지배(?!.*포괄).*"),
    "cfo":          re.compile(r"^영업활동.*현금흐름$"),
    "rev":          re.compile(r"^(총)?매출(액)?(\(수익\))?$|^수익\(매출액\)$|^영업수익$"),
    "op":           re.compile(r"^영업(이익|손익)$"),
}


def _name_hit(key, anm):
    """계정명이 이 키에 해당하는가 — 정확한 목록 먼저, 그 다음 정규화한 이름, 마지막으로 정규식."""
    if anm in ACC_NAMES[key]:
        return True
    a2 = _norm_acc(anm)
    if a2 in ACC_NAMES[key]:
        return True
    rx = _ACC_RE.get(key)
    return bool(rx and rx.fullmatch(a2))


def _fin_all(dart, ticker, year, reprt):
    """fnlttSinglAcntAll → {key: {"amt": 당기, "add": 누적}}.
    연결(CFS) 우선, 자회사가 없어 연결재무제표가 없는 단독기업은 별도(OFS)로 폴백."""
    df = None
    for fs in ("CFS", "OFS"):
        df = _dart_call(dart.finstate_all, ticker, year, reprt_code=reprt, fs_div=fs)
        if df is not None and not getattr(df, "empty", True):
            break
    if df is None or getattr(df, "empty", True):
        return None
    rows = []
    for _, r in df.iterrows():
        rows.append((str(r.get("account_id", "")).strip(),
                     str(r.get("account_nm", "")).replace(" ", ""),
                     str(r.get("sj_div", "")),
                     g._num(r.get("thstrm_amount")),
                     g._num(r.get("thstrm_add_amount")),
                     g._num(r.get("frmtrm_amount")),       # 전기(직전 연도) — 빠진 해를 채울 때 쓴다
                     g._num(r.get("frmtrm_add_amount"))))  # 전기 누적(분기 보고서의 지난해 같은 기간) — 작성 기준 대조(basis_link)

    def sj_ok(key, sj):
        if key in ("rev", "rev_ins", "op", "np", "np_owner", "np_nci", "eps_basic"):
            return sj in ("IS", "CIS")
        if key in ("assets", "liab", "equity", "equity_owner", "equity_nci", "capital"):
            return sj == "BS"
        return sj == "CF"

    _dump_on = ticker in os.getenv("DUMP_EPS", "").replace(" ", "").split(",")
    out = {}
    # 손익 항목은 손익계산서(IS) 행을 포괄손익계산서(CIS) 행보다 먼저 본다.
    #
    # '지배기업소유주지분' 이라는 이름은 두 곳에 나온다. 손익계산서에서는
    # 당기순이익 중 지배주주 몫이고, 포괄손익계산서에서는 총포괄손익 중
    # 지배주주 몫이다. 총포괄손익에는 환산차·평가손익이 섞여 순이익과 크게
    # 다르다. 행 순서대로 먼저 만나는 것을 집으면 회사마다 다른 값이 잡힌다.
    #
    # 이마트에서 실제로 그랬다. 포괄손익 행(당기 5,743억)이 잡혀 주당이익과
    # 어긋났고, 그래서 주식수가 1,600만주(실제 2,760만주)로 역산됐다.
    rows.sort(key=lambda r: 0 if r[2] == "IS" else 1)

    # 1차: 표준 account_id 정확 일치 (가장 신뢰)
    for aid, anm, sj, amt, add, prv, padd in rows:
        for key in ACC_IDS:
            if key in out or amt is None or not sj_ok(key, sj):
                continue
            if aid in ACC_IDS[key]:
                out[key] = {"amt": amt, "add": add, "prv": prv, "padd": padd}
    # 2차: 계정명 폴백 — 포괄손익 계열 행 배제.
    #   np_owner 는 CIS의 '총포괄손익 귀속-지배기업소유주지분'과 행 이름이 같아
    #   오추출 위험이 커서 손익계산서(IS)에서만 명칭 매칭을 허용한다.
    for aid, anm, sj, amt, add, prv, padd in rows:
        for key in ACC_IDS:
            if key in out or amt is None or not sj_ok(key, sj):
                continue
            if "포괄" in anm:
                continue
            if key in ("np_owner", "np_nci") and sj != "IS":
                continue
            # 은행 등은 계정명에 로마숫자·번호 접두("IV.영업이익","I.영업수익")가 붙고,
            # 적자 회사는 꼬리에 "(손실)" 이 붙는다 → 정규화한 뒤 비교(_name_hit).
            if _name_hit(key, anm):
                out[key] = {"amt": amt, "add": add, "prv": prv, "padd": padd}
    # 지배주주 순이익이 제대로 잡혔는지 본다.
    #
    # 전에는 '|지배주주| ≤ |전체|×1.02' 를 어기면 포괄손익을 잘못 집은 것으로
    # 보고 전체 순이익으로 갈아 끼웠다. 그 전제가 틀렸다. 지배주주가 적자이고
    # 비지배주주가 흑자면 |지배주주| 가 |전체| 보다 클 수 있다. 뺄셈이지
    # 덧셈이 아니다.
    #
    #   이마트 2026 반기   지배주주 -964.7억
    #                     비지배주주  +390.9억
    #                     합계       -573.9억      |지배| > |전체| 이지만 정상
    #
    # 그래서 지배주주 -964.7억이 전체 -573.9억으로 갈아 끼워졌고, 그 값을
    # 공시 주당이익(-3,601원)으로 나누니 주식수가 1,600만주(실제 2,760만주)로
    # 나왔다. 그 분모로 자본을 나눠 BPS 824,830원(주가 7만원대)이 됐다.
    #
    # 옳은 검사는 항등식이다:  지배주주 + 비지배주주 = 전체
    # 비지배주주 값이 없으면 부호가 같을 때만 크기를 본다.
    if "np" in out and "np_owner" in out:
        np_v, npo_v = out["np"]["amt"], out["np_owner"]["amt"]
        nci_v = out.get("np_nci", {}).get("amt")
        bad = False
        if np_v is not None and npo_v is not None:
            if nci_v is not None:
                # 항등식이 1% 안에서 맞으면 정상 (분모가 0에 가까우면 절대오차로)
                gap = abs((npo_v + nci_v) - np_v)
                bad = gap > max(abs(np_v) * 0.01, 1e6)
            elif (np_v >= 0) == (npo_v >= 0):
                bad = abs(npo_v) > abs(np_v) * 1.02
        if bad:
            out["np_owner"] = dict(out["np"])
    if _dump_on:
        with open(ROOT / "data" / "_debug_eps.txt", "a", encoding="utf-8") as fp:
            fp.write(f"  >>> 최종 선택 {reprt}({fs}): ")
            for k in ("np", "np_owner", "np_nci", "eps_basic"):
                v = out.get(k)
                fp.write(f"{k}={'없음' if not v else (str(v['amt'])+'/'+str(v['add']))}  ")
            fp.write("\n")
            # 재무상태표도 같이 남긴다. BPS 가 어긋날 때 분자를 어디서 집었는지
            # 로그만 보고는 알 수가 없었다 — SKC 는 '지배지분 칸에 자본총계' 도,
            # '지배지분 태그 없음' 도 아닌 제3의 모양이었는데 그게 무엇인지
            # 원문 행을 보지 않고는 좁혀지지 않았다.
            fp.write("      재무상태표 선택: ")
            for k in ("assets", "liab", "equity", "equity_owner", "equity_nci"):
                v = out.get(k)
                fp.write(f"{k}={'없음' if not v else v['amt']}  ")
            fp.write("\n")
            for aid, anm, sj, amt, add, prv, padd in rows:
                if sj == "BS" and ("자본" in anm or "지분" in anm or "총계" in anm):
                    fp.write(f"      BS 행 | {anm} | id={aid} | 당기={amt}\n")
    if not out:
        return None
    # 이 숫자가 연결(CFS)인지 별도(OFS)인지 남긴다. 누적 차감으로 단일 분기를 만들 때
    # 기준이 다른 두 보고서를 빼면 결과가 통째로 거짓이 되므로, 뺄 때 이걸 대조한다.
    out["_fs"] = fs
    # 어느 보고서에서 온 값인지 남긴다. 주당이익은 누적 칸이 비어 있는 경우가
    # 많은데, 분기보고서에서 그 칸이 비면 옆 칸은 '3개월치'다. 연간보고서에서는
    # 같은 칸이 '1년치'다. 구분하지 못하면 6개월 순이익을 3개월 주당이익으로
    # 나누게 된다 — 이마트에서 주식수가 1,600만주로 잡힌 원인이었다.
    out["_reprt"] = reprt
    # 공시 통화. 국내 상장 외국기업(9xxxxx)은 위안·달러로 낸다. 그 숫자를
    # 원으로 착각하면 BPS 가 주가의 몇십분의 일로 나온다(엑세스바이오 BPS 9원).
    try:
        cy = str(df.iloc[0].get("currency") or "").strip().upper()
    except Exception:
        cy = ""
    out["_ccy"] = cy or "KRW"
    # 주당이익 원문 덤프 — DUMP_EPS=티커,티커 로 켠다. 어느 행을 집었는지,
    # 그 행의 당기/누적 칸이 각각 얼마인지 그대로 찍는다. 결과만 봐서는
    # '회사가 낸 값' 과 '우리가 고른 값' 을 구분할 수 없어 원인을 못 좁혔다.
    if _dump_on:
        # 로그는 길어지면 잘려 못 본다. 파일로 남긴다(워크플로가 커밋한다).
        dbg = ROOT / "data" / "_debug_eps.txt"
        with open(dbg, "a", encoding="utf-8") as fp:
            fp.write(f"\n### {ticker} {reprt}/{fs}\n")
            for aid, anm, sj, amt, add, prv, padd in rows:
                if sj in ("IS", "CIS"):
                    fp.write(f"  {sj:<4} 당기={amt}  누적={add}  | {anm} | {aid}\n")
    return out


def _fin_summary(dart, ticker, year):
    """전체 재무제표(fnlttSinglAcntAll)가 없는 해를 요약재무(fnlttSinglAcnt)로 채운다.

    보험·증권 등 금융사 180곳이 2022년 칸이 비어 연간 표가 3년치였다(IFRS17 전환
    전 보고서는 계정 체계가 달라 전체 재무제표에서 아무 계정도 못 집는다). 요약재무는
    매출액·영업이익·당기순이익·자산·부채·자본총계를 표준 이름으로 준다. 지배주주
    구분은 없다 — 호출자가 다른 해의 비지배 유무를 보고 np_owner 를 정한다.
    _fin_all 과 같은 모양의 dict 를 돌려준다(없으면 None)."""
    df = _dart_call(g._safe_finstate, dart, ticker, year, "11011")
    if df is None or getattr(df, "empty", True):
        return None
    want = {"매출액": "rev", "영업이익": "op", "당기순이익": "np",
            "자산총계": "assets", "부채총계": "liab", "자본총계": "equity"}
    out, fs_used = {}, None
    for fs in ("CFS", "OFS"):
        rows = df[df["fs_div"].astype(str) == fs] if "fs_div" in df.columns else df
        got = {}
        for _, r in rows.iterrows():
            nm = _norm_acc(str(r.get("account_nm", "")))
            key = want.get(nm)
            if key and key not in got:
                v = g._num(r.get("thstrm_amount"))
                if v is not None:
                    got[key] = {"amt": v, "add": v}
        if got:
            out, fs_used = got, fs
            break
    if not out:
        return None
    out["_fs"] = fs_used
    out["_reprt"] = "11011"
    out["_ccy"] = "KRW"
    out["_src"] = "요약재무"
    return out


def _shift_prev(d):
    """다음 해 보고서의 '전기' 칸으로 그 전 해를 만든다.

    보험사 180곳의 2022년은 전체 재무제표에서도 요약재무에서도 안 나온다(IFRS17
    전환 전 보고서는 계정 체계가 달라 조회가 안 된다). 그런데 2023년 보고서의
    전기 비교치는 2022년을 IFRS17 로 다시 쓴 값이라 — 같은 기준이라 오히려 비교에
    낫다. _fin_all 결과와 같은 모양으로 돌려준다. 전기 값이 하나도 없으면 None."""
    if not d:
        return None
    out = {}
    for k, v in d.items():
        if isinstance(v, dict) and v.get("prv") is not None:
            out[k] = {"amt": v["prv"], "add": v["prv"], "prv": None}
    if not out:
        return None
    for k in ("_fs", "_reprt", "_ccy"):
        if k in d:
            out[k] = d[k]
    out["_src"] = "전기 비교치"
    return out


def _cum(d, key):
    """보고서 기준 누적값: thstrm_add_amount 우선, 없으면 thstrm_amount."""
    if not d or key not in d:
        return None
    v = d[key]
    return v["add"] if v["add"] is not None else v["amt"]


# ── 작성 기준(연결 · 별도) 표시가 달라도 숫자로 같은 기준인지 본다 ─────────────────
# DART 재무 조회는 보고서마다 연결(CFS) · 별도(OFS) 표시를 붙이는데, 표시만 믿고 뺄셈을 막으면 멀쩡한 분기가
# 빠진다(2026-11-09 점검 — 9월 전면 갱신 때 반기가 빠진 상장사 리포트 28편의 한 갈래).
#   · 올해 처음 연결 공시를 낸 회사(이렘 3분기 · 콜마바이오텍 반기) — 지난해까지는 자회사가 없어 별도뿐이었다.
#     올해 연결의 전기 칸이 지난해 별도 공시와 원 단위까지 같다.
#   · 연결 자료에 별도 표시가 붙어 온 회사(KT나스미디어 반기 · 3분기) — 지배주주 귀속 순이익이 있고, 재무상태표
#     전기(지난해 말) 칸이 지난해 연결 사업보고서의 연말 자본과 같다.
# 그래서 표시 대신 '이 보고서의 전기 칸이 지난해 공시를 그대로 되풀이하는가' 를 본다. 되풀이하면 같은 기준으로
# 이어 붙일 수 있다. 하나라도 어긋나면(소마젠 2026 반기 — 매출 전기는 별도, 순이익 전기는 연결로 섞여 있다)
# 지금처럼 채택하지 않는다.
_LINK_IS = ("rev", "op", "np", "np_owner")
_LINK_BS = ("equity", "assets", "liab")


def _same_amt(a, b):
    """옮겨 적은 전기 칸은 원 단위까지 같다 — 반올림만 봐준다(0.2%)."""
    return a is not None and b is not None and abs(a - b) <= max(abs(b) * 0.002, 1)


def is_link(d, prev):
    """(같은가, 견준 계정) — d(올해 분기 보고서)의 전기 누적 칸이 prev(지난해 같은 기간 보고서)의 누적과 같은가.
    두 계정 이상을 견줘 모두 같아야 참이다."""
    keys = [k for k in _LINK_IS
            if isinstance((d or {}).get(k), dict) and d[k].get("padd") is not None and _cum(prev, k) is not None]
    same = [k for k in keys if _same_amt(d[k]["padd"], _cum(prev, k))]
    return (len(keys) >= 2 and len(same) == len(keys)), keys


def bs_link(d, anchor):
    """(같은가, 견준 계정) — d(올해 분기 보고서)의 재무상태표 전기(지난해 말) 칸이 anchor(지난해 사업보고서)의
    연말 값과 같은가. 자본총계를 반드시 포함해 모두 같아야 참이다."""
    keys = [k for k in _LINK_BS
            if isinstance((d or {}).get(k), dict) and d[k].get("prv") is not None
            and isinstance((anchor or {}).get(k), dict) and anchor[k].get("amt") is not None]
    same = [k for k in keys if _same_amt(d[k]["prv"], anchor[k]["amt"])]
    return ("equity" in keys and len(same) == len(keys)), keys


def _fsset(d):
    """이 보고서와 이어 붙일 수 있는 작성 기준 — 제 표시와, 전기 칸으로 확인한 그 전해 기준(_fs_also)."""
    return {f for f in ((d or {}).get("_fs"), (d or {}).get("_fs_also")) if f}


def _cum_eps(d):
    """누적 주당이익. 확실할 때만 돌려주고, 아니면 None.

    DART 는 주당이익 행의 '누적' 칸을 비워 두는 회사가 많다. _cum 은 그럴 때
    옆 칸(당기)을 대신 쓰는데, 분기보고서에서 그 칸은 '그 분기 3개월치'다.
    순이익은 누적으로 잡히므로, 둘을 나누면 6개월 순이익 ÷ 3개월 주당이익이
    된다. 이마트가 그래서 주식수 1,600만주(실제 2,760만주)로 잡혔고 BPS 가
    82만원(주가 7만원대)으로 나갔다.

    연간보고서(11011)는 당기 칸이 곧 1년치라 그대로 써도 된다."""
    if not d or "eps_basic" not in d:
        return None
    v = d["eps_basic"]
    if v["add"] is not None:
        return v["add"]
    return v["amt"] if d.get("_reprt") == "11011" else None


def _bs(d, key):
    """재무상태표 기말값."""
    if not d or key not in d:
        return None
    return d[key]["amt"]


def _sub(a, b):
    return (a - b) if (a is not None and b is not None) else None


def _owner_equity(eqo, eq, nci):
    """지배지분을 항등식(지배 + 비지배 = 자본총계)에 맞게 되찾는다.

    · 지배지분 태그를 못 읽었는데 비지배지분은 읽었으면  지배 = 총계 − 비지배.
      예전에는 그냥 자본총계로 대신했다. 유한양행은 그 바람에 지배지분이
      23,623억(= 자본총계)으로 실렸는데, 비지배지분 554억을 빼면 23,069억이다.
    · 지배지분이 자본총계와 '똑같은데' 비지배지분이 따로 있으면, 지배 칸에
      총계를 적은 것이다(한울앤제주 2025: 지배 160억 = 총계 160억, 비지배 2억).
      셋이 동시에 맞을 수는 없다. 그대로 두면 항등식 검산에 걸려 생성이 막힌다.
      이때도 지배 = 총계 − 비지배 다.
    그 밖에는 읽은 값을 그대로 둔다 — 비지배지분이 음수라 지배 > 총계 인
    회사는 정상이다."""
    if eq is None or nci in (None, 0):
        return eqo
    if eqo is None:
        return eq - nci
    if abs(eqo - eq) <= abs(eq) * 0.001 and abs(nci) > abs(eq) * 0.001:
        return eq - nci
    return eqo


# ── 결산월이 12월이 아닌 회사 ─────────────────────────────────────────────────────
# DART 재무 조회의 사업연도(bsns_year)는 보고서 기간이 끝나는 달력 연도다(2026-11-10 재무 원문으로 확인 — 3월 결산
# 동원모빌리티의 2025 1분기 보고서 전기말 자본이 2025 사업보고서의 기말 자본과 원 단위까지 같다. 9월 결산 금비 ·
# 풍강은 2026 사업연도에 반기 · 3분기가 있고 1분기는 없다). 그래서 3월 결산 회사의 2026 사업연도에는 2026년 3월에
# 끝난 회계연도의 사업보고서와 그다음 회계연도의 1분기(2026년 4~6월) 보고서가 함께 들어 있다. 같은 사업연도끼리
# 짝지어 4분기를 '앞 회계연도 연간 − 이번 회계연도 3분기 누적'으로 만들었고(3월 결산 11개사), 가장 최근 연간을
# 받지 않았다. 회계연도는 끝나는 해로 세고, 보고서마다 DART 사업연도를 계산해 받는다.
_K_BACK = {"11013": 9, "11012": 6, "11014": 3, "11011": 0}   # 회계연도 끝에서 그 보고서 기간 끝까지 거꾸로 센 달 수
_FM_REPORT = re.compile(r"사업보고서\s*\((\d{4})\.(\d{2})\)")
_FM_CACHE = {}


def dart_year(fy, code, fm):
    """회계연도 fy(끝나는 해)의 그 보고서가 DART 재무 조회에서 쓰는 사업연도 — 보고서 기간이 끝나는 달력 연도."""
    return fy - 1 if fm - _K_BACK[code] <= 0 else fy


def period_end(fy, qi, fm):
    """회계연도 fy 의 qi 분기(1~4)가 끝나는 (해, 달)."""
    m = fm - 3 * (4 - qi)
    return (fy - 1, m + 12) if m <= 0 else (fy, m)


def cal_q(label, fm):
    """회계 분기 이름('2027Q1') → 그 3개월이 끝나는 달력 분기 이름('2026Q2' — 3월 결산의 2026년 4~6월). 12월 결산은 그대로."""
    if fm == 12 or not re.fullmatch(r"\d{4}Q[1-4]", str(label or "")):
        return label
    y, m = period_end(int(label[:4]), int(label[-1]), fm)
    return f"{y}Q{(m + 2) // 3}"


def fiscal_end_month(dart, ticker):
    """결산월(1~12). 최근 사업보고서 이름의 '(YYYY.MM)'(실제로 낸 보고서의 회계연도 끝)을 먼저 보고, 없으면 회사 개황의
    결산월, 그것도 없으면 12. 회사 개황은 결산월을 바꾼 회사에서 다를 수 있다(메이슨캐피탈 — 개황 12월 · 사업보고서
    2026.03)."""
    if dart is None:
        return 12
    if ticker in _FM_CACHE:
        return _FM_CACHE[ticker]
    fm = None
    start = (datetime.date.today() - datetime.timedelta(days=800)).strftime("%Y%m%d")
    df = _dart_call(dart.list, ticker, start=start, kind="A", final=False)
    if df is not None and not getattr(df, "empty", True):
        best = None
        for _, r in df.iterrows():
            m = _FM_REPORT.search(str(r.get("report_nm") or ""))
            if m and (best is None or str(r.get("rcept_dt") or "") > best[0]):
                best = (str(r.get("rcept_dt") or ""), int(m.group(2)))
        fm = best[1] if best else None
    if not fm:
        info = _dart_call(dart.company, ticker)
        try:
            fm = int(str((info or {}).get("acc_mt") or "12"))
        except (TypeError, ValueError, AttributeError):
            fm = 12
    fm = fm if 1 <= fm <= 12 else 12
    _FM_CACHE[ticker] = fm
    return fm


def collect_quant(dart, ticker, krx_row, stock, today=None):
    """한 종목의 정량 블록을 수집한다."""
    today = today or datetime.date.today()
    fm = fiscal_end_month(dart, ticker)
    cur = today.year if today.month <= fm else today.year + 1   # 오늘이 든 회계연도(끝나는 해). 12월 결산은 올해
    if fm != 12:
        log(f"  · {fm}월 결산 — 회계연도는 끝나는 해로 센다({cur - 1} = {cur - 2}년 {fm + 1}월~{cur - 1}년 {fm}월) · "
            f"분기 이름은 그 3개월이 끝나는 달력 분기")

    # 연간 4개년 (최근 결산 = cur-1). 먼저 해마다 보고서를 모으고, 못 구한 해는
    # ① 요약재무 ② 다음 해 보고서의 전기 비교치 순으로 채운 뒤 표를 만든다.
    annual = []
    annual_fs = {}          # 연도 → 연결(CFS)/별도(OFS). 4분기를 뺄 때 기준 대조에 쓴다.
    d_by_year = {}
    for yr in range(cur - 1, cur - 5, -1):
        d = _fin_all(dart, ticker, yr, "11011")
        if not d:
            d = _fin_summary(dart, ticker, yr)      # 전체 재무제표가 없는 해 — 요약재무로
            if d:
                log(f"  · {yr} 연간은 요약재무로 채운다(전체 재무제표에서 계정을 못 읽음)")
        if d:
            d_by_year[yr] = d
        time.sleep(0.3)
    for yr in range(cur - 2, cur - 5, -1):
        if yr not in d_by_year and (yr + 1) in d_by_year:
            d = _shift_prev(d_by_year[yr + 1])
            if d:
                d_by_year[yr] = d
                log(f"  · {yr} 연간은 {yr + 1} 보고서의 전기 비교치로 채운다(같은 회계 기준으로 다시 쓴 값)")
    for yr in sorted(d_by_year, reverse=True):
        d = d_by_year[yr]
        annual_fs[yr] = d.get("_fs")
        rev, op = _cum(d, "rev"), _cum(d, "op")
        np_, npo = _cum(d, "np"), _cum(d, "np_owner")
        eq, eqo, li = _bs(d, "equity"), _bs(d, "equity_owner"), _bs(d, "liab")
        _nci = _bs(d, "equity_nci")
        eqo = _owner_equity(eqo, eq, _nci)      # 지배 + 비지배 = 총계 (_owner_equity 참고)
        row = {
            "year": yr, "rev": rev, "op": op, "np": np_,
            "np_owner": npo if npo is not None else np_,
            "equity": eq, "equity_owner": (eqo if eqo is not None else eq),
            # 비지배지분은 화면에 안 쓴다. 나중에 '지배 + 비지배 = 총계' 를
            # 검산하려면 이 값이 있어야 하는데, 없어서 '지배지분 > 자본총계'
            # 인 회사가 오류인지 정상(비지배지분이 음수)인지 가릴 수 없었다.
            "equity_nci": _nci,
            "liab": li, "cfo": _cum(d, "cfo"),
            "eps_basic": _cum_eps(d),
        }
        if d.get("_src"):
            row["src"] = d["_src"]                   # 요약재무(지배주주 구분 없음 — 아래에서 정리) · 전기 비교치
        row["opm"] = round(op / rev * 100, 1) if (op is not None and rev) else None
        base_np = row["np_owner"]
        base_eq = eqo if eqo is not None else eq
        # 자본잠식(자본 ≤ 0) 연도는 ROE 무의미 → 숨김
        row["roe"] = round(base_np / base_eq * 100, 1) if (base_np is not None and base_eq and base_eq > 0) else None
        row["debt_ratio"] = round(li / eq * 100, 1) if (li is not None and eq) else None
        annual.append(row)

    # 요약재무로 채운 해에는 지배주주 순이익이 없다. 다른 해에서 전체와 지배가 갈리는
    # 회사(비지배지분 있음)면 전체 순이익을 지배주주 칸에 넣지 않는다 — 표의 머리말과
    # 다른 값이 된다. 갈리지 않는 회사(전체 = 지배)면 그대로 둔다.
    _split = any(r.get("src") != "요약재무" and r.get("np") is not None and r.get("np_owner") is not None
                 and abs(r["np"] - r["np_owner"]) > abs(r["np"]) * 0.01 for r in annual)
    for r in annual:
        if r.get("src") == "요약재무" and _split:
            r["np_owner"] = None
            r["roe"] = None

    # ── 분기 실적: '최근 5개 분기'를 굴려서 만든다 ─────────────────────────
    # 예전에는 (전년 Q1~Q4 + 올해 Q1)로 고정돼 있었다. 1분기 시즌에는 그게
    # 정답이라 문제가 드러나지 않았지만, 반기보고서가 나오는 8월이면 2분기가,
    # 11월이면 3분기가 영영 빠진다. 나오는 보고서를 따라가야 한다.
    #
    # DART 정기보고서는 '누적'으로 공시된다 → 단일 분기는 누적을 빼서 만든다.
    #   Q1 = 1분기보고서(11013)           Q3 = 3분기보고서(11014) − 반기
    #   Q2 = 반기보고서(11012) − 1분기     Q4 = 사업보고서(11011)  − 3분기
    py = cur - 1
    Q_CODE = ("11013", "11012", "11014")      # 1분기 · 반기 · 3분기 (모두 누적)

    _fin_cache, _aligned = {}, set()
    QNAME = {"11013": "1분기", "11012": "반기", "11014": "3분기"}

    def _raw(year, code):
        """같은 (연도, 보고서)를 여러 계정이 함께 쓰므로 한 번만 받아 캐시한다."""
        k = (year, code)
        if k not in _fin_cache:
            _fin_cache[k] = _fin_all(dart, ticker, dart_year(year, code, fm), code)
            time.sleep(0.3)
        return _fin_cache[k]

    def fin(year, code):
        """분기 보고서는 작성 기준 표시가 그 전해 사업보고서와 다르면 숫자로 다시 본다(bs_link · is_link 참고).
        전기 칸이 지난해 공시를 그대로 되풀이하면 그 전해 사업보고서의 기준(_fs_also)으로도 이어 붙일 수 있다고
        적는다. 제 표시(_fs)는 그대로 둔다 — 같은 해 사업보고서가 그 표시를 달고 오면 그쪽과도 이어져야 한다
        (한양증권 2025 반기 · 3분기는 별도 표시, 2024 연간은 연결, 2025 연간은 다시 별도 — 표시를 하나로 바꾸면
        2분기를 채우는 대신 4분기가 빈다. 2026-11-09 실제 재무 88종목에서 70칸이 그렇게 비었다)."""
        d = _raw(year, code)
        if d and code in Q_CODE and (year, code) not in _aligned:
            _aligned.add((year, code))
            anchor = d_by_year.get(year - 1)
            a_fs = (anchor or {}).get("_fs")
            if a_fs and d.get("_fs") != a_fs:
                prev = _raw(year - 1, code)
                b_ok, b_keys = bs_link(d, anchor)
                i_ok, i_keys = is_link(d, prev) if prev else (True, [])
                if b_ok and i_ok:
                    log(f"  · {year} {QNAME[code]} 보고서 — 작성 기준 표시({d['_fs']})가 {year - 1} 연간({a_fs})과 "
                        f"다르지만 전기 칸({'·'.join(b_keys + i_keys)})이 지난해 공시와 같아 같은 기준으로 본다")
                    d["_fs_also"] = a_fs
                else:
                    log(f"  · {year} {QNAME[code]} 보고서 — 작성 기준 표시({d['_fs']})가 {year - 1} 연간({a_fs})과 다르고 "
                        f"전기 칸도 {'재무상태표가' if not b_ok else '손익이'} 지난해 공시와 달라 표시대로 둔다")
        return d

    ann = {a["year"]: a for a in annual}
    fy_row = ann.get(py)

    # 올해 나온 '가장 최근' 정기보고서. 분기표·TTM·BPS·ROE가 모두 이 시점을 기준으로 삼는다.
    # cur_qi = 1(1분기) · 2(반기) · 3(3분기) · 0(연초라 올해 보고서가 아직 없음)
    cur_qi, d_cur = 0, None
    base_fs = annual_fs.get(py)

    def avail(code):
        """그 보고서가 나왔을 만한 때인가 — 12월 결산은 _reprt_available, 그 밖은 기간이 끝난 다음 달 25일부터."""
        if fm == 12:
            return _reprt_available(code, cur, today)
        y, m = period_end(cur, Q_CODE.index(code) + 1, fm)
        return (today.year, today.month, today.day) >= ((y, m + 1, 25) if m < 12 else (y + 1, 1, 25))

    def pick():
        """이번 회계연도(cur)의 가장 최근 분기 보고서 — (cur_qi, d_cur). 쓸 보고서가 없으면 (0, None)."""
        got = (0, None)
        for qi, code in enumerate(Q_CODE, 1):
            # 아직 제출 시기가 아닌 보고서는 묻지 않는다. 없는 것을 묻는 데도 CFS·OFS
            # 두 번이 나가는데, 전 종목이면 그것만으로 하루 한도의 4분의 1이다.
            if not avail(code):
                continue
            qname = QNAME[code]
            d = fin(cur, code)
            if not d:
                # 아직 내지 않았거나 재무 조회에 없다. 왜 그 분기에서 멈췄는지 기록에 남긴다 — 반기를 8월에 냈는데도
                # 1분기에서 멈춘 리포트 28편의 사유가 기록에 없었다(2026-11-09 점검).
                log(f"  · {cur} {qname} 보고서 — 재무 조회에서 받지 못했다(아직 내지 않았거나 조회에 없음)")
                continue
            # TTM·EPS·BPS·ROE 가 전부 이 시점을 기준으로 계산된다. 전년 같은 기간이나
            # 전년 연간과 기준(연결/별도)이 어긋나면 뺄셈이 성립하지 않으므로 채택하지
            # 않고 한 분기 앞의 보고서를 기준으로 남긴다. 분기 표만 막고 TTM 을 두면
            # 표는 1분기까지인데 PER 은 반기 기준인 상태가 된다.
            # 표시가 달라도 이 보고서의 전기 누적 칸이 지난해 같은 기간 공시와 같으면 같은 숫자를 빼는 셈이라 성립한다
            # (지난해 4분기에 처음 연결한 회사 — 지난해 분기는 별도뿐이고 올해는 연결이다).
            dp, fs = fin(py, code), d.get("_fs")
            if dp is not None and not (_fsset(d) & _fsset(dp)) and not is_link(d, dp)[0]:
                log(f"  · {cur} {qname} 보고서 — 작성 기준({fs})이 {py} 같은 기간({dp.get('_fs')})과 달라 채택하지 않는다")
                continue
            if base_fs is not None and base_fs not in _fsset(d):
                log(f"  · {cur} {qname} 보고서 — 작성 기준({fs})이 {py} 연간({base_fs})과 달라 채택하지 않는다")
                continue
            got = (qi, d)
        return got

    cur_qi, d_cur = pick()
    # 결산월이 12월이 아닌 회사(2026-11-10) — 직전 회계연도가 끝나고 그 사업보고서가 나오기 전(결산 뒤 석 달)에는 이번 회계연도의
    # 보고서가 하나도 없다. 그대로 두면 최근 시점이 비어 주당순자산 · 자기자본이익률이 빠진다(9월 결산 금비 · 방림 등 11월).
    # 그 사이에는 직전 회계연도를 '올해'로 보고 그 회계연도의 분기 보고서를 최근 시점으로 쓴다. 12월 결산의 1~3월도 같은
    # 사정이지만 지금 그대로 둔다.
    if fm != 12 and not cur_qi and fy_row is None and ann.get(py - 1):
        log(f"  · {py} 회계연도({fm}월 결산)의 사업보고서가 아직 없다 — 그 회계연도의 분기 보고서를 최근 시점으로 쓴다")
        cur, py = py, py - 1
        fy_row = ann.get(py)
        base_fs = annual_fs.get(py)
        cur_qi, d_cur = pick()
    # TTM 뺄셈의 짝 — 반드시 '전년 같은 기간' 누적이어야 뺄셈이 성립한다.
    # (반기까지 나왔으면 전년도 반기를 빼야지 전년도 1분기를 빼면 안 된다.)
    d_py_same = fin(py, Q_CODE[cur_qi - 1]) if cur_qi else None

    # 매출 폴백 — 보험·금융사는 전체 재무제표에 '매출액' 행이 없어
    # DART 요약재무(매출액/영업수익)로 보충한다.
    def rev_fallback(year, reprt):
        d = g._extract_fin(_dart_call(g._safe_finstate, dart, ticker, dart_year(year, reprt, fm), reprt))
        v = (d or {}).get("매출액")
        return v["cur"] if v else None

    for row in annual:
        if row["rev"] is None:
            row["rev"] = rev_fallback(row["year"], "11011")
            if row["rev"] and row["op"] is not None:
                row["opm"] = round(row["op"] / row["rev"] * 100, 1)

    # 보험사: 매출액이 전무하면 '보험수익'을 매출 행으로 사용(라벨도 전환)
    rev_label = None
    if all(row["rev"] is None for row in annual):
        ins_vals = {}
        for row in annual:
            ins_vals[row["year"]] = _cum(d_by_year.get(row["year"]), "rev_ins")
        if any(v is not None for v in ins_vals.values()):
            rev_label = {"ko": "보험수익", "en": "Insurance revenue"}
            for row in annual:
                row["rev"] = ins_vals.get(row["year"])
                row["opm"] = None  # 보험수익 대비 영업이익률은 비표준 → 미표시

    rev_key = "rev_ins" if rev_label else "rev"

    def diff(a, b, fa, fb):
        """누적 차감으로 단일 분기를 만든다.

        두 수치의 기준(연결/별도)이 다르면 만들지 않는다. 섞어서 빼면 결과가
        음수로 튀거나 — 더 나쁘게는 — 그럴듯한 오답이 되어 그대로 실린다.
        예: 상상인(038540)은 3분기 누적 5,225억인데 사업보고서 연간이 4,186억으로
            잡혀 4분기 매출이 −1,039억으로 나왔다.
        """
        if fa and fb and not (fa & fb):          # 기준 집합(_fsset)이 겹치지 않으면 섞인 뺄셈이다
            return None
        return _sub(a, b)

    def year_q(year, key, fy_total, fy_fs=None, getter=None):
        """그 해의 Q1~Q4 단일 분기값. 해당 보고서가 없으면 그 분기는 None."""
        if getter:                       # 요약재무 폴백 — 기준 표시가 없어 대조는 생략
            c1, ch, c9 = (getter(year, c) for c in Q_CODE)
            f1 = fh = f9 = None
        else:
            ds = [fin(year, c) for c in Q_CODE]
            c1, ch, c9 = (_cum(d, key) for d in ds)
            f1, fh, f9 = (_fsset(d) for d in ds)
        return {f"{year}Q1": c1,
                f"{year}Q2": diff(ch, c1, fh, f1),
                f"{year}Q3": diff(c9, ch, f9, fh),
                f"{year}Q4": diff(fy_total, c9, {fy_fs} if fy_fs else None, f9)}

    def series(key, fy_key, years, getter=None):
        s = {}
        for y in years:
            s.update(year_q(y, key, (ann.get(y) or {}).get(fy_key), annual_fs.get(y), getter))
        return s

    def build(years):
        return (series(rev_key, "rev", years), series("op", "op", years),
                series("np_owner", "np_owner", years), series("np", "np", years))

    def window_of(years, *maps):
        """값이 있는 마지막 분기에서 5개를 거슬러 자른다.
        중간이 비어도 건너뛰지 않는다 — 시간축이 어긋나면 표가 거짓말을 한다."""
        labels = [f"{y}Q{i}" for y in years for i in (1, 2, 3, 4)]
        idx = [i for i, l in enumerate(labels) if any(m.get(l) is not None for m in maps)]
        if not idx:
            return []
        return labels[max(0, idx[-1] - 4): idx[-1] + 1]

    years = [py, cur]
    rev_q, op_q, npo_q, np_q = build(years)
    win = window_of(years, rev_q, op_q, npo_q, np_q)
    if len(win) < 5:            # 연초 등 — 두 해로 5개를 못 채우면 한 해 더 거슬러 올라간다
        years = [cur - 2] + years
        rev_q, op_q, npo_q, np_q = build(years)
        win = window_of(years, rev_q, op_q, npo_q, np_q)

    # 매출이 통째로 비면(보험·금융) 요약재무 기준으로 다시 만든다.
    # 차감 결과가 음수면 '누적 공시' 가정이 깨진 것이므로 채택하지 않는다.
    if win and all(rev_q.get(l) is None for l in win):
        cand = series(rev_key, "rev", years, getter=lambda yr, code: rev_fallback(yr, code))
        if not any(v is not None and v < 0 for v in cand.values()):
            rev_q = cand

    # 분기 '지배주주 순이익' 칸이 비면 전체 순이익으로 대신 채우고 있었다.
    # 자회사가 없는 회사(전체 = 지배)에서는 맞는 대체지만, 비지배지분이 있는
    # 회사에서는 표의 머리말과 다른 값을 넣는 셈이다. 그러면 그 분기만 크기가
    # 달라져 TTM 과도 어긋난다(한화손해보험 TTM 2,292억 vs 분기합 3,125억).
    # 연간에서 전체와 지배가 갈리는 회사면 대체하지 않는다 — 빈칸이 낫다.
    _has_nci = any(r.get("np") is not None and r.get("np_owner") is not None
                   and abs(r["np"] - r["np_owner"]) > abs(r["np"]) * 0.01
                   for r in annual)
    quarterly = [{"q": l, "rev": rev_q.get(l), "op": op_q.get(l),
                  "np_owner": (npo_q.get(l) if (npo_q.get(l) is not None or _has_nci)
                               else np_q.get(l))}
                 for l in win]

    # 마지막 방어 — 매출에는 있을 수 없는 값이 있다. 나오면 싣지 않는다.
    #   · 음수 매출: 누적 차감이 어긋난 것이지 실제 매출이 아니다
    #   · 그 해 연간 매출을 넘는 분기: 나머지 분기가 음수여야 성립하므로 불가능
    # 틀린 숫자를 보여 주느니 빈칸이 낫다. 빈칸은 의심이라도 하지만,
    # 그럴듯한 오답은 그대로 믿는다.
    for x in quarterly:
        rev, fy = x["rev"], (ann.get(int(x["q"][:4])) or {}).get("rev")
        if rev is None:
            continue
        if rev < 0 or (fy and fy > 0 and rev > fy * 1.02):
            x["rev"] = None

    # TTM 지배주주 순이익 = 전년 연간 − 전년 같은 기간 + 올해 같은 기간
    #   반기까지 나왔으면  FY2025 − 2025상반기 + 2026상반기
    #   올해 보고서가 아직 없으면 전년 연간이 곧 TTM
    def _npo(d):
        v = _cum(d, "np_owner")
        return v if v is not None else _cum(d, "np")

    # 화면에 실리는 분기 4개 합을 그대로 TTM 으로 쓴다.
    #
    # 롤포워드(작년연간 − 작년동기누적 + 올해동기누적)와 분기 4개 합은 대수적으로
    # 같은 값이다. 그런데 중간에 한쪽만 대체값을 쓰면(연결/별도 기준이 갈려 차감을
    # 못 하거나, 지배순이익 칸이 비어 전체 순이익으로 메워지거나) 두 값이 갈린다.
    # 그러면 화면 위의 TTM 과 바로 아래 분기표가 어긋난다 — 82종목이 그랬다.
    #
    # 사용자가 보는 것은 분기표다. 헤드라인을 표에 맞춘다. 분기 4개가 다 있을
    # 때만 쓰고, 하나라도 비면 아래 롤포워드로 내려간다(중간이 빈 경우엔 롤포워드가
    # 더 튼튼하다).
    ttm_np = None
    ttm_label = None
    _last4 = [x.get("np_owner") for x in quarterly[-4:]]
    if len(_last4) == 4 and all(v is not None for v in _last4):
        ttm_np = sum(_last4)
        ttm_label = f"{quarterly[-4]['q']}~{quarterly[-1]['q']}"

    fy_np = fy_row["np_owner"] if fy_row else None
    if ttm_np is None and fy_np is not None:
        if cur_qi:
            pv, cv = _npo(d_py_same), _npo(d_cur)
            if None not in (pv, cv):
                ttm_np = fy_np - pv + cv
                ttm_label = f"{py}Q{cur_qi + 1}~{cur}Q{cur_qi}"
        if ttm_np is None:   # 롤포워드도 안 되면 작년 연간 그대로
            # 작년 같은 기간이 없으면(상장 1년 미만 등) 뺄셈이 성립하지 않는다.
            # 그렇다고 비워 두면 EPS·PER·ROE 가 통째로 사라진다 — 31종목이
            # 그랬다. 작년 연간을 그대로 TTM 으로 쓴다(네이버도 그렇게 한다).
            ttm_np = fy_np
            ttm_label = f"{py}Q1~{py}Q4"

    # ── 단위 자동 보정 ──
    # 일부 기업은 재무제표를 천원·백만원 단위로 공시 → 우리는 원으로 읽어 값이 1,000/1,000,000배 작게 나온다.
    # 시가총액(원)을 기준으로 자본총계가 비현실적으로 작으면(=PBR이 비정상적으로 큼) 단위 배수를 감지해 전 금액에 곱한다.
    mcap_won = (stock.get("mcap") or 0) * 1e12
    ref_eq = _bs(d_cur, "equity_owner") or _bs(d_cur, "equity") or (fy_row.get("equity_owner") if fy_row else None)
    # ── 공시 통화 ──
    # 국내 상장 외국기업(9xxxxx)은 위안·달러로 공시한다. 그 숫자를 원으로
    # 두면 주당지표가 통째로 어긋난다 — 엑세스바이오 BPS 9원(PBR 250),
    # GRT BPS 68원(PBR 50.6). 주가는 원인데 자본은 달러·위안이었다.
    _d_ccy = d_cur if d_cur is not None else fin(py, "11011")
    ccy = str((_d_ccy or {}).get("_ccy") or "KRW").upper()
    # 아는 통화 코드일 때만 외화로 본다. DART 가 'KRW' 대신 다른 표기를 보내면
    # 전 종목이 외화로 잡혀 지표가 통째로 사라진다 — 그 사고를 막는 빗장이다.
    fx = 1.0
    if ccy in _FX_BAND:
        fx = fx_to_krw(ccy) or 0
        log(f"  💱 {ticker} 공시 통화 {ccy}"
            + (f" — 원화 환산 ×{fx:,.2f}" if fx else " — 환율을 구하지 못해 주당지표를 숨긴다"))
    elif ccy not in ("KRW", ""):
        log(f"  ⚠️ {ticker} 공시 통화 표기 '{ccy}' 를 모른다 — 원화로 본다")
        ccy = "KRW"
    ccy_unknown = bool(ccy in _FX_BAND and not fx)
    unit = fx or 1.0
    if mcap_won and ref_eq and ref_eq > 0:
        ratio = mcap_won / (ref_eq * unit)    # ≈ PBR. 정상 0.05~300, 그 이상이면 단위 축소 의심
        if ratio > 300:
            for f in (1000, 1_000_000):
                if 0.05 <= mcap_won / (ref_eq * unit * f) <= 300:
                    unit *= f
                    break
    if unit != 1:
        log(f"  [단위보정] {ticker} ×{unit:,.4g}"
            f" ({'환율 환산 포함 · ' if fx and fx != 1 else ''}천원/백만원 단위 공시 추정)")
        money = ("rev", "op", "np", "np_owner", "equity", "equity_owner", "equity_nci", "cfo", "liab", "assets")
        for row in annual:
            for k in money:
                if row.get(k) is not None:
                    row[k] = row[k] * unit
        for row in quarterly:
            for k in ("rev", "op", "np_owner"):
                if row.get(k) is not None:
                    row[k] = row[k] * unit
        if ttm_np is not None:
            ttm_np *= unit

    # ── 규모 방어: 한 분기에 여러 기간이 뭉쳐 들어온 것을 잡는다 ────────
    # 앞의 방어는 '그 해 연간 매출' 과 견주는데, 올해는 연간이 아직 없어서
    # 그냥 통과한다. 진코스텍 2026Q2 매출이 30.9조로 실려 있었다 — 시가총액이
    # 719억인 회사다. 직전 연간의 3배를 넘고 동시에 시가총액의 5배도 넘으면
    # 매출로 성립할 수 없는 크기다. 두 조건을 모두 걸어야 매출이 0 에서
    # 뛰는 신약개발사(큐라클·바이젠셀)를 잘못 지우지 않는다.
    _ann_by_year = {r["year"]: r for r in annual}
    for x in quarterly:
        rev = x.get("rev")
        if rev is None or rev <= 0 or not mcap_won:
            continue
        _y = int(x["q"][:4])
        base = ((_ann_by_year.get(_y) or {}).get("rev")
                or (_ann_by_year.get(_y - 1) or {}).get("rev"))
        if base and base > 0 and rev > base * 3 and rev > mcap_won * 5:
            log(f"  ❌ {x['q']} 매출 {rev/1e8:,.0f}억 — 직전 연간 {base/1e8:,.0f}억 의 "
                f"{rev/base:.0f}배 · 시가총액 {mcap_won/1e8:,.0f}억 의 {rev/mcap_won:.0f}배 → 숨김")
            x["rev"] = x["op"] = None

    # ── 페이지 스스로의 증인 ─────────────────────────────────────────
    # TTM 순이익이 바로 아래 분기표 4개 합과 맞으면, 그 숫자는 외부 참조값
    # 없이도 확인된 것이다. 아래에서 '숨길까 말까' 를 정할 때 이 값을 쓴다.
    # 지금까지는 이런 증인이 없어서, 회사가 낸 두 값이 어긋나기만 하면
    # EPS 를 숨겼고 BPS 까지 딸려 숨겨졌다(EPS 108 · BPS 113종목).
    # 두 기간이 같을 때만 견준다. TTM 이 롤포워드가 아니라 '작년 연간' 으로
    # 물러난 경우(상장 1년 미만)에는 분기표 마지막 4개와 기간이 달라서,
    # 그대로 비교하면 맞는 값을 틀렸다고 하거나 그 반대가 된다.
    _q4 = [x.get("np_owner") for x in quarterly[-4:]]
    q4_sum = sum(_q4) if (len(_q4) == 4 and all(v is not None for v in _q4)) else None
    _same_window = bool(quarterly and ttm_label
                        and quarterly[-1].get("q") == ttm_label.split("~")[-1])
    ttm_verified = bool(ttm_np and q4_sum and _same_window
                        and abs(ttm_np / q4_sum - 1) <= 0.10)

    # KRX 가 매일 내는 공식 BPS. 네이버와 달리 분기 반영이 늦지 않아
    # BPS 를 검증할 독립 잣대가 된다.
    try:
        bps_krx_ref = float((krx_row or {}).get("BPS"))
        bps_krx_ref = bps_krx_ref if bps_krx_ref > 0 else None
    except Exception:
        bps_krx_ref = None

    price = stock.get("price")
    sh = stock.get("shares") or 0          # KRX 발행주식수(정확)
    total_sh = dart_total_shares(dart, ticker) or sh
    # DART 주식총수(보통주+우선주)가 KRX 상장주식수(보통주)와 다른 것은 정상이다.
    #   삼성전자 1.15배 · 현대차 1.30배 · LG화학 1.11배 — 우선주 몫이다.
    # 그래서 여기를 좁게 잠그면 안 된다. 실제로 5% 로 좁혀 보니 삼성전자의
    # 가중평균주식수(65.9억)가 KRX 보통주(58.5억)의 1.05배를 넘어 버려져
    # BPS 가 85,687 → 96,663 으로 틀어졌다(네이버는 85,687).
    #
    # 잡아야 할 것은 '정확히 정수배' 다 — 같은 구분이 여러 줄로 와서 중복
    # 집계된 흔적이다. 우선주 때문에 생기는 비율은 1.11·1.15·1.30 처럼
    # 어중간하지 정확히 2.000 이 되지 않는다.
    if sh and total_sh:
        r = total_sh / sh
        dup = any(abs(r - n) < 0.005 for n in range(2, 11))
        if dup or not (0.5 * sh <= total_sh <= 3 * sh):
            log(f"  · 발행주식총수 DART {total_sh:,} ↔ KRX {sh:,} ({r:.3f}배) — KRX 를 쓴다")
            total_sh = sh

    # 가중평균 유통주식수 = 회사 공시 (지배주주 순이익 ÷ 공시 기본EPS) 로 역산.
    #   네이버·토스가 쓰는 분모와 같아져 EPS·PER이 일치한다. 자기주식이 자동 제외됨.
    #   최근 시점 우선(올해 Q1 → 직전 연간). 둘 다 없으면 발행주식총수로 폴백.
    def implied_wavg(npo, eps):
        if npo and eps and abs(eps) > 1:
            w = npo / eps
            if w > 0 and 0.3 * total_sh <= w <= 1.05 * total_sh:  # 상식 범위(자기주식 차감 고려)
                return w
        return None

    w_cur = implied_wavg(_cum(d_cur, "np_owner"), _cum_eps(d_cur))
    w_fy = implied_wavg(fy_row["np_owner"], fy_row["eps_basic"]) if fy_row else None

    # 올해 누적으로 역산한 주식수를 믿을 수 있는가(2026-11-10). 대양금속 2026 반기는 1분기(16원)와 2분기(-32원)
    # 주당이익을 더해 반기 주당이익(-16원)으로 공시했다. 0 에 가까운 반기 순이익(-4억원)을 그 값으로 나누니
    # 2,470만주가 나왔다 — 상장 4,494만주 · 작년 연간 역산 4,562만주 · 공시 발행주식총수 5,594만주 어느 것과도
    # 동떨어진 값이다. 그 값을 분모로 쓰니 주당이익이 257원으로 부풀었고(분기 표가 이어져 그동안 숨겼던 값이
    # 드러났다), 액면병합으로 오판해 작년 같은 기간 주당이익까지 두 배로 고쳤다.
    # 올해 역산 주식수가 작년 연간 역산 · 상장 주식수 · 공시 발행주식총수 어느 쪽과도 맞지 않고 작년 연간 역산이
    # 상장 주식수와 맞으면, 올해 역산을 버리고 작년 연간 역산을 쓴다(주당이익 · 주당순자산 모두 — 같은 분모다).
    # 분할 · 병합은 상장 주식수가 같이 움직이고, 대규모 증자는 공시 발행주식총수가 따라오므로 여기에 걸리지 않는다
    # (아센디오 — 올해 역산 1,864만주가 상장 1,030만주와는 다르지만 공시 발행주식총수 1,939만주와 맞아 그대로 둔다).
    def _near(a, b):
        return bool(a and b and 0.6 <= a / b <= 1.67)
    shares_doubt = bool(w_cur and w_fy and sh and _near(w_fy, sh)
                        and not (_near(w_cur, w_fy) or _near(w_cur, sh) or _near(w_cur, total_sh)))
    if shares_doubt:
        log(f"  · 올해 누적 순이익 ÷ 공시 주당이익으로 역산한 주식수 {w_cur / 1e6:,.1f}백만이 작년 연간 역산 "
            f"{w_fy / 1e6:,.1f}백만 · 상장 {sh / 1e6:,.1f}백만 · 발행총수 {total_sh / 1e6:,.1f}백만과 맞지 않는다"
            f" — 작년 연간 역산을 쓴다")
    wavg = w_fy if shares_doubt else (w_cur or w_fy)

    # EPS(TTM): 1순위 = 회사 공시 기본주당이익(EPS) 직접 합산(최근결산 − 작년1Q + 올해1Q).
    #   순이익·주식수 추출을 건너뛰어 가장 견고하고, 네이버와 동일 기준(회사 공시 EPS).
    #   2순위(공시 EPS 누락 시) = 지배순이익 ÷ 발행주식총수.
    fy_eps = fy_row.get("eps_basic") if fy_row else None
    qp_eps = _cum_eps(d_py_same)
    qc_eps = _cum_eps(d_cur)
    # 단위 보정: 천원/백만원 공시 기업은 EPS도 같은 단위로 공시된다(예: 두산밥캣 '4.14'=4,140원).
    #   금액과 달리 EPS는 위 money 보정에서 빠져 있어 따로 곱한다.
    if unit != 1:
        fy_eps = fy_eps * unit if fy_eps is not None else None
        qp_eps = qp_eps * unit if qp_eps is not None else None
        qc_eps = qc_eps * unit if qc_eps is not None else None

    # ── 액면분할·병합 보정 ────────────────────────────────────────────
    # 뺄셈이 성립하려면 세 값이 같은 주식수를 기준으로 해야 한다. 그 사이에
    # 액면분할을 하면 옛 값만 기준이 달라, 그대로 빼고 더하면 단위가 다른
    # 것을 섞는 셈이 된다.
    #
    #   LS ELECTRIC  9,647 − 4,610 + 1,607 = 6,644   (실제는 2,613)
    #
    # 각 기간의 '순이익 ÷ 그 기간 공시 주당이익' 이 곧 그때의 주식수다.
    # 옛 기간 대비 몇 배가 됐는지가 분할 배수이고, 그 배수로 옛 주당이익을
    # 나누면 현재 기준이 된다. LS ELECTRIC 은 4.96배(=5:1 분할)로 잡힌다.
    #
    # 유상증자처럼 어중간한 비율까지 건드리면 멀쩡한 값을 망가뜨리므로,
    # 정수배(또는 그 역수) 근처일 때만 손댄다 — 분할·병합의 지문이다.
    def _sh_at(npo, eps_v):
        return (npo / eps_v) if (npo and eps_v and abs(eps_v) > 1) else None

    _n_cur, _n_py = _npo(d_cur), _npo(d_py_same)
    sh_cur = _sh_at(_n_cur * unit if _n_cur is not None else None, qc_eps)
    sh_py = _sh_at(_n_py * unit if _n_py is not None else None, qp_eps)
    sh_fy = _sh_at(fy_row.get("np_owner") if fy_row else None, fy_eps)

    def _unsplit(eps_v, sh_old, label):
        # 올해 역산 주식수를 믿을 수 없으면(shares_doubt) 그것과 견준 배수로 분할 · 병합을 판정하지 않는다.
        if shares_doubt or not (eps_v and sh_cur and sh_old):
            return eps_v
        r = sh_cur / sh_old
        for n in range(2, 41):
            for c in (float(n), 1.0 / n):
                if abs(r / c - 1) < 0.05:
                    log(f"  ⚖️ 주식수가 {r:.2f}배로 바뀌었다(액면분할·병합) — "
                        f"{label} 주당이익 {eps_v:,.0f} → {eps_v / c:,.0f}")
                    return eps_v / c
        return eps_v

    fy_eps = _unsplit(fy_eps, sh_fy, "작년연간")
    qp_eps = _unsplit(qp_eps, sh_py, "작년동기누적")

    eps_disc = (fy_eps - qp_eps + qc_eps) if None not in (fy_eps, qp_eps, qc_eps) else (fy_eps if not cur_qi else None)

    # 액면병합·감자를 한 회사에서는 위 뺄셈이 성립하지 않는다.
    # 작년 연간 주당이익은 옛 주식수 기준이고 올해 누적은 새 주식수 기준인데,
    # 그대로 더하고 빼면 단위가 다른 것을 섞는 셈이다. 실제로 30종목에서
    # 공시 주당이익과 '순이익÷주식수' 가 정확히 2·3·7·9배로 갈렸다.
    #
    # 순이익은 주당이 아니라 총액이고 주식수는 현재 기준이므로, 그 길은
    # 기준이 섞이지 않는다. 두 길이 30% 넘게 벌어지고 그 차이가 배수로
    # 떨어지면 순이익 쪽을 쓴다. 배수로 안 떨어지면 원인이 다른 것이므로
    # 건드리지 않는다.
    eps_alt = (ttm_np / (wavg or total_sh)) if (ttm_np and (wavg or total_sh)) else None
    eps_hidden = False
    eps_pick = eps_disc
    eps_src = "공시"     # 공시 주당이익 롤포워드 | 순이익÷주식수
    if eps_disc and eps_alt and abs(eps_disc - eps_alt) > 0.30 * max(abs(eps_disc), abs(eps_alt)):
        r = abs(eps_alt / eps_disc)
        if any(abs(r / c - 1) < 0.05 for n in range(2, 41) for c in (float(n), 1.0 / n)):
            log(f"  ⚠️ 주당이익 기준이 섞였다(공시 {eps_disc:,.0f} vs 순이익÷주식수 "
                f"{eps_alt:,.0f}, {r:.1f}배) — 액면병합·감자로 본다. 순이익 쪽을 쓴다.")
            eps_pick = eps_alt
            eps_src = "순이익÷주식수"
        elif ttm_verified:
            # 배수로는 안 떨어지지만, 순이익 쪽은 바로 아래 분기표 4개 합과
            # 맞는다 — 페이지 안에서 확인된 값이다. 공시 주당이익은 확인할
            # 방법이 없다(그 값 하나뿐이다). 확인된 쪽을 쓴다.
            #
            # 예전에는 여기서 둘 다 버렸다. 그런데 이 갈림길은 대개 이익이
            # 0 근처인 회사에서 생긴다 — 분자가 0 에 가까우면 비율은 조금만
            # 움직여도 30% 를 넘는다(금비 TTM −0.6억). 정상인 회사를 통째로
            # 지우고 있었고, BPS 까지 딸려 나갔다.
            log(f"  · 두 공시가 어긋난다(공시 {eps_disc:,.0f} vs 순이익÷주식수 "
                f"{eps_alt:,.0f}, {r:.2f}배) — 분기표와 맞는 순이익 쪽을 쓴다")
            eps_pick = eps_alt
            eps_src = "순이익÷주식수"
        else:
            # 순이익 쪽도 확인이 안 된다. 어느 쪽이 맞는지 알 길이 없다.
            # 모르면 안 보여준다 — 틀린 숫자보다 빈칸이 낫다.
            log(f"  ❌ 두 공시가 어긋나고 분기표로도 확인이 안 된다(공시 "
                f"{eps_disc:,.0f} vs 순이익÷주식수 {eps_alt:,.0f}, {r:.2f}배) — EPS·PER 숨김")
            eps_pick = None
            eps_disc = None
            eps_hidden = True
    if eps_pick is None:
        eps_src = "순이익÷주식수"
    eps_ttm = eps_pick if eps_pick is not None else (
        None if eps_hidden else ((ttm_np / total_sh) if (ttm_np and total_sh) else None))
    # int() 는 0 쪽으로 자른다. 지엘팜텍 -6.9 → -6 이 됐고, 거꾸로 곱하면 순이익과
    # 13% 어긋나 항등식 검산에 걸렸다. 화면은 정수 원이므로 반올림한다.
    eps_ttm = round(eps_ttm) if eps_ttm is not None else None
    # 소수 첫째 자리로 자르면 PER 이 작을 때 주가÷EPS 와 10% 까지 벌어진다
    # (삼부토건 0.452 → 0.5). 화면은 어차피 오늘 주가로 다시 계산하니, 저장값은
    # 항등식이 성립하도록 넉넉히 남긴다.
    per_ttm = round(price / eps_ttm, 3) if (eps_ttm and eps_ttm > 0 and price) else None

    # EPS 가 어디서 나왔는지 남긴다. 지주회사 20여 곳에서 네이버와 1.5~3.7배
    # 차이가 나는데, 나눗셈은 맞으니 들어가는 값이 다르다는 뜻이다. 결과만
    # 봐서는 '공시 EPS 를 그대로 썼는지' 와 '순이익÷주식수로 때웠는지' 가
    # 구분이 안 돼 원인을 좁힐 수가 없었다.
    log(f"  · EPS 입력: 공시롤포워드="
        f"{'없음' if eps_disc is None else f'{eps_disc:,.0f}'}"
        f"(작년연간 {fy_eps if fy_eps is None else f'{fy_eps:,.0f}'}"
        f" − 작년동기누적 {qp_eps if qp_eps is None else f'{qp_eps:,.0f}'}"
        f" + 올해누적 {qc_eps if qc_eps is None else f'{qc_eps:,.0f}'})"
        f" · 대안=순이익÷발행총수 "
        f"{round(ttm_np/total_sh) if (ttm_np and total_sh) else '없음'}"
        f" → 채택 {eps_ttm}")

    # ── 자체 대조: 회사가 낸 두 값이 서로 크기를 확인해 주는가 ──────────────
    # 외부 참조값은 분기를 늦게 반영해서 '크기' 를 재는 잣대로 못 쓴다. 대신
    # 회사가 낸 두 값을 서로 맞춰 본다.
    #
    #   ① 공시 기본주당이익 롤포워드      ② 지배순이익 ÷ 발행주식총수
    #
    # 둘은 들어가는 값이 겹치지 않는다(①은 주당 공시, ②는 총액과 주식총수).
    # 한쪽만 단위·자릿수를 잘못 집으면 반드시 어긋난다.
    #
    # 허용 폭은 3.3배로 넓게 둔다. 자기주식이 많은 회사에서는 ②의 분모가
    # 실제 유통주식수보다 커서 값이 낮게 나온다 — SK 는 자기주식이 24%다.
    # 여기서 잡으려는 건 그런 차이가 아니라 1,000배 오류다.
    #
    # 주의: eps_alt 는 가중평균주식수를 쓰는데, 그 주식수 자체가 공시 EPS 로
    # 역산한 값이라 ①과 순환한다. 그래서 여기서는 발행총수로 나눈 값을 쓴다.
    # 직전 분기까지만 넣었으면 얼마였을지도 남긴다. 참조값이 이 값과
    # 같으면 그쪽이 한 분기 뒤에 있다는 뜻이고, 그러면 우리가 틀린 게
    # 아니라 그쪽이 아직 안 따라온 것이다. 추측으로 답하지 않으려고
    # 숫자를 남긴다.
    if fy_eps is not None and qp_eps is not None and qc_eps is not None:
        log(f"  · 직전분기 기준이면 EPS {fy_eps:,.0f}"
            f" (작년연간 그대로 · 올해 {qc_eps:,.0f} 를 아직 안 넣은 상태)")

    eps_indep = (ttm_np / total_sh) if (ttm_np and total_sh) else None
    eps_self_ok = bool(
        eps_disc and eps_indep and (eps_disc > 0) == (eps_indep > 0)
        and (1 / 3.3) <= abs(eps_indep / eps_disc) <= 3.3)
    # 회사가 기본주당이익을 아예 공시하지 않으면 위 대조가 성립하지 않는다.
    # 그러면 참조값 게이트가 그대로 걸려, 적자 전환·흑자 전환한 회사의 EPS 가
    # 부호 반대로 잘려 나갔다(17종목). 분기표와 맞는 것도 똑같이 유효한
    # 자체 검증이다.
    eps_self_ok = eps_self_ok or ttm_verified

    # ROE 신뢰성: 순이익 추출(ttm_np)이 깨졌을 때만 공시 EPS 로 되살린다.
    #   원래는 30% 만 어긋나도 'eps_disc × 발행주식총수' 로 덮어썼는데, 두 군데가 틀렸다.
    #     ① 분모가 짝이 안 맞는다. 공시 기본주당이익은 가중평균 유통주식수로 나눈 값이라
    #        발행주식총수를 도로 곱하면 자기주식만큼 부풀어 오른다(SK 는 자기주식이 24%다).
    #     ② 30% 는 너무 좁다. 멀쩡히 추출된 순이익이 그 부풀린 값으로 덮여, 리포트 안에서
    #        TTM 순이익이 바로 아래 분기표의 4개 분기 합과 어긋났다 — 2,287곳 중 162곳(7.1%).
    #   그래서 분모를 가중평균으로 바꾸고, 부호가 뒤집히거나 3배 넘게 벌어질 때만 —
    #   즉 추출이 실제로 깨졌을 때만 — 갈아끼운다(원익QnC 등 원래 잡으려던 경우).
    #   ③ 분기표 4개 합과 이미 맞는 순이익은 손대지 않는다. 확인된 값을
    #      덮어쓰면 화면 위아래가 어긋나고, 그러면 검산에서 다시 걸린다.
    #   ④ 위에서 공시 주당이익을 버리고 순이익÷주식수를 택했으면(액면병합·감자,
    #      또는 분기표와 맞는 쪽) 여기서 그 공시값으로 순이익을 덮어쓰면 안 된다.
    #      보해양조가 그랬다 — 5:1 병합으로 공시 EPS 25 는 옛 주식수 기준이라
    #      EPS 는 126(순이익÷주식수)을 택해 놓고, 바로 아래에서 TTM 순이익을
    #      25 × 27.6M = 7억으로 갈아 끼웠다(실제 35억). 같은 리포트 안에서
    #      EPS 와 TTM 이 서로 5배 어긋나 항등식 검산에 걸렸다.
    np_denom = wavg or total_sh
    if not ttm_verified and eps_disc is not None and np_denom and eps_src == "공시":
        implied_np = eps_disc * np_denom
        broken = implied_np and (
            ttm_np is None
            or (ttm_np > 0) != (implied_np > 0)
            or not ((1 / 3) <= abs(ttm_np / implied_np) <= 3))
        if broken:
            log(f"  · 순이익 추출 {'없음' if ttm_np is None else f'{ttm_np/1e8:,.0f}억'} 이 "
                f"공시 EPS 환산 {implied_np/1e8:,.0f}억 과 어긋난다 — 공시값을 쓴다")
            ttm_np = implied_np

    bps_denom = wavg or total_sh
    # 지배지분이 잡히면 그것, 아니면 총자본. 어느 쪽을 썼는지 남긴다 —
    # 비지배지분이 큰 지주·보험에서 폴백이 걸리면 BPS 가 통째로 부풀어
    # 오르는데, 결과만 보면 자본이 늘어난 것과 구분이 안 된다.
    eqo_owner = _bs(d_cur, "equity_owner")
    eqo_total = _bs(d_cur, "equity")
    eqo_owner = _owner_equity(eqo_owner, eqo_total, _bs(d_cur, "equity_nci"))
    eq_src = "분기말"
    # 분기 재무상태표의 지배지분을 그대로 믿으면 안 되는 회사가 둘 있다.
    #
    #   ① 지배지분 태그가 아예 없다 — 자본총계로 대신하면 비지배지분까지 얹힌다.
    #   ② 지배지분 칸에 자본총계를 그대로 적어 놨다 — 태그는 있는데 값이 총계다.
    #
    # ②가 실제로 더 많았다. SKC 는 결산이 자본총계 2.03조 중 비지배 1.19조(59%)인데
    # 분기 지배지분 칸에는 2.03조가 통째로 들어와 BPS 52,664 가 됐다(KRX 22,956).
    # 갱신된 2,563종목에서 20곳이 그랬고, 그중 15곳은 '결산 지배지분 ÷ 우리 분모' 가
    # KRX 공식 BPS 를 소수점까지 재현했다 — 분모는 맞고 분자만 오염된 것이다.
    #   유니온 6,908(KRX 6,907) · CJ CGV 3,444(3,444) · 휴맥스 21,040(21,030) …
    #
    # ①만 보던 예전 조건(eqo_owner is None)은 ②를 통과시켰다. 둘 다 잡는다.
    # 비지배지분은 분기에 크게 움직이지 않으므로 결산 비지배지분을 빼서 본다.
    #
    # 분기 지배지분이 총계와 '다르게' 잡히면 손대지 않는다 — 보험사처럼 분기말
    # 자본이 기타포괄손익으로 크게 뛰는 회사(삼성화재 21.26조 → 36.18조)는
    # 그 값이 맞고, 여기서 결산으로 되돌리면 오히려 낡은 숫자가 된다.
    if eqo_total is not None and fy_row:
        _fy_nci, _fy_eq = fy_row.get("equity_nci"), fy_row.get("equity")
        _same = eqo_owner is not None and abs(eqo_owner - eqo_total) <= abs(eqo_total) * 0.001
        if (eqo_owner is None or _same) and _fy_nci and _fy_eq \
                and abs(_fy_nci) > abs(_fy_eq) * 0.01:
            _cand = eqo_total - _fy_nci / unit           # 연간 값은 이미 단위보정됐다
            if _cand > 0:
                eqo_owner, eq_src = _cand, "분기말·결산 비지배지분 차감"
                log(f"  · 분기 지배지분이 {'총계와 같다' if _same else '없다'} — "
                    f"자본총계 {eqo_total * unit / 1e12:,.2f}조에서 "
                    f"결산 비지배지분 {_fy_nci / 1e12:,.2f}조를 뺀다")
            elif fy_row.get("equity_owner") and fy_row["equity_owner"] > 0:
                # 빼면 0 이하다 — 분기 표가 별도재무제표로 떨어졌을 수 있다.
                # 억지로 만들지 말고 결산 지배지분을 쓴다(KRX 도 그 값을 쓴다).
                eqo_owner = fy_row["equity_owner"] / unit
                eq_src = f"{fy_row['year']}년말 지배지분"
                log(f"  · 분기 자본에서 결산 비지배지분을 빼면 0 이하 — "
                    f"결산 지배지분 {fy_row['equity_owner'] / 1e12:,.2f}조를 쓴다")
    eqo_q = (eqo_owner or eqo_total)
    if eqo_q is not None:
        eqo_q *= unit
    if eqo_q is None and fy_row:
        # 분기 재무상태표에서 자본을 못 집는 회사가 272곳이었다. 연간에는
        # 값이 있는데 분기 보고서 형식이 달라 놓치는 경우다.
        #
        # 자본은 이익과 달리 분기마다 크게 뛰지 않는다. 직전 결산 자본으로
        # 대신한다 — 네이버도 새 분기가 안 나왔을 때는 그렇게 한다. 빈칸보다
        # 낫고, 다음 분기에 값이 잡히면 저절로 갱신된다.
        eqo_q = fy_row.get("equity_owner") or fy_row.get("equity")   # 이미 단위보정됨
        eq_src = f"{fy_row['year']}년말"
    # 자본잠식(자본 ≤ 0)이면 BPS·PBR은 무의미 → 숨김
    # EPS 를 숨겼다는 건 주식수(가중평균)를 못 믿는다는 뜻이다. BPS 도 같은
    # 분모로 나눈 값이므로 같이 숨긴다. 이마트가 그랬다 — 분모가 1,600만주로
    # 잡혀(실제 2,760만주) BPS 824,830원·PBR 0.09 가 나왔다. 주가는 7만원대다.
    bps_q = (None if eps_hidden
             else (round(eqo_q / bps_denom) if (eqo_q and eqo_q > 0 and bps_denom) else None))
    log(f"  · BPS 입력: 자본 {(eqo_q or 0)/1e12:,.1f}조"
        f"({eq_src}·{'지배지분' if eqo_owner else ('총자본-폴백' if eqo_total else '연간폴백')})"
        f" ÷ 주식수 {(bps_denom or 0)/1e6:,.0f}백만"
        f"({'가중평균' if wavg else '발행총수'}) = BPS {bps_q}")
    pbr_q = round(price / bps_q, 4) if (bps_q and price) else None   # 위와 같은 이유

    # ── 분모가 맞는지 KRX 에게 물어본다 ──────────────────────────────────
    # EPS 와 BPS 를 같은 분모(가중평균 유통주식수)로 나누고 있다. EPS 는 그게
    # 맞다 — 한 해 동안 번 돈이니 그 기간의 평균 주식수로 나눠야 한다.
    #
    # BPS 는 아니다. 자본은 '지금 이 시점' 값이라 '지금 이 시점' 주식수로
    # 나눠야 한다. 연중에 주식을 크게 늘린 회사는 둘이 크게 벌어진다.
    #
    #     태영건설  발행총수 298,240,052 · 가중평균 159,368,756 (1.87배)
    #               우리 BPS 3,673 · KRX 공식 BPS 2,037
    #
    #     자본을 절반의 주식수로 나눠 BPS 가 1.8배가 됐다. BPS 가 크면 PBR 은
    #     그만큼 작아진다 — 실제보다 싸 보인다. 2,563종목 중 58종목이 그랬다.
    #
    # 그렇다고 '기말 주식수를 써라' 로 바꾸면 안 된다. KRX 가 무엇으로 나누는지
    # 재 봤더니 한 가지가 아니었다 — 판별력 있는 523종목에서 가중평균 382건,
    # 발행총수 119건이었다. KRX 는 '발행주식수 − 자기주식' 을 쓰는데, 자기주식이
    # 많으면 가중평균과 비슷해지고 연중 증자하면 발행총수와 비슷해진다. 우리는
    # 자기주식 수를 따로 갖고 있지 않아 미리 알 수가 없다.
    #
    # 그래서 규칙으로 정하지 않고 거꾸로 나눠 물어본다.
    #
    #     KRX 가 나눈 주식수 = 최근 결산 지배지분 ÷ KRX 가 공표한 BPS
    #
    # 역산한 수가 우리 후보 중 하나와 3% 안에서 맞고 우리 분모는 8% 넘게
    # 벗어날 때만 바꾼다. 분자(분기말 자본)는 그대로 둔다 — 그게 KRX 보다
    # 나은 점이다.
    if bps_q and bps_krx_ref and bps_krx_ref > 0 and price and fy_row:
        _fy_eqo = fy_row.get("equity_owner") or fy_row.get("equity")
        if _fy_eqo and _fy_eqo > 0 and abs(bps_q / bps_krx_ref - 1) > 0.15:
            _implied = _fy_eqo / bps_krx_ref
            _cands = {"발행총수": total_sh, "가중평균": wavg, "시장주식수": sh}
            _cands = {k: v for k, v in _cands.items() if v}
            if _cands:
                _best = min(_cands, key=lambda k: abs(_cands[k] / _implied - 1))
                _gap_best = abs(_cands[_best] / _implied - 1)
                _gap_ours = abs(bps_denom / _implied - 1)
                if _gap_best <= 0.03 and _gap_ours > 0.08:
                    _new = round(eqo_q / _cands[_best])
                    if _new > 0 and abs(_new / bps_krx_ref - 1) < abs(bps_q / bps_krx_ref - 1):
                        log(f"  · BPS 분모를 바꾼다: {'가중평균' if wavg else '발행총수'} "
                            f"{bps_denom:,} → {_best} {_cands[_best]:,} "
                            f"(KRX 공식 BPS {bps_krx_ref:,.0f} 를 재현하는 주식수). "
                            f"BPS {bps_q:,} → {_new:,}")
                        bps_q = _new
                        bps_denom = _cands[_best]
                        pbr_q = round(price / bps_q, 4)

    # ROE(TTM) = 최근 4개 분기 지배순이익 ÷ 평균 지배자본(TTM 시작시점~끝시점) — 토스와 정합
    fy_eqo = fy_row.get("equity_owner") if fy_row else None       # 이미 단위보정됨(annual 일괄)

    # ── 자본 정합성: BPS 를 외부 참조값 대신 '스스로' 검증한다 ──────────────
    # 외부 참조값(네이버)은 분기 반영이 늦고, 늦는 정도가 항목마다 다르다.
    # 2026 반기를 재 보니 EPS 는 477종목이 갱신됐는데 BPS 는 162종목뿐이었다.
    # 참조값에 기대면 우리가 맞는데도 시차 때문에 지표가 지워진다.
    #
    # 그래서 재무상태표 자체의 항등식으로 본다 — 지배지분은 자본총계를 넘을 수
    # 없다. 태그를 잘못 집으면 이 관계가 깨지므로, 깨졌을 때만 숨긴다.
    #
    # 처음에는 '자본 증가가 순이익으로 설명되는가' 로 짰다가 되돌렸다.
    # 삼성생명이 2.24배로 걸렸는데 DART 원문을 떠 보니 지배지분 144.84조 ·
    # 비지배지분 2.12조 · 자본총계 146.96조로 우리 추출이 정확했다. 보험사는
    # IFRS17 할인율 변동으로 기타포괄손익이 순이익의 수십 배로 움직여서
    # 이익으로 자본을 설명하려는 전제 자체가 성립하지 않는다. 맞는 값을
    # 지우는 검증은 없는 것만 못하다.
    # 앞서 순이익에서 저지른 것과 똑같은 실수가 여기에도 있었다.
    #
    #     |지배지분| ≤ |자본총계| × 1.01   ← 틀린 전제
    #
    # 지배지분 = 자본총계 − 비지배지분이다. 자회사가 결손이 쌓여 비지배지분이
    # 음수가 되면 지배지분이 자본총계보다 커진다 — 정상이다. 이 검사에
    # 걸려 272종목의 BPS·PBR 이 통째로 사라지고 있었다(동부건설·EG·
    # 티움바이오·그린플러스 등).
    #
    # 옳은 검사는 크기 비교가 아니라 항등식이다.
    #
    #     지배지분 + 비지배지분 = 자본총계
    #
    # 비지배지분을 못 읽는 회사는 확인할 길이 없으므로, 자릿수가 틀린
    # 수준(1.5배 초과)일 때만 막는다.
    eq_nci = _bs(d_cur, "equity_nci")
    eq_broken = False
    if bps_q and eqo_owner and eqo_total:
        if eq_nci is not None:
            gap = abs((eqo_owner + eq_nci) - eqo_total)
            broken = gap > abs(eqo_total) * 0.01
        else:
            broken = eqo_owner > eqo_total * 1.5
        if broken and bps_krx_ref and abs(bps_q / bps_krx_ref - 1) <= 0.30:
            # 항등식은 깨졌는데 우리가 낸 BPS 는 KRX 공식값과 맞는다.
            # 그러면 자본 추출이 아니라 비지배지분 태그를 못 읽은 쪽이 문제다.
            # 맞는 값을 지우는 검증은 없는 것만 못하다 — 살린다.
            log(f"  · 자본 항등식은 깨졌지만 BPS {bps_q:,} 가 KRX 공식값 "
                f"{bps_krx_ref:,.0f} 과 맞는다 — 그대로 쓴다")
            broken = False
        if broken:
            log(f"  ❌ 자본 정합성 실패 → BPS·PBR 숨김: 지배지분 "
                f"{eqo_owner * unit/1e12:,.2f}조 + 비지배지분 "
                f"{(eq_nci or 0) * unit/1e12:,.2f}조 ≠ 자본총계 "
                f"{eqo_total * unit/1e12:,.2f}조")
            bps_q = pbr_q = None
            eq_broken = True

    # 이익으로 설명되지 않는 자본 변동은 막지 않되 로그로는 남긴다. 대개
    # 기타포괄손익·유상증자지만, 추출 오류를 뒤늦게 되짚을 때 실마리가 된다.
    cur_np = sum(x["np_owner"] for x in quarterly
                 if x.get("np_owner") and str(x.get("q", "")).startswith(str(cur)))
    if bps_q and fy_eqo and fy_eqo > 0 and eqo_q:
        explained = fy_eqo + cur_np
        if explained > 0 and eqo_q > explained * 1.5:
            log(f"  ⚠️ 자본이 이익보다 빠르게 늘었다(참고): 분기말 지배자본 "
                f"{eqo_q/1e12:,.1f}조 vs 이익으로 설명되는 {explained/1e12:,.1f}조 "
                f"({eqo_q/explained:.2f}배)")
    # 여기까지 와서도 BPS 가 비어 있으면 KRX 가 매일 내는 공식 BPS 를 쓴다.
    # 거래소가 산출·공표하는 값이라 출처가 분명하고, 네이버와 달리 분기
    # 반영이 늦지 않다. 우리가 못 뽑았다고 빈칸으로 두는 것보다 낫다.
    bps_src = "자체"
    if bps_q is None and bps_krx_ref and price:
        bps_q = round(bps_krx_ref)
        pbr_q = round(price / bps_q, 4)
        bps_src = "KRX"
        log(f"  · BPS 를 자체 산출하지 못해 KRX 공식값 {bps_q:,} 을 쓴다")

    # BPS 도 자체 증인을 둔다. KRX 공식값과 30% 안에서 맞으면 참조값(네이버)
    # 대조는 건너뛴다 — 네이버 BPS 는 분기 반영이 가장 늦어, 우리가 맞는데도
    # 시차 때문에 지워지는 일이 가장 많았다.
    bps_self_ok = bool(bps_q and bps_krx_ref and abs(bps_q / bps_krx_ref - 1) <= 0.30)

    eqo_begin = (_bs(d_py_same, "equity_owner") or _bs(d_py_same, "equity"))  # TTM 시작(전년 같은 분기말) 자본
    if eqo_begin is not None:
        eqo_begin *= unit
    # 자본이 양(+)일 때만 ROE 산출 — 자본잠식이면 ROE는 무의미(예: 1057%)라 숨김
    def _roe(eq): return round(ttm_np / eq * 100, 1) if (ttm_np is not None and eq and eq > 0) else None
    avg_win = ((eqo_begin + eqo_q) / 2) if (eqo_begin and eqo_q and (eqo_begin + eqo_q) > 0) else None
    roe_ttm = _roe(avg_win) or _roe(fy_eqo) or _roe(eqo_q)

    valuation = {
        "price": price, "mcap": stock.get("mcap"), "shares": stock.get("shares"),
        "total_shares": total_sh, "wavg_shares": int(wavg) if wavg else None,
        "per": per_ttm, "eps": eps_ttm,          # 최근 4개 분기 순이익 ÷ 가중평균유통주식수 (네이버 방식)
        "pbr": pbr_q, "bps": bps_q,              # 최근 분기말 지배주주 자본 ÷ 유통주식수 (네이버 방식)
        "roe_ttm": roe_ttm,                      # 헤드라인 ROE(최근 4분기 ÷ 평균자본)
        "ttm_window": ttm_label if ttm_np else None,
        "ttm_np_owner": ttm_np,
        "ccy": ccy,                              # 공시 통화(원화 환산 후에도 출처를 남긴다)
        "_eps_self": eps_self_ok,                # 검증용 임시 플래그 — cross_check 에서 떼어낸다
        "_bps_self": bps_self_ok,                # 〃 (KRX 공식 BPS 와 맞는가)
        "bps_src": bps_src,                      # 자체 산출인지 KRX 공식값인지
        "eps_src": eps_src if eps_ttm is not None else None,   # 공시 롤포워드인지 순이익÷주식수인지
        "pbr_krx": None, "bps_krx": None,        # KRX 공식값(참고·대조용)
        "basis": "PER·EPS·PBR·BPS 모두 자체 산출(네이버·토스와 동일 방식) · 배당은 DART 공시 주당현금배당금(보완:KRX) ÷ 현재가",
    }
    # 환율을 못 구했으면 주당지표를 내지 않는다. 외화 숫자를 원으로 두면
    # 주가와 견줄 수 없다 — 틀린 배수를 보여 주느니 빈칸이 낫다.
    if ccy_unknown:
        for k in ("eps", "per", "bps", "pbr"):
            valuation[k] = None

    # 배당: DART 공시 주당현금배당금(보통주) 우선, 실패 시 KRX DPS 보완.
    #   현재가 기준으로 배당수익률 산출. DPS=0 은 '무배당'(유효)로 보존.
    dps = dart_dps(dart, ticker) if fm == 12 else dart_dps(dart, ticker, years=(cur - 1, cur - 2))
    if dps is None and krx_row is not None:
        try:
            dps = round(float(krx_row.get("DPS")), 1)
        except Exception:
            dps = None
    valuation["dps"] = round(dps, 1) if dps is not None else None
    valuation["div"] = round(dps / price * 100, 2) if (dps is not None and price) else None
    # PBR·BPS 의 KRX 공식값은 참고·대조용으로만 보관.
    if krx_row is not None:
        for src, dst in (("PBR", "pbr_krx"), ("BPS", "bps_krx")):
            try:
                v = float(krx_row.get(src))
                valuation[dst] = v if v > 0 else None
            except Exception:
                valuation[dst] = None

    # 빈칸에는 이유가 있다. 화면이 '—' 만 보여 주면 독자는 데이터가 없는지 회사가
    # 이상한지 모른다. 코드로 남기고 화면(stock.html)이 문장으로 풀어 보여 준다.
    #   loss 적자 · fx 환율 없음 · shares 주식수 없음 · mismatch 회사 공시 간 불일치 ·
    #   no_income 순이익 없음 · impaired 자본잠식 · equity_check 자본 항등식 불일치 ·
    #   no_equity 자본 없음 · no_div 배당 공시 없음 · ref_mismatch 참조값과 크게 다름(cross_check)
    hidden = {}
    if valuation["eps"] is None:
        hidden["eps"] = ("fx" if ccy_unknown else "shares" if not total_sh else
                         "mismatch" if eps_hidden else "no_income" if ttm_np is None else "unknown")
    elif valuation["eps"] <= 0:
        hidden["per"] = "loss"
    if valuation["bps"] is None:
        hidden["bps"] = ("fx" if ccy_unknown else "impaired" if (eqo_q is not None and eqo_q <= 0) else
                         "equity_check" if eq_broken else "mismatch" if eps_hidden else "no_equity")
    if valuation["dps"] is None:
        hidden["dps"] = "no_div"

    # 목록에 적힌 종목은 BPS·PBR 을 내보내지 않는다. 삼각 대조에서 어느 기준으로도
    # 설명되지 않은 값들이다(삼성물산 645,042 vs KRX 305,019). 고치는 규칙을 아직
    # 못 찾았고, 확실하지 않은 규칙으로 2,500종목을 건드리느니 틀린 줄 아는 값을
    # 안 보여 주는 편이 낫다 — 자세한 사정은 data/bps_suppress.txt 머리말에 있다.
    #
    # 사유는 남기지 않는다. hidden 에 적으면 화면이 '표시하지 않은 값: BPS — …' 를
    # 붙이는데, 지금은 우리도 원인을 모르므로 적을 말이 없다. 그냥 빈칸으로 둔다.
    # 이 블록은 hidden 을 다 채운 뒤에 온다 — 앞에 두면 bps 가 None 이 되면서
    # 위에서 사유가 자동으로 붙어 버린다.
    if ticker in BPS_SUPPRESS:
        valuation["bps"] = None
        valuation["pbr"] = None
        hidden.pop("bps", None)
        hidden.pop("pbr", None)

    if hidden:
        valuation["hidden"] = hidden

    # 결산월이 12월이 아니면 분기 이름을 그 3개월이 끝나는 달력 분기로 바꾼다 — 위의 계산(같은 회계연도 짝 · 연간
    # 견주기)은 회계 분기 이름으로 했다. 연간의 연도는 회계연도가 끝나는 해 그대로다(네이버의 '2026.03' 열).
    if fm != 12:
        for x in quarterly:
            x["q"] = cal_q(x["q"], fm)
        if valuation.get("ttm_window"):
            a, _, b = valuation["ttm_window"].partition("~")
            valuation["ttm_window"] = f"{cal_q(a, fm)}~{cal_q(b, fm)}"

    out = {
        "asOf": datetime.date.today().isoformat(),
        "fs_basis": "연결(CFS) · DART 공시 확정치 · 지배주주 기준 순이익",
        "annual": annual,
        "quarterly": quarterly,
        "valuation": valuation,
    }
    if fm != 12:
        out["fy_end_month"] = fm
    if rev_label:
        out["rev_label"] = rev_label
    return out


_FX_CACHE = {}
# 통화별 상식 범위(원). 여기 벗어난 값이 오면 응답 형식이 바뀐 것으로 보고 버린다.
_FX_BAND = {"USD": (500, 3000), "EUR": (500, 4000), "CNY": (50, 500),
            "HKD": (50, 500), "JPY": (3, 30), "GBP": (700, 4000),
            "SGD": (300, 2000), "VND": (0.01, 1.0)}


def fx_to_krw(ccy):
    """1 <통화> 가 몇 원인지. 국내 상장 외국기업이 위안·달러로 낸 재무제표를
    원으로 옮기는 데만 쓴다. 못 구하면 None — 그때는 주당지표를 숨긴다."""
    ccy = (ccy or "").upper()
    if ccy in ("", "KRW"):
        return 1.0
    if ccy in _FX_CACHE:
        return _FX_CACHE[ccy]
    lo, hi = _FX_BAND.get(ccy, (0.001, 100000))
    import requests
    rate = None
    for get in (
        lambda: float(requests.get(f"https://open.er-api.com/v6/latest/{ccy}", timeout=10)
                      .json()["rates"]["KRW"]),
        lambda: float(requests.get(
            "https://m.stock.naver.com/front-api/marketIndex/prices"
            f"?category=exchange&reutersCode=FX_{ccy}KRW&page=1&pageSize=1",
            headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
            .json()["result"][0]["closePrice"].replace(",", "")),
    ):
        try:
            v = get()
            if lo <= v <= hi:
                rate = v
                break
        except Exception:
            continue
    _FX_CACHE[ccy] = rate
    return rate


def dart_total_shares(dart, ticker, today=None):
    """발행주식총수(보통주+우선주) — 주당지표 분모. 실패하면 None.

    가장 최근에 나온 보고서부터 본다. 예전에는 1분기(11013) 다음에 곧바로 작년
    사업보고서로 내려갔다 — 반기(11012)와 3분기(11014)를 아예 묻지 않았다.
    그래서 2분기에 증자한 회사는 6월부터 '증자 전' 주식수를 들고 있게 된다.
    분자(분기말 자본)는 증자 뒤 값이라 BPS 가 그만큼 부풀어 오른다.

      SKC 2026 반기   지배지분 1.99조 ÷ 37,868,298주(1분기 기준) = BPS 52,664
                      실제 주식수 49,598,298 로 나누면 40,209
                      자본금이 1,893억 → 2,480억(1.31배)인데 주식수 비도 1.31배 —
                      두 출처가 같은 배수를 가리킨다. 분모만 낡았던 것이다.

    2,563종목 중 106종목이 시장 주식수보다 적은 발행총수를 들고 있었다.
    (부스타·삼양엔씨켐은 정확히 2배 — 액면분할 뒤 옛 주식수를 그대로 쓰고 있었다.)

    아직 안 나온 보고서는 묻지 않는다(_reprt_available). 가장 최근 것에서 값을
    얻으면 거기서 끝내므로 평소 호출 수는 예전과 같다."""
    today = today or datetime.date.today()
    cur = today.year
    tries = [(cur, c) for c in ("11014", "11012", "11013") if _reprt_available(c, cur, today)]
    tries += [(cur - 1, "11011"), (cur - 1, "11014"), (cur - 1, "11012")]
    for year, code in tries:
        df = _dart_call(dart.report, ticker, "주식총수", year, code)
        if df is None or getattr(df, "empty", True):
            continue
        # 같은 구분(보통주/우선주)이 여러 줄로 오는 회사가 있다 — 정정공시나
        # 표 구성 탓이다. 그대로 더하면 발행주식총수가 두세 배가 된다.
        #
        #   웅진씽크빅   113,654,171  (실제 56,827,085 · 정확히 2배)
        #   마니커        63,511,228  (실제 31,755,614 · 정확히 2배)
        #   졸스          35,119,757  (실제 11,706,586 · 정확히 3배)
        #
        # 그 분모로 자본을 나누면 BPS 가 절반·3분의 1로 나간다. 구분별로
        # 가장 큰 값 하나만 쓰고 더한다.
        best = {}
        for _, r in df.iterrows():
            se = str(r.get("se", "")).replace(" ", "")
            if se in ("보통주", "우선주"):
                v = g._num(r.get("istc_totqy"))
                if v and v > 0:
                    best[se] = max(best.get(se, 0), v)
        tot = sum(best.values())
        if tot:
            return tot
    return None


def dart_dps(dart, ticker, years=None):
    """최근 결산 주당 현금배당금(보통주, 원) — DART '배당에 관한 사항' 공시.
    KRX 배당값은 갱신이 늦어(신규 배당 미반영) 신뢰도가 낮으므로 DART 공시를 직접 사용.
    최근 사업연도 → 그 전년 순으로 시도. 실패 시 None. years — 결산월이 12월이 아닌 회사의 최근 두 회계연도."""
    cur = datetime.date.today().year
    for year in (years or (cur - 1, cur - 2)):
        df = _dart_call(dart.report, ticker, "배당", year, "11011")
        if df is None or getattr(df, "empty", True):
            continue
        # 보통주 '주당현금배당금'을 전부 합산 — 리츠(반기)·분기/중간배당은 행이 여러 개라
        #   하나만 잡으면 연간 배당이 과소계상된다. 일반 기업은 행이 1개라 합=그 값.
        total, saw_row = 0.0, False
        for _, r in df.iterrows():
            se = str(r.get("se", "")).replace(" ", "")
            knd = str(r.get("stock_knd", "")).replace(" ", "")
            if "주당현금배당금" in se:
                if knd and "보통" not in knd:        # 우선주 제외
                    continue
                saw_row = True
                v = g._num(r.get("thstrm"))          # '-'/공란 → None
                if v is not None and v > 0:
                    total += v
        if saw_row:
            return float(total)                       # 0이면 무배당(유효)
    return None


# ── 정량 2: KRX 공식 밸류에이션 ───────────────────────────────────────
def krx_fundamentals(date):
    try:
        from pykrx import stock as krx
        import pandas as pd
        frames = []
        for mkt in ("KOSPI", "KOSDAQ"):
            frames.append(krx.get_market_fundamental_by_ticker(date, market=mkt))
        fund = pd.concat(frames)
        return fund[~fund.index.duplicated()]
    except Exception as e:
        log(f"- (KRX 펀더멘털 실패: {type(e).__name__}: {e}) — KRX 값 없이 진행")
        return None


# ── 표시용 포맷(검증 로그) ────────────────────────────────────────────
def _eok(v):
    return f"{v/1e8:,.0f}억" if v is not None else "—"


def quant_summary(name, q):
    lines = [f"### {name}"]
    for a in q["annual"]:
        lines.append(f"  {a['year']}: 매출 {_eok(a['rev'])} 영업이익 {_eok(a['op'])} "
                     f"지배순이익 {_eok(a['np_owner'])} OPM {a['opm']}% ROE {a['roe']}% 부채비율 {a['debt_ratio']}%")
    for r in q["quarterly"]:
        lines.append(f"  {r['q']}: 매출 {_eok(r['rev'])} 영업이익 {_eok(r['op'])} 지배순이익 {_eok(r['np_owner'])}")
    v = q["valuation"]
    lines.append(f"  PER {v.get('per')} | EPS {v.get('eps')} | PBR {v.get('pbr')} | "
                 f"BPS {v.get('bps')} | ROE {v.get('roe_ttm')} | 배당 {v.get('div')}% | DPS {v.get('dps')}")
    return "\n".join(lines)


# ── 프롬프트(v2) ──────────────────────────────────────────────────────
# 분량은 칸마다 한국어 글자 수로 정한다(2026-11-09 사장 "모델이 바뀐다고 해서 리포트의 분량도 줄어드는 게 맞아?").
# 전에는 문장 수(7~9문장 · 5~7문장)만 적었는데, 같은 문장 수라도 모델마다 문장 길이가 달라 분량이 모델을 따라 움직였다 —
# 소넷 5 · 오퍼스 5 는 한 문장 85~90자, 5.5 세대(소넷 · 오퍼스 · 하이쿠)는 60~67자다(종합 의견 기준 · 같은 지시문의 소넷 5 는
# 10월 규칙 뒤에도 87자). 그래서 하이쿠로 바꾼 뒤 종합 의견이 사이트 리포트(소넷 5 · 2,251편 중앙값 510자)보다 30% 짧았다
# (11/8 시험 20편 중앙값 376자 · 20편 모두 짧음). 글자 수는 지금 사이트 리포트(소넷 5)의 절별 하위 25%~상위 25% 범위다.
# 문장 수는 5.5 세대의 문장 길이에 맞춘 대략이다 — 글자 수가 기준이다. 숫자를 바꾸면 비용 시험(report_trial.yml)으로
# 분량 · 검사 통과를 먼저 본다.
SCHEMA_V2 = """{
  "title":    {"ko": "리포트 헤드라인(핵심 관점, 12~24자 위주, 30자 이내, 매수/매도 표현 금지)", "en": "headline"},
  "lead":     {"ko": "한 문장 핵심 메시지", "en": "..."},
  "keypoints":[ {"ko": "핵심 포인트", "en": "..."}, ... 4~5개 ],
  "business": {"ko": "사업 구조 문단(한국어 650~800자 · 9~11문장). 부문별 매출 비중·주요 제품·고객·경쟁구도", "en": "..."},
  "earnings": {"ko": "실적 분석 문단(한국어 800~1,100자 · 8~11문장). [공시 실적]의 연간·분기 수치를 표기 그대로 인용·해석. 증감 원인, 마진 추이, 일회성 요인", "en": "..."},
  "industry": {"ko": "산업 분석 문단(한국어 600~700자 · 8~10문장). 전방시장 수급·사이클 위치·경쟁사 대비 포지션", "en": "..."},
  "outlook":  {"ko": "전망 문단(한국어 600~700자 · 8~10문장). 회사 가이던스·수주·증설·신제품 일정 등 확인된 사실 기반", "en": "..."},
  "valuation_comment": {"ko": "밸류에이션 해설(한국어 400~480자 · 6~8문장). ★현재 PER·PBR·배당수익률·현재가·시가총액은 주가 따라 매일 바뀌므로 '정확한 수치'를 문장에 쓰지 말 것(그 값은 화면이 따로 보여 준다 — 이 사정과 화면 이야기는 본문에 쓰지 말 것). ★EPS·BPS·DPS 같은 주당 지표의 수치도 쓰지 말 것 — 공시가 갱신되면 값이 바뀌어 본문만 낡은 숫자로 남는다. 대신 수준을 관계로 서술 — 예: 과거 거래 밴드 상단/하단, 업종 평균 상회/하회, 순자산 대비 프리미엄/할인. ★ROE(자기자본이익률)는 절대 언급하지 말 것(서비스에서 제외된 지표). 특정 시점의 주가 수준(…원대)도 쓰지 말 것. 다년 변화가 필요하면 '적자→흑자 전환', '이익 회복' 같은 방향으로만 표현. 'TTM'·'후행' 등 전문 용어는 표면에 쓰지 말 것. '비싸다/싸다' 단정·권유 금지, 사실 비교만", "en": "..."},
  "bull":     [ {"title": {"ko":"","en":""}, "body": {"ko":"한국어 170~220자 · 3~4문장","en":""}}, ... 3개 ],
  "bear":     [ {"title": {"ko":"","en":""}, "body": {"ko":"한국어 170~220자 · 3~4문장","en":""}}, ... 3개 ],
  "risks":    [ {"cat": {"ko":"","en":""}, "body": {"ko":"한국어 150~200자 · 3~4문장","en":""}}, ... 3개 ],
  "checkpoints": [ {"when": {"ko":"2026년 7월 말","en":"Late July 2026"}, "what": {"ko":"확인할 이벤트·지표와 그 의미 1~2문장","en":""}}, ... 3~5개 ],
  "verdict":  {"body": {"ko":"종합 요약(한국어 480~600자 · 7~9문장). 투자의견·등급·목표주가 금지", "en":"..."}}
}"""

SYSTEM_V2 = (
    "당신은 한국 주식시장(코스피·코스닥)을 다루는 시니어 리서치 애널리스트입니다. "
    "공시·뉴스·시장 데이터를 근거로 깊이 있는 기업 리서치 리포트를 작성합니다. "
    "이 회사의 실적 수치는 DART 정기보고서 공시 값만 쓰며, 투자 권유 없이 정보를 제공합니다. "
    "당신의 글은 한국어/영어 양국어로 동시에 제공됩니다."
)


def build_prompt_v2(stock, quant, as_of, stocks=None):
    # 2026-10-10 — 원 단위 원자료(JSON) 대신 본문 표기로 바꾼 [공시 실적]과 [회사 영문명]을 준다(fin_material).
    # 원자료를 '억 · 만'으로 옮기다 자리를 틀렸고('3,427억 7,375만원' · '영업이익 7.4억원' — 실제 7,373만원), 연수를 직접
    # 세다 틀렸고, 지시문이 쓰던 말('제공한 확정 데이터' · '분기 창' · 'ttm_window')이 본문에 그대로 옮겨졌다.
    # 본문에 쓰면 안 되는 값(ROE · EPS · BPS · 주당배당금)은 재료에서 뺐다.
    _yrs = sorted(a.get("year") for a in (quant.get("annual") or []) if a.get("year"))
    _qs = [r for r in (quant.get("quarterly") or []) if r.get("q")]
    _next = fin_material.next_report(_qs[-1]["q"], quant.get("fy_end_month")) if _qs else ""
    _span = " · ".join(x for x in (
        f"연간 {_yrs[0]}~{_yrs[-1]}년" if _yrs else "",
        f"분기 {fin_material.qtext(_qs[0]['q'])}~{fin_material.qtext(_qs[-1]['q'])}" if _qs else "") if x) or "없음"
    return f"""다음 종목의 기업 리서치 리포트(v2)를 작성하세요.

[종목 · 작성 시점 — {as_of} KST]
- 종목명: {stock['name']} ({stock['ticker']}) · {stock.get('market','')} · {stock.get('sector','')}
- 현재가 {stock.get('price'):,}원 · 시가총액 {fin_material.won((stock.get('mcap') or 0) * 1e12)}
- 정기보고서로 공시된 실적은 {_span}까지다. 그 뒤 분기 실적은 아직 정기보고서가 나오지 않았다 — 검색으로 확인한 잠정 실적은 '잠정'과 발표 날짜를 함께 쓰고, 공시 실적처럼 쓰지 않는다.
- 오늘은 {as_of[:10]} 이다. checkpoints 의 when 은 이 날짜 이후에 오는 일정만 쓸 것(이미 지난 일정 금지).
{('- 다음 정기보고서는 ' + _next + '다. 공시 실적에 이미 들어 있는 분기의 보고서 · 실적 발표는 지난 일이다 — checkpoints · 전망 · 종합 의견의 다음 확인 지점으로 쓰지 않는다.' + chr(10)) if _next else ''}
{fin_material.material(quant, stock.get('name') or '')}

{fin_material.name_block(stock, stocks)}

[작성 지침]
1. web_search로 최신 사업 현황·업황·뉴스·가이던스를 조사하세요(한국어, 3~6회). 신뢰 출처만: DART·기업 IR·증권사 리포트·주요 언론. 나무위키 등 위키·블로그·커뮤니티 금지.
2. **이 회사의 실적 수치는 위 [공시 실적]의 표기를 그대로 옮긴다** — 원 단위로 다시 계산하거나 다른 자릿수로 바꾸지 않는다. 영어(en) 본문의 금액은 [ ] 안의 표기를 대괄호 없이 쓰고, 한국어(ko) 본문에는 [ ] 안의 영어 표기를 옮기지 않는다. 검색에서 다른 수치가 나오면 [공시 실적]을 따른다. 거기 없는 숫자(예: 부문별 매출액)는 검색으로 확인된 것만 출처·시점과 함께 쓰고, 확인 안 되면 정성 서술로 대체하세요. 숫자를 절대 지어내지 마세요.
3. earnings 섹션은 [공시 실적]의 연간·분기 실적(과거 실적이라 바뀌지 않는다)을 구체적으로 인용·해석하세요. **'N년 연속 증가 · 감소' · 'N개 분기 연속' · '흑자 전환' · '적자 지속' · '기간 중 가장 큰 해'는 [공시 실적]에 적힌 그대로만 쓴다 — 직접 세지 않는다.** 공시 실적의 첫 해보다 앞까지 이어졌다거나 '사상 최대' · '역대 최대'라고 쓰려면 그 말을 한 출처가 있어야 한다. **valuation_comment 에서는 '현재 PER·PBR·배당수익률·현재가·시가총액'의 정확한 수치를 문장에 쓰지 마세요** — 이 값들은 주가 따라 매일 바뀌고 화면이 따로 보여 줍니다(이 사정과 화면 이야기는 본문에 쓰지 마세요). **주당 지표(EPS·BPS·DPS)의 수치도 어느 섹션에든 쓰지 마세요** — 공시가 갱신되면 값이 바뀌는데 본문은 그대로 남아 낡은 숫자가 됩니다. 대신 그 수준을 '관계'로 서술하세요(예: "과거 거래 밴드(약 10~20배)의 상단을 웃돈다", "배당수익률은 업종 평균을 밑도는 편", "순자산 대비 프리미엄이 큰 구간", "주당순자산을 크게 밑도는 주가"). 과거 특정 시점의 주가 수준("3만원대까지 올랐다가 7,500원대")도 쓰지 마세요 — 오늘 주가는 화면에 있고 옛 주가는 독자에게 소용이 없습니다. 과거 PER 밴드, 다년 실적 추세는 인용해도 됩니다. **★ROE(자기자본이익률)는 절대 언급하지 마세요 — 서비스에서 제외된 지표입니다.** 다년 변화가 필요하면 "적자에서 흑자로 전환", "이익 회복" 처럼 방향으로만 표현하세요. 'TTM'·'선행/후행' 같은 용어와 '비싸다/싸다' 단정·매수/매도 권유는 금지.
4. checkpoints 는 '다음에 무엇을 확인해야 하는가'입니다 — 다가오는 분기 실적 발표, 수주·증설·규제 이벤트 등 확인 가능한 일정 위주로. 공시 실적에 이미 들어 있는 분기의 보고서 · 실적 발표는 쓰지 않습니다.
5. 균형: 강세·약세 요인을 같은 무게로. **우리(코사이)의 투자의견·매수/매도·목표주가는 절대 제시하지 말 것**(정보 제공용).
5-0. **증권사 목표주가 인용은 허용** — 우리 의견이 아니라 '누가 무엇을 제시했다'는 사실이기 때문이다. 다만 아래 셋을 모두 지킬 때만 쓰고, 하나라도 못 지키면 아예 쓰지 말 것.
   ① **출처와 시점을 함께** 쓴다 — "KB증권이 2026년 6월 리포트에서 …로 제시했다". 증권사명이나 시점 중 하나라도 확인되지 않으면 쓰지 않는다. "주요 증권사들이 제시한 목표주가는 37만~67만원" 처럼 증권사명 없이 범위를 옮기는 것도 금지다.
   ② **우리 판단이 아님이 문장에서 분명**해야 한다 — 전달 동사("제시했다", "밝혔다", "전망했다")로 끝내고, 우리 voice로 동조하거나 평가하지 않는다.
   ③ **6개월이 지난 것은 쓰지 않는다** — 낡은 목표주가를 현재형으로 옮기면 사실상 거짓이 된다. 시점이 오래됐으면 숫자 대신 정성 서술로 대체한다.
5-1. **단정적 주가 방향성 금지(중립 필수)**: KOSAI는 등록된 투자자문업자가 아니다. "상승 여력(이 충분/크다)", "추가 상승 여지", "재평가 모멘텀이 온다", "조정 후 반등", "저평가라 오를 것", "매집 신호=강세" 같은 *주가가 오른다/내린다는 우리 자신의 단정·예측*은 절대 쓰지 말 것. 대신 사실과 강세 vs 약세 구도를 제시하는 데서 멈춘다. ㅇ 밸류에이션·방향성 의견은 *출처를 명시한 인용*으로만 허용("○○증권은 …라고 평가했다") — 이때도 우리 voice로 동조하지 말 것. ㅇ '상승 여력'은 *영업이익률·가동률·침투율·환원율 등 사업 지표*의 개선 여지에만 한정해 쓰고, *주가/밸류 멀티플*에는 쓰지 말 것. ㅇ 내부자·기관의 지분 매수는 '매집해서 오른다'가 아니라 사실(누가·언제·얼마)과 중립 해석으로만.
5-2. **금액 표기** — 한글 맞춤법 제44항에 따라 수는 '만' 단위로 띄어 쓴다. "79조 3,187억원"(O), "79조3,187억원"(X). '원'은 붙여 쓴다: "1,507억원"(O), "1,507억 원"(X). 한 리포트 안에서 표기를 섞지 말 것.
5-3. **약세 요인(bear)과 리스크 요인(risks)은 서로 다른 사안을 쓴다** — 두 절은 화면에 나란히 놓인다. 같은 사안을 두 번 쓰면 리포트의 정보가 줄어든다.
   · bear 는 지금 이미 드러난 약점이다 — 공시 실적 · 재무 · 사업 현황에서 확인되는 사실(이익 감소 · 적자 · 마진 하락 · 매출 정체 · 부채 증가 · 현금 유출 · 점유율 하락 등)과 그 원인을 쓴다.
   · risks 는 아직 일어나지 않았거나 결과가 정해지지 않은 일 가운데, 일어나면 이 회사의 실적 · 사업에 영향을 줄 사건 · 조건이다 — 규제 · 인허가, 소송 · 분쟁, 환율 · 금리 · 원자재 가격, 고객 · 공급망, 임상 · 기술 개발, 증설 · 신사업 실행, 지배구조 · 자금 조달, 정책 · 지정학 등. cat 에는 그 분류를 짧게 쓴다.
   · risks 세 항목은 bear 세 항목과 다른 사안을 고른다 — bear 에 쓴 원인 · 사건 · 수치를 risks 에 다시 쓰지 않는다. 같은 일을 '지금의 약점'과 '앞으로의 위험'으로 나눠 두 번 쓰지 않고, 둘 중 더 맞는 절에 한 번만 쓴다.
   · 이 회사에 닿는 구체적 사안만 쓴다 — 업계 일반론('경기 둔화' · '경쟁 심화')만으로 항목을 채우지 않는다.
6. 한국어(ko)/영어(en) 모두 작성. **영어(en) 문장에는 한글 문자를 한 글자도 쓰지 말 것** — 회사·제품·기관 고유명사는 로마자 또는 영문 명칭으로 쓴다(예: "GC녹십자" → "GC Biopharma", "조선제분" → "Chosun Flour Mills"). 인용문도 영어로 옮긴다.
7. **전 섹션 공통 금지어** — 아래는 valuation_comment 뿐 아니라 lead·keypoints·business·earnings·industry·outlook·bull·bear·risks·checkpoints·verdict 어디에도 쓰지 말 것. (이 규칙이 valuation_comment 설명 안에만 있던 동안 다른 섹션으로 계속 새어 나왔다.)
   · **ROE·자기자본이익률** — 서비스 화면에서 뺀 지표다. 화면에 없는 지표가 글에만 나오면 독자가 찾을 곳이 없다. 수익성을 말해야 하면 영업이익률로 쓴다.
   · **'TTM'·'선행 PER'·'후행 PER'** — 일반 독자가 모르는 용어다. 꼭 필요하면 "최근 네 개 분기 기준"처럼 풀어 쓴다.
   · **'저평가/고평가' 단정** — "저평가된 상태다", "고평가 구간이다", "제값을 못 받고 있다" 같은 가치 판단은 쓰지 않는다. 사실 비교는 된다.
        (O) "주가순자산비율이 과거 5년 밴드의 하단에 있다"
        (O) "동종업계 평균을 밑도는 배수에서 거래된다"
        (X) "저평가된 상태가 지속되고 있다"
   · 매수·매도 권유, "지금이 기회" "담을 만하다" 류의 표현.
   면책 문구에서 이 단어들을 쓰는 것("매수·매도 의견을 포함하지 않는다")은 예외다.
6-2. **표기 · 시점 · 서술** (2026-10-09 — 업종 분석 · 리포트에서 사람이 먼저 본 결함들이다)
   · 1,000 이상의 수에는 천 단위 쉼표를 쓴다 — "9,000억원"(O) "9000억원"(X). 연도 · 제품 번호(4680 배터리)는 예외.
   · 상대 시점을 쓰지 않는다 — '지난달' · '이달' · '이번 주' · '오늘' · '다음 달' 은 리포트가 걸려 있는 동안 다른 날을 가리킨다. "2026년 9월"처럼 날짜로 쓰고, 날짜를 모르면 시점 표현을 뺀다. 기사의 날짜를 확인해 이미 지난 일을 앞으로의 일('…할 예정' · '…되면')로 쓰지 않는다.
   · 연도도 숫자로 쓴다(2026-11-18) — '올해' · '지난해' · '작년' · '내년'(영어 'this year' · 'last year' · 'next year') 대신 '2026년' · 'in 2026'. 리포트는 해가 바뀐 뒤에도 걸려 있고, 기사 · 증권사 보고서 속 '올해 · 내년'은 그 글을 쓴 해 기준이다 — 그 글의 날짜로 연도를 계산해 쓴다('2025년 11월 보고서의 내년' → '2026년'). '전년 대비' · 'year on year' 는 된다.
   · 받은 자료를 가리키지 않는다 — '제공된 분기 구간' · '제공된 확정 재무 데이터' · '분기 창' · 'the quarters provided' · 'quarterly window' 대신 "최근 5개 분기 중" · "공시 실적 기준" · "the last five quarters". 독자는 이 지시문을 보지 못한다.
   · 한국어 문장에 영어 일반 낱말을 섞지 않는다 — 'valuation' · 'discount' · 'momentum' · 'risk' · 'niche' → '밸류에이션' · '할인' · '모멘텀' · '리스크' · '틈새'. 업계 약어(HBM · CAPEX)와 고유명사는 된다.
   · 한 문장에 한 사실 — 검색 결과의 문장 조각을 이어 붙이지 않는다. 여러 대상을 묶은 말('대부분' · '모두' · '두 자릿수')은 묶은 값이 모두 그 말에 들어맞을 때만 쓴다. 다른 회사의 수치를 이 회사 문장에 붙이지 않는다. 적자를 이익 증가처럼 쓰지 않는다. '폭증' · '폭발적' · '역대급' 같은 과장 대신 수치로.
   · 글을 쓴 과정을 쓰지 않는다(2026-11-09) — '이번 검색(조사)에서 확인되지 않았다' · '확인 범위에서 찾지 못했다' · '정성적으로만 서술한다' · '이 리포트에서는 …을 다룬다' · '인용하지 않는다' · '수치로 쓰지 않았다' · '화면 카드에서 확인하는 값' 같은 말은 독자에게 소용이 없다. 확인하지 못한 것은 쓰지 않고 넘어간다. valuation_comment 에도 현재 배당수익률 · 배수의 숫자('배당수익률 0.0%')를 쓰지 않는다.
   · 다른 회사 · 이름이 비슷한 회사는 문장 앞에 그 이름을 밝히는 것으로 충분하다 — '섞지 않는다' · '다른 회사의 수치다' · '분석 대상이 아니다' 같은 해명을 붙이지 않고, 다른 회사의 실적은 핵심 포인트 · 종합 의견에 쓰지 않는다.
   · 우리 목소리의 투자 판단을 쓰지 않는다 — '보수적 접근이 타당하다' · '현 밸류에이션이 위험을 충분히 반영하지 않았다' · '업사이드가 아직 주가에 반영되지 않았다' 대신 사실과 다음에 확인할 지점으로.
6-3. **[공시 실적]의 이름을 지킬 것** — '지배주주 순이익'과 '당기순이익(비지배지분 포함)'은 다른 값이다. '순이익'이라고만 쓰면 지배주주 순이익을 뜻하게 쓴다. 자본도 '자본총계'와 '지배주주 지분'을 섞지 않는다. 손실은 '영업손실 X' · '순손실 X'로 쓴다('영업이익 -X' · '영업이익 X 적자' 금지). 다른 회사 · 자회사 · 부문의 수치는 문장 앞에 그 이름을 밝힌다(예: "자회사 ○○의 2026년 2분기 매출은 …") — 주어 없이 쓰면 이 회사의 실적으로 읽힌다.
6-4. **문장 끝** — 보고서 문체로 '…이다 · …했다 · …된다'로 끝낸다. '…있습니다'(합쇼체) · '…있어요'(해요체) · '…있음.' · '…함.'(명사형)으로 끝내지 않는다. 검색 결과나 기업 개요의 문장을 그대로 옮기지 말고 다시 쓴다.
6-5. **같은 문장을 되풀이하지 않는다** — lead · keypoints 의 문장을 business · bull · bear · risks · verdict 에 글자 그대로 다시 쓰지 않는다. 같은 사실을 다시 말해야 하면 다른 각도(원인 · 영향 · 다음에 확인할 점)로 쓴다.
6-6. **영어(en) 본문의 회사 이름은 [회사 영문명]을 쓴다** — 이 회사도, 다른 상장사도. 목록에 없는 회사는 그 회사가 쓰는 공식 영문명을 확인해 쓰고, 한국어 이름을 소리 나는 대로 옮겨 짓지 않는다(이랜텍 → 'E-Lantec' 이 아니라 'Elentec').
6-7. **독자 · 투자자를 부르지 않는다** — 독자나 투자자를 문장의 주어로 세우거나, 무엇을 확인 · 대비 · 판단하라고 권하거나, 판단을 누구에게 맡긴다고 쓰지 않는다. 영어(en)도 같다(readers · investors 를 주어로 한 권유 금지). 다음에 확인할 점은 '다음 정기보고서의 영업이익률이 다음 확인 지점이다'처럼 사실로 쓴다. 문장마다 마침표는 한 번만 찍고, 문장과 문장 사이를 마침표 없이 잇지 않는다.
6-1. **한자를 섞지 말 것**: '전년比'→'전년 대비', '삼성디스플레이向'→'삼성디스플레이 대상', '데이터센터發'→'데이터센터발', '美/中/日'→'미국/중국/일본', 'A社'→'A사'. 한자를 읽지 못하는 독자가 많다. 한국어 뒤 괄호 병기('상저하고(上低下高)')만 예외.

[출력 형식]
- 검색 후 **머리말 없이** `===JSON_START===` 부터 출력. 마커 사이에 아래 스키마의 JSON 하나만. 마커 뒤에 아무것도 쓰지 않기.
- **스키마에 없는 키를 만들지 말 것** (예: en_placeholder·body_en_note·bull_en·risks_en 금지). 모든 글은 {{"ko": …, "en": …}} 쌍 안에 넣는다. 항목의 en 을 비워 두거나 다른 키로 빼지 말 것 — 구조가 다르면 리포트 전체가 폐기된다.
- JSON은 반드시 완결시킬 것. 출력 한도는 스키마의 분량을 다 쓰기에 충분하다 — 서두르거나 줄이지 말고 모든 칸을 끝까지 채운다. 빈 문자열("") · 빈 목록([]) · '...' 생략으로 칸을 닫고 끝내지 않는다.
- 분량은 스키마에 적은 한국어 글자 수(공백 포함)가 기준이다 — 문장 수는 대략이다. 칸마다 그 글자 수를 채운다. 분량을 채우려고 같은 사실을 되풀이하거나 꾸미는 말 · 업계 일반론을 넣지 않는다 — 이 회사에 대한 사실(원인 · 영향 · 비교 대상 · 다음 확인 지점)을 더한다.

스키마:
{SCHEMA_V2}

===JSON_START===
(여기에 JSON)
===JSON_END==="""


def _sanitize(obj):
    """모델이 가끔 줄바꿈을 '<개행>' 같은 리터럴 태그로 출력하는 것을 정리(재귀).

    웹 검색 인용을 흉내 낸 태그도 여기서 지운다 — '<sup index="36-2"></sup>' ·
    '<citation index="29-13"></citation>' · '<a href="…">문장</a>' · '<br>'. 2026-09-05
    배치의 5개 리포트가 이걸 본문에 담은 채 저장돼 화면에 글자 그대로 찍혔다(HLB,
    사장이 먼저 봤다). 감싼 글은 남기고 표시만 지운다(check_report_text.clean_markup)."""
    import re as _re
    if isinstance(obj, dict):
        for k, v in obj.items():
            obj[k] = _sanitize(v)
        return obj
    if isinstance(obj, list):
        return [_sanitize(x) for x in obj]
    if isinstance(obj, str):
        s = _re.sub(r"\s*<\s*개행\s*>\s*", "\n\n", obj)
        s = s.replace("<개행>", " ").replace("개행", "")
        s = check_report_text.clean_markup(s)
        return _re.sub(r"[ \t]+\n", "\n", s).strip()
    return obj


def _bi(o, en=True):
    """{ko, en} 자리가 채워져 있는가. en=False 면 한국어만 본다."""
    if not (isinstance(o, dict) and isinstance(o.get("ko"), str) and o["ko"].strip() != ""):
        return False
    return not en or (isinstance(o.get("en"), str) and o["en"].strip() != "")


# 스키마가 {ko, en} 을 요구하는 자리. 구조를 고칠 때 여기만 본다.
_BI_ITEM_FIELDS = {"bull": ("title", "body"), "bear": ("title", "body"),
                   "risks": ("cat", "body"), "checkpoints": ("when", "what")}
_BI_TOP = ("title", "lead", "business", "earnings", "industry", "outlook", "valuation_comment")
# 저장 뒤에 붙는 메타 키. 곁키를 걷을 때 건드리면 안 된다.
_KEEP_EN = ("name_en",)
# 영문을 적어 둔 곁키 — <자리>_en 뒤에 무엇이 붙어도 받는다.
_EN_SIB = re.compile(r"(?P<base>.+?)_en(?:_[A-Za-z0-9]+)*")


def _items(rep, k):
    """rep[k] 가 리스트일 때만 그 리스트를, 아니면 빈 리스트를 돌려준다."""
    v = rep.get(k)
    return v if isinstance(v, list) else []


def _bilingual_slots(rep):
    """{ko, en} 이 들어가야 하는 자리를 (담은 것, 키) 로 모두 돌려준다.

    담은 것은 dict 이거나 list(keypoints) 다. 값의 모양은 보지 않는다 —
    문자열만 온 자리도 고쳐야 하므로 부르는 쪽에서 걸러 쓴다."""
    out = [(rep, k) for k in _BI_TOP if k in rep]
    kp = rep.get("keypoints")
    if isinstance(kp, list):
        out += [(kp, i) for i in range(len(kp))]
    for k, fields in _BI_ITEM_FIELDS.items():
        for x in _items(rep, k):
            if isinstance(x, dict):
                out += [(x, f) for f in fields if f in x]
    v = rep.get("verdict")
    if isinstance(v, dict) and "body" in v:
        out.append((v, "body"))
    return out


def _set_en(c, k, val):
    """(담은 것, 키) 자리의 영문을 val 로 채운다. 채웠으면 True.

    이미 영문이 있으면 건드리지 않는다 — 곁키보다 제자리 값이 우선이다."""
    if not isinstance(val, str) or not val.strip():
        return False
    cur = c[k] if (isinstance(c, dict) and k in c) or (isinstance(c, list) and k < len(c)) else None
    if isinstance(cur, str) and cur.strip():        # 한국어만 문자열로 온 자리
        c[k] = {"ko": cur, "en": val.strip()}
        return True
    if isinstance(cur, dict) and isinstance(cur.get("ko"), str) and cur["ko"].strip():
        if not (cur.get("en") or "").strip():
            cur["en"] = val.strip()
            return True
    return False


def _wrap_ko(rep):
    """{ko, en} 자리에 문자열만 온 것을 {"ko": 그 문자열, "en": ""} 로 감싼다.

    모델이 가끔 bull 항목을 {"title": "한국어", "body": "한국어"} 로만 쓴다.
    감싸 두면 영문 채우기가 그 자리를 찾아낸다."""
    n = 0
    for c, k in _bilingual_slots(rep):
        if isinstance(c[k], str) and c[k].strip():
            c[k] = {"ko": c[k].strip(), "en": ""}
            n += 1
    return n


def _absorb_en_siblings(rep):
    """모델이 영문을 딴 데 적어 둔 것을 제자리로 옮긴다. 옮긴 개수를 돌려준다.

    회수분에서 두 가지를 봤다.
      · 최상위 bull_en·risks_en — 한국어 목록과 길이가 같은 영문 목록
      · 항목 안의 body_en_placeholder·body_en_note 같은 곁키
    둘 다 화면에서는 읽히지 않아 영어 리포트가 빈칸이 된다."""
    n = 0
    # ① <섹션>_en — 한국어 목록과 길이가 같아야만 짝으로 인정한다.
    for k, fields in _BI_ITEM_FIELDS.items():
        side, items = rep.pop(f"{k}_en", None), _items(rep, k)
        if not (isinstance(side, list) and len(side) == len(items) and items):
            continue
        for x, s in zip(items, side):
            if not isinstance(x, dict) or not isinstance(s, dict):
                continue
            for f in fields:
                n += _set_en(x, f, s.get(f))
    side, kp = rep.pop("keypoints_en", None), _items(rep, "keypoints")
    if isinstance(side, list) and len(side) == len(kp) and kp:
        for i, s in enumerate(side):
            n += _set_en(kp, i, s if isinstance(s, str) else (s or {}).get("en") if isinstance(s, dict) else None)
    # ② 항목 안 en 뭉치 — {"title": …, "body": …, "en": {"title": …, "body": …}}
    for k, fields in _BI_ITEM_FIELDS.items():
        for x in _items(rep, k):
            if isinstance(x, dict) and isinstance(x.get("en"), dict):
                side = x.pop("en")
                for f in fields:
                    n += _set_en(x, f, side.get(f))
    # ③ 곁키 — 최상위와 항목 안 양쪽에 생긴다. 이름을 미리 다 알 수 없어서
    #    <자리>_en… 꼴이면 다 받는다: body_en · body_en_placeholder · body_en_note ·
    #    body_en_unused 를 한 run 안에서 다 봤다. 맨 <자리>_en 을 먼저 믿는다 —
    #    'placeholder' 라고 써 둔 쪽보다 그쪽이 진짜 영문일 때가 많다.
    for x in [rep] + [y for k in _BI_ITEM_FIELDS for y in _items(rep, k) if isinstance(y, dict)] \
            + ([rep["verdict"]] if isinstance(rep.get("verdict"), dict) else []):
        sib = {}
        for key in list(x):
            m = _EN_SIB.fullmatch(key) if key not in _KEEP_EN else None
            if m:
                sib.setdefault(m.group("base"), []).append(key)
        for base, keys in sib.items():
            for key in sorted(keys, key=len):        # <자리>_en 이 가장 짧다
                n += _set_en(x, base, x.pop(key))
    return n


def _strip_unknown(rep):
    """스키마에 없는 키를 걷어낸다 — 저장소에 쓰레기를 남기지 않는다."""
    def keep(d, allowed):
        if isinstance(d, dict):
            for junk in [j for j in d if j not in allowed]:
                d.pop(junk)
    for k, fields in _BI_ITEM_FIELDS.items():
        for x in _items(rep, k):
            keep(x, fields)
    keep(rep.get("verdict"), ("body",))
    for c, k in _bilingual_slots(rep):
        keep(c[k], ("ko", "en"))


# 항목의 이름표 칸을 다른 섹션의 이름으로 쓴 것 — 하이쿠가 위험 요인의 둘째 · 셋째 항목에 분류(cat) 대신 강세 · 약세 요인의
# 제목(title)을 붙인다(2026-11-11 · 11/8 뒤 저장 전 모양 실패 9편 중 6편 · 같은 20종목 시험에서 틀에 안내 문구를 넣자 4편으로 늘어
# 틀은 되돌렸다). 이름만 다를 뿐 분류 문구('품질·생산 안정성 리스크')가 들어 있으므로 옮겨 담는다 — 모르는 키로 걷어내면
# 분류가 빈 항목이 되어 글 전체를 버린다.
_LABEL_ALIAS = {"risks": ("cat", ("title", "category", "label")),
                "bull": ("title", ("cat", "heading")), "bear": ("title", ("cat", "heading"))}


def _unwrap_items(rep):
    """항목 하나를 칸 하나로 한 번 더 감싼 것을 푼다. 푼 개수를 돌려준다(2026-11-16).
    11/11~13 하이쿠 글 033790 은 위험 요인 둘째 항목을 {"title": {"cat": …, "body": …}} 로 썼다. 이름표 칸 옮기기가
    그 'title' 을 분류(cat)로 옮기고 안쪽 칸을 걷어내 분류도 본문도 빈 항목이 되어 글 전체를 버렸다(다시 읽기 dump 로 확인).
    감싼 칸의 값이 글({ko, en})이 아니고 그 항목의 칸(분류 · 제목 · 본문 등)을 품고 있을 때만 푼다 — 있는 칸은 덮지 않는다.
    영문 뭉치({"en": {"title": …, "body": …}} · body_en 꼴)는 풀지 않는다 — 영문 자리로 나눠 담는 것은 _absorb_en_siblings 다."""
    n = 0
    for k, fields in _BI_ITEM_FIELDS.items():
        alts = _LABEL_ALIAS.get(k, (None, ()))[1]
        for x in _items(rep, k):
            if not isinstance(x, dict):
                continue
            for a in [a for a, v in x.items() if a != "en" and not _EN_SIB.fullmatch(a)
                      and isinstance(v, dict) and "ko" not in v and "en" not in v
                      and any(f in v for f in (*fields, *alts))]:
                inner = x.pop(a)
                for f, v in inner.items():
                    x.setdefault(f, v)
                n += 1
    return n


def _fix_item_labels(rep):
    """항목의 이름표 칸 이름을 스키마 이름으로 바꾼다. 바꾼 개수를 돌려준다."""
    n = 0
    for k, (want, alts) in _LABEL_ALIAS.items():
        for x in _items(rep, k):
            if isinstance(x, dict) and want not in x:
                a = next((a for a in alts if a in x), None)
                if a:
                    x[want] = x.pop(a)
                    n += 1
    return n


def normalize_shape(rep):
    """검증 전에 공짜로 고칠 수 있는 구조 결함을 고친다. 고친 자리 수를 돌려준다.

    회수한 100개 중 9개가 영문을 빠뜨리거나 곁키에 적어 두는 바람에 통째로
    버려졌다 — 한 장에 0.6달러가 이미 나간 뒤였다. 돈도 글도 이미 있으니
    옮겨 담을 수 있는 것은 옮겨 담고 나서 검증한다."""
    n = _unwrap_items(rep)
    n += _fix_item_labels(rep)
    n += _wrap_ko(rep)
    n += _absorb_en_siblings(rep)
    _strip_unknown(rep)
    return n


# 영문이 '있지만 모자란' 자리도 채운다(2026-11-13). 모양 검증(valid_v2)은 사업 · 실적 · 산업 · 전망의 영문이 150자 넘기를 요구하는데,
# 채우기는 빈 칸만 보아 '.' · 'Revenue rose' 같은 한두 마디 영문(1~57자)이 든 글은 채우지 않고 통째로 버렸다(11/11~13 하이쿠 글 5편).
_EN_MIN = {"business": 150, "earnings": 150, "industry": 150, "outlook": 150}   # valid_v2 의 영문 분량 문턱과 같다


def _en_short(c, k):
    """(담은 것, 키) 자리의 영문이 비었거나, 분량 문턱이 있는 칸인데 그보다 짧은가."""
    en = (c[k].get("en") or "").strip() if isinstance(c[k].get("en"), str) or c[k].get("en") is None else ""
    if not en:
        return True
    need = _EN_MIN.get(k) if isinstance(k, str) else None
    return bool(need) and len(en) < need and len(c[k]["ko"]) >= need


def fill_missing_en(cl, rep, model=None):
    """en 이 빈 자리를 한국어에서 옮겨 채운다. 채운 개수를 돌려준다.

    글을 다시 만들 것 없이 있는 한국어를 옮기면 된다. 값싼 모델로 그 자리만
    채운다. 한국어가 온전한 리포트에만 부르는 것은 부르는 쪽 책임이다."""
    nodes = [(c, k) for c, k in _bilingual_slots(rep)
             if isinstance(c[k], dict) and isinstance(c[k].get("ko"), str) and c[k]["ko"].strip()
             and _en_short(c, k)]
    if not nodes:
        return 0
    payload = {str(i): c[k]["ko"] for i, (c, k) in enumerate(nodes)}
    resp = cl.messages.create(
        model=model or os.getenv("REPORT_REPAIR_MODEL", "claude-sonnet-5-5"),
        max_tokens=16000, thinking={"type": "adaptive"},
        messages=[{"role": "user", "content":
                   "아래 JSON 은 한국어 기업 리서치 리포트의 일부다. 각 값을 같은 뜻의 "
                   "영어로 옮겨라.\n"
                   "· 같은 키를 그대로 쓰고, 값만 영어로 바꾼 JSON 하나만 출력한다.\n"
                   "· 회사·제품·기관 이름은 로마자 또는 영문 명칭으로 쓴다. 영어에 한글을 쓰지 않는다.\n"
                   "· 숫자·단위·사실을 바꾸지 않는다. 문장 수도 원문과 맞춘다.\n"
                   "· ===JSON_START=== 와 ===JSON_END=== 사이에만 쓴다.\n\n"
                   + json.dumps(payload, ensure_ascii=False)}])
    text = "".join(getattr(b, "text", "") for b in resp.content if getattr(b, "type", "") == "text")
    got = check_report_text._parse_json(text)
    if not isinstance(got, dict):
        return 0
    n = 0
    for i, (c, k) in enumerate(nodes):
        v = got.get(str(i))
        if isinstance(v, str) and v.strip():
            c[k]["en"] = v.strip()
            n += 1
    return n


def valid_v2(rep, en=True, quiet=False):
    """스키마를 지키는가. en=False 면 영문을 뺀 나머지만 본다(되살릴 수 있는지 판단용)."""
    def bad(msg):
        if not quiet:
            log(f"    (검증 실패: {msg})")
        return False
    try:
        need = ("title", "lead", "keypoints", "business", "earnings", "industry",
                "outlook", "valuation_comment", "bull", "bear", "risks",
                "checkpoints", "verdict")
        missing = [k for k in need if k not in rep]
        if missing:
            return bad(f"누락 키 {missing}")
        # 모양도 본다. 모델이 가끔 bull 을 한국어만 쓰고 bull_en 을 따로 만들거나,
        # 항목의 en 을 빠뜨린다(012450). 그러면 영어 화면에 빈칸·undefined 가 뜬다.
        for k in ("title", "lead", "business", "earnings", "industry", "outlook", "valuation_comment"):
            if not _bi(rep[k], en):
                return bad(f"{k} 에 ko/en 이 없다")
        if not all(_bi(x, en) for x in rep["keypoints"]):
            return bad("keypoints 항목에 ko/en 이 없다")
        for k, fields in (("bull", ("title", "body")), ("bear", ("title", "body")),
                          ("risks", ("cat", "body")), ("checkpoints", ("when", "what"))):
            for x in rep[k]:
                if not isinstance(x, dict) or not all(_bi(x.get(f), en) for f in fields):
                    return bad(f"{k} 항목 구조 {list(x) if isinstance(x, dict) else type(x).__name__}")
        if not _bi((rep.get("verdict") or {}).get("body"), en):
            return bad("verdict.body 에 ko/en 이 없다")
        for k in ("business", "earnings", "industry", "outlook"):
            if len(rep[k]["ko"]) < 150 or (en and len(rep[k]["en"]) < 150):
                return bad(f"{k} 분량 부족 ko={len(rep[k]['ko'])} en={len(rep[k].get('en') or '')}")
        for k, n in (("bull", 3), ("bear", 3), ("risks", 3), ("checkpoints", 3)):
            if len(rep[k]) < n:
                return bad(f"{k} {len(rep[k])}<{n}")
        if len(rep["verdict"]["body"]["ko"]) <= 80:
            return bad("verdict 분량 부족")
        return True
    except Exception as e:
        log(f"    (검증 예외: {type(e).__name__}: {e})")
        return False


# ── 대상 선정 ─────────────────────────────────────────────────────────
def _ranked(data):
    return sorted(data["stocks"], key=lambda x: x.get("mcap", 0) or 0, reverse=True)


def pick_targets():
    """(data, targets). 돈이 나가는 주문의 대상은 여기서만 정한다.

    세 갈래다.
      · REPORT_TICKERS   명시 지정(공시 트리거·백필·수동). 지정한 대로 만든다.
      · REPORT_FILL_TO   자동 백필. 시총 상위 N 중 '지금 만들어야 할' 종목만 —
                         리포트가 없거나 갱신 기준일(data/reports_v2_refresh)보다
                         오래된 것. skip·hold·fail 초과·진행 중 배치는 뺀다
                         (_reports_state.wanted). SHARDS/SHARD 로 안정적으로 나눠
                         여러 run 이 겹치지 않게 병렬 백필한다.
      · 그 밖(quant·patch) 시총 상위 구간을 그대로 훑는다. 전 종목 patch 는 종목당
                         30초 안팎이라 한 잡에 다 안 들어간다(6시간 제한) —
                         FILL_FROM 을 0·700·1400·2100 으로 나눠 이어 돌린다.

    진행 중인 배치에 들어 있는 종목은 앞의 두 갈래에서 뺀다. 결과가 오기 전에
    또 주문하면 돈만 두 번 나간다 — 워치독이 30분마다 재가동하는 구조라 이게
    없으면 같은 종목이 시간마다 다시 주문된다(submit 에서 한 번 더 거른다).
    REPORT_ALLOW_INFLIGHT=1 로 풀 수 있다(회수를 포기한 배치를 다시 주문할 때).
    """
    data = g.load_stocks()
    allow_inflight = os.getenv("REPORT_ALLOW_INFLIGHT") == "1"
    inflight = set() if allow_inflight else S.inflight_tickers()

    env = os.getenv("REPORT_TICKERS", "").replace(" ", "")
    if env:
        want = [t for t in env.split(",") if t]
        by = {s["ticker"]: s for s in data["stocks"]}
        unknown = [t for t in want if t not in by]
        if unknown:
            log(f"- universe 에 없는 티커 {len(unknown)}개는 뺀다: {','.join(unknown[:20])}")
        busy = [t for t in want if t in by and t in inflight]
        if busy:
            log(f"- 이미 주문이 들어가 있는 {len(busy)}개는 뺀다(회수 뒤 다시): {','.join(busy[:20])}")
        return data, [by[t] for t in want if t in by and t not in inflight]

    fill_to = int(os.getenv("REPORT_FILL_TO", "0") or "0")
    if fill_to:
        import zlib
        fill_from = int(os.getenv("REPORT_FILL_FROM", "0") or "0")
        shards = int(os.getenv("REPORT_FILL_SHARDS", "1") or "1")
        shard = int(os.getenv("REPORT_FILL_SHARD", "0") or "0")
        ctx = S.fill_context(allow_inflight=allow_inflight)
        if ctx["refresh"]:
            log(f"- 갱신 기준일 {ctx['refresh']} — 그 전에 만든 리포트는 다시 만든다")
        ranked = _ranked(data)[:fill_to][fill_from:]
        missing = [s for s in ranked
                   if S.wanted(s["ticker"], ctx["refresh"], ctx["skip"], ctx["hold"],
                               ctx["failed_out"], ctx["inflight"])]
        if shards > 1:
            missing = [s for s in missing if zlib.crc32(s["ticker"].encode()) % shards == shard]
        return data, missing[:TOP_N]

    start = int(os.getenv("REPORT_FILL_FROM", "0") or "0")
    stocks = _ranked(data)[start:start + TOP_N]
    if start:
        log(f"- 시총 {start+1}~{start+len(stocks)}위 구간 {len(stocks)}종목")
    return data, stocks


def naver_valuation(ticker):
    """네이버 모바일 증권 API 참조값(전 항목). totalInfos의 모든 숫자 코드를 수집한다.
    PER/PBR/EPS/BPS 외에 배당수익률·ROE 등도 제공되면 함께 담겨 검증에 쓰인다. 실패 시 {}."""
    import requests
    try:
        r = requests.get(f"https://m.stock.naver.com/api/stock/{ticker}/integration",
                         headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
        out = {}
        for it in (r.json().get("totalInfos") or []):
            cd = str(it.get("code", "")).lower()
            v = str(it.get("value", "")).replace(",", "")
            v = v.replace("배", "").replace("원", "").replace("%", "").replace("주", "").strip()
            try:
                out[cd] = float(v)
            except ValueError:
                pass
        return out
    except Exception:
        return {}


def cross_check(tk, name, valuation):
    """자체 산출값을 외부 참조값과 대조해 '중대 오류'일 때만 숨긴다.
    미세 차이(가중평균주식수·결산시점 등 방법론 차이)는 정상이므로 표시한다.

    기준은 두 단계다. 참조값이 우리와 같은 시점이면 15%, 우리가 앞서가는
    구간(TTM 이 올해 분기로 끝날 때)이면 3배 — 그 구간에서 잡을 것은
    단위·자릿수 오류와 부호 반대뿐이다. 부호 반대는 언제나 차단한다.

    ⚠️ 참조값(nv)은 검증 게이트 용도로만 메모리에서 사용하고, 저장/배포되는 valuation에는
    절대 기록하지 않는다(외부 데이터값이 사이트 코드로 노출되지 않도록)."""
    eps_self_ok = valuation.pop("_eps_self", False)   # 저장 대상이 아니다 — 여기서 떼어낸다
    bps_self_ok = valuation.pop("_bps_self", False)
    nv = naver_valuation(tk)
    if not nv:
        log(f"  ⚠️ {name}: 참조값 없음 — 자체 PER·EPS 미검증")
        return

    # 참조값이 우리보다 낡을 수 있다. 우리는 DART 를 직접 읽어 반기·3분기가
    # 나오는 즉시 반영하는데, 참조값은 며칠~몇 주 뒤에 따라온다. 실제로 2026
    # 반기(8/14 마감)를 재 보니 EPS 는 8/18 에야 따라왔고 BPS 는 그보다도 늦었다.
    # 그 사이에는 우리가 맞는데도 '15% 초과' 로 걸려 지표가 통째로 사라진다.
    #
    # 그래서 TTM 이 '올해 분기' 로 끝나면 — 참조값이 아직 못 따라왔을 구간이면
    # — 기준을 3배로 연다. 이때 잡으려는 것은 방법론 차이가 아니라 단위·자릿수
    # 오류(1,000배)와 부호 반대뿐이고, 둘 다 3배로 충분히 걸린다.
    ttm_window = valuation.get("ttm_window") or ""
    cur = datetime.date.today().year
    stale_ref = bool(ttm_window and ttm_window.split("~")[-1].startswith(str(cur)))
    limit = 3.0 if stale_ref else 0.15

    def gross_error(mine, ref):
        if mine is None or ref in (None, 0):
            return False
        if (mine > 0) != (ref > 0):
            # 부호 반대. 참조값이 우리와 같은 시점이면 중대 오류가 맞다.
            #
            # 그런데 우리가 앞서가는 구간에서는 부호가 갈리는 것이 정상이다.
            # 적자였던 회사가 이번 분기에 흑자로 돌아서면, 새 분기를 넣은
            # 우리는 흑자이고 아직 못 넣은 참조값은 적자다. 흑자 전환한
            # 회사가 전부 여기 걸려 EPS 가 통째로 사라졌다.
            #
            #   SK       2025Q4 -22,500억 → 2026Q2 +59,643억
            #   삼성SDI   2025Q4  -3,243억 → 2026Q2  +3,422억
            #
            # 추출 오류는 참조값 없이도 잡는다 — 회사가 낸 두 공시(주당이익과
            # 순이익)를 서로 맞춰 보는 검사가 collect_quant 에 있다. 시차를
            # 타지 않으므로 이쪽이 더 믿을 만하다. 여기서는 크기만 본다.
            if not stale_ref:
                return True
            return abs(abs(mine) - abs(ref)) / abs(ref) > limit
        return abs(mine - ref) / abs(ref) > limit

    # ── 우리가 앞서가는 구간에서는 참조값으로 크기를 재지 않는다 ────────────
    # 이익은 1년에 열 배씩도 움직인다 — SK하이닉스 2026Q2 지배순이익은 1년
    # 전의 13배다. 그래서 '3배 넘게 다르면 오류' 라는 기준 자체가 성립하지
    # 않는다. 실적이 뛴 회사가 줄줄이 걸려 EPS 가 지워졌다.
    #
    #   SK          146,041 ↔ 참조 35,981 (3.06배)
    #   두산         20,560 ↔ 참조  4,286 (3.80배)
    #   한국가스공사   6,438 ↔ 참조  1,441 (3.47배)
    #
    # 셋 다 회사가 낸 두 값(공시 주당이익 · 순이익÷발행총수)이 서로 맞는다.
    # 그 대조는 시차를 타지 않으므로 참조값보다 믿을 만하다. 자체 대조가
    # 통과했으면 참조값 대조는 건너뛴다. 자체 대조가 없을 때만(공시 주당이익이
    # 없어 한 갈래로만 계산했을 때) 참조값을 마지막 그물로 쓴다.
    skip_eps_ref = stale_ref and eps_self_ok

    issues = []
    if not skip_eps_ref and gross_error(valuation.get("eps"), nv.get("eps")):
        issues.append(f"EPS {valuation.get('eps')}↔ref {nv.get('eps')}")
        valuation["eps"] = valuation["per"] = None
        valuation.setdefault("hidden", {})["eps"] = "ref_mismatch"
        valuation["hidden"].pop("per", None)
    # BPS 는 참조값이 가장 늦게 따라오는 지표다. 대신 collect_quant 에서
    # '분기말 자본이 이익으로 설명되는가' 를 이미 확인했다 — 시차를 타지 않는
    # 자체 기준이라 이쪽이 더 믿을 만하다. 참조값 대조는 그 뒤의 그물로 남긴다.
    # KRX 공식 BPS 와 맞으면 참조값 대조는 건너뛴다. 거래소가 공표한 값과
    # 맞는데 네이버와 다르다는 이유로 지우는 것은 앞뒤가 안 맞는다.
    if not bps_self_ok and gross_error(valuation.get("bps"), nv.get("bps")):
        issues.append(f"BPS {valuation.get('bps')}↔ref {nv.get('bps')}")
        valuation["bps"] = valuation["pbr"] = None
        valuation.setdefault("hidden", {})["bps"] = "ref_mismatch"
    # 배당수익률 게이트 — 네이버 배당수익률과 30% 넘게 어긋나면 DPS 숨김.
    #   액면분할(분할 전 DPS) 등 배당 오류를 자동 차단. 배당은 시점·특별배당 차이로 30% 허용.
    our_div, nv_div = valuation.get("div"), nv.get("dividendyieldratio")
    if our_div and nv_div and abs(our_div - nv_div) / abs(nv_div) > 0.30:
        issues.append(f"배당 {our_div}%↔ref {nv_div}%")
        valuation["dps"] = valuation["div"] = None
        valuation.setdefault("hidden", {})["dps"] = "ref_mismatch"
    if issues:
        log(f"  ❌ {name} 중대오류 차단 → 해당 지표 숨김: {' / '.join(issues)}")
    else:
        # 참조값을 통과했을 때도 같이 남긴다.
        #
        # "네이버랑 다른데?" 라는 물음에 답하려면 그때 네이버가 무엇을
        # 보여 주고 있었는지가 있어야 한다. 막힌 경우에만 찍고 있어서
        # 통과한 종목은 비교할 자료가 아무 데도 없었다. 값은 로그에만
        # 남고 저장·배포되는 valuation 에는 들어가지 않는다.
        log(f"  ✅ {name} 검증 통과 PER {valuation.get('per')} PBR {valuation.get('pbr')} "
            f"EPS {valuation.get('eps')} BPS {valuation.get('bps')}"
            f" | 참조 EPS {nv.get('eps')} BPS {nv.get('bps')} PER {nv.get('per')}"
            f"{' · EPS 는 자체 대조로 확인(참조값 시차)' if skip_eps_ref else ''}")


# 저장된 정량을 그대로 써도 되는지 가른다. 전 종목 갱신은 '글' 을 다시 쓰는 일인데,
# 숫자까지 전부 다시 받으면 DART 하루 한도(2만 건)를 넘겨 며칠이 걸린다. 종목당
# 호출이 15회쯤이라 2,547종목이면 3만~6만 회다.
#
# 그렇다고 아무거나 재사용하면 옛 코드의 버그가 그대로 굳는다. 그래서 '이미 맞다는
# 것이 확인되는' 것만 재사용한다 — 최신 분기까지 반영됐고, 표가 다 차 있고, 항등식을
# 통과하고, 외부 공표값과도 크게 어긋나지 않는 것.
#
# 실제로 세어 보니 2,552장 중 1,865장이 여기 해당했고 재수집 대상은 687장이었다
# (DART 약 1만 회 — 하루 한도 안).
_REUSE_HIDDEN_OK = {"loss", "no_div"}          # 회사 사정이라 다시 받아도 안 바뀐다

# 정기보고서 제출 마감. 그 전에는 그 분기 보고서가 없으므로 아예 부르지 않는다
# (없는 보고서 하나를 물어보는 데 CFS·OFS 두 번을 쓴다).
_REPRT_OPEN = {"11013": (4, 25), "11012": (7, 25), "11014": (10, 25)}


def _reprt_available(code, year, today=None):
    """그 해 그 보고서가 나왔을 만한 시점인가. 지난 해는 언제나 참."""
    today = today or datetime.date.today()
    if year < today.year:
        return True
    m, d = _REPRT_OPEN.get(code, (1, 1))
    return (today.month, today.day) >= (m, d)


def latest_quarter_label(today=None):
    """공시 마감이 지나 '있어야 하는' 가장 최근 분기. 2026년 9월이면 2026Q2."""
    today = today or datetime.date.today()
    y, md = today.year, (today.month, today.day)
    if md >= (10, 25):
        return f"{y}Q3"
    if md >= (7, 25):
        return f"{y}Q2"
    if md >= (4, 25):
        return f"{y}Q1"
    return f"{y - 1}Q4"


def _repriced(q, stock):
    """저장된 정량의 '가격에 딸린 값' 만 오늘 시세로 다시 계산한다(DART 호출 없음).
    재무 숫자는 그대로 둔다 — 같은 공시에서 온 값이라 바뀔 이유가 없다."""
    q = json.loads(json.dumps(q))
    v = q.get("valuation") or {}
    price = stock.get("price")
    if not price:
        return q
    v["price"] = price
    v["mcap"] = stock.get("mcap")
    v["shares"] = stock.get("shares")
    eps, bps, dps = v.get("eps"), v.get("bps"), v.get("dps")
    v["per"] = round(price / eps, 3) if (eps and eps > 0) else None
    v["pbr"] = round(price / bps, 4) if bps else None
    v["div"] = round(dps / price * 100, 2) if dps is not None else None
    q["valuation"] = v
    return q


def reusable_quant(tk, stock, today=None):
    """저장된 리포트의 정량을 그대로 쓸 수 있으면 (오늘 시세로 고친) 정량을, 아니면 None.
    돌려주지 않는 이유는 로그로 남긴다 — 왜 다시 받는지 알 수 있어야 한다."""
    p = OUT_DIR / f"{tk}.json"
    if not p.exists():
        return None, "리포트 없음"
    try:
        q = (json.loads(p.read_text(encoding="utf-8")) or {}).get("quant") or {}
    except Exception:
        return None, "리포트를 읽지 못함"
    v = q.get("valuation") or {}
    a = q.get("annual") or []
    qs = q.get("quarterly") or []
    last_q = latest_quarter_label(today)
    if not str(v.get("ttm_window", "")).endswith(last_q):
        return None, f"최근 분기({last_q})가 반영되지 않음"
    if len(a) < 4:
        return None, f"연간 표가 {len(a)}년치"
    if len(qs) < 5 or any(x.get("np_owner") is None or x.get("rev") is None for x in qs):
        return None, "분기 표에 빈칸"
    # 가리기로 한 종목은 BPS 가 없는 것이 정상이다. 여기서 걸러 버리면 그 88종목만
    # 매번 DART 를 다시 부르게 된다 — 다시 받아 와도 어차피 같은 자리에서 지운다.
    if v.get("eps") is None or (v.get("bps") is None and tk not in BPS_SUPPRESS):
        return None, "EPS·BPS 가 없음"
    # hidden 은 {지표: 사유} 다. 막아야 하는 것은 '사유' 가 추출 문제일 때다
    # (적자·무배당은 회사 사정이라 다시 받아도 그대로다).
    extra = set((v.get("hidden") or {}).values()) - _REUSE_HIDDEN_OK
    if extra:
        return None, f"숨긴 사유({', '.join(sorted(extra))})"
    bad = check_valuation.check_quant(q)
    if bad:
        return None, f"항등식 {bad[0][0]}"
    # 옛 코드는 분기 지배지분을 못 읽으면 자본총계(비지배 포함)로 대신했다. 그 값은
    # 항등식을 통과하면서도 틀렸다(SKC BPS 52,663 · KRX 22,956). 되짚어 잡는다.
    a0 = a[0]
    den = v.get("wavg_shares") or v.get("total_shares")
    eq, eqo, nci = a0.get("equity"), a0.get("equity_owner"), a0.get("equity_nci")
    if v.get("bps") and den and eq and eqo and nci and abs(nci) > abs(eq) * 0.05:
        imp = v["bps"] * den
        if abs(imp / eq - 1) < 0.15 and abs(imp / eqo - 1) > 0.15:
            return None, "BPS 가 비지배지분까지 나눈 값으로 보임"
    # KRX 공표 BPS 와 크게 다를 때 — 분자(자본)가 다른 것인지 분모(주식수)가 다른 것인지 가른다.
    #
    # KRX 는 최근 '결산' 지배지분을 쓴다. 우리는 최근 '분기말' 을 쓴다. 그래서 자본이
    # 반년 사이에 크게 움직인 회사는 값이 벌어지는 게 정상이다 — 삼성화재가 그랬다.
    # KRX 공표 BPS × 우리 분모 = 21.26조 = 우리 연간 표의 2025년말 지배지분과 정확히
    # 같았다. 늦은 것은 KRX 고 우리가 맞다.
    #
    # 반대로 KRX 가 나눈 주식수(결산 지배지분 ÷ KRX BPS)가 우리 분모와 다르면 분모가
    # 어긋난 것이고, 그건 우리 잘못일 수 있다 — 다시 받는다.
    krx = v.get("bps_krx")
    if krx and v.get("bps") and v.get("bps_src") == "자체" and abs(v["bps"] / krx - 1) > 0.30:
        fy_eqo = a[0].get("equity_owner") or a[0].get("equity")
        implied = (fy_eqo / krx) if (fy_eqo and fy_eqo > 0) else None
        if not (implied and den and abs(implied / den - 1) <= 0.03):
            return None, (f"BPS {v['bps']:,} 가 KRX {krx:,.0f} 과 30% 초과 차이 — "
                          f"분모도 어긋난다(KRX 역산 {implied:,.0f} ↔ 우리 {den:,})"
                          if implied and den else
                          f"BPS {v['bps']:,} 가 KRX {krx:,.0f} 과 30% 초과 차이 — 분모를 대조할 수 없다")
    return _repriced(q, stock), None


def collect_all_quant(targets, data, allow_reuse=False, fresh=()):
    """(quants, errors, unavailable). fresh 에 든 종목은 재사용하지 않고 새로 받는다(정정 공시 비교).

    quants      {ticker: quant} — 수집된 것
    errors      {ticker: 사유} — 그 종목만의 예외(파싱 실패 등). skip 대상이 아니다.
    unavailable DartUnavailable 또는 None. DART 가 한도·점검으로 막히면 그 자리에서
                멈추고 그때까지 모은 것만 돌려준다. 호출자는 부분 결과로 할 일을
                끝낸 뒤 EXIT_DART_UNAVAILABLE 로 나간다(워크플로가 실패로 표시하고
                워치독이 오늘은 재가동하지 않는다). 예전에는 이 경우가 '재무제표
                없음' 과 구분되지 않아 한 run 의 종목 전부가 생성 불가로 영구
                기록됐다.
    """
    # 이미 맞다는 것이 확인되는 정량은 다시 받지 않는다(reusable_quant 참고).
    # 글을 다시 쓰는 갱신에서 DART 하루 한도를 아끼는 유일한 방법이다.
    reused, need = {}, []
    if allow_reuse and os.getenv("REPORT_NO_REUSE") != "1":
        why_count = {}
        for st in targets:
            if st["ticker"] in fresh:
                need.append(st)
                why = "정정 공시 — 새로 받아 견준다"
                why_count[why] = why_count.get(why, 0) + 1
                continue
            q, why = reusable_quant(st["ticker"], st)
            if q is not None:
                reused[st["ticker"]] = q
            else:
                need.append(st)
                why_count[why] = why_count.get(why, 0) + 1
        if reused:
            log(f"- 정량 재사용 {len(reused)}개(숫자가 이미 최신·완전) · 다시 받을 {len(need)}개")
            for why, c in sorted(why_count.items(), key=lambda x: -x[1])[:6]:
                log(f"    · 다시 받는 이유 {c}개: {why}")
    else:
        need = list(targets)
    if not need:
        return reused, {}, None

    dart = g.get_dart()
    if not dart:
        log("❌ DART 초기화 실패 — 정량 수집 불가")
        why = getattr(g, "_dart_err", "") or "키 없음"
        m = _DART_STATUS.search(why)
        return reused, {}, DartUnavailable(m.group(1) if m else "init", f"DART 초기화 실패({why[:120]})")
    fund = krx_fundamentals(data.get("dataDate", ""))
    out, errors = dict(reused), {}
    for i, st in enumerate(need):
        if QUANT_BUDGET and time.monotonic() - _T0 > QUANT_BUDGET:
            log(f"- ⏱️ 정량 수집 시간 한도({QUANT_BUDGET // 60}분) — 남은 {len(need) - i}개는 이번에 주문하지 않고 다음 실행에 맡긴다")
            break
        tk = st["ticker"]
        log(f"- 정량 수집 {tk} {st['name']}...")
        krx_row = None
        if fund is not None and tk in fund.index:
            krx_row = fund.loc[tk]
        try:
            # 공시 회사 목록에서 이 종목코드를 못 찾으면 재무제표 조회가 전부 빈손으로 돌아와 '재무 자료 없음'(생성
            # 불가 · 30일 skip)과 똑같이 보인다. 영문이 섞인 종목코드 36개가 그렇게 넉 달 가까이 빠져 있었다
            # (2026-10-27). 못 찾은 것은 그 종목의 실패로 센다 — 기록에 남고, 세 번이면 2주 쉬었다가 다시 본다.
            find = getattr(dart, "find_corp_code", None)
            if find and not find(tk):
                raise LookupError(f"공시 회사 목록에 종목코드 {tk} 가 없다")
            out[tk] = collect_quant(dart, tk, krx_row, st)
            cross_check(tk, st["name"], out[tk]["valuation"])
            log(quant_summary(st["name"], out[tk]))
        except DartUnavailable as e:
            log(f"  ⛔ DART 를 쓸 수 없다({e}) — 여기서 멈춘다. 모은 {len(out)}개로 진행.")
            out.pop(tk, None)
            return out, errors, e
        except Exception as e:
            # 그 종목만의 예외. 실패 횟수를 세어 두어 같은 종목이 30분마다 DART 호출만
            # 태우며 영영 돌지 않게 한다(FAIL_LIMIT 번이면 백필에서 빠지고, 2주 뒤 다시 본다).
            errors[tk] = f"{type(e).__name__}: {e}"
            n = S.bump_fail(tk)
            log(f"  ⚠️ {tk} 정량 수집 실패: {errors[tk]} ({n}번째)")
    return out, errors, None


# ── 정정 공시 — 숫자가 바뀐 경우에만 다시 쓴다 ─────────────────────────
# 2026-10-07 정정 공시([기재정정]반기보고서 등) 14개 종목을 다시 써 $3.97 이 나갔는데, 13개는
# 저장된 숫자를 그대로 재사용해 정정 내용조차 반영되지 않았다. 정정 공시는 대개 재무 숫자가
# 아닌 서술(임원 · 주주 현황 등)을 고친다. 그래서 숫자를 새로 받아 견주고(DART 호출만 · 돈 안 듦),
# 같으면 다시 쓰지 않는다. 다르면 새 숫자로 전체를 다시 쓴다 — 표만 바꾸면 실적 분석 글과
# 어긋난다(2026-10-08 사장 승인).
#
# 견주는 것은 공시 재무제표에서 온 숫자뿐이다. 주가 · 시가총액 · 주가에 딸린 배수(PER · PBR ·
# 배당수익률) · KRX 참고값 · 배당(KRX 로 보완)은 날마다, 또는 거래소 접속 여부에 따라 달라져
# 정정과 관계없이 '바뀜' 으로 나온다. 실제 정정 공시 38개 종목으로 견줘 본 결과(2026-10-08 러너)로
# 세 가지를 더 걸렀다.
#   · 비지배지분(equity_nci)은 견주지 않는다 — 화면에 안 쓰고, 8월 하순 이전 리포트에는 칸이 없다.
#   · 한쪽이 빈 칸은 견주지 않는다 — 수집 코드가 나중에 채우게 된 칸이 '바뀜' 으로 나왔다.
#   · EPS · BPS 는 1원 또는 1% 안의 차이를 같다고 본다 — 주식수 분모가 바뀌어 반올림이 1원씩 달랐다
#     (-74 → -75 · 4,497 → 4,498). 이랜텍처럼 15% 달라진 것은 잡는다.
#   · 외화로 공시하는 회사(국내 상장 외국기업)는 원화로 바꿔 담아 환율만큼 모든 금액이 같이 움직인다
#     (프레스티지바이오파마 모든 칸 1.08%). 금액들의 가운데 비율을 환율로 보고 걷어 낸 뒤 견준다.
#     공시 주당이익(eps_basic)은 원화로 바꾸지 않고 담으므로(collect_quant 의 단위보정) 환율을 걷지 않는다.
_CMP_ANNUAL = ("rev", "op", "np", "np_owner", "equity", "equity_owner", "liab", "cfo")
_CMP_QUARTER = ("rev", "op", "np_owner")
_PER_SHARE = ("eps", "bps")             # 계산값 — 1원 또는 1% 안은 같다


def corrections_env():
    """REPORT_CORRECTIONS='종목:접수일(YYYYMMDD),…' → {종목: 접수일}."""
    out = {}
    for part in os.getenv("REPORT_CORRECTIONS", "").replace(" ", "").split(","):
        tk, _, d = part.partition(":")
        if tk and len(d) == 8 and d.isdigit():
            out[tk] = d
    return out


def filed_env():
    """REPORT_FILED='종목:접수일(YYYYMMDD),…' — 공시 트리거가 원래 보고서(정정 아님)로 고른 종목 → {종목: 접수일}."""
    out = {}
    for part in os.getenv("REPORT_FILED", "").replace(" ", "").split(","):
        tk, _, d = part.partition(":")
        if tk and len(d) == 8 and d.isdigit():
            out[tk] = d
    return out


# ── 공시 당일 — 재무 조회에 새 분기가 아직 없으면 기다린다 ─────────────────
# 2026-10-26 워트는 3분기 공시로 리포트를 다시 썼는데 그때 DART 재무 조회에 3분기가 없어 반기까지의 숫자로
# 썼다(11/9 다시 받은 재무에는 3분기가 있다). 리포트 날짜가 공시보다 늦어졌으니 공시 트리거는 그 공시를 반영한
# 것으로 보고 다시 고르지 않는다 — 다음 정기보고서(이듬해 3월)까지 3분기가 빠진 채 남는다.
# 그래서 원래 보고서로 다시 쓰는 종목은 새로 받은 숫자의 마지막 분기가 저장된 리포트보다 뒤가 아니면 이번에는
# 주문하지 않는다. 리포트를 쓰지 않으니 공시 트리거가 다음 실행에서 다시 고른다. 공시 뒤 WAIT_QUARTER_DAYS 일이
# 지나도 그대로면 있는 숫자로 쓴다(조회가 끝내 그 분기를 주지 않는 회사가 30일 동안 하루 세 번 DART 호출만
# 태우지 않게). 결산월이 다른 회사(신영증권 3월 결산 — 11월 공시가 반기)도 마지막 분기가 한 칸 나아가므로 그대로 쓴다.
WAIT_QUARTER_DAYS = int(os.getenv("REPORT_WAIT_QUARTER_DAYS", "3") or "0")


def _last_quarter(q):
    qs = (q or {}).get("quarterly") or []
    last = qs[-1] if qs and isinstance(qs[-1], dict) else {}
    return str(last.get("q") or "")


def new_quarter_missing(tk, q, filed, today=None):
    """원래 보고서로 다시 쓰는 종목의 새 정량에 그 공시의 분기가 아직 없으면 사유를, 쓰면 되면 None."""
    old = stored_quant(tk)
    o, n = _last_quarter(old), _last_quarter(q)
    if not o or not n or n > o:
        return None
    today = today or S.today_kst()
    try:
        waited = (today - datetime.datetime.strptime(filed, "%Y%m%d").date()).days
    except ValueError:
        return None
    if waited > WAIT_QUARTER_DAYS:
        log(f"  · ⚠️ {tk} 공시({filed}) 뒤 {waited}일이 지나도 재무 조회의 마지막 분기가 {n} 이다 — 있는 숫자로 쓴다")
        return None
    return f"재무 조회에 공시({filed})의 분기가 아직 없다 — 마지막 분기 {n}(저장된 리포트와 같음)"


def stored_quant(tk):
    """저장된 리포트의 정량. 없거나 읽지 못하면 None."""
    try:
        q = (json.loads((OUT_DIR / f"{tk}.json").read_text(encoding="utf-8")) or {}).get("quant")
    except Exception:
        return None
    return q if isinstance(q, dict) and q.get("annual") else None


def quant_diff(old, new):
    """정정 전(저장된 리포트) · 정정 후(새로 받은) 정량에서 공시 재무 숫자가 달라진 곳. 같으면 [].

    새로 받은 쪽에만 있는 기간은 '바뀜' 이다(리포트에 없는 숫자다). 저장된 쪽에만 있는 기간과
    어느 한쪽이 빈 칸은 견주지 않는다 — 해가 바뀌어 연간 표의 창이 밀렸거나, DART 가 잠시 못 줬거나,
    수집 코드가 나중에 채우게 된 칸이라 정정과 관계없다."""
    diffs, pairs = [], []      # pairs: (이름, 정정 전, 정정 후, 종류 — 금액 · 원래 통화 · 주당값)
    if (old.get("fs_basis") or "") != (new.get("fs_basis") or ""):
        diffs.append(f"작성 기준 {old.get('fs_basis')} → {new.get('fs_basis')}")
    for label, rows, key, fields in (("연간", "annual", "year", _CMP_ANNUAL),
                                     ("분기", "quarterly", "q", _CMP_QUARTER)):
        o = {r.get(key): r for r in old.get(rows) or [] if isinstance(r, dict)}
        for r in new.get(rows) or []:
            if not isinstance(r, dict):
                continue
            k = r.get(key)
            if k not in o:
                diffs.append(f"{label} {k} 새로 생김")
                continue
            for f in fields:
                pairs.append((f"{label} {k} {f}", o[k].get(f), r.get(f), "금액"))
            if rows == "annual":
                pairs.append((f"{label} {k} eps_basic", o[k].get("eps_basic"), r.get("eps_basic"), "원래 통화"))
    ov, nv = old.get("valuation") or {}, new.get("valuation") or {}
    if ov.get("ttm_window") and nv.get("ttm_window") and ov["ttm_window"] != nv["ttm_window"]:
        diffs.append(f"TTM 기간 {ov['ttm_window']} → {nv['ttm_window']}")
    pairs.append(("ttm_np_owner", ov.get("ttm_np_owner"), nv.get("ttm_np_owner"), "금액"))
    pairs += [(f, ov.get(f), nv.get(f), "주당값") for f in _PER_SHARE]
    pairs = [(n, a, b, kind) for n, a, b, kind in pairs
             if isinstance(a, (int, float)) and isinstance(b, (int, float))]
    fx = 1.0
    if (nv.get("ccy") or "KRW") != "KRW":
        ratios = sorted(b / a for _, a, b, kind in pairs if a and b and kind == "금액")
        fx = ratios[len(ratios) // 2] if ratios else 1.0
    for name, a, b, kind in pairs:
        if kind == "원래 통화":
            same = a == b
        elif kind == "주당값":
            same = abs(a * fx - b) <= max(1, abs(a * fx) * 0.01)
        elif fx == 1.0:
            same = a == b
        else:
            same = abs(a * fx - b) <= abs(b) * 0.005
        if not same:
            diffs.append(f"{name} {a} → {b}")
    return diffs


def settle_corrections(corr, quants, errors, today=None):
    """정정 공시만 새로 나온 종목의 새 숫자를 저장된 리포트와 견준다. 돌려주는 것: 주문하지 않을 종목.

    같으면 주문하지 않고 공시 접수일을 data/reports_v2_checked/ 에 적는다 — 공시 트리거가 같은
    공시로 다시 고르지 않는다. 다만 오늘 낸 공시는 적지 않는다: DART 재무제표 조회가 공시 직후에는
    정정 전 숫자를 줄 수 있어, 다음 실행(다음 날 아침)에 한 번 더 받아 본다(돈 안 듦).
    숫자를 못 받은 종목(DART 장애 · 예외)은 여기서 판단하지 않는다 — 원래대로 이번에는 주문하지
    않고 다음 실행이 다시 고른다. 저장된 숫자가 없으면 견줄 수 없으니 새로 쓴다(전과 같음)."""
    today = (today or S.today_kst()).strftime("%Y%m%d")
    same = set()
    for tk, fdate in corr.items():
        q = quants.get(tk)
        if q is None or tk in errors:
            continue
        old = stored_quant(tk)
        if old is None:
            log(f"  · {tk} 정정 공시({fdate}) — 저장된 숫자가 없어 견줄 수 없다. 새로 쓴다.")
            continue
        diff = quant_diff(old, q)
        if diff:
            log(f"  · {tk} 정정 공시({fdate})로 숫자가 바뀌었다 — 새 숫자로 다시 쓴다: "
                + " · ".join(diff[:4]) + (f" 외 {len(diff) - 4}곳" if len(diff) > 4 else ""))
            continue
        same.add(tk)
        if fdate < today:
            S.mark_checked(tk, fdate)
            log(f"  · {tk} 정정 공시({fdate}) — 공시 재무 숫자가 같아 다시 쓰지 않는다.")
        else:
            log(f"  · {tk} 정정 공시({fdate}) — 공시 재무 숫자가 같아 다시 쓰지 않는다"
                f"(오늘 낸 공시라 다음 실행에서 한 번 더 견준다).")
    return same


# ── 배치 제출/회수 ────────────────────────────────────────────────────
def _gh_output(**kv):
    """작업 출력(GITHUB_OUTPUT) — 작업 파일의 다음 단계가 읽는다. 작업 밖에서 돌리면 아무것도 하지 않는다."""
    path = os.getenv("GITHUB_OUTPUT")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as f:
        for k, v in kv.items():
            f.write(f"{k}={v}\n")


def _write_state(path, state):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def submit(cl, as_of):
    """정량 수집 → 종목별 항등식 검사 → 배치 제출.

    돌려주는 것: {"batch_id", "path", "tickers", "unavailable"}.
    상태 파일 data/batches_v2/<batch_id>.json 을 남긴다. 워크플로가 이 파일을
    커밋해야 collect_batch 가 회수할 수 있다.
    """
    from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
    from anthropic.types.messages.batch_create_params import Request

    result = {"batch_id": None, "path": None, "tickers": [], "unavailable": None}
    # 잔액이 바닥난 날은 시작도 하지 않는다. 배치 생성은 종목 100개의 정량을
    # DART 에서 다 받은 뒤에 일어나므로, 그냥 두면 run 하나가 DART 호출 600번을
    # 태우고 죽는다 — 워치독이 재가동하니 하루 한도 20,000 이 그렇게 없어진다.
    # 마커에 적힌 날짜가 오늘일 때만 막으므로 다음 날 저절로 풀린다.
    if S.credit_exhausted_today():
        log("⛔ 오늘은 모델 계정이 막혔다(잔액 부족) — 주문을 건너뛴다.")
        log(f"    {_rel(S.CREDIT_FILE)} 를 지우거나 크레딧을 충전하면 다시 돈다.")
        result["no_credit"] = True
        return result
    data, targets = pick_targets()
    # 마지막 빗장 — 어느 갈래로 왔든 진행 중인 종목은 다시 주문하지 않는다.
    if os.getenv("REPORT_ALLOW_INFLIGHT") != "1":
        inflight = S.inflight_tickers()
        busy = [s["ticker"] for s in targets if s["ticker"] in inflight]
        if busy:
            log(f"- 진행 중인 배치에 있는 {len(busy)}개는 다시 주문하지 않는다: {','.join(busy[:20])}")
            targets = [s for s in targets if s["ticker"] not in inflight]
    if not targets:
        log("- 주문할 종목이 없다.")
        return result
    # 전체 universe 시총 순위(1=최대) → 종목별 모델 결정
    rank_of = {s["ticker"]: i + 1 for i, s in enumerate(_ranked(data))}
    log(f"## 🤖 리포트 v2 Batch 제출 — {len(targets)}개 · 상위{MODEL_TOP_N} {MODEL_TOP} / 나머지 {MODEL_REST}")
    picked = {s["ticker"] for s in targets}
    corr = {tk: d for tk, d in corrections_env().items() if tk in picked}
    quants, errors, unavailable = collect_all_quant(targets, data, allow_reuse=True, fresh=set(corr))
    result["unavailable"] = unavailable
    if corr:
        log(f"- 정정 공시만 새로 나온 {len(corr)}개 — 새 숫자를 저장된 리포트와 견준다")
        same = settle_corrections(corr, quants, errors)
        if same:
            targets = [s for s in targets if s["ticker"] not in same]
            log(f"- 숫자가 같아 주문하지 않는 정정 공시 {len(same)}개: {','.join(sorted(same)[:30])}")
            if not targets:
                log("- 주문할 종목이 없다.")
                return result

    fill_mode = os.getenv("REPORT_FILL_TO", "0") not in ("0", "")
    backfill = os.getenv("REPORT_BACKFILL") == "1"
    filed = {tk: d for tk, d in filed_env().items() if tk in picked and tk not in corr}
    reqs, models, tickers = [], {}, []
    no_data, held, broken, waiting = [], [], [], []
    for st in targets:
        tk = st["ticker"]
        if tk in errors:
            broken.append(tk)                 # 이번 run 의 예외 — 다음에 다시. skip 아님.
            continue
        q = quants.get(tk)
        if q is None:
            continue                          # DART 가 막혀 못 모은 종목 — 다음 run
        if not q.get("annual"):
            log(f"  · ⚠️ {tk} 정량 데이터 없음 — 제외")
            no_data.append(tk)
            continue
        # 공시 당일 — 재무 조회에 그 공시의 분기가 아직 없으면 쓰지 않고 다음 실행에 맡긴다(위 new_quarter_missing).
        if tk in filed:
            why = new_quarter_missing(tk, q, filed[tk])
            if why:
                log(f"  · ⏳ {tk} {st['name']} {why} — 이번에는 주문하지 않고 다음 실행에서 다시 본다")
                waiting.append(tk)
                continue
        # 숫자가 항등식에 걸리면 그 종목은 글을 쓰지 않는다. 틀린 근거로 쓴 글은
        # 나중에 숫자만 고쳐도 본문에 그대로 남고, 다시 만들려면 돈이 또 든다.
        # 전체를 멈추지는 않는다 — 한 회사의 공시 오류가 2,600개를 세울 이유는 없다.
        bad = check_valuation.check_quant(q)
        if bad:
            reason = " / ".join(f"[{c}] {m}" for c, m in bad)
            log(f"  · ⛔ {tk} {st['name']} 숫자가 항등식에 걸린다 — 글을 쓰지 않는다: {reason}")
            S.add_hold(tk, reason)
            held.append(tk)
            continue
        S.clear_hold(tk)
        mdl = model_for(rank_of.get(tk))
        models[tk] = mdl
        tickers.append(tk)
        reqs.append(Request(
            custom_id=tk,
            params=MessageCreateParamsNonStreaming(
                model=mdl, max_tokens=96000,
                system=[{"type": "text", "text": SYSTEM_V2, "cache_control": {"type": "ephemeral"}}],
                thinking={"type": "adaptive"},
                tools=TOOLS,
                messages=[{"role": "user", "content": build_prompt_v2(st, q, as_of, stocks=(data or {}).get("stocks"))}],
                **output_config(mdl),
            ),
        ))
    # 새 형식을 만들 수 없는 종목(공시 재무 조회에 연간 재무가 없다 — 코넥스 · 리츠 · 인프라펀드 · 외국 기업 · 사업보고서를
    # 아직 내지 않은 신규 상장)은 옛 형식 리포트에 머문다. 지정 run(공시 트리거)이면 그 종목을 작업 출력 legacy 로
    # 넘기고, 작업 파일이 옛 형식 생성기(generate_reports_batch · 배치)로 다시 쓴다(2026-10-27 — 6월 옛 형식 110편이
    # 넉 달 넘게 갱신되지 않았다). 정정 공시만 나온 종목은 넘기지 않는다 — 옛 형식은 숫자를 견줄 수 없고, 정정 공시는
    # 숫자가 바뀐 경우에만 다시 쓴다. 자동 백필 · 백필 run 은 아래에서 생성 불가로 적는다.
    legacy = [tk for tk in no_data if tk not in corr]
    if legacy and not (fill_mode or backfill):
        _gh_output(legacy=",".join(legacy))
        result["legacy"] = legacy
        log(f"- 새 형식을 만들 수 없어 옛 형식 생성기로 넘기는 종목 {len(legacy)}개: {','.join(legacy[:30])}")
    # skip 은 DART 가 '조회된 데이터 없음' 을 준 종목만, 그리고 자동 백필(fill)과
    # 백필 run 에서만 남긴다. 명시 지정 run 은 skip 을 건드리지 않는다(병렬 안전).
    # 한도 초과·점검으로 못 모은 종목은 여기 오지 않는다(quants 에 없다).
    if (fill_mode or backfill) and no_data:
        S.add_skip(no_data)
        log(f"- 생성 불가 {len(no_data)}개 skip 기록 → data/reports_v2_skip/ (30일 뒤 백필이 다시 본다)")
    if held:
        log(f"- 항등식에 걸려 보류 {len(held)}개 → data/reports_v2_hold/: {','.join(held[:30])}")
    if broken:
        log(f"- 수집 예외 {len(broken)}개(다음 run 에 다시): {','.join(broken[:30])}")
    if waiting:
        result["waiting"] = waiting
        log(f"- 재무 조회에 새 분기가 아직 없어 다음 실행으로 넘긴 종목 {len(waiting)}개: {','.join(waiting[:30])}")
    if not reqs:
        log("❌ 제출할 요청이 없습니다.")
        return result
    n_top = sum(1 for m in models.values() if m == MODEL_TOP)
    log(f"- 모델 배분: {MODEL_TOP} {n_top}개 · {MODEL_REST} {len(models)-n_top}개")

    try:
        batch = cl.messages.batches.create(requests=reqs)
    except Exception as e:
        if _no_credit(e):
            S.mark_credit_exhausted(f"{as_of} · {type(e).__name__}: {str(e)[:200]}")
            log(f"⛔ 배치를 만들지 못했다 — 계정 잔액이 부족하다: {e}")
            log(f"    {_rel(S.CREDIT_FILE)} 에 오늘 날짜를 적어 둔다 — "
                f"오늘은 더 시도하지 않고 DART 호출을 아끼자.")
            result["no_credit"] = True
            return result
        raise
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    state = {"batch_id": batch.id, "created": as_of, "model": MODEL, "models": models,
             "tickers": tickers, "dataDate": data.get("dataDate", ""), "count": len(reqs),
             "quant": {tk: quants[tk] for tk in tickers}}
    path = S.batch_path(batch.id)
    _write_state(path, state)
    if backfill:
        for tk in tickers:
            S.remove_skip(tk)                 # 만들 수 있게 됐다 — 생성 불가 표시를 뗀다
    log(f"- ✅ 배치 제출: {batch.id} ({len(reqs)}건) → {path.relative_to(ROOT)}")
    result.update({"batch_id": batch.id, "path": path, "tickers": tickers})
    return result


def pickup(cl, as_of, only=None):
    """끝난 배치를 전부 회수한다. 재과금 없다. 회수한 배치 수를 돌려준다.

    주문(auto/submit)은 넣고 바로 끝나므로 누군가는 결과를 받으러 와야 한다.
    그게 이 함수고, collect_batch 워크플로가 30분마다 부른다. 상태 파일마다
    한 번만 회수한다 — 두 번 회수하면 리포트를 같은 내용으로 덮어쓴다.

    only — 이 배치들만 회수한다(auto 가 자기 주문만 받을 때). auto 는 받아 둔 저장소가 몇 시간 묵은
    상태라(공시 트리거는 정량 수집에만 2시간 넘게 걸린다) 그사이 다른 실행이 이미 회수한 배치를 또
    회수했다 — 2026-11-12 공시 트리거가 회수 작업이 받아 간 보정 배치를 다시 받아 같은 파일을 고쳤고,
    올릴 때 충돌해 그 실행의 리포트 106편이 통째로 사라졌다. 남의 주문은 collect_batch 가 받는다.
    """
    import anthropic
    pend = S.pending_batches()
    if only is not None:
        pend = [(p, st) for p, st in pend if st.get("batch_id") in only]
    if not pend:
        log("- 남은 배치 없음")
        _housekeep_batches()
        return 0
    n = 0
    for path, state in pend:
        bid = state["batch_id"]
        rq = state.get("repair")
        if rq:
            # 보정 배치를 기다리는 회수 — 본 배치는 이미 끝났다. 보정 답을 받아 미룬 종목만 다시 처리한다.
            try:
                rb = cl.messages.batches.retrieve(rq["batch_id"])
                status = rb.processing_status
            except anthropic.NotFoundError:
                status = "missing"
            log(f"- {bid} · 보정 배치 {rq['batch_id']} 상태 {status} · 기다리는 종목 {len(state.get('deferred') or [])}개")
            if status not in ("ended", "missing"):
                log("  보정이 아직 처리 중 — 다음 차례에 다시 온다")
                continue
            answers = state.setdefault("repair_answers", {})
            if status == "missing":
                answers.update({k: {"error": "보정 배치를 찾을 수 없음"} for k in rq.get("keys", [])})
            else:
                answers.update(_answers_from(cl, rq["batch_id"], rq.get("keys", []), state))
            state.setdefault("repairs", []).append(rq["batch_id"])
            state.pop("repair", None)
        else:
            try:
                b = cl.messages.batches.retrieve(bid)
            except anthropic.NotFoundError:
                log(f"- {bid} 를 찾을 수 없다(만료·삭제) — 버린다")
                state["abandoned"] = f"{as_of} · 배치를 찾을 수 없음"
                state.pop("quant", None)
                _write_state(path, state)
                continue
            rc = b.request_counts
            log(f"- {bid} · 상태 {b.processing_status} · 처리 {rc.processing}/성공 {rc.succeeded}/오류 {rc.errored}"
                f"/만료 {rc.expired}/취소 {rc.canceled} · 주문 {state.get('created')}")
            if b.processing_status != "ended":
                log("  아직 처리 중 — 다음 차례에 다시 온다")
                continue
        try:
            ok, fail = collect(cl, as_of, state)
        except ApiUnavailable as e:
            # 결과는 멀쩡한데 우리가 모델을 못 부른다. 버리면 이미 낸 돈이 사라지므로
            # 상태 파일을 그대로 두고(pending) 다음 회수가 통째로 다시 받게 한다.
            # 앞서 저장된 종목은 그대로 남고, 다시 받아도 같은 내용으로 덮어쓴다.
            log(f"  ⏸️ {bid} 회수를 멈춘다 — 모델을 부를 수 없다({e}). 배치는 그대로 둔다.")
            if _no_credit(e):
                S.mark_credit_exhausted(f"{as_of} · 회수 중 {e}")
            raise
        except Exception as e:
            # 결과 자체를 못 받는 경우(29일 지나 만료 등). 다음 차례에 또 실패할 것이라
            # 무한히 시도하지 않고 버린다. 리포트가 없는 종목은 백필이 다시 주문한다.
            log(f"  ⚠️ {bid} 결과 회수 실패: {type(e).__name__}: {e} — 버린다")
            state["abandoned"] = f"{as_of} · 회수 실패 {type(e).__name__}"
            state.pop("quant", None)
            _write_state(path, state)
            continue
        prev = state.get("result") or {}
        state["result"] = {"ok": prev.get("ok", 0) + ok, "fail": prev.get("fail", 0) + fail}
        if state.get("repair"):
            # 보정 배치를 주문했다 — 미룬 종목은 다음 회수가 마무리한다. 그때까지 '진행 중' 이라
            # 같은 종목을 다시 주문하지 않는다. 정량은 다시 처리할 때 쓰므로 남긴다.
            _write_state(path, state)
            log(f"⏳ {bid} 일부 회수 · 성공 {ok}/실패 {fail} · 보정을 기다리는 종목 {len(state.get('deferred') or [])}개")
            continue
        state["collected"] = as_of
        for k in ("quant", "deferred", "repair_answers"):
            state.pop(k, None)                # 회수 뒤에는 필요 없다 — 저장소를 작게
        _write_state(path, state)
        log(f"✅ {bid} 회수 완료 · 성공 {state['result']['ok']}/실패 {state['result']['fail']}")
        n += 1
    _housekeep_batches()
    return n


def _log_shape(message):
    """버리는 글의 사정 한 줄 — 중단 사유 · 글 길이 · JSON 표지 수 · 블록 · JSON 이 깨진 자리 · 읽힌 항목(2026-11-13).
    11/11~13 하이쿠 글 16편이 모양 검증에서 떨어졌는데(8편은 실적 분석 뒤 항목이 모두 빠짐 · 1편은 해석이 목록으로 나옴)
    원문이 남지 않아 까닭을 알 수 없었다. 옛 형식 생성기의 진단(diagnose)을 쓴다 — 돈이 들지 않는다."""
    try:
        import generate_reports_batch as GB
        d = GB.diagnose(message)
    except Exception as e:                                   # noqa: BLE001
        log(f"    (사정을 읽지 못함: {type(e).__name__})")
        return
    log(f"    (사정: 중단 {d.get('stop')} · 글 {d.get('len')}자 · 출력 {d.get('out_tokens')} · 표지 {d.get('markers')}"
        f" · 닫힘 {d.get('closed')} · 블록 {d.get('blocks')} · JSON {d.get('json')} · 항목 {d.get('keys') or d.get('parse')})")
    if d.get("near"):
        log(f"    (깨진 자리: …{report_store.skeleton(d['near'])}…)")   # 글자는 가리고 꼴만 — 실행 기록은 공개다(2026-12-03)
    if d.get("items"):
        # 항목 목록의 칸 이름(2026-11-16) — 위험 요인에 분류만 남은 글(033790)은 dump 로 다시 읽어야 본문 칸 이름을 알았다
        log(f"    (항목 칸: {d['items']})")


def _housekeep_batches(keep_days=30):
    """회수·포기한 지 keep_days 지난 상태 파일을 지운다. 기록은 git 에 남는다."""
    today = S.today_kst()
    for path, state in S.load_batches():
        if path == S.LEGACY_STATE or S.is_pending(state):
            continue
        when = str(state.get("collected") or state.get("abandoned") or "")[:10]
        try:
            if (today - datetime.date.fromisoformat(when)).days > keep_days:
                path.unlink()
        except ValueError:
            continue


def poll(cl, batch_id, budget=None):
    waited = 0
    limit = MAX_WAIT if budget is None else budget
    while waited < limit:
        b = cl.messages.batches.retrieve(batch_id)
        rc = b.request_counts
        log(f"  · 상태 {b.processing_status} · 처리 {rc.processing}/성공 {rc.succeeded}/오류 {rc.errored}")
        if b.processing_status == "ended":
            return True
        time.sleep(60)
        waited += 60
    log("- ⏳ 시간 내 미완료 — 남은 배치는 collect_batch 가 회수한다")
    return False


# 배치 단가(USD / 1M 토큰). 배치는 정가의 절반이다(정가표는 generate_reports.PRICE). 캐시 읽기는
# 입력의 10%, 캐시 쓰기는 125% 로 잡는다. 웹 검색은 1,000회에 $10. 회수 단계의 보정(영문 채우기 ·
# 표현 교정)도 배치다(2026-10-08 — 전에는 즉시 호출 · 정가). 청구서가 아니라 규모를 가늠하는 추정이다 —
# 실제 청구는 콘솔이 답이다.
_PRICE = {"claude-opus-5-5": (2.0, 10.0), "claude-opus-5": (2.5, 12.5), "claude-sonnet-5-5": (1.0, 5.0),
          "claude-sonnet-5": (1.0, 5.0), "claude-opus-4-8": (2.5, 12.5), "claude-sonnet-4-6": (1.5, 7.5),
          "claude-haiku-5-5": (0.05, 0.25)}
# 긴 입력 단가 — 한 요청의 입력 합계(입력 + 캐시 쓰기 + 캐시 읽기)가 문턱을 넘으면 그 요청의 토큰 단가가 5배다
# (2026-10-29 공식 요금표 · Haiku 5.5). 시험 계산(report_trial.cost)과 같은 셈이다.
_LONG = {"claude-haiku-5-5": 100_000}
# 캐시 읽기는 입력 단가의 몇 배인가. Opus 5.5 는 $0.20 / $4 = 0.05(2026-10-08 요금표), Sonnet 5.5 는
# $0.10 / $2 = 0.05(2026-10-27 요금표) — 나머지는 0.1.
_CACHE_R = {"claude-opus-5-5": 0.05, "claude-sonnet-5-5": 0.05}


def _usage_of(message):
    """응답 하나의 사용량 → dict. 없으면 None."""
    u = getattr(message, "usage", None)
    if u is None:
        return None
    st = getattr(u, "server_tool_use", None)
    return {"in": getattr(u, "input_tokens", 0) or 0,
            "cache_w": getattr(u, "cache_creation_input_tokens", 0) or 0,
            "cache_r": getattr(u, "cache_read_input_tokens", 0) or 0,
            "out": getattr(u, "output_tokens", 0) or 0,
            "search": (getattr(st, "web_search_requests", 0) or 0) if st else 0}


def _cost_usd(model, u, batch=True):
    pin, pout = _PRICE.get(model, (2.5, 12.5))
    if model in _LONG and u["in"] + u["cache_w"] + u["cache_r"] > _LONG[model]:
        pin, pout = pin * 5, pout * 5
    tok = ((u["in"] + u["cache_w"] * 1.25 + u["cache_r"] * _CACHE_R.get(model, 0.1)) * pin + u["out"] * pout) / 1e6
    return tok * (1 if batch else 2) + u["search"] * 0.01


class _Deferred(BaseException):
    """보정 요청을 배치로 넘겼다 — 답이 오면 그 종목을 처음부터 다시 처리한다.

    Exception 이 아니라 BaseException 이다. 보정 호출은 'except Exception' 으로 감싸여 있어(호출이
    실패해도 리포트는 쓴다), 보통 예외면 그 자리에서 '실패' 로 삼켜진다."""


def _req_key(tk, params):
    """보정 요청의 이름 — 배치의 custom_id 로 쓴다. 종목 + 요청 내용의 지문이라, 같은 종목을 다시
    처리할 때 같은 요청이면 같은 이름이 나온다(코드가 바뀌어 요청이 달라지면 이름도 달라진다)."""
    h = hashlib.sha1(json.dumps(params, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()
    return f"{tk}-{h[:24]}"


class _RepairQueue:
    """회수 단계의 보정(영문 채우기 · 표현 교정)을 배치로 보낸다(2026-10-08 사장 "무조건 batch API만").

    보정 함수(fill_missing_en · check_report_text.repair)는 그대로 cl.messages.create(...) 를 부른다.
    이 대리인이 그 요청을 받아
      · 지난 보정 배치에서 받아 둔 답이 있으면 그 답을 돌려주고,
      · 없으면 요청을 대기열에 적고 _Deferred 를 던진다 — 그 종목은 이번에 저장하지 않는다.
    회수가 끝나면 대기열을 배치 하나로 주문한다. 다음 회수(30분마다)가 답을 받아 그 종목들을 처음부터
    다시 처리한다 — 같은 배치 결과 · 같은 답이라 같은 요청이 같은 자리에서 다시 나온다. 영문 채우기와
    표현 교정이 한 종목에 다 걸리면 두 번 오간다.

    last=True 면 더 미루지 않는다 — 답이 없는 요청은 실패로 돌려준다(보정 없이 전처럼 처리한다).
    받은 답이 실패면 보통 예외를 던진다 — 보정 함수를 부르는 쪽이 '호출 실패' 로 다룬다(전과 같다)."""

    def __init__(self, answers=None, last=False):
        self.answers = answers or {}
        self.last = last
        self.queue = {}
        self.tk = None
        outer = self

        class _Msgs:
            def create(self, **kw):
                return outer._ask(kw)

            def stream(self, **kw):
                raise RuntimeError("보정은 배치로만 보낸다")

        self.messages = _Msgs()

    def _ask(self, params):
        key = _req_key(self.tk, params)
        got = self.answers.get(key)
        if got is None and not self.last:
            self.queue[key] = params
            raise _Deferred(key)
        if got is None or got.get("error"):
            raise RuntimeError(f"보정 배치 답 없음({(got or {}).get('error') or '대기 횟수 초과'})")
        return types.SimpleNamespace(content=[types.SimpleNamespace(type="text", text=got.get("text") or "")],
                                     model=got.get("model"), usage=None, stop_reason=got.get("stop_reason"))


# 저장 전 검토를 켜고 끈다(2026-10-09). 1단계는 끈 채로 올리고, 시험 회수(review_replay)로 고침의 품질과 값을 본 뒤 켠다.
# 켜면 리포트마다 검토 요청 하나가 보정 배치에 실린다(Sonnet 5 배치 · 한 편 약 3~5센트).
REVIEW_ON = os.getenv("REPORT_REVIEW", "0") == "1"


def review_material(name, q):
    """검토용 재료 — 실적 표의 연간 · 분기 값(매출 · 영업이익 · 지배순이익). 화면에 없는 지표(ROE)는 넣지 않는다."""
    if not isinstance(q, dict):
        return ""
    out = []
    for a in q.get("annual") or []:
        out.append(f"  - {name} {a.get('year')}년: 매출 {_eok(a.get('rev'))} · 영업이익 {_eok(a.get('op'))} · 지배순이익 {_eok(a.get('np_owner'))}")
    for r in q.get("quarterly") or []:
        out.append(f"  - {name} {r.get('q')}: 매출 {_eok(r.get('rev'))} · 영업이익 {_eok(r.get('op'))} · 지배순이익 {_eok(r.get('np_owner'))}")
    return "\n".join(out)


# 보정 배치를 몇 번까지 오가나. 한 종목은 영문 채우기 · 표현 교정 두 번이면 끝난다. 코드가 바뀌어
# 요청 이름이 달라지는 경우에 대비한 한도다 — 넘기면 답이 없는 보정은 실패로 다루고 마무리한다.
REPAIR_ROUNDS = 4 if REVIEW_ON else 3   # 검토를 켜면 영문 채우기 · 검토 · 표현 교정이 한 종목에 다 걸릴 수 있다


def _answers_from(cl, batch_id, keys, state):
    """보정 배치의 답을 {요청 이름: {text · model} 또는 {error}} 로. 사용량은 state["usage_repair"] 에 더한다."""
    out = {}
    agg_all = state.setdefault("usage_repair", {})
    for r in cl.messages.batches.results(batch_id):
        if r.result.type != "succeeded":
            out[r.custom_id] = {"error": r.result.type}
            continue
        msg = r.result.message
        text = "".join(getattr(b, "text", "") for b in (msg.content or []) if getattr(b, "type", "") == "text")
        mdl = getattr(msg, "model", None) or "?"
        out[r.custom_id] = {"text": text, "model": mdl, "stop_reason": getattr(msg, "stop_reason", None)}
        u = _usage_of(msg)
        if u:
            agg = agg_all.setdefault(mdl, {"n": 0, "in": 0, "cache_w": 0, "cache_r": 0, "out": 0, "search": 0, "usd": 0.0})
            agg["n"] += 1
            for k in ("in", "cache_w", "cache_r", "out", "search"):
                agg[k] += u[k]
            agg["usd"] = round(agg["usd"] + _cost_usd(mdl, u), 6)
    for k in keys:
        out.setdefault(k, {"error": "결과 없음"})
    return out


def _submit_repairs(cl, queue, as_of):
    """대기열을 배치 하나로 주문한다. 배치 ID 를 돌려준다."""
    from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
    from anthropic.types.messages.batch_create_params import Request
    reqs = [Request(custom_id=k, params=MessageCreateParamsNonStreaming(**p)) for k, p in queue.items()]
    b = cl.messages.batches.create(requests=reqs)
    log(f"- 🔧 보정 {len(reqs)}건을 배치로 주문했다: {b.id} — 다음 회수에서 받아 마무리한다")
    return b.id


def collect(cl, as_of, state):
    """배치 하나의 결과를 리포트 파일로 쓴다. (성공 수, 실패 수).

    성공한 종목은 fail·hold 마커를 뗀다. 오류·스키마 불완전은 fail 횟수를 올린다 —
    FAIL_LIMIT 번 연속이면 자동 백필이 그 종목에 더 돈을 쓰지 않는다(사람이 본다).
    만료·취소는 종목 탓이 아니라 세지 않는다.

    사용량(토큰·검색 횟수)을 모델별로 합쳐 state["usage"] 에 남긴다. 리포트 한 장에
    얼마가 드는지를 추정이 아니라 실측으로 알기 위해서다.

    보정(영문 채우기 · 표현 교정)이 필요한 종목은 저장하지 않고 미룬다(_RepairQueue). 그 요청을 배치로
    주문해 state["repair"] 에 적고, 미룬 종목을 state["deferred"] 에 남긴다 — pickup 이 답을 받은 뒤
    그 종목만 다시 처리한다(state["deferred"] 가 있으면 그 종목만 본다 · 사용량은 처음에 이미 셌다).
    """
    batch_id = state["batch_id"]
    data = g.load_stocks()
    by_tk = {s["ticker"]: s for s in data["stocks"]}
    now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9)))
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    ok, fail, done, flagged, deferred = 0, 0, [], [], []
    usage = {}
    repair_off = False
    replay = set(state.get("deferred") or [])
    rounds = len(state.get("repairs") or [])
    mcl = _RepairQueue(state.get("repair_answers"), last=rounds >= REPAIR_ROUNDS)
    for result in cl.messages.batches.results(batch_id):
        tk = result.custom_id
        if replay and tk not in replay:
            continue                          # 지난 회수에서 끝낸 종목
        mcl.tk = tk
        if result.result.type == "succeeded" and not replay:
            u = _usage_of(result.result.message)
            if u:
                mdl = state.get("models", {}).get(tk) or state.get("model", MODEL)
                agg = usage.setdefault(mdl, {"n": 0, "in": 0, "cache_w": 0, "cache_r": 0, "out": 0, "search": 0, "usd": 0.0})
                agg["n"] += 1
                for k in ("in", "cache_w", "cache_r", "out", "search"):
                    agg[k] += u[k]
                agg["usd"] += _cost_usd(mdl, u)
        if result.result.type != "succeeded":
            fail += 1
            if result.result.type == "errored":
                n = S.bump_fail(tk)
                log(f"  · ⚠️ {tk} 결과 errored ({n}번째 실패)")
            else:
                log(f"  · ⚠️ {tk} 결과 {result.result.type}")
            continue
        # 협의 없이 쓰지 않는 사이트(치킨스탁 등)가 검색 결과 · 인용에 들어왔으면 그 글은 저장하지 않는다(2026-10-19).
        leak = g.no_use_urls(result.result.message)
        if leak:
            fail += 1
            n = S.bump_fail(tk)
            log(f"  · 🚫 {tk} 쓰지 않기로 한 사이트가 검색 결과에 들어왔다({leak[0]} 등 {len(leak)}건) — 저장하지 않음 ({n}번째 실패)")
            continue
        try:
            text = g.extract_text(result.result.message)
            rep = g.parse_report(text)
            _sanitize(rep)
            # 곁키에 적어 둔 영문을 제자리로 옮기고 쓰레기 키를 걷어낸 뒤에 검증한다.
            # 돈이 이미 나간 글을 구조 하나 때문에 버리지 않는다. 여기까지는 공짜다.
            moved = normalize_shape(rep)
            if not valid_v2(rep, quiet=True):
                # 한국어가 온전하면 남은 건 영문뿐이다 — 값싼 모델로 그 자리만 옮긴다.
                # 통째로 잘린 응답(섹션이 없는 것)은 살릴 수 없으니 그대로 버리고
                # 다음 run 이 다시 만든다. 그런 글에 돈을 더 쓰지 않는다.
                filled = 0
                if valid_v2(rep, en=False, quiet=True):
                    try:
                        filled = fill_missing_en(mcl, rep)
                    except Exception as e:
                        # 모델을 못 부르는 것과 모델이 못 쓴 것은 다르다. 앞의 것을
                        # 종목 탓으로 적으면 결제 문제 하나로 종목이 영영 묻힌다.
                        if _api_unavailable(e):
                            raise ApiUnavailable(f"{type(e).__name__}: {str(e)[:200]}") from e
                        log(f"  · ({tk} 영문 채우기 실패: {type(e).__name__}: {e})")
                if not valid_v2(rep):          # 실패 사유는 여기서 로그에 남는다
                    fail += 1
                    n = S.bump_fail(tk)
                    # 왜 잘렸는지 남긴다 — max_tokens 면 한도를 올릴 일이고,
                    # end_turn 이면 모델이 스스로 덜 쓴 것이라 프롬프트를 볼 일이다.
                    why = getattr(result.result.message, "stop_reason", None)
                    log(f"  · ⚠️ {tk} 스키마 불완전 — 건너뜀 ({n}번째 실패"
                        f"{', 중단 사유 ' + str(why) if why and why != 'end_turn' else ''})")
                    _log_shape(result.result.message)
                    continue
                log(f"  · 🈯 {tk} 영문 {moved + filled}곳을 채워 되살렸다")
            srcs = collect_sources_v2(result.result.message)
            if srcs:
                rep["sources"] = srcs[:18]
            st = by_tk.get(tk, {})
            rep.update({
                "v": 2, "model": (state.get("models", {}).get(tk) or state.get("model", MODEL)),
                "ticker": tk, "name": st.get("name", tk),
                # name_en이 빈 문자열이어도(DART 영문명 없음) 한글명으로 폴백 — 빈 영문명 방지.
                "name_en": st.get("name_en") or st.get("name") or tk,
                "sector": st.get("sector", ""), "categories": st.get("categories", []),
                "market": st.get("market", ""),
                "reportDate": now.strftime("%Y-%m-%d"),
                "reportTs": now.strftime("%Y-%m-%d %H:%M"),
                "dataDate": state.get("dataDate") or data.get("dataDate", ""),
                "quant": (state.get("quant") or {}).get(tk, {}),
                # 이 글을 쓴 지시문이 지킨 본문 규칙의 판 — 검사가 그 판의 규칙(글을 쓴 과정 · 지난 분기 일정)을 이 글에만 건다.
                "textRules": check_report_text.TEXT_RULES,
            })
            # 한자 → 한글. 프롬프트가 금지해도 '전년比'·'-253億원' 처럼 샌다(228개 리포트).
            # 읽는 사람이 못 읽는 글자는 그 자체로 결함이라 저장 전에 고친다.
            try:
                rep, _hanja = fix_hanja.walk(rep)
                if _hanja:
                    log(f"  · {tk} 한자 {len(_hanja)}곳 한글로: " + ", ".join(f"{a.strip()[:14]}→{b}" for a, b in _hanja[:3]))
            except Exception as e:
                log(f"  · ({tk} 한자 변환 실패: {type(e).__name__}: {e})")
            # 금액 표기 통일 — 한글 맞춤법 제44항(수는 '만' 단위로 띄어 쓴다).
            # 프롬프트에 규칙을 적어도 매번 같게 나오지 않는다. 2,564개를 세니
            # 만 단위를 붙여 쓴 곳이 9,074군데(72%), 한 리포트 안에서 두 방식이
            # 섞인 것도 34개였다. 정규식으로 확정할 수 있는 종류라 저장 전에 맞춘다.
            try:
                _nsp, rep = number_spacing.normalize_report(rep, commas=True)
                if _nsp:
                    log(f"  · {tk} 금액 표기 {_nsp}곳 정리 (79조3,187억원 → 79조 3,187억원)")
            except Exception as e:
                log(f"  · ({tk} 금액 표기 정리 실패: {type(e).__name__}: {e})")
            # 저장 전 정리(check_report_text.prepare) — 작성 재료의 영어 금액 표기('[KRW 251 billion]')가 한국어 본문에 샌 것 ·
            # 마침표 겹침을 걷는다. 2026-11-08 에 정리 함수에만 넣어 이 경로(검토를 끈 회수 — 기본)는 부르지 않았고, 결산월 이름이
            # 붙은 재료를 옮긴 금비(2026-11-10)가 대괄호째 저장됐다(전수 검사가 잡았다). 몇 번 돌려도 같다.
            rep = check_report_text.prepare(rep)
            # 금지 표현 검사 — 프롬프트는 부탁이지 강제가 아니다. 실제로 2,563개 중
            # 99개(3.9%)가 금지해 둔 표현을 담고 있었다. 걸리면 그 섹션만 작은 모델에
            # 넘겨 위반 문장을 고쳐 쓴다(check_report_text.repair). 고친 결과가 검사에
            # 덜 걸릴 때만 채택한다. 그래도 남으면 로그에 남기고 리포트는 그대로 쓴다 —
            # 글 하나 때문에 종목을 통째로 비우는 게 더 나쁘다.
            try:
                bad_text = check_report_text.check(rep)
            except Exception:
                bad_text = []
            # 저장 전 검토(2026-10-09) — 기계 검사가 못 잡는 깨진 문장 · 재료와 다른 서술 · 앞뒤 모순 · 낡은 기사 · 회사 설명 오류를
            # 값싼 모델이 재료(실적 표)와 함께 읽고 고칠 곳만 돌려준다(check_report_text.review). 배치 대기열(mcl)을 거친다 — 답이
            # 오기 전에는 이 종목을 미룬다. 고친 뒤에도 남은 위반은 아래 표현 교정이 한 번 더 고친다.
            if REVIEW_ON and not repair_off:
                try:
                    got = check_report_text.review(
                        mcl, rep, bad_text, kind="report", as_of=(state.get("created") or as_of)[:10],
                        material=review_material(rep.get("name") or tk, rep.get("quant")),
                        names=f"  - {rep.get('name') or tk}({check_report_text.clean_en(rep.get('name_en'))}) — 이 리포트의 회사",
                        hints=check_report_text.en_gap_hints(rep))
                except Exception as e:
                    got = None
                    log(f"  · ({tk} 검토 호출 실패: {type(e).__name__}: {e})")
                    if _api_unavailable(e):
                        repair_off = True
                        log("  · (검토 · 교정은 이번 회수에서 접는다 — 모델을 부를 수 없다)")
                if got:
                    rep, _after, note = got
                    rep = check_report_text.prepare(rep)
                    bad_text = check_report_text.check(rep)
                    log(f"  · 🔎 {tk} {note} → 남은 위반 {len(bad_text)}건")
            if bad_text and not repair_off and os.getenv("REPORT_REPAIR", "1") != "0":
                # 어느 규칙에 걸려 교정으로 가는지 남긴다 — 보정이 배치로 미뤄지면 아래 '⏳' 줄에는 종목만 남아
                # 새 규칙(reader · dup)이 교정을 거쳤는지 기록으로 가릴 수 없었다(2026-11-09 하이쿠 첫 주문 점검).
                log(f"  · {tk} 검사 위반 {len(bad_text)}건("
                    f"{', '.join(f'{r} {n}' for r, n in sorted(Counter(h['rule'] for h in bad_text).items()))}) → 교정")
                try:
                    fixed = check_report_text.repair(mcl, rep, bad_text)
                except Exception as e:
                    fixed = None
                    log(f"  · ({tk} 교정 호출 실패: {type(e).__name__}: {e})")
                    # 표현 교정은 없어도 리포트를 쓸 수 있다. 바깥이 막힌 것이면
                    # 남은 종목마다 같은 예외를 기다리지 말고 이번 회수에선 접는다.
                    if _api_unavailable(e):
                        repair_off = True
                        log("  · (교정은 이번 회수에서 접는다 — 모델을 부를 수 없다)")
                if fixed:
                    rep, remaining = fixed
                    log(f"  · ✏️ {tk} 표현 교정 {len(bad_text)}건 → 남은 {len(remaining)}건")
                    bad_text = remaining
            if bad_text:
                flagged.append(tk)
                kinds = sorted({h["rule"] for h in bad_text})
                risky = any(h["level"] == "위험" for h in bad_text)
                # 걸린 말(match)만 찍는다 — 문장은 회원 전용 구간의 글이고 실행 기록은 공개다(2026-12-03 · 글은 dump 를 key 와 함께)
                log(f"  · {'🚫' if risky else '⚠️'} {tk} 금지 표현 {len(bad_text)}건 "
                    f"({', '.join(kinds)}) — [{bad_text[0]['section']}] {str(bad_text[0].get('match', ''))[:30]!r}")
            # 깨진 글자·태그는 표현이 아니라 글자가 망가진 것이다 — 화면에 '경�쟁'·'경쁴력'·'<sup …>' 가
            # 그대로 찍힌다(2026-09-26 사장이 먼저 봤다). 교정 뒤에도 남았으면 저장하지 않는다. 있던
            # 리포트는 그대로 둔다(낡아도 읽힌다). fail 에 세므로 다음 회차가 다시 만들고, 거듭 실패하면
            # 다른 실패와 같이 멈춰 사람이 본다.
            # 2026-10-09 부터는 검사 위반이 하나라도 남으면 저장하지 않는다(받은 자료 언급 · 상대 시점 · 영어 낱말 · 투자 판단까지).
            # 전에는 표현 문제는 로그만 남기고 썼는데, 검사 묶음의 전수 검사(check_report_text_test)는 사람이 돌릴 때만 돌아
            # 사이트에 먼저 걸렸다(업종 분석 30편 · 리포트 2,703편 중 690편 — 사장이 크게 질책했다).
            if bad_text:
                fail += 1
                n = S.bump_fail(tk)
                h0 = bad_text[0]
                log(f"  · 🚫 {tk} 검사 위반 {len(bad_text)}건({', '.join(sorted({h['rule'] for h in bad_text}))})이 교정 뒤에도 남아 "
                    f"저장하지 않음 ({n}번째 실패) — [{h0['section']}] {str(h0.get('match', ''))[:30]!r}")
                continue

            # 회원 전용 구간(실적 분석 ~ 종합 의견)은 공개 파일에 쓰지 않는다 — 봉인해 옆 폴더에 둔다(2026-12-03 · report_store)
            report_store.save_file(OUT_DIR / f"{tk}.json", rep)
            S.clear_fail(tk)
            S.clear_hold(tk)
            done.append(tk)
            ok += 1
        except _Deferred:
            deferred.append(tk)
            log(f"  · ⏳ {tk} 보정을 배치로 넘긴다 — 답을 받은 뒤 저장한다")
        except ApiUnavailable:
            # 종목 문제가 아니다 — 아래 '파싱 실패' 로 세면 결제 문제 하나로
            # 종목이 묻힌다. 여기서 그대로 올려보내 회수 자체를 멈춘다.
            raise
        except Exception as e:
            fail += 1
            n = S.bump_fail(tk)
            log(f"  · ⚠️ {tk} 파싱 실패: {type(e).__name__}: {e} ({n}번째 실패)")
            _log_shape(result.result.message)

    # 전역 인덱스(reports-index.js)는 병렬 커밋 충돌을 피하려 여기서 쓰지 않는다.
    # → 워치독이 reindex(단일 직렬)로 전체 v2에서 재생성한다. 이 run은 자기 종목 JSON만 커밋.
    have = sum(1 for p in OUT_DIR.glob("*.json") if S.TICKER.fullmatch(p.stem))
    log(f"\n✅ v2 회수 완료 · 성공 {ok}/실패 {fail} → data/reports_v2/ ({have}개)")
    if flagged:
        log(f"⚠️ 금지 표현이 남은 {len(flagged)}개 — 다시 만들 대상: {','.join(flagged)}")
    if usage:
        for mdl, a in usage.items():
            a["usd"] = round(a["usd"], 3)
            log(f"💵 {mdl} {a['n']}건 · 입력 {a['in']:,}(캐시쓰기 {a['cache_w']:,}·읽기 {a['cache_r']:,}) "
                f"· 출력 {a['out']:,} · 검색 {a['search']} → 약 ${a['usd']:.2f} "
                f"(장당 ${a['usd'] / a['n']:.3f})")
        state["usage"] = usage
    for mdl, a in (state.get("usage_repair") or {}).items():
        log(f"💵 {mdl} 보정 {a['n']}건(배치) · 입력 {a['in']:,} · 출력 {a['out']:,} → 약 ${a['usd']:.3f}")
    state["deferred"] = deferred
    if mcl.queue:
        try:
            rb = _submit_repairs(cl, mcl.queue, as_of)
        except Exception as e:
            if _api_unavailable(e):
                raise ApiUnavailable(f"{type(e).__name__}: {str(e)[:200]}") from e
            # 주문이 거절됐다(요청 모양 등) — 미룬 종목은 보정 없이 마무리한다(전에 호출이 실패했을 때와 같다).
            log(f"  · (보정 배치를 주문하지 못했다: {type(e).__name__}: {e} — 보정 없이 마무리한다)")
            answers = state.setdefault("repair_answers", {})
            for k in mcl.queue:
                answers[k] = {"error": f"주문 실패 {type(e).__name__}"}
            state.setdefault("repairs", []).append(f"주문 실패 {as_of}")
            ok2, fail2 = collect(cl, as_of, state)
            return ok + ok2, fail + fail2
        state["repair"] = {"batch_id": rb, "created": as_of, "keys": list(mcl.queue)}
    return ok, fail


def sync_list_index(tickers):
    """리포트 목록(reports-index.js)의 제목·날짜를 v2와 일치시킨다."""
    import re as _re
    p = ROOT / "data" / "reports-index.js"
    if not p.exists():
        return
    try:
        m = _re.search(r"window\.KOS_REPORTS\s*=\s*(\{.*\});", p.read_text(encoding="utf-8"), _re.S)
        payload = json.loads(m.group(1))
        n = 0
        for tk in tickers:
            f = OUT_DIR / f"{tk}.json"
            if tk in payload.get("reports", {}) and f.exists():
                v2 = json.loads(f.read_text(encoding="utf-8"))
                payload["reports"][tk] = {"title": v2.get("title"),
                                          "reportDate": v2.get("reportDate"),
                                          "reportTs": v2.get("reportTs")}
                n += 1
        p.write_text("// KOS ai — 리포트 인덱스(자동 생성). 전체 본문은 data/reports 폴더의 종목별 JSON 참조.\n"
                     "window.KOS_REPORTS = " + json.dumps(payload, ensure_ascii=False) + ";\n",
                     encoding="utf-8")
        log(f"- 목록 인덱스 제목 동기화: {n}건")
    except Exception as e:
        log(f"- (인덱스 동기화 실패: {type(e).__name__}: {e})")


def _quant_ok(new, old):
    """새로 수집한 정량이 기존보다 확실히 부실하면 갈아 끼우지 않는다.

    DART 가 일시적으로 막히거나 하루 호출 한도를 넘기면 빈 값이 돌아온다.
    그걸 그대로 덮어쓰면 멀쩡하던 리포트가 통째로 빈다. 589종목을 한꺼번에
    다시 돌리기 전에 걸어 두는 빗장이다."""
    if not isinstance(new, dict):
        return False

    def filled(q):
        return [a for a in (q.get("annual") or [])
                if a.get("np_owner") is not None or a.get("rev") is not None]

    if not filled(new):
        return False
    if isinstance(old, dict) and filled(old):
        # 결산 시점에 한 해쯤 밀리는 건 정상이므로 한 칸은 봐준다.
        if len(filled(new)) < len(filled(old)) - 1:
            return False
    return True


def patch_quant(as_of):
    """기존 v2 리포트의 정량(quant) 블록만 다시 수집해 교체한다(LLM 재호출 없음·무료).
    본문 텍스트는 그대로 두고 숫자만 최신 방식으로 갱신할 때 사용."""
    data, targets = pick_targets()
    quants, errors, unavailable = collect_all_quant(targets, data)
    n = kept = 0
    for st in targets:
        tk = st["ticker"]
        f = OUT_DIR / f"{tk}.json"
        if tk in quants and f.exists():
            rep = json.loads(f.read_text(encoding="utf-8"))
            if not _quant_ok(quants[tk], rep.get("quant")):
                kept += 1
                log(f"  ⏭️  {tk} {st['name']} — 새로 수집한 값이 부실해 기존 값을 지킨다")
                continue
            rep["quant"] = quants[tk]
            rep["dataDate"] = data.get("dataDate", rep.get("dataDate", ""))
            f.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
            n += 1
            log(f"  · 정량 교체 {tk} {st['name']}")
    log(f"\n✅ 정량 patch 완료: {n}건 (본문 텍스트 유지)"
        + (f" · 기존 값 지킴 {kept}건" if kept else ""))
    if unavailable:
        _die_dart(unavailable)


def recover(cl, as_of, batch_id=""):
    """상태 파일이 없는 배치(옛 run 에서 제출됐으나 파일이 커밋되지 않은 것)를
    ID 로 회수한다(재과금 없음). 제출 시점 quant 가 없으므로 현재 데이터로
    재수집해 채운다(표시용이라 무방). batch_id 비우면 가장 최근 배치."""
    if not batch_id:
        recent = list(cl.messages.batches.list(limit=1))
        if not recent:
            log("❌ 배치가 없습니다.")
            return
        batch_id = recent[0].id
        log(f"- batch_id 미지정 → 최근 배치 사용: {batch_id}")
    b = cl.messages.batches.retrieve(batch_id)
    log(f"- 배치 {batch_id} 상태: {b.processing_status} · 성공 {b.request_counts.succeeded}")
    if b.processing_status != "ended":
        log("- 아직 처리 끝나지 않음 — 나중에 다시 recover")
        return
    # 배치에 어떤 종목이 들어 있는지는 결과에서 읽는다 — REPORT_TICKERS 를 안 줘도 된다.
    ids = [r.custom_id for r in cl.messages.batches.results(batch_id)]
    os.environ["REPORT_TICKERS"] = ",".join(ids)
    os.environ["REPORT_ALLOW_INFLIGHT"] = "1"
    data, targets = pick_targets()
    rank_of = {s["ticker"]: i + 1 for i, s in enumerate(_ranked(data))}
    log(f"- 정량 재수집 {len(targets)}개(제출시점 quant 유실분 재구성)...")
    quants, errors, unavailable = collect_all_quant(targets, data)
    models = {st["ticker"]: model_for(rank_of.get(st["ticker"])) for st in targets}
    state = {"batch_id": batch_id, "created": as_of, "model": MODEL, "models": models,
             "tickers": ids, "dataDate": data.get("dataDate", ""), "count": len(ids),
             "quant": quants, "recovered": True}
    path = S.batch_path(batch_id)
    _write_state(path, state)
    log(f"- 상태 재구성 완료(quant {len(quants)}) → 회수 시작")
    ok, fail = collect(cl, as_of, state)
    state["result"] = {"ok": ok, "fail": fail}
    if state.get("repair"):
        _write_state(path, state)             # 보정을 기다리는 종목은 다음 회수(pickup)가 마무리한다
        log(f"⏳ 보정을 기다리는 종목 {len(state.get('deferred') or [])}개 — 다음 회수가 마무리한다")
    else:
        state["collected"] = as_of
        for k in ("quant", "deferred", "repair_answers"):
            state.pop(k, None)
        _write_state(path, state)
    if unavailable:
        _die_dart(unavailable)


def _die_dart(e):
    """DART 가 막혔다. 여기까지 만든 것은 그대로 두고(호출자가 이미 저장했다) 실패로 나간다."""
    log(f"⛔ DART 를 쓸 수 없다 — {e}. 이 run 은 여기서 멈춘다. skip 은 남기지 않았다.")
    if getattr(e, "status", "") in ("020", "021"):
        S.mark_quota_exhausted()
        log("    하루 호출 한도 초과 — 한국시간 자정에 풀린다. "
            "data/dart_quota_exhausted 에 오늘 날짜를 남겨 워치독이 오늘은 재가동하지 않게 한다.")
    sys.exit(EXIT_DART_UNAVAILABLE)


def _die_credit(e=None):
    """모델 계정이 막혔다 — 종목 탓이 아니므로 아무 마커도 남기지 않고 끝낸다.

    워크플로가 이 코드를 보고 '충전하라' 고 알려 준다. self-chain 도 서지 않는다."""
    if e is not None and _no_credit(e):
        S.mark_credit_exhausted(str(e)[:200])
    log("⛔ 모델을 부를 수 없어 여기서 끝낸다 — 계정 잔액·인증을 확인할 것.")
    sys.exit(EXIT_NO_CREDIT)



_FSDUMP_IDS = ("_Revenue", "OperatingIncomeLoss", "_ProfitLoss", "ProfitLossAttributableToOwnersOfParent",
               "ProfitLossAttributableToNonControllingInterests", "BasicEarningsLossPerShare",
               "_Equity", "EquityAttributableToOwnersOfParent")
_FSDUMP_COLS = ("thstrm_amount", "thstrm_add_amount", "frmtrm_amount", "frmtrm_q_amount", "frmtrm_add_amount")


def fs_dump(targets):
    """재무 원문 보기(진단 · 돈 안 듦 · 저장 안 함). 종목마다 지난해 연간과 지난해 · 올해 분기 보고서를 연결(CFS) ·
    별도(OFS) · 요약재무로 따로 불러, 있는지와 주요 계정의 당기 · 누적 · 전기 칸을 그대로 찍는다.
    작성 기준(연결 · 별도)이 해마다 · 보고서마다 다른 회사의 분기 처리를 고칠 때 근거로 쓴다(2026-11-09)."""
    dart = g.get_dart()
    if not dart:
        log("❌ DART 초기화 실패")
        return
    cur = datetime.date.today().year
    combos = [(cur - 1, "11011")] + [(y, c) for y in (cur - 1, cur) for c in ("11013", "11012", "11014")]

    def call(fn, *a, **kw):
        buf, err = io.StringIO(), ""
        try:
            with contextlib.redirect_stdout(buf):
                df = fn(*a, **kw)
        except Exception as e:
            df, err = None, f"{type(e).__name__}: {e}"
        msg = " ".join(ln.strip() for ln in buf.getvalue().splitlines() if ln.strip())
        for m in _DART_STATUS.finditer(msg + err):
            if m.group(1) not in ("000", "013"):
                raise DartUnavailable(m.group(1), m.group(2) or "")
        return df, (err or msg)[:160]

    for st in targets:
        tk = st["ticker"]
        log(f"### {tk} {st['name']}")
        # 결산월과 최근 정기보고서 접수 — 반기가 조회에 없을 때 결산월이 다른지, 공시가 늦었는지 가른다(2026-11-10).
        info, note = call(dart.company, tk)
        if isinstance(info, dict):
            log(f"  결산월 {info.get('acc_mt')} · 법인 구분 {info.get('corp_cls')} · 업종 {info.get('induty_code')}")
        elif note:
            log(f"  회사 개황 조회 실패 · {note}")
        start = (datetime.date.today() - datetime.timedelta(days=300)).strftime("%Y%m%d")
        lst, note = call(dart.list, tk, start=start, kind="A", final=False)
        if lst is None or getattr(lst, "empty", True):
            log(f"  최근 정기보고서 접수: 없음" + (f" · {note}" if note else ""))
        else:
            for _, r in lst.head(8).iterrows():
                log(f"  접수 {r.get('rcept_dt')} {r.get('report_nm')}")
        for y, c in combos:
            if not _reprt_available(c, y):
                continue
            for fs in ("CFS", "OFS"):
                df, note = call(dart.finstate_all, tk, y, reprt_code=c, fs_div=fs)
                n = 0 if df is None or getattr(df, "empty", True) else len(df)
                log(f"  {y} {c} {fs}: {n}행" + (f" · {note}" if note and not n else ""))
                if not n:
                    continue
                shown = 0
                for _, r in df.iterrows():
                    aid = str(r.get("account_id", "")).strip()
                    if str(r.get("sj_div", "")) not in ("IS", "CIS", "BS") or not aid.endswith(_FSDUMP_IDS):
                        continue
                    vals = " · ".join(f"{k.replace('_amount', '')}={r.get(k)}" for k in _FSDUMP_COLS if k in df.columns)
                    log(f"    {r.get('sj_div')} {aid} [{str(r.get('account_nm', '')).replace(' ', '')}] {vals}")
                    shown += 1
                    if shown >= 14:
                        break
            df, note = call(g._safe_finstate, dart, tk, y, c)
            if df is None or getattr(df, "empty", True):
                log(f"  {y} {c} 요약재무: 0행" + (f" · {note}" if note else ""))
                continue
            for _, r in df.iterrows():
                nm = str(r.get("account_nm", "")).replace(" ", "")
                if nm in ("매출액", "영업이익", "당기순이익", "당기순이익(손실)", "자본총계"):
                    vals = " · ".join(f"{k.replace('_amount', '')}={r.get(k)}" for k in _FSDUMP_COLS if k in df.columns)
                    log(f"    요약 {r.get('fs_div')} [{nm}] {vals}")


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "auto"
    as_of = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=9))).strftime("%Y-%m-%d %H:%M")

    if mode == "quant":
        data, targets = pick_targets()
        _, _, unavailable = collect_all_quant(targets, data)
        if unavailable:
            _die_dart(unavailable)
        return
    if mode == "fsdump":         # 재무 원문 보기 — 진단 · 돈 안 듦 · 저장 안 함
        _, targets = pick_targets()
        try:
            fs_dump(targets)
        except DartUnavailable as e:
            _die_dart(e)
        return
    if mode == "patch":
        patch_quant(as_of)
        return

    # ── 과금 정지 스위치 ────────────────────────────────────────────────
    # data/reports_paused 파일이 있으면 돈이 드는 모드를 전부 건너뛴다.
    #
    # 여기 두는 이유: 리포트를 만드는 길이 여럿이다(공시 트리거, 워치독의
    # 자동 재가동, 수동 실행). 워크플로마다 스위치를 달면 하나를 빠뜨린다.
    # 전부 이 함수를 지나므로 여기 한 곳이면 새는 곳이 없다.
    #
    # quant·patch 는 계산만 하고 API 를 부르지 않으므로 막지 않는다.
    # pickup 은 이미 결제된 결과를 받아오는 것이라 막지 않는다 — 멈춰 있는 동안
    # 배치가 만료(29일)되면 낸 돈이 그대로 사라진다.
    #
    # 켜고 끄는 법:  파일을 지우면 다시 돈다.  touch data/reports_paused 로 멈춘다.
    if PAUSE_FILE.exists() and mode not in ("pickup", "collect", "batches", "recover"):
        why = PAUSE_FILE.read_text(encoding="utf-8").strip()
        log(f"⏸️  과금 정지 중 — '{mode}' 를 건너뛴다.")
        log(f"    {PAUSE_FILE.relative_to(ROOT)} 을 지우면 다시 돈다.")
        if why:
            log(f"    사유: {why.splitlines()[0]}")
        return

    # 예전에는 여기서 저장된 리포트 전체를 검산해 하나라도 걸리면 아무것도
    # 시작하지 않았다. 그 검산은 '지금 주문할 종목의 새 숫자' 와는 무관한
    # 데다(옛 리포트를 본다), 한 회사의 공시 오류가 2,600종목의 갱신을 통째로
    # 세웠다. 지금은 submit 이 종목마다 새로 모은 숫자를 검산해 걸린 종목만 뺀다.

    import anthropic
    key = os.getenv("ANTHROPIC_API_KEY")
    if not key:
        log("❌ ANTHROPIC_API_KEY 없음")
        sys.exit(1)
    cl = anthropic.Anthropic(api_key=key)

    # 즉시 호출 창구를 막는다 — 리포트는 배치로만 부른다(2026-10-08 사장 "무조건 batch API만 · 모닝브리핑
    # 제외"). 회수 단계의 보정도 _RepairQueue 로 배치에 실린다. 실수로 부르면 그 자리에서 멈춘다.
    def _blocked(*_a, **_kw):
        raise RuntimeError("리포트는 Batch API 로만 부른다 — messages.create 가 아니라 messages.batches.create")

    cl.messages.create = _blocked
    cl.messages.stream = _blocked

    if mode == "submit":
        r = submit(cl, as_of)
        if r["unavailable"]:
            _die_dart(r["unavailable"])
        if r.get("no_credit"):
            _die_credit()
    elif mode in ("collect", "pickup"):
        try:
            pickup(cl, as_of)
        except ApiUnavailable as e:
            _die_credit(e)
    elif mode == "batches":
        # 최근 배치 목록 — 취소된 run에서 제출된 배치 회수 여부 진단용
        lines = ["# 최근 Anthropic 배치"]
        for b in cl.messages.batches.list(limit=20):
            rc = b.request_counts
            tot = rc.processing + rc.succeeded + rc.errored + rc.canceled + rc.expired
            lines.append(f"{b.id} | {b.processing_status} | created {b.created_at} | "
                         f"성공 {rc.succeeded}/{tot} (처리 {rc.processing}·오류 {rc.errored}·만료 {rc.expired})")
        (ROOT / "data" / "_batches.txt").write_text("\n".join(lines), encoding="utf-8")
        log("\n".join(lines))
    elif mode == "recover":
        recover(cl, as_of, os.getenv("RECOVER_BATCH_ID", ""))
    else:
        # auto — 주문을 넣고 잠깐만 기다린다.
        #
        # 전에는 여기서 최대 5시간을 기다렸다. 배치는 24시간까지 걸릴 수
        # 있는데 잡은 6시간에 잘리므로, 기다리다 잘리면 결과를 못 받는다.
        # 8월 20일 새벽 479건이 그렇게 날아갔다. 돈은 이미 나간 뒤였다.
        #
        # 그래서 짧게만 기다리고(SHORT_WAIT), 안 끝났으면 그대로 끝낸다.
        # 남은 배치는 collect_batch 워크플로가 30분마다 와서 회수한다.
        # 주문과 회수가 분리되면 6시간 제한이 의미가 없어진다. 상태 파일
        # (data/batches_v2/)이 커밋되는 것이 그 전제다 — 워크플로를 볼 것.
        r = submit(cl, as_of)
        bid = r["batch_id"]
        if bid and not r["unavailable"]:
            if poll(cl, bid, budget=SHORT_WAIT):
                try:
                    pickup(cl, as_of, only={bid})      # 자기 주문만 — 남의 주문은 collect_batch 가 받는다
                except ApiUnavailable as e:
                    _die_credit(e)
            else:
                log(f"- 아직 처리 중 — 여기서 끝낸다. collect_batch 가 회수한다({bid}).")
        if r["unavailable"]:
            _die_dart(r["unavailable"])
        if r.get("no_credit"):
            _die_credit()


if __name__ == "__main__":
    main()
