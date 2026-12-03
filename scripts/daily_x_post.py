#!/usr/bin/env python3
"""하루 1종목 — X(트위터) 게시용 '한국어' 글을 텔레그램으로 푸시.

장 마감 후 실행. 그날 '급등한 종목'(거래대금·시총으로 거른 진짜 급등주) 중 1개를
골라, 우리 리포트·시세를 근거로 Claude가 개인투자자가 흥미롭게 읽을 한국어 X 글을
작성해 텔레그램으로 보낸다. 사람은 검토 후 X에 복붙만 하면 됨(자동 게시 X — 정지·스팸 방지).

훅은 '오늘 몇 % 급등'이고, 본문은 '이 회사가 뭐 하는 곳인지'를 리포트로 풀어준다.
급등 촉매를 확실히 모르면 지어내지 않는다.

원칙: 중립. 매수/매도·목표주가·"오른다/추격" 금지. 사실+양면(강/약)만. 끝에 면책 1줄.

필요 시크릿: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, ANTHROPIC_API_KEY
환경변수(옵션): NEWS_MODEL(기본 claude-sonnet-4-6), X_TICKER(수동지정),
              X_FORCE(1이면 같은 날 재전송 허용·테스트용),
              X_SURGE_MIN(급등 기준 %, 기본 7), X_TV_MIN(거래대금 하한 원, 기본 5e9),
              X_MCAP_MIN(시총 하한 조, 기본 0.05)
"""
import os
import re
import sys
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import number_spacing  # noqa: E402  시가총액 표기 — 1조 미만은 억(0.0조 → 500억)

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "data" / "_x_daily.json"
KST = timezone(timedelta(hours=9))

TG_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TG_CHAT = os.getenv("TELEGRAM_CHAT_ID", "").strip()
ANTHROPIC_KEY = os.getenv("ANTHROPIC_API_KEY", "").strip()
MODEL = os.getenv("NEWS_MODEL", "claude-sonnet-4-6")
NO_REPEAT = 45   # 최근 N종목은 다시 안 뽑음(로테이션)
POOL = 180       # 인지도 높은 상위 시총 N개 중에서만 선정


def log(*a):
    print(*a, flush=True)


def loadjs(path, var):
    t = (ROOT / path).read_text(encoding="utf-8")
    m = re.search(re.escape(var) + r"\s*=\s*(\{.*)", t, re.S)
    return json.loads(m.group(1).rstrip().rstrip(";"))


def load_state():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return {"last_date": "", "recent": []}


def save_state(st):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")


def _stats(stock, valmap):
    p = stock.get("price")
    e = valmap.get(stock["ticker"], {})
    eps, bps, dps = e.get("eps"), e.get("bps"), e.get("dps")
    per = round(p / eps, 1) if (eps and eps > 0 and p) else None
    pbr = round(p / bps, 2) if (bps and bps > 0 and p) else None
    div = round(dps / p * 100, 2) if (dps and p) else None
    return per, pbr, div


def _thesis(tk):
    try:
        rp = json.loads((ROOT / "data" / "reports_v2" / f"{tk}.json").read_text(encoding="utf-8"))
        return t2(rp.get("title")), t2(rp.get("lead"))
    except Exception:
        return "", ""


SURGE_MIN = float(os.getenv("X_SURGE_MIN", "7"))     # 급등 기준(%)
TV_MIN = float(os.getenv("X_TV_MIN", "5e9"))          # 거래대금 하한(원) — 실제 관심의 증거
MCAP_MIN = float(os.getenv("X_MCAP_MIN", "0.05"))     # 시총 하한(조) — 순수 잡주 제외


