#!/usr/bin/env python3
"""사업자 정보를 전 페이지 푸터에 넣는다 — 여기가 유일한 원본이다.

왜 스크립트로 두나. 사업자 정보는 페이지마다 같은 내용이 들어가야 하는데,
푸터가 있는 페이지가 17개다. 손으로 넣으면 주소나 연락처가 바뀔 때 한두
페이지가 빠지고, 그러면 '사이트마다 사업자 정보가 다른' 상태가 된다.
카카오 비즈니스 정보 심사에서 가장 많은 반려 사유가 바로 그 불일치다.

아래 BIZ 만 고치고 이 파일을 다시 돌리면 전 페이지가 같이 갱신된다.

  python3 scripts/patch_biz_footer.py            # 넣기/갱신
  python3 scripts/patch_biz_footer.py --check    # 쓰지 않고 검사만
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# ── 사업자 정보 (원본) ────────────────────────────────────────────────
#   사업자등록증과 글자 하나까지 같아야 한다. 카카오 비즈 앱에 등록하는
#   회사명·사업자번호도 여기와 같아야 심사를 통과한다.
BIZ = [
    ("상호", "코사이", "KOSAI"),
    ("대표", "임범준", "Beomjun Lim"),
    ("사업자등록번호", "380-25-02019", None),
    ("주소", "서울시 양천구 목동동로12길 50, 동성빌딩 4층 459호",
     "#459, 4F Dongseong Bldg., 50 Mokdongdong-ro 12-gil, Yangcheon-gu, Seoul, Republic of Korea"),
    ("이메일", "hello@kosai.kr", None),
]
# 라벨 번역
LABEL_EN = {
    "상호": "Company", "대표": "CEO", "사업자등록번호": "Business Reg. No.",
    "주소": "Address", "이메일": "Email",
}
# 라벨은 '전자우편'(전자상거래법 제10조의 법령 용어)이 아니라 '이메일'로 쓴다.
# 법이 요구하는 것은 정보를 표시하는 것이지 라벨의 글자가 아니고, 이 사이트의
# 문의 화면이 이미 '이메일'로 쓰고 있어서 푸터만 다른 말을 쓰면 안에서 어긋난다.
# '연락처'는 보통 전화번호를 가리키므로 이메일만 있는 지금은 맞지 않는다.
#
# 통신판매업 신고번호와 대표전화는 아직 없다. 실사이트에 결제를 붙이는
# 시점에 전자상거래법상 필수가 되므로 아래 SELL 에 채운다.

# ── 통신판매를 시작하면 더하는 사업자 표시 (2026-11-25 · 유료화 시행 준비 — 처음 2027-01-01, 2026-12-24 2027-02-01 로 연기) ──────────
#   전자상거래법 제10조제1항제3호(전화번호) · 시행령 제11조의4(호스팅서비스를 제공하는 자의 상호) ·
#   제13조제1항제3호(통신판매업 신고번호와 신고를 받은 기관). 무료인 지금은 전자상거래가 아니라 의무가 없다.
#   새 디자인 꼬리(comp_common.sell_spans)가 스테이징에는 늘, 실사이트에는 유료 시행일(comp_common.PAID_LIVE)부터 싣는다.
#   값이 빈 칸이면 스테이징은 '(신고 후 기재)' 처럼 비워 두고, 실사이트는 PAID_LIVE 를 켜도 만들지 않고 멈춘다.
#   값이 생기면 여기와 functions/index.js 의 MAIL_ORDER_NO · BIZ_PHONE(결제 메일 꼬리)을 같은 값으로 채운다.
#   (옛 디자인 푸터 — 관리자 화면 — 에는 싣지 않는다. 회원이 보는 화면이 아니다.)
#   유사투자자문업 신고 줄은 현행 약관 제9조의 약속이다 — '유료 서비스를 개시하기 전에 통신판매업 신고와 유사투자자문업 신고를
#   마치고, 그 신고 사항을 서비스 화면에 표시합니다'. 금융감독원이 수리하면 그 신고번호(번호가 없으면 수리일)를 적는다.
#   칸은 (이름, 값, 영어 이름, 영어 값). 값에 한글이 있으면(신고번호의 '제 … 호' · 신고 기관 · 수리일) 영어 값을 꼭 채운다 —
#   영어 화면은 이름만 바꾸고 값은 그대로 두므로, 비워 두면 영어 종목 페이지 꼬리에 한글이 남아 실사이트 생성기가 멈춘다.
SELL = [
    ("통신판매업 신고", "", "Mail-order Sales Registration No.", ""),   # 예: '제2026-서울양천-0000호(양천구청)' · 'No. 2026-Seoul Yangcheon-0000 (Yangcheon-gu Office)'
    ("유사투자자문업 신고", "", "Quasi-investment Advisory Business Report", ""),   # functions/index.js 의 ADVISORY_NO 와 같은 값 · 예: '2026년 12월 20일 수리' · 'Accepted December 20, 2026'
    ("대표전화", "0505-197-0505", "Phone", "0505-197-0505"),
    ("호스팅서비스", "GitHub, Inc.", "Hosting provider", ""),   # 사이트를 올려 두는 곳(GitHub Pages)
]

MARK_START = "<!-- BIZ:START · scripts/patch_biz_footer.py 가 넣는다 -->"
MARK_END = "<!-- BIZ:END -->"

# margin-top 96px — 위의 면책 상자를 뺀 뒤(2026-09-24) 링크와 사업자 정보가 붙어 보여서 18 → 40 → 96 으로 벌렸다(사장: "훨씬 더").
# padding-top 22px — 아래 foot-bottom 의 margin-top(22px)과 같게 해서 사업자 정보가 위·아래 선 한가운데 온다(사장: "약간 위로 올라간 느낌").
CSS_BOX = (".biz{display:flex;flex-wrap:wrap;gap:6px 18px;margin-top:96px;padding-top:22px;"
           "border-top:1px solid var(--border-2);font:500 12px/1.7 var(--font-sans);"
           "color:var(--fg-3)}\n")
CSS_B = ".biz b{font-weight:600;color:var(--fg-2)}\n"


def block(indent):
    rows = "".join(f'{indent}  <span>{label} <b>{ko}</b></span>\n' for label, ko, _ in BIZ)
    return (f'{indent}{MARK_START}\n'
            f'{indent}<div class="biz">\n{rows}{indent}</div>\n'
            f'{indent}{MARK_END}\n')


def dict_entries():
    pairs = [(k, v) for k, v in LABEL_EN.items()]
    pairs += [(ko, en) for _, ko, en in BIZ if en]
    return "".join(f'  "{k}":"{v}",\n' for k, v in pairs)


def patch(path, check=False):
    s = orig = path.read_text(encoding="utf-8")
    notes = []

    # ① 마크업 — foot-bottom 바로 앞에 넣는다(저작권 위). 그 위에 있던 면책 상자는
    #    2026-09-24 에 뺐다(scripts/strip_footer_disclaimer.py). foot-bottom 은
    #    17개 페이지가 모두 같은 모양이라 앵커로 쓴다.
    m = re.search(r'^([ \t]*)<div class="foot-bottom"', s, re.M)
    if not m:
        return None, ["foot-bottom 을 못 찾음"]
    indent = m.group(1)
    new_block = block(indent)

    # 표시(BIZ:START)가 없는데 .biz 덩어리가 이미 있으면, 손으로 넣어 둔
    # 옛 것이다. 스테이징 15개가 [상호]·[000-00-00000] 같은 자리표시자를
    # 그대로 달고 있었다. 걷어내고 아래에서 새로 넣는다. 안 걷어내면
    # 한 페이지에 사업자 정보가 두 벌 생긴다.
    if MARK_START not in s and '<div class="biz">' in s:
        s, n = re.subn(r'^[ \t]*<div class="biz">.*?</div>\n', "", s,
                       count=1, flags=re.S | re.M)
        if n:
            notes.append("옛 덩어리 제거")
            m = re.search(r'^([ \t]*)<div class="foot-bottom"', s, re.M)

    if MARK_START in s:
        # 앞의 공백까지 같이 먹어야 한다. 안 그러면 남은 들여쓰기 위에
        # new_block 이 제 들여쓰기를 또 붙여서, 돌릴 때마다 표시 줄이
        # 여섯 칸씩 밀려난다(실사이트가 이미 두 번 밀려 있었다).
        s = re.sub(r"^[ \t]*" + re.escape(MARK_START) + r".*?" + re.escape(MARK_END) + r"\n",
                   new_block, s, flags=re.S | re.M)
        notes.append("마크업 갱신")
    else:
        s = s[:m.start()] + new_block + s[m.start():]
        notes.append("마크업 추가")

    # ② CSS — 이미 있는 규칙은 다시 넣지 않는다. 어떤 페이지는 .biz b 만
    #    미리 갖고 있어서, 통째로 넣으면 같은 선언이 두 번 생긴다.
    add = ""
    if ".biz{" not in s:
        add += CSS_BOX
    if ".biz b{" not in s:
        add += CSS_B
    if add:
        s = re.sub(r"^([ \t]*)\.foot-bottom\{", add + r"\1.foot-bottom{", s, count=1, flags=re.M)
        notes.append("CSS 추가")

    # ③ 영문 사전 — 첫 register({ 바로 뒤에 넣는다. 이미 있으면 통째로 갈아끼운다.
    entries = dict_entries()
    tag_s, tag_e = "  /* BIZ:I18N:START */\n", "  /* BIZ:I18N:END */\n"
    if tag_s in s:
        s = re.sub(re.escape(tag_s) + r".*?" + re.escape(tag_e), tag_s + entries + tag_e,
                   s, flags=re.S)
        notes.append("사전 갱신")
    else:
        m2 = re.search(r"KOSi18n\.register\(\{\s*\n", s)
        if m2:
            s = s[:m2.end()] + tag_s + entries + tag_e + s[m2.end():]
            notes.append("사전 추가")
        else:
            notes.append("⚠️ register({ 를 못 찾아 사전은 건너뜀")

    if s != orig and not check:
        path.write_text(s, encoding="utf-8")
    return (s != orig), notes


def main():
    check = "--check" in sys.argv
    # 실사이트와 스테이징을 같이 훑는다. 스테이징만 빠져 있던 탓에 그쪽
    # 푸터가 자리표시자([상호]·[000-00-00000])인 채로 오래 남아 있었다.
    cand = sorted(ROOT.glob("*.html")) + sorted(ROOT.glob("staging/*.html"))
    pages = [p for p in cand
             if 'class="foot-bottom"' in p.read_text(encoding="utf-8")]
    changed = 0
    for p in pages:
        did, notes = patch(p, check)
        rel = p.relative_to(ROOT).as_posix()
        if did is None:
            print(f"  ❌ {rel}: {notes[0]}")
            continue
        if did:
            changed += 1
        print(f"  {'·' if did else ' '} {rel:28} {' / '.join(notes)}")
    print(f"\n{'검사만 — ' if check else ''}푸터 {len(pages)}개 중 {changed}개 갱신")
    # --check 는 어긋난 곳이 있으면 실패로 끝낸다. check_all.sh 가 이걸 보고
    # 막는다. 스크립트만 있고 아무도 안 돌려서, 스테이징 15개가 [상호]·
    # [000-00-00000] 같은 자리표시자를 그대로 달고 오래 서 있었다.
    if check and changed:
        print("  → 푸터가 원본과 어긋난다. python3 scripts/patch_biz_footer.py 를 돌려라.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
