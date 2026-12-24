#!/usr/bin/env python3
"""스테이징(kosai.kr/staging/)을 새 디자인으로 통째로 낸다 — 사장 2026-09-26 "여태까지 디자인한 것들을 스테이징에 적용".

    python3 scripts/build_staging.py              # staging/*.html 을 다시 만들고 ?v= 를 찍는다
    python3 scripts/build_staging.py --out /tmp/x # 다른 곳에 내 본다(검사·비교용)
    python3 scripts/build_staging.py --check      # 만든 결과가 저장소와 같은지만 본다 (check_all.sh)

시안 빌더(build_*_comp.py)와 같은 코드가 comp_common.set_mode('staging') 으로 돈다 — 상대 경로 · STAGING 띠 ·
실제 모듈 연결은 comp_common.finish() 가 한다. 그래서 시안과 스테이징의 옷은 늘 같다.

모닝브리핑 지난 호(2026-10-04 사장 "모닝브리핑 지난 호 스테이징에 만들어봐")는 build_brief_comp.build_archive() 가 낸다 — 발행한 브리핑마다
brief-YYYY-MM-DD.html 과 목록 brief-archive.html. 아침 브리핑 작업이 이 생성기를 돌리고 staging/ 을 통째로 올리므로 새 호도 그날 생긴다.
랜딩처럼 실패해도 다른 페이지는 만들고 있던 지난 호를 그대로 둔다(--check 에서는 실패로 친다).

첫 페이지(index.html)는 랜딩 새 디자인이다(2026-10-02 사장 "일단 우리가 만든 랜딩페이지 새 디자인을 스테이징 사이트로 옮겨줘") —
scripts/concepts/landing.py 의 build_staging() 이 낸다(그림은 staging/img/ 로 복사). 매일 바뀌는 값은 data-live 로 표시돼 있어
--check 는 그 자리를 빼고 견준다(landing.mask). 아침 브리핑 작업이 이 생성기를 돌리므로, 랜딩이 실패해도 다른 페이지는 만들고
있던 index.html 을 그대로 둔다(--check 에서는 실패로 친다).
"""
import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import comp_common as C  # noqa: E402

C.set_mode('staging')
import build_about_comp, build_auth_comp, build_brief_comp, build_forms_comp, build_home_comp  # noqa: E402
import build_industry_comp, build_legal_comp, build_reports_comp, build_watchlist_comp  # noqa: E402
import build_pricing, build_checkout, build_settings_staging, build_stock_staging  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent / 'concepts'))
try:   # 첫 페이지(랜딩 새 디자인) — scripts/concepts/landing.py. 읽다가 실패해도 다른 페이지는 만든다(아침 브리핑 작업)
    import landing  # noqa: E402
    LANDING_ERR = None
except Exception as e:  # pragma: no cover
    landing, LANDING_ERR = None, e