def build_candidates(st):
    """그날 '급등한 종목' 후보 추림. 순수 상위 상승주엔 초소형 잡주가 많으므로
    거래대금(관심)·시총 하한으로 걸러 '진짜 급등주'만 남긴다. 리포트 있는 종목만."""
    live = loadjs("data/stocks.js", "window.KOS_LIVE_DATA")["stocks"]
    valmap = loadjs("data/valuation.js", "window.KOS_VALUATION")["stocks"]
    have = set(p.stem for p in (ROOT / "data" / "reports_v2").glob("*.json"))
    recent = set(st.get("recent", [])[-NO_REPEAT:])
    base = [s for s in live if s["ticker"] in have and s["ticker"] not in recent
            and (s.get("trading_value") or 0) >= TV_MIN
            and (s.get("mcap") or 0) >= MCAP_MIN]

    # 급등 문턱을 점진적으로 완화(장 전체가 약한 날에도 항상 후보 확보)
    movers = []
    for thr in (SURGE_MIN, 5, 3, 1.5, 0.5):
        movers = sorted([s for s in base if (s.get("change") or 0) >= thr],
                        key=lambda s: s.get("change") or 0, reverse=True)[:15]
        if movers:
            log(f"급등 기준 {thr}% · 후보 {len(movers)}종목")
            break

    cands = []
    for s in movers:
        per, pbr, div = _stats(s, valmap)
        title, lead = _thesis(s["ticker"])
        cands.append({"stock": s, "tag": "surge", "per": per, "pbr": pbr, "div": div,
                      "change": s.get("change"), "title": title, "lead": lead})
    # 최후 폴백: 그래도 없으면 거래대금 상위 상승주(리포트 보유) 1개
    fb = sorted([s for s in live if s["ticker"] in have and (s.get("change") or 0) > 0],
                key=lambda s: s.get("trading_value") or 0, reverse=True)
    fallback = fb[0] if fb else None
    return cands, fallback


def choose_with_judgment(cands):
    """후보 중 '오늘 올릴 1개'를 Claude 편집 판단으로 선정."""
    if len(cands) == 1:
        return cands[0]["stock"]
    import anthropic
    client = anthropic.Anthropic(api_key=ANTHROPIC_KEY)
    rows = []
    for c in cands:
        s = c["stock"]
        rows.append(
            f'{s["ticker"]} {s.get("name")} | {s.get("sector")} | 당일 {c["change"]}% '
            f'| 시총 {number_spacing.mcap_text(s.get("mcap"))} | PER {c["per"]} | PBR {c["pbr"]} '
            f'| 배당 {c["div"]}% | [{c["tag"]}] | 논지: {(c["lead"] or c["title"])[:160]}')
    sys_p = (
        "You are the editor of KOSAI, an English research brand on Korean stocks. "
        "Pick exactly ONE stock from the list that is the most worth a single research post TODAY. "
        "Prefer (a) a clear positive development today (a strong up-move usually reflects real news/catalyst), "
        "or (b) a genuinely interesting valuation or quality setup with a solid business. "
        "Avoid names whose only story is decline, distress, or a one-off spike with no substance. "
        "KOSAI is neutral: do NOT pick because 'it will go up' — pick what is most informative and discussion-worthy. "
        "Return ONLY JSON: {\"ticker\":\"<6 digits>\",\"why\":\"<short reason in Korean>\"}."
    )
    usr = "후보:\n" + "\n".join(rows)
    try:
        msg = client.messages.create(model=MODEL, max_tokens=300, system=sys_p,
                                     messages=[{"role": "user", "content": usr}])
        txt = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        m = re.search(r"\{.*\}", txt, re.S)
        data = json.loads(m.group(0)) if m else {}
        tk = (data.get("ticker") or "").strip()
        log("편집 선정:", tk, "|", data.get("why", ""))
        hit = next((c["stock"] for c in cands if c["stock"]["ticker"] == tk), None)
        return hit or cands[0]["stock"]
    except Exception as e:
        log("선정 판단 실패, 첫 후보 사용:", e)
        return cands[0]["stock"]


