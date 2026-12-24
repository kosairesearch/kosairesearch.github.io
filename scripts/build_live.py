#!/usr/bin/env python3
"""실사이트(kosai.kr 루트)를 새 디자인으로 낸다 — 2026-10-03 사장 "우리가 새로 디자인한 페이지들 … 실사이트로 옮겨줘.
근데 실사이트에는 멤버십 페이지가 없잖아. 그런 거 잘 고려해서 옮겨줘".

    python3 scripts/build_live.py            # 루트 페이지 · 모듈 둘(i18n.js · auth-state.js) · 첫 화면 그림 · 종목 페이지(stock/)를 다시 만들고 ?v= 를 찍는다
    python3 scripts/build_live.py --check    # 만든 결과가 저장소와 같은지 · 멤버십 흔적이 없는지만 본다 (check_all.sh)

스테이징(build_staging.py)과 같은 생성기가 comp_common.set_mode('live') 로 돈다. 다른 점은 comp_common 의 live 모드가 맡는다 —
절대 주소, STAGING 띠 · 모의 결제 없음, 멤버십 없음(머리 · 꼬리 메뉴, 종목 잠금, 결제 모듈, 설정의 구독 칸), 검색 노출 머리(LIVE_SEO),
번역 엔진 · 통계 머리 스크립트, 루트 모듈 꼬리.

루트 모듈 가운데 둘은 스테이징 모듈에서 만든다:
  · i18n.js     — staging/i18n.js 그대로(두 사이트가 같은 엔진)
  · auth-state.js — staging/auth-state.js 에서 /*@paid*/ … /*@/paid*/ (구독 안내)를 빼고 /*@live … @*/ 를 푼 것
나머지 모듈은 루트 파일을 그대로 쓴다(settings-panel.js 는 구독 칸이 없는 루트 판 — tests/settings-panel.test.mjs).

매일 바뀌는 첫 화면 값(data-live="이름")은 --check 가 빼고 견준다 — 값은 stamp_counts.py 가 30분마다 맞추고 그쪽 --check 가 본다.
모닝브리핑(brief.html)은 아침 작업의 render_brief.py 가 같은 생성기로 그린다(발행된 가장 최근 브리핑). 지난 호(호마다
brief-YYYY-MM-DD.html · 목록 brief-archive.html · 2026-10-04)도 render_brief 가 발행 직후에 만들고, 여기서도 같은 함수(build_brief_comp.build_archive)로
다시 만든다 — --check 는 발행 목록에서 빠진 호의 페이지가 남아 있어도 잡는다.
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import comp_common as C  # noqa: E402

C.set_mode('live')
import build_about_comp, build_auth_comp, build_brief_comp, build_forms_comp, build_home_comp  # noqa: E402
import build_industry_comp, build_legal_comp, build_reports_comp, build_watchlist_comp  # noqa: E402
import build_settings_staging, build_stock_staging, build_404  # noqa: E402
import stamp_assets  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent / 'concepts'))
import landing  # noqa: E402

PAGES = ['index.html', 'Home.html', 'Reports.html', 'industry.html', 'Watchlist.html', 'brief.html', 'About.html', 'Terms.html', 'Privacy.html',
         'Contact.html', 'Feedback.html', 'Login.html', 'Signup.html', 'Consent.html', 'auth-action.html', 'Settings.html', 'stock.html', '404.html']
MODULES = ['i18n.js', 'auth-state.js']
NOINDEX = {'Watchlist.html', 'Consent.html', 'auth-action.html', '404.html'}   # 옛 실사이트와 같다


def notice_pages():
    """약관 · 방침 개정 공지 기간의 실사이트 페이지 — comp_common.NOTICE_LIVE 를 켰을 때만(사장 승인 뒤 · 시행 30일 전까지).
    시행일을 연기했으면(2026-12-24) 연기 공지 Notice-delay.html 도 — 처음 공지 Notice.html 은 그대로 둔다."""
    if not C.NOTICE_LIVE:
        return []
    return ['Notice.html', 'Terms-2027.html', 'Privacy-2027.html'] + (['Notice-delay.html'] if build_legal_comp.delayed() else [])


def access_pages():
    """리포트 열람 방법 변경 공지(2026-11-26 공고 · 12-03 시행) — comp_common.ACCESS_NOTICE 를 켰을 때. 시행 뒤에도 기록으로 둔다."""
    return ['Notice-access.html'] if C.ACCESS_NOTICE else []

_PAID = re.compile(r'/\*@paid\*/(.*?)/\*@/paid\*/', re.S)
_LIVE = re.compile(r'/\*@live\n(.*?)\n@\*/', re.S)


def live_module(src):
    """스테이징 모듈 → 실사이트 모듈: 유료 구간(/*@paid*/ … /*@/paid*/)을 빼고 실사이트 전용(/*@live … @*/)을 푼다."""
    out = _LIVE.sub(lambda m: m.group(1), _PAID.sub('', src))
    assert '/*@' not in out and '@*/' not in out
    return out


def build_modules(out_dir: Path):
    stg = ROOT / 'staging'
    (out_dir / 'i18n.js').write_text((stg / 'i18n.js').read_text(encoding='utf-8'), encoding='utf-8')
    head = ('/* 실사이트 사본 — scripts/build_live.py 가 staging/auth-state.js 에서 만든다(구독 안내 구간 @paid 를 빼고). 여기를 고치지 말고\n'
            '   staging/auth-state.js 를 고친 뒤 python3 scripts/build_live.py 를 돌린다. */\n')
    (out_dir / 'auth-state.js').write_text(head + live_module((stg / 'auth-state.js').read_text(encoding='utf-8')), encoding='utf-8')


def build_pages(out_dir: Path):
    C.set_mode('live')
    o = lambda n: str(out_dir / n)  # noqa: E731
    build_home_comp.build(o('Home.html'))
    build_reports_comp.build(o('Reports.html'))
    build_industry_comp.build(o('industry.html'))
    build_watchlist_comp.build(o('Watchlist.html'))
    build_brief_comp.build(None, o('brief.html'))   # 발행된 가장 최근 브리핑
    build_brief_comp.build_archive(out_dir)         # 지난 호 — 호마다 brief-YYYY-MM-DD.html 과 목록 brief-archive.html(2026-10-04)
    build_about_comp.build(o('About.html'))
    build_legal_comp.build('terms', o('Terms.html'))
    build_legal_comp.build('privacy', o('Privacy.html'))
    if C.NOTICE_LIVE:   # 개정 공지 기간 — 공지 · 개정 전문(시행 예정)
        build_legal_comp.build('notice', o('Notice.html'))
        if build_legal_comp.delayed():   # 시행일 연기 공지(2026-12-24 · 2027-01-01 → 2027-02-01)
            build_legal_comp.build('delay', o('Notice-delay.html'))
        build_legal_comp.build('terms', o('Terms-2027.html'), upcoming=True)
        build_legal_comp.build('privacy', o('Privacy-2027.html'), upcoming=True)
    if C.ACCESS_NOTICE:   # 리포트 열람 방법 변경 공지 — 실적 분석 ~ 종합 의견을 로그인한 회원에게(무료)
        build_legal_comp.build('access', o('Notice-access.html'))
    build_forms_comp.build({'contact': o('Contact.html'), 'feedback': o('Feedback.html')})
    build_auth_comp.build({'login': o('Login.html'), 'signup': o('Signup.html'), 'consent': o('Consent.html'),
                           'action': o('auth-action.html'), 'settings': o('_unused.html')})   # 설정은 아래 build_settings_staging(live)
    build_settings_staging.build(o('Settings.html'), live=True)
    C.set_mode('live')
    build_stock_staging.build(out_dir)
    build_404.build(o('404.html'))
    landing.build_live(str(out_dir))
    C.set_mode('live')


# 실사이트에 있으면 안 되는 것 — 멤버십 화면 · 결제 · 모의 결제 · 스테이징 · 시안의 흔적
FORBIDDEN = ('pricing.html', 'checkout.html', 'billing.html', 'paywall.js', 'checkout.js', 'subscription-api', 'payment-config',
             'demo-backend', 'KOSPaywall', '__KOSDEMO', 'kos-staging-bar', 'data-staging', '/preview/', '../data/', '../assets/', '../fonts/',
             'lockCard', 'paywall=')
# 번역 사전(페이지 끝 JSON)에도 멤버십 · 스테이징 문구를 싣지 않는다 — 화면에는 안 보여도 페이지 소스에는 보인다.
# 스테이징 전용 말은 scripts/i18n/staging.json 이 원본이다(STAGING 띠 · 멤버십 메뉴).
DICT_FORBIDDEN = ('멤버십', '모의 결제', '구독 관리', '구독 초기화', '결제 내역')
FORBIDDEN_JS = {'auth-state.js': ('subscriptions', 'KOSPaywall', '구독 관리로 이동', 'wd-sub', 'wd-tosubs', 'activeSub(uid)'),
                'settings-panel.js': ('subscription-api', 'payment-config', 'paneSubscription')}


def visible_text(html):
    t = re.sub(r'<(script|style)\b.*?</\1>', ' ', html, flags=re.S)
    t = re.sub(r'<!--.*?-->', ' ', t, flags=re.S)
    return re.sub(r'<[^>]+>', ' ', t)


def archive_pages(dir_: Path):
    """지난 호 페이지 이름 — 호마다 brief-YYYY-MM-DD.html 과 목록 brief-archive.html(build_brief_comp.build_archive)."""
    return sorted(f.name for f in dir_.glob('brief-????-??-??.html')) + [build_brief_comp.ARCHIVE]


def audit(dir_: Path):
    """멤버십 · 스테이징 흔적, 색인 설정, 모듈 문법. 문제 목록을 돌려준다."""
    bad = []
    stg_keys = {re.sub(r'\s+', ' ', k).strip() for k in json.loads((ROOT / 'scripts/i18n/staging.json').read_text(encoding='utf-8')) if not k.startswith('//')}
    # 약관 개정 공지 · 유료판 약관 · 방침은 멤버십 도입을 알리는 글이라 '멤버십' 낱말이 들어 있는 것이 맞다(2026-11-25 · NOTICE_LIVE ·
    # PAID_LIVE). 그 페이지들에서만 그 낱말을 허용하고, 모의 결제 · 구독 관리 같은 스테이징 흔적은 그대로 막는다.
    legal_paid = set(notice_pages()) | ({'Terms.html', 'Privacy.html'} if C.PAID_LIVE else set())
    for name in PAGES + notice_pages() + access_pages() + archive_pages(dir_):
        f = dir_ / name
        if not f.exists():
            bad.append(f'{name} 없음')
            continue
        h = f.read_text(encoding='utf-8')
        for w in FORBIDDEN:
            if w in h:
                bad.append(f'{name}: "{w}"')
        # 종목 링크는 종목마다 만든 페이지(/stock/005930.html)로 — 옛 주소는 껍데기(stock.html) 자신만 안다(comp_common.live_stock_links)
        if name != 'stock.html' and 'stock.html?ticker=' in h:
            bad.append(f'{name}: 옛 종목 주소(stock.html?ticker=)가 남았다 — /stock/종목코드.html 로 가야 한다')
        # 공통 사전(comp_common.i18n_block) 블록만 — 모닝브리핑 본문 사전(기사 문장)은 화면에 보이는 글이라 보지 않는다
        for m in re.finditer(r'<script type="application/json" data-kos-i18n>(.*?)</script>', h, re.S):
            if not h.startswith('\n<script>window.KOSi18n&&KOSi18n.load()</script>', m.end()):
                continue
            for k in json.loads(m.group(1).replace('<\\/', '</')):
                if k in stg_keys or any(w in k for w in DICT_FORBIDDEN if not (w == '멤버십' and name in legal_paid)):
                    bad.append(f'{name}: 번역 사전에 멤버십 · 스테이징 문구 "{k[:30]}"')
        vt = visible_text(h) + ' '.join(re.findall(r'<title>(.*?)</title>', h, re.S))
        for w in ('디자인 시안', 'STAGING') if name in legal_paid else ('멤버십', '디자인 시안', 'STAGING'):
            if w in vt:
                bad.append(f'{name}: 화면 글 · 제목에 "{w}"')
        ni = bool(re.search(r'<meta name="robots" content="[^"]*noindex', h))
        if ni != (name in NOINDEX):
            bad.append(f'{name}: 색인 설정이 옛 실사이트와 다르다(noindex={ni})')
        if name != '404.html':
            if '<link rel="canonical"' not in h:
                bad.append(f'{name}: canonical 없음')
            if 'src="analytics.js' not in h or 'src="i18n.js' not in h:
                bad.append(f'{name}: 통계 · 번역 머리 스크립트 없음')
    for name, words in FORBIDDEN_JS.items():
        f = dir_ / name if (dir_ / name).exists() else ROOT / name
        s = f.read_text(encoding='utf-8')
        for w in words:
            if w in s:
                bad.append(f'{name}: "{w}"')
    node = shutil.which('node')
    if node:
        for name in MODULES:
            f = dir_ / name
            if f.exists():
                r = subprocess.run([node, '--check', str(f)], capture_output=True, text=True)
                if r.returncode:
                    bad.append(f'{name}: 문법 오류 {r.stderr.strip()[:200]}')
    return bad


def unstamped(s):
    return re.sub(r'\?v=[0-9a-f]{8}', '', s)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--check', action='store_true')
    a = ap.parse_args()
    if a.check:
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            try:
                build_modules(t)
                build_pages(t)
            except Exception as e:  # noqa: BLE001
                print(f'❌ 실사이트 생성기가 멈췄다: {type(e).__name__}: {e}')
                sys.exit(1)
            diff = []
            for name in MODULES:
                cur = ROOT / name
                if not cur.exists() or unstamped(cur.read_text(encoding='utf-8')) != unstamped((t / name).read_text(encoding='utf-8')):
                    diff.append(name)
            for name in PAGES + notice_pages() + access_pages() + archive_pages(t):
                cur = ROOT / name
                have = cur.read_text(encoding='utf-8') if cur.exists() else None
                fresh = (t / name).read_text(encoding='utf-8')
                if name == 'index.html' and have is not None:   # 첫 화면 — 매일 바뀌는 값(data-live)은 빼고 견준다(머리에는 숫자가 없다 · check_seo 7)
                    have, fresh = (re.sub(r'(국내 상장 )[\d,]+(개 종목)', r'\1#\2', landing.mask(x)) for x in (have, fresh))
                if have != fresh:
                    diff.append(name)
            for name in archive_pages(ROOT):   # 지난 호 — 발행 목록에서 빠진 호의 페이지가 남아 있으면
                if not (t / name).exists():
                    diff.append(name + '(생성기에 없는 호)')
            for f in sorted((t / 'img').glob('*.webp')):
                cur = ROOT / 'img' / f.name
                if not cur.exists() or cur.read_bytes() != f.read_bytes():
                    diff.append('img/' + f.name)
            bad = audit(ROOT)
            if diff:
                print('❌ 실사이트가 생성기와 다르다: ' + ', '.join(diff) + ' → python3 scripts/build_live.py')
            if bad:
                print('❌ 실사이트 점검:\n   ' + '\n   '.join(bad))
            if not diff and not bad:
                print(f'✅ 실사이트 = 생성기 결과 ({len(PAGES)}장 · 지난 호 {len(archive_pages(t)) - 1}편 · 모듈 {len(MODULES)}) · 멤버십 · 스테이징 흔적 없음')
            sys.exit(1 if diff or bad else 0)
    build_modules(ROOT)
    subprocess.run([sys.executable, str(ROOT / 'scripts/stamp_assets.py')], check=True)   # 새 모듈 안의 import 에 ?v= — 페이지 도장의 바탕
    build_pages(ROOT)
    subprocess.run([sys.executable, str(ROOT / 'scripts/stamp_assets.py')], check=True)   # 모듈이 바뀌어 도장이 달라진 페이지(관리자 화면 등)까지
    import build_stock_static   # 종목마다 미리 만든 페이지(stock/) — 머리 · 꼬리 · 모듈 도장이 위 페이지들과 같아야 한다
    build_stock_static.build()
    bad = audit(ROOT)
    if bad:
        print('❌ 실사이트 점검:\n   ' + '\n   '.join(bad))
        sys.exit(1)
    print(f'✅ 실사이트 {len(PAGES)}장 · 모듈 {len(MODULES)}')


if __name__ == '__main__':
    main()