def build_all(out_dir: Path, strict=False):
    out_dir.mkdir(parents=True, exist_ok=True)
    build_home_comp.build(str(out_dir / 'Home.html'))
    build_reports_comp.build(str(out_dir / 'Reports.html'))
    build_industry_comp.build(str(out_dir / 'industry.html'))
    build_watchlist_comp.build(str(out_dir / 'Watchlist.html'))
    build_brief_comp.build(None, str(out_dir / 'brief.html'))
    build_about_comp.build(str(out_dir / 'About.html'))
    build_legal_comp.build('terms', str(out_dir / 'Terms.html'))
    build_legal_comp.build('privacy', str(out_dir / 'Privacy.html'))
    build_legal_comp.build('notice', str(out_dir / 'Notice.html'))   # 약관 · 방침 개정 공지(2026-11-30 공고) — 스테이징은 늘 싣는다
    if build_legal_comp.delayed():   # 시행일 연기 공지(2026-12-24 · 2027-01-01 → 2027-02-01) — 처음 공지는 그대로 두고 더한다
        build_legal_comp.build('delay', str(out_dir / 'Notice-delay.html'))
    build_forms_comp.build({'contact': str(out_dir / 'Contact.html'), 'feedback': str(out_dir / 'Feedback.html')})
    build_auth_comp.build({'login': str(out_dir / 'Login.html'), 'signup': str(out_dir / 'Signup.html'), 'consent': str(out_dir / 'Consent.html'),
                           'action': str(out_dir / 'auth-action.html'), 'settings': str(out_dir / '_unused.html')})   # 설정은 build_settings_staging
    build_pricing.build(str(out_dir / 'pricing.html'))
    build_checkout.build(str(out_dir / 'checkout.html'))
    build_settings_staging.build(str(out_dir / 'Settings.html'))
    build_stock_staging.build(out_dir)   # 종목 상세 — JS 렌더 + 페이월
    try:
        if landing is None:
            raise RuntimeError(f'랜딩 생성기를 읽지 못했다: {LANDING_ERR}')
        landing.build_staging(str(out_dir))   # 첫 페이지 — 랜딩 새 디자인
        print(f'✅ {out_dir / "index.html"} · 랜딩')
    except Exception as e:   # 아침 브리핑 작업을 멈추지 않는다 — 있던 index.html 은 그대로
        if strict:
            raise
        print(f'⚠ 랜딩(index.html)을 만들지 못했다 — 있던 파일을 그대로 둔다: {e}')
    # 지난 호 — 호마다 brief-YYYY-MM-DD.html 과 목록 brief-archive.html(2026-10-04). 맨 끝에 둔다: 앞의 페이지에서 멈추면 새 호 파일이
    # 생기지 않고(아침 작업은 staging 을 되돌린다), 여기서 멈추면 있던 지난 호를 그대로 둔다(build_archive 는 다 만든 뒤에 쓴다).
    try:
        build_brief_comp.build_archive(out_dir)
    except Exception as e:
        if strict:
            raise
        print(f'⚠ 지난 호를 만들지 못했다 — 있던 파일을 그대로 둔다: {e}')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=str(ROOT / 'staging'))
    ap.add_argument('--check', action='store_true')
    a = ap.parse_args()
    if a.check:
        import stamp_assets  # noqa: E402  저장소의 페이지는 ?v= 가 찍혀 있다 — 같은 규칙으로 찍은 뒤 견준다
        hashes = {p.name: stamp_assets.digest(p.read_text(encoding='utf-8')) for p in (ROOT / 'staging').glob('*.js')}
        with tempfile.TemporaryDirectory() as td:
            try:
                build_all(Path(td), strict=True)
            except Exception as e:
                print(f'❌ 스테이징 생성기가 멈췄다: {e}')
                sys.exit(1)
            bad = []
            for f in sorted(Path(td).glob('*.html')):
                cur = ROOT / 'staging' / f.name
                fresh, _ = stamp_assets.stamp(f.read_text(encoding='utf-8'), hashes)
                have = cur.read_text(encoding='utf-8') if cur.exists() else None
                if f.name == 'index.html' and have is not None and landing is not None:   # 랜딩 — 매일 바뀌는 값(data-live)은 빼고 견준다
                    have, fresh = landing.mask(have), landing.mask(fresh)
                if have != fresh:
                    bad.append(f.name)
            for f in sorted((ROOT / 'staging').glob('brief-????-??-??.html')):   # 지난 호 — 발행 목록에서 빠진 호의 페이지가 남아 있으면
                if not (Path(td) / f.name).exists():
                    bad.append(f.name + '(생성기에 없는 호)')
            for f in sorted((Path(td) / 'img').glob('*.webp')):   # 랜딩 그림(시안 그림의 사본)
                cur = ROOT / 'staging' / 'img' / f.name
                if not cur.exists() or cur.read_bytes() != f.read_bytes():
                    bad.append('img/' + f.name)
            print(('❌ 스테이징이 생성기와 다르다: ' + ', '.join(bad) + ' → python3 scripts/build_staging.py') if bad else '✅ 스테이징 = 생성기 결과')
            sys.exit(1 if bad else 0)
    build_all(Path(a.out))
    if Path(a.out).resolve() == (ROOT / 'staging').resolve():
        subprocess.run([sys.executable, str(ROOT / 'scripts/stamp_assets.py')], check=True)   # 모듈 주소에 ?v=해시
    print(f'✅ {a.out}')


if __name__ == '__main__':
    main()