def pick_ticker(st):
    """오늘 올릴 종목 1개 — 모멘텀/밸류 후보군에서 Claude가 편집 선정(시총순 아님)."""
    forced = os.getenv("X_TICKER", "").strip()
    if forced:
        live = loadjs("data/stocks.js", "window.KOS_LIVE_DATA")["stocks"]
        return next((s for s in live if s["ticker"] == forced), None)
    cands, fallback = build_candidates(st)
    if not cands:
        log("후보 없음 — 폴백(시총 상위 미사용분) 사용.")
        return fallback
    log(f"후보 {len(cands)}종목(모멘텀+밸류) 중 선정 진행.")
    return choose_with_judgment(cands)


def t2(node, lang="en"):
    if isinstance(node, dict):
        return (node.get(lang) or node.get("ko") or "").strip()
    return (node or "").strip() if isinstance(node, str) else ""


def build_brief(stock):
    """Claude에 넘길 종목 브리프(한국어) — 당일 급등 + 리포트 본문 + 시세 스냅샷."""
    tk = stock["ticker"]
    import report_store   # 회원 전용 구간은 봉인돼 있다(2026-12-03) — 풀어서 합친다(열쇠가 없으면 멈춘다)
    rp = report_store.read(ROOT / "data" / "reports_v2" / f"{tk}.json")
    val = loadjs("data/valuation.js", "window.KOS_VALUATION")["stocks"].get(tk, {})
    p = stock.get("price")
    eps, bps, dps = val.get("eps"), val.get("bps"), val.get("dps")
    per = round(p / eps, 1) if (eps and eps > 0 and p) else None
    pbr = round(p / bps, 2) if (bps and p) else None
    div = round(dps / p * 100, 2) if (dps and p) else None
    tv = stock.get("trading_value") or 0
    snap = {
        "name_ko": stock.get("name"),
        "name_en": stock.get("name_en") or stock.get("name"),
        "ticker": tk,
        "sector": stock.get("sector"),
        "당일등락_pct": stock.get("change"),
        "현재가_원": p,
        "거래대금_억": round(tv / 1e8) if tv else None,
        "시총_조": round(stock.get("mcap", 0), 2) if stock.get("mcap") else None,
        "PER": per, "PBR": pbr, "배당수익률_pct": div,
    }
    L = lambda node: t2(node, "ko")   # 리포트는 한국어로 뽑는다
    lines = ["[오늘 시세 스냅샷]", json.dumps(snap, ensure_ascii=False)]
    lines += ["", "[우리 리포트 — 여기 있는 사실만 활용]"]
    lines.append("제목: " + L(rp.get("title")))
    lines.append("리드: " + L(rp.get("lead")))
    kps = rp.get("keypoints") or []
    if kps:
        lines.append("핵심 포인트:")
        for k in kps[:5]:
            lines.append(" - " + L(k))
    for sec, label in (("business", "사업"), ("earnings", "실적"),
                       ("outlook", "전망"), ("valuation_comment", "밸류에이션")):
        v = L(rp.get(sec))
        if v:
            lines.append(f"{label}: {v}")
    for side, label in (("bull", "강세논리"), ("bear", "약세논리")):
        arr = rp.get(side) or []
        if arr:
            lines.append(f"{label}:")
            for it in arr[:3]:
                lines.append(f" - {L(it.get('title'))}: {L(it.get('body'))[:240]}")
    return "\n".join(lines), snap


STYLE_FILE = ROOT / "data" / "x_style_examples.json"


def build_style_block(n=5):
    """data/x_style_examples.json(반응 좋은 실제 X 글)에서 몇 개를 뽑아 '문체 참고' 블록을 만든다.
    내용·종목·추천은 절대 인용 금지 — 톤·리듬·훅만 학습. 파일이 없으면 빈 문자열(기존 동작 유지)."""
    try:
        data = json.loads(STYLE_FILE.read_text(encoding="utf-8"))
        ex = [e.get("text", "").strip() for e in data.get("examples", []) if e.get("text")]
    except Exception:
        return ""
    if not ex:
        return ""
    import random
    pick = random.sample(ex, min(n, len(ex)))
    log(f"🎨 스타일 예시 {len(ex)}개 중 {len(pick)}개 반영")
    joined = "\n\n".join(f"- {t}" for t in pick)
    return (
        " STYLE REFERENCE (voice + format, NOT content): below are real, high-engagement posts "
        "from finance X. Closely emulate their human VOICE, rhythm, sentence shape, how they open, "
        "and how they BREAK LINES and structure the post — write like these were written. Do NOT "
        "borrow their tickers, facts, opinions, or any buy/sell stance; those are theirs, not "
        "ours, and the COMPLIANCE and content rules above always win.\n"
        + joined
    )


def draft(brief, snap):
    """모델은 각 섹션의 '내용'만 JSON으로 낸다. 제목·헤더·순서 같은 레이아웃은
    코드(build_post)가 100% 조립한다 — 포맷·용어·면책을 코드로 강제한 것과 같은 원리.
    이렇게 하면 모델이 헤더를 빠뜨리거나 순서를 바꿔도 최종 글 구조는 항상 동일하다."""
    import anthropic
    client = anthropic.Anthropic(api_key=ANTHROPIC_KEY)
    sys_p = (
        "너는 KOSAI의 리서치 애널리스트다. 그날 급등한 종목 하나에 대해, 증권사 리서치 노트 수준의 "
        "한국어 종목 분석 '내용'을 만든다. 한국어로만. 개인 블로그 잡담이 아니라 '전문 리포트'다.\n\n"
        "[중요] 너는 '내용'만 쓴다. 제목 줄·섹션 헤더(■)·메타 줄·면책 문구·순서는 코드가 조립하므로 "
        "너는 절대 쓰지 않는다. 아래 JSON 필드에 각 섹션의 알맹이만 채운다.\n\n"
        "[출력 — JSON만] 아래 스키마 그대로 반환:\n"
        "{\n"
        '  "headline": "<리포트 제목 한 줄(15~35자, 명사형). 오늘 이 종목의 핵심 논지를 압축>",\n'
        '  "surge": "<오늘 상승의 맥락 1~2문장>",\n'
        '  "business": "<무슨 회사이고 무엇으로 매출을 내는지 1~2문장>",\n'
        '  "metrics": "<매출·영업이익·흑자전환 여부 등 숫자와 PER·PBR·배당수익률 서술 1~2문장>",\n'
        '  "bull": ["<강세 논리1>", "<강세 논리2>", "<강세 논리3(선택)>"],\n'
        '  "bear": ["<약세·리스크1>", "<약세·리스크2>", "<약세·리스크3(선택)>"],\n'
        '  "verdict": "<중립적 결론 1~2문장. 방향성 단정 금지>"\n'
        "}\n"
        "bull·bear는 각각 2~3개 항목의 문자열 배열. 나머지는 문자열.\n\n"
        "[제목(headline) 규칙] 증권사 리포트 헤드라인처럼 구체적 논지를 담는다. "
        "좋은 예: '본업 회복과 매각 모멘텀, 이중 촉매' / '국산 P-CAB 신약, 흑자 전환의 시작'. "
        "클릭베이트·AI 티 금지: '~의 모든 것·총정리·완벽정리·주목·이유·전망·살펴보기·바로 이것', "
        "물음표 낚시, 이모지, 과장 형용사(폭발적·초강세 등) 금지.\n"
        "[surge] 오늘 상승의 맥락. 단, 구체적 촉매를 노트에서 확인할 수 없으면 지어내지 말고 "
        "'구체적 촉매는 확인이 필요하다'는 취지를 명시한 뒤 실적·모멘텀 등 배경 요인으로 분석적으로 서술.\n"
        "[metrics] 노트/스냅샷에 있는 수치만. 지어내지 마라.\n"
        "[문체] 전문 애널리스트의 문어체 '~다' 종결. 금융 용어는 정확히"
        "(P-CAB·원외처방액·마일스톤·부채비율 등 그대로). "
        "각 필드 안에서 이모지·해시태그·링크·물결(~)·전각 대시(—)·■·머리기호(-) 금지(순수 문장만).\n"
        "[분량·호흡] 문장은 짧고 명확하게. 한 문장이 길어지면 두 문장으로 쪼갠다. "
        "쉼표로 3개 이상 나열하지 말고 짧은 문장으로 나눠라. 서술 필드는 각 1~2문장으로 간결하게.\n"
        "[AI 티 금지] '따라서·또한·한편·정리하면·결론적으로·요약하면·살펴보자' 같은 상투 접속/마무리, "
        "억지 좌우대칭 균형, 교과서식 전개 금지. 확신 있는 애널리스트의 목소리로.\n"
        "[컴플라이언스 — KOSAI는 등록 투자자문사가 아니다] 중립 엄수. 매수/매도 권유, 목표주가, "
        "'오른다/더 간다/지금 사라/저평가라 오를 것' 금지. 급등했다고 추격을 부추기지 마라. "
        "강세와 리스크를 같은 무게로 제시하고 판단은 독자에게 맡겨라."
    )
    usr = (
        f"{brief}\n\n"
        "위 종목으로 리서치 노트의 '내용'을 위 JSON 스키마로만 반환하라. 코드가 레이아웃을 조립한다."
    )
    msg = client.messages.create(
        model=MODEL, max_tokens=2000, system=sys_p,
        messages=[{"role": "user", "content": usr}],
    )
    txt = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
    if getattr(msg, "stop_reason", "") == "max_tokens":
        log("⚠ 응답이 max_tokens로 잘림 — 상한을 더 올려야 할 수 있음.")
    m = re.search(r"\{.*\}", txt, re.S)
    if not m:
        log("draft 파싱 실패. 응답 앞부분:", txt[:200].replace("\n", " "))
        return None
    try:
        from json_repair import repair_json
        return json.loads(repair_json(m.group(0)))
    except Exception as e:
        log("draft JSON 복구 실패:", e, "| 응답 앞부분:", txt[:200].replace("\n", " "))
        try:
            return json.loads(m.group(0))
        except Exception:
            return None


def _clean_field(s):
    """모델이 필드 안에 실수로 넣은 레이아웃 기호(■·머리기호·전각대시)를 제거."""
    s = re.sub(r"\s*[—–]\s*", ", ", (s or "")).strip()   # 전각 대시 → 쉼표(공백 정리)
    s = re.sub(r"^[\s■\-·•]+", "", s).strip()   # 앞머리 기호 제거
    return s


def build_post(d, snap):
    """모델 JSON 내용 + 고정 레이아웃을 코드가 조립 → 구조가 항상 동일.
    제목 → 메타 줄 → 6개 ■ 섹션(순서·이름 고정) → 면책. 서술부는 문장별 줄바꿈."""
    name = snap.get("name_ko") or ""
    tk = snap.get("ticker") or ""
    sector = snap.get("sector") or ""
    chg = snap.get("당일등락_pct")
    chg_s = f"+{chg}%" if isinstance(chg, (int, float)) and chg >= 0 else f"{chg}%"

    headline = _clean_field(d.get("headline")) or f"{name}, 당일 {chg_s} 급등"
    meta_bits = [f"{name}({tk})"]
    if sector:
        meta_bits.append(sector)
    meta_bits.append(f"당일 {chg_s}")
    meta = " · ".join(meta_bits)

    def para(node):
        return _clean_field(node)

    def bullets(arr):
        out = []
        for it in (arr or []):
            v = _clean_field(it if isinstance(it, str) else "")
            if v:
                out.append("- " + v)
        return out

    lines = [headline, meta, ""]
    sections = [
        ("■ 급등 포인트", para(d.get("surge")), None),
        ("■ 기업 개요", para(d.get("business")), None),
        ("■ 실적·밸류에이션", para(d.get("metrics")), None),
        ("■ 투자 포인트", None, bullets(d.get("bull"))),
        ("■ 리스크", None, bullets(d.get("bear"))),
        ("■ 총평", para(d.get("verdict")), None),
    ]
    for header, prose, items in sections:
        lines.append(header)
        if items:
            lines.extend(items)
        elif prose:
            lines.append(prose)
        lines.append("")
    raw = "\n".join(lines).strip()
    return format_report(raw)


def _send_one(text):
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
            data={"chat_id": TG_CHAT, "text": text, "disable_web_page_preview": "true"},
            timeout=20,
        )
        if not r.ok:
            log("텔레그램 응답 오류:", r.status_code, r.text[:400])
        else:
            try:
                res = r.json().get("result", {})
                ch = res.get("chat", {})
                log(f"텔레그램 OK · msg_id {res.get('message_id')} · chat_id {ch.get('id')} "
                    f"· {ch.get('type')} · {ch.get('title') or ch.get('username') or ch.get('first_name')}")
            except Exception:
                pass
        return r.ok
    except Exception as e:
        log("텔레그램 예외:", e)
        return False


def _chunk(text, limit=4000):
    """텔레그램 4096자 한도 대비 — 줄 경계 우선으로 분할."""
    if len(text) <= limit:
        return [text]
    parts, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > limit and cur:
            parts.append(cur)
            cur = ""
        # 한 줄 자체가 한도를 넘으면 강제 분할
        while len(line) > limit:
            parts.append(line[:limit])
            line = line[limit:]
        cur = line if not cur else cur + "\n" + line
    if cur:
        parts.append(cur)
    return parts


def tg_send(text):
    ok = True
    for part in _chunk(text):
        ok = _send_one(part) and ok
    return ok


_ABBRS = ["Co.", "Ltd.", "Inc.", "Corp.", "Pharm.", "Ph.", "Dr.", "Mr.", "Ms.", "Mrs.",
          "vs.", "U.S.", "e.g.", "i.e.", "No.", "St.", "Sr.", "Jr.", "etc.", "approx."]


def normalize_terms(text):
    """영어 글은 해외 독자용 — 한국/일본식 약어를 영어권 표준으로 강제 치환.
    프롬프트가 어겨도 코드가 확실히 바꾼다(포맷 강제와 동일 원칙).
    · PER → P/E, PBR → P/B (대문자 토큰만; 영어 단어 'per'는 건드리지 않음)
    · BPS → book value per share (대문자 토큰만; 소수점/'50 bps'(basis points)는 소문자라 제외)"""
    t = text or ""
    t = re.sub(r"\bPER\b", "P/E", t)
    t = re.sub(r"\bPBR\b", "P/B", t)
    t = re.sub(r"\bBPS\b", "book value per share", t)
    return t


def _sentences(block):
    """한 블록을 문장 리스트로 분할(한/영 공용). 약어·소수점에서는 안 끊는다.
    한글 문장('~했다. 다음은')과 영어 문장 모두 '문장부호+공백'에서 끊는다."""
    t = re.sub(r"\s*\n\s*", " ", (block or "")).strip()
    for a in _ABBRS:                       # 영어 약어 마침표 임시 보호
        t = t.replace(a, a.replace(".", "\x00"))
    t = re.sub(r"(\d)\.(\d)", "\\1\x01\\2", t)   # 소수점(48.0 등) 보호
    parts = re.split(r"(?<=[.!?])\s+", t)         # 한글·영어 공통: 종결부호+공백
    return [p.replace("\x00", ".").replace("\x01", ".").strip()
            for p in parts if p.strip()]


def format_report(text):
    """리포트 가독성 정리 — 섹션 헤더(■)·개조식(-)·제목줄은 그대로 두고, 서술형 문단은
    문장마다 줄을 바꿔 '따닥따닥' 붙는 걸 막는다. 섹션 사이 빈 줄은 유지."""
    text = re.sub(r"\s*[—–]\s*", ", ", (text or ""))   # 전각 대시 → 쉼표(코드 강제, 공백 정리)
    out, seen_section = [], False
    for raw in text.split("\n"):
        s = raw.strip()
        if not s:
            out.append("")                       # 빈 줄(섹션 구분) 유지
            continue
        if s.startswith("■"):
            seen_section = True
            out.append(s)
            continue
        if not seen_section:                     # 제목·메타 줄(전문 앞) → 그대로 유지
            out.append(s)
            continue
        if s[0] in "-·•":                         # 개조식 → 한 줄 유지
            out.append(s)
            continue
        sents = _sentences(s)                     # 서술형 → 문장별 줄바꿈
        out.extend(sents if sents else [s])
    t = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()
    return t


def format_paragraphs(text):
    """문단을 코드로 강제 정리 — 짧은 문장 + 명확한 문단 구분(빈 줄).
    · 그룹(문단) 사이는 빈 줄로 구분, 그룹 안은 문장마다 한 줄(단일 줄바꿈).
    · 모델이 문단 구분을 했으면(빈 줄) 그 그룹을 존중하고, 안 했으면(한 덩어리)
      문장 3개씩 묶어 구분을 만든다 → 항상 '짧은 줄 묶음 + 빈 줄'."""
    blocks = [b for b in re.split(r"\n\s*\n", (text or "").strip()) if b.strip()]
    if len(blocks) <= 1:                    # 모델이 안 나눔 → 문장 3개씩 그룹핑
        s = _sentences(blocks[0]) if blocks else []
        groups = ["\n".join(s[i:i + 3]) for i in range(0, len(s), 3)]
    else:                                   # 모델 문단 그룹 존중, 그룹 안만 문장별 줄바꿈
        groups = ["\n".join(_sentences(b)) for b in blocks]
    return "\n\n".join(g for g in groups if g)


def main():
    miss = [n for n, v in (("TELEGRAM_BOT_TOKEN", TG_TOKEN),
                           ("TELEGRAM_CHAT_ID", TG_CHAT),
                           ("ANTHROPIC_API_KEY", ANTHROPIC_KEY)) if not v]
    if miss:
        log("❌ 시크릿 미설정:", ", ".join(miss), "— 레포 Settings>Secrets 확인 필요.")
        sys.exit(1)
    today = datetime.now(KST).strftime("%Y%m%d")
    force = os.getenv("X_FORCE", "").lower() in ("1", "true", "yes")
    st = load_state()
    if st.get("last_date") == today and not force and not os.getenv("X_TICKER"):
        log(f"⏭ 오늘({today}) 이미 전송함 — 스킵(재전송하려면 force 체크).")  # 백업 크론 중복 방지
        return

    stock = pick_ticker(st)
    if not stock:
        log("❌ 후보 종목 없음 — 종료.")
        sys.exit(1)
    log(f"선정: {stock['ticker']} {stock.get('name')} · 당일 {stock.get('change')}%")
    brief, snap = build_brief(stock)
    d = draft(brief, snap)
    if not d or not (d.get("headline") or d.get("surge") or d.get("business")):
        log("❌ 초안 생성 실패(Claude 응답 파싱 불가) — 종료.")
        sys.exit(1)

    tk = stock["ticker"]
    # 레이아웃(제목·헤더·순서)은 코드가 조립 → 구조가 항상 동일. 면책은 코드가 자동 부착.
    msg = build_post(d, snap)
    log("=== 생성된 KO 글 ===\n" + msg + "\n=== 끝 ===")
    msg += "\n\n※ 공시·공개데이터 기반 정보이며 투자 권유가 아닙니다."
    if tg_send(msg):
        st["last_date"] = today
        st.setdefault("recent", []).append(tk)
        st["recent"] = st["recent"][-200:]
        save_state(st)
        log(f"✅ 전송 완료 — {tk} {snap['name_ko']} (당일 {stock.get('change')}%)")
    else:
        log("❌ 텔레그램 전송 실패 — 위 '텔레그램 응답 오류' 로그 확인.")
        sys.exit(1)


if __name__ == "__main__":
    main()
