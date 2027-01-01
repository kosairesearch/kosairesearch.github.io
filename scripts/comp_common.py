"""새 디자인 공통 부품 — 머리(head)·토큰·바탕 CSS·헤더·푸터·공통 스크립트.

build_*_comp.py 가 같은 것을 쓴다. 한 곳을 고치면 모든 페이지가 같이 바뀐다.

모드 둘 (set_mode):
  · preview — kosai.kr/preview/ 의 시안. 절대 경로(/data · /assets), 링크는 /preview/x.html, 로그인은 ?user= 흉내.
  · staging — kosai.kr/staging/ 의 실제 스테이징 페이지. 상대 경로(../data · ../assets · Home.html), STAGING 띠,
    demo-backend · analytics 머리 스크립트, 페이지마다 실제 모듈(auth-state · auth-guard · watchlist …) 꼬리 스크립트,
    옛 모듈이 쓰는 토큰 별칭(--fg-1 …). 페이지는 emit() 으로 내야 finish() 가 경로를 바꾼다.
  · live — kosai.kr 루트의 실사이트 페이지(2026-10-03 사장 "새로 디자인한 페이지들을 실사이트로 옮겨줘"). 절대 경로, 띠 없음,
    멤버십 없음(머리 · 꼬리 · 종목 잠금 · 결제 모듈 모두 뺀다), 검색 노출 머리(설명 · canonical · 공유 · 색인 여부 — LIVE_SEO),
    번역 엔진 · 통계 머리 스크립트, 페이지마다 루트 모듈 꼬리. emit() 이 ?v= 도장까지 찍는다. scripts/build_live.py 가 낸다.
"""
import json
import re
from pathlib import Path


IND_JS = '''
<script>
/* 활성 표시선 — 컨테이너마다 선 하나를 두고, 활성 항목(.on)의 자리로 미끄러뜨린다.
   axis 'x' = 밑줄, 'y' = 왼쪽 세로선. sel 로 활성 항목 선택자를 바꿀 수 있다(기본 .on).
   첫 자리는 그냥 놓고, 그 뒤부터 element.animate() 로 이전 자리에서 새 자리로 움직인다.
   CSS transition 을 안 쓰는 이유: 휴대폰 목차 띠가 헤더 안으로 옮겨 붙는 프레임에 항목이 같이 바뀌면
   방금 옮겨진 요소라 transition 이 시작되지 않는다. animate() 는 DOM 이동과 무관하게 움직인다.
   window.kosIndMs 로 길이를 바꿀 수 있다(시험용). 움직임 줄이기 설정이면 바로 놓는다. */
window.kosInd=function(box,axis,sel){
  if(!box)return function(){};
  if(box.__ind)return box.__ind;
  var ind=document.createElement('span');ind.className='ind '+(axis==='y'?'ind-v':'ind-h');ind.setAttribute('aria-hidden','true');box.appendChild(ind);
  var last=null,placed=false,anim=null,rm=window.matchMedia?matchMedia('(prefers-reduced-motion:reduce)'):null;
  function move(force){
    var a=box.querySelector(sel||'.on');
    if(!a){ind.style.opacity='0';last=null;return}
    if(a===last&&!force)return;
    var b=box.getBoundingClientRect(),r=a.getBoundingClientRect();
    if(!r.width&&!r.height)return;
    last=a;
    var x=r.left-b.left-box.clientLeft+box.scrollLeft,y=r.top-b.top-box.clientTop+box.scrollTop;
    var to={transform:'translate('+x+'px,'+(axis==='y'?y:y+r.height-2)+'px)'};
    if(axis==='y')to.height=r.height+'px';else to.width=r.width+'px';
    var from=null;
    if(placed&&ind.animate&&!(rm&&rm.matches)){var cs=getComputedStyle(ind);from={transform:cs.transform};if(axis==='y')from.height=cs.height;else from.width=cs.width;if(anim){anim.cancel();anim=null}}
    ind.style.opacity='';ind.style.transform=to.transform;if(axis==='y')ind.style.height=to.height;else ind.style.width=to.width;
    if(from){anim=ind.animate([from,to],{duration:window.kosIndMs||300,easing:'cubic-bezier(.2,.8,.2,1)'});anim.onfinish=function(){anim=null}}
    placed=true;
  }
  addEventListener('resize',function(){move(true)});
  if(document.fonts&&document.fonts.ready)document.fonts.ready.then(function(){move(true)});
  box.__ind=move;move();return move;
};
</script>'''

MODE = 'preview'   # set_mode() 로 바꾼다

# ── 유료화(2027-02-01 시행 — 처음 공지는 2027-01-01, 2026-12-24 연기) 스위치 — 실사이트에만 듣는다. 스테이징은 늘 '시행 뒤' 모습이다 ──────────────────────────────
# NOTICE_LIVE  약관 · 방침 개정 공지(Notice.html · Terms-2027.html · Privacy-2027.html · 약관 화면 안내 상자 · 꼬리 '약관 개정 안내')를
#              실사이트에 싣는다. 사장 승인 뒤 켠다(시행 30일 전 — 2026년 12월 2일까지). 회원 개별 통지 메일과 같은 날.
# SIMIL_LIVE   유사투자자문업자 법정 표시(꼬리 문구 · 회사 소개 문장 — 자본시장법 제101조의3). 금융감독원 파인 신고현황에 게시된 날(= 수리 · 별도 통지 없음) 켠다.
# PAID_LIVE    시행일(2027-02-01)에 실사이트 Terms.html · Privacy.html 을 유료판 원문으로 바꾼다.
# 날짜를 미루면 켜지 말고 공지를 '시행일 연기'로 고친다(CLAUDE.md '유료화를 시작할 때' 날짜 규칙). 2026-12-24 에 한 번 미뤘다 —
#              처음 공지(Notice.html)는 그대로 두고 연기 공지(Notice-delay.html · build_legal_comp 'delay')를 더했다.
NOTICE_LIVE = True
SIMIL_LIVE = False
PAID_LIVE = False

# ── 리포트 열람 방법 변경(2026-11-26 공고 · 2026-12-03 시행) — 사장 2026-11-26 "회원가입 후 리포트 열람할 수 있도록 … 7일 뒤에 바로 시행" ──
# 리포트의 실적 분석 ~ 종합 의견을 로그인한 회원에게 제공한다(무료 · 약관 본문은 그대로 — 현행 약관 제4조의 서비스 변경 공지).
# 실사이트에만 듣는다 — 스테이징은 늘 유료화 뒤 모습(구독 잠금)이다.
# ACCESS_NOTICE  공지(Notice-access.html) · 꼬리 '리포트 열람 안내' · 시행 전 리포트 화면의 안내 한 줄을 싣는다(공고일부터).
# ACCESS_GATE    시행일에 켠다 — 리포트 화면이 그 절들을 로그인한 회원에게만 그린다. 같은 날 처리방침 · 회사 소개 문장을 공지 4항대로
#                고친다(CLAUDE.md '리포트 열람 방법 변경' 절).
ACCESS_NOTICE = True
ACCESS_GATE = True
# 시행 시각 — 이 시각이 지나면 실사이트 리포트 화면이 스스로 잠근다(브라우저 시계 · build_stock_staging.PAGE_JS 의 GATE_AT). 미리 그리기(노드)도
# 같은 시계로 판단하므로, 시행 뒤 처음 도는 종목 페이지 생성(데이터 갱신 · 리포트 워치독 · 신규 상장)부터 잠근 절의 글이 페이지에 실리지 않는다.
# ACCESS_GATE 는 시각과 관계없이 지금 잠근다 — 시험이 쓰고, 시행일 정리 때 켜 둔다(그러면 시행 전 안내 한 줄과 시각 판단이 빠진다).
ACCESS_GATE_AT = '2026-12-03T00:00:00+09:00'
# 시행일 정리(ACCESS_GATE) 뒤 실사이트의 가입 화면 소개 · 회사 소개는 로그인하면 리포트 전체를 연다는 것을 앞세운다(build_auth_comp · build_about_comp).
# 유료 구독을 권하는 말은 넣지 않는다(신고 수리 전). 스테이징은 유료화 뒤 모습이라 그대로다.
SIGNUP_SUB = '무료 계정을 만드시면 관심종목을 저장하고 여러 기기에서 함께 보실 수 있습니다.'
SIGNUP_SUB_GATE = '무료 계정을 만드시면 리포트 전체를 열람하실 수 있으며, 관심종목을 저장해 여러 기기에서 함께 보실 수 있습니다.'

# 스테이징 머리: demo-backend 는 반드시 <head> 의 첫 module 이어야 한다(__KOSDEMO 를 먼저 세워야 paywall·subscription-api·checkout 이 모의로 돈다).
STAGING_HEAD = '''<script src="i18n.js"></script>
<script type="module" src="demo-backend.js"></script>
<script src="analytics.js"></script>
'''
# 실사이트 머리 — 번역 엔진은 앞에(영어로 정한 사람에게 한국어가 먼저 비치지 않게 본문을 가린다), 통계(GA4 · 네이버)는 그다음.
# 맨 이름(i18n.js)으로 적어야 stamp_assets.py 가 ?v= 를 찍는다 — /i18n.js 처럼 쓰면 도장이 빠지고 경고도 없다.
# 404.html 은 없는 주소 어디에서나 열리므로(상대 주소가 깨진다) 스크립트를 넣지 않는다(head(scripts=False)).
LIVE_HEAD = '<meta name="referrer" content="strict-origin-when-cross-origin">\n<script src="i18n.js"></script>\n<script src="analytics.js"></script>\n'
SITE = 'https://kosai.kr'
OG_IMAGE = SITE + '/assets/og-image.png?v=4'   # 1200×630 — 첫 화면의 점 행성과 로고(scripts/build_og_image.mjs · 2026-10-04 사장 1안).
#   그림을 바꾸면 ?v= 를 올린다 — 카카오톡은 사진 주소로 휴대폰에 보관해, 주소가 같으면 옛 사진이 남는다
# 페이지마다 검색 설명 · 색인 여부. 설명은 그 페이지 머리의 소개 문장(새 디자인 문구)을 쓴다 — 머리에 소개 문장이 없는 페이지만 따로 적었다.
# 색인 여부는 옛 실사이트와 같다: 관심종목 · 약관 동의 · 계정 인증만 noindex(robots.txt 도 관심종목 · 계정 인증을 막는다).
# 종목 상세(stock.html)와 첫 화면(index.html)은 생성기가 머리를 직접 쓴다(종목별 canonical · 구조화 데이터).
LIVE_SEO = {
    'Home.html': ('종목명이나 종목코드로 리포트를 찾으실 수 있습니다. 최신 리포트와 업종별 거래대금 상위 종목을 함께 제공합니다.', None),
    'Reports.html': ('국내 상장사의 분석 리포트를 종목별로 확인하실 수 있습니다.', None),
    'industry.html': ('국내 상장사를 업종별로 나누어 시가총액과 등락률, 업종 분석을 제공합니다.', None),
    'Watchlist.html': ('추가하신 종목을 모아 보여 드립니다.', 'noindex,nofollow'),
    'brief.html': ('전일 국내 증시와 간밤의 해외 시장, 주요 일정을 정리합니다. 발행 시각은 거래일 오전 7시 30분 전후입니다.', None),
    'About.html': ('KOSAI의 서비스와 분석 방식, 사용하는 데이터, 갱신 주기를 소개합니다.', None),
    'Contact.html': ('서비스 의견과 협업 제안, 데이터 오류 제보를 보내 주시기 바랍니다. 영업일 기준 2~3일 내에 답변드립니다.', None),
    'Feedback.html': ('KOSAI를 이용하시면서 느끼신 점을 들려주시기 바랍니다.', None),
    'Terms.html': ('KOSAI 서비스 이용에 관한 기본적인 사항을 규정합니다.', None),
    'Privacy.html': ('KOSAI는 이용자의 개인정보를 소중히 여기며, 관련 법령을 준수합니다.', None),
    'Notice.html': ('2027년 1월 1일부터 유료 서비스(멤버십)를 도입함에 따라 이용약관과 개인정보 처리방침을 개정합니다.', None),
    'Notice-delay.html': ('2026년 11월 30일에 공지한 이용약관 및 개인정보 처리방침 개정의 시행일을 2027년 2월 1일로 연기합니다.', None),
    'Terms-2027.html': ('2027년 2월 1일부터 시행하는 개정 이용약관입니다.', None),
    'Privacy-2027.html': ('2027년 2월 1일부터 시행하는 개정 개인정보 처리방침입니다.', None),
    'Notice-access.html': ('2026년 12월 3일부터 리포트의 실적 분석부터 종합 의견까지를 로그인한 회원에게 제공합니다.', None),
    'Login.html': ('KOSAI 계정으로 로그인하시면 관심종목과 리포트를 이어서 보실 수 있습니다.', None),
    'Signup.html': (SIGNUP_SUB_GATE if (ACCESS_NOTICE and ACCESS_GATE) else SIGNUP_SUB, None),
    'Consent.html': ('가입을 완료하시려면 약관에 동의하여 주시기 바랍니다.', 'noindex,nofollow'),
    'auth-action.html': ('KOSAI 계정의 이메일 인증과 비밀번호 재설정을 처리합니다.', 'noindex,nofollow'),
    'Settings.html': ('화면 테마와 언어, 알림 수신, 계정 정보를 설정하실 수 있습니다.', None),
}


def _attr(v):
    return str(v).replace('&', '&amp;').replace('"', '&quot;').replace('<', '&lt;').replace('>', '&gt;')


def seo_tags(url, title, desc, robots=None, og_type='website', og_title=None, og_desc=None):
    """검색 노출 머리 — 설명 · canonical · 공유(og · twitter) · 아이콘. 실사이트 페이지만 쓴다(시안 · 스테이징은 noindex)."""
    og_title, og_desc = og_title or title, og_desc or desc
    return ((f'<meta name="robots" content="{robots}">\n' if robots else '')
            + f'<meta name="description" content="{_attr(desc)}">\n<link rel="canonical" href="{url}">\n'
            f'<meta property="og:type" content="{og_type}">\n<meta property="og:site_name" content="KOSAI">\n<meta property="og:locale" content="ko_KR">\n'
            f'<meta property="og:title" content="{_attr(og_title)}">\n<meta property="og:description" content="{_attr(og_desc)}">\n'
            f'<meta property="og:url" content="{url}">\n<meta property="og:image" content="{OG_IMAGE}">\n'
            '<meta property="og:image:width" content="1200">\n<meta property="og:image:height" content="630">\n'
            f'<meta name="twitter:card" content="summary_large_image">\n<meta name="twitter:title" content="{_attr(og_title)}">\n'
            f'<meta name="twitter:description" content="{_attr(og_desc)}">\n<meta name="twitter:image" content="{OG_IMAGE}">\n'
            '<link rel="icon" type="image/svg+xml" href="/assets/kosai-icon-dark.svg?v=k2">\n<link rel="apple-touch-icon" href="/assets/apple-touch-icon.png?v=k2">\n')


# 글꼴 — Pretendard 1.3.9 공식 분할판(fonts/pretendard-subset.css · scripts/build_font_subset.py). 글자 묶음마다 파일이 나뉘어
# 페이지에 나온 글자의 묶음만 받는다. 전에는 굵기 넷의 통파일(각 790~820KB, 합 3.2MB)을 preload 로 모든 페이지가 받았다(2026-09-26).
# 가리지 않는 방식(media=print 꼼수)으로 바꾸지 말 것 — 페이지를 옮길 때마다 기본 글꼴이 먼저 그려져 깜빡인다.
PRELOADS = '<link rel="stylesheet" href="/fonts/pretendard-subset.css">\n'


_ROBOTS_DEFAULT = object()   # 기본값 표시 — 시안 · 스테이징은 noindex, 실사이트는 finish() 가 LIVE_SEO 로 정한다


def head(title, robots=_ROBOTS_DEFAULT, extra='', scripts=True):
    """머리. 시안·스테이징은 noindex(기본). 실사이트(live)는 기본값이면 robots 줄을 쓰지 않는다 — 색인 여부는 finish() 가
    LIVE_SEO 로 정한다(404 처럼 robots 를 직접 주면 그대로 쓴다). 실제 종목 페이지 생성기는 extra(설명·canonical·OG·JSON-LD)를 준다.
    scripts=False — 실사이트 머리 스크립트(번역 · 통계)를 넣지 않는다(404).
    theme-color 는 테마를 따라 바꾼다(안드로이드 크롬 · iOS 15~18). iOS 26 사파리는 #kosEdgeTop/Bot 띠가 맡는다(CLAUDE.md 2026-09-24)."""
    if robots is _ROBOTS_DEFAULT:
        robots = None if MODE == 'live' else 'noindex,nofollow'
    robots_tag = f'<meta name="robots" content="{robots}">\n' if robots else ''
    stg = STAGING_HEAD if MODE == 'staging' else (LIVE_HEAD if MODE == 'live' and scripts else '')
    mark = ' data-staging' if MODE == 'staging' else ''
    return f'''<!doctype html>
<html lang="ko"{mark}>
<head>
<meta charset="utf-8">
{stg}<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="format-detection" content="telephone=no">
{robots_tag}<meta name="theme-color" content="#f9f8f6">
<title>{title}</title>
{extra}<link rel="icon" href="/assets/favicon.png?v=k2">
{PRELOADS}<script>(function(){{var t='light';try{{t=localStorage.getItem('kos-theme')||'light'}}catch(e){{}}document.documentElement.setAttribute('data-theme',t);}})();</script>
<script id="kosThemeColor">(function(){{var m=document.querySelector('meta[name="theme-color"]'),r=document.documentElement;
  function tc(){{m.setAttribute('content',r.getAttribute('data-theme')==='dark'?'#0d0d0e':'#f9f8f6')}}
  tc();new MutationObserver(tc).observe(r,{{attributes:true,attributeFilter:['data-theme']}})}})();</script>''' + IND_JS


# 글꼴 · 색 토큰 · 바탕 · 헤더 · 푸터. 라이트 바탕 #f9f8f6 · 먹색 #141414 (CLAUDE.md 2026-09-24 결정).
# 생성기는 CSS 를 쓴다 — set_mode() 가 CSS_ALL 에서 모드에 맞게 고른다(실사이트는 STAGING 띠 규칙을 뺀다).
CSS_ALL = CSS = ''':root{
  --bg:#f9f8f6; --surface:#ffffff; --surface-2:#f1efeb;
  --ink:#141414; --ink-72:rgba(20,20,20,.72); --ink-62:rgba(20,20,20,.62); --ink-30:rgba(20,20,20,.30);
  --hair:rgba(20,20,20,.08); --line:rgba(20,20,20,.14);
  --up:#c8102e; --down:#1e5fbf; --up-bg:rgba(200,16,46,.08); --down-bg:rgba(30,95,191,.08);
  --font:"Pretendard",-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;
  --wrap:1120px; --pad:32px; --nav-bar:rgba(249,248,246,.72);
  color-scheme:light;
}
:root[data-theme="dark"]{
  --bg:#0d0d0e; --surface:#161617; --surface-2:#1e1e20;
  --ink:#ececea; --ink-72:rgba(236,236,234,.72); --ink-62:rgba(236,236,234,.62); --ink-30:rgba(236,236,234,.30);
  --hair:rgba(255,255,255,.08); --line:rgba(255,255,255,.14);
  --up:#f0655f; --down:#6f9cf5; --up-bg:rgba(240,101,95,.12); --down-bg:rgba(111,156,245,.12);
  --nav-bar:rgba(13,13,14,.72);
  color-scheme:dark;
}
/* 가격 방향 색 — 한국어는 오르면 빨강 · 내리면 파랑, 영어는 해외 관례대로 오르면 초록 · 내리면 빨강(실사이트 영어판과 같은 방향).
   --up 은 오류 · 경고 글자에도 쓰므로 그대로 두고, 가격 방향(.up · .down · 강세/약세 점)만 이 둘을 쓴다.
   초록은 빨강과 밝기를 맞췄다 — 바탕에 대한 명암비 라이트 5.4:1 · 다크 6.5:1(빨강 5.5:1 · 6.2:1). */
:root{--rise:var(--up);--fall:var(--down)}
:root[lang="en"]{--rise:#0a7637;--fall:var(--up)}
:root[lang="en"][data-theme="dark"]{--rise:#31aa64}
*{box-sizing:border-box}
html{scroll-behavior:smooth;scroll-padding-top:calc(84px + var(--kos-bar-h,0px));overflow-x:clip}
/* 페이지 전환 — 실사이트와 같은 문서 간 크로스페이드(크롬 126+ · 사파리 18.2+). 띠와 헤더는 이름을 줘 제자리에 두고 본문만 바뀐다. */
@view-transition{navigation:auto}
.kos-staging-bar{view-transition-name:kos-bar} .nav{view-transition-name:kos-nav}
/* 옛 모듈(auth-state · settings-panel · auth-guard · consent · checkout)이 쓰는 토큰 이름 — 새 토큰에 잇는다. 모듈을 새 이름으로 고칠 때까지의 다리 */
:root{--font-sans:var(--font);--fg-1:var(--ink);--fg-2:var(--ink-72);--fg-3:var(--ink-62);--bg-1:var(--surface);--border-2:var(--line);--shadow-2:0 8px 24px rgba(20,20,20,.08);--brand-blue:var(--ink);--brand-cyan:var(--ink-72);--radius-sm:8px;--radius-md:12px;--radius-lg:16px}
[hidden]{display:none!important} /* hidden 속성이 .pager{display:flex} 같은 클래스 규칙에 밀리지 않게 */
body{margin:0;background:var(--bg);color:var(--ink);font-family:var(--font);-webkit-font-smoothing:antialiased;font-variant-numeric:tabular-nums lining-nums;word-break:keep-all;overflow-wrap:anywhere}
a{color:inherit;text-decoration:none}
::selection{background:rgba(20,20,20,.14)} :root[data-theme="dark"] ::selection{background:rgba(255,255,255,.22)}
.wrap{max-width:var(--wrap);margin:0 auto;padding:0 var(--pad)}
.up{color:var(--rise)} .down{color:var(--fall)} .flat{color:var(--ink-62)}
/* 헤더 — 사이트 규칙 그대로(60px · 맨 위 투명 · 내리면 띠) */
.nav{position:sticky;top:var(--kos-bar-h,0px);z-index:50;height:60px;display:flex;align-items:center;justify-content:space-between;padding:0;transition:background-color .2s,box-shadow .2s}
.nav.scrolled{background:var(--nav-bar);box-shadow:0 1px 0 var(--hair);-webkit-backdrop-filter:blur(16px);backdrop-filter:blur(16px)}
.nav-in{width:100%;max-width:var(--wrap);margin:0 auto;padding:0 var(--pad);display:flex;align-items:center;justify-content:space-between;position:relative}
.brand img{height:14px;display:block} .brand .dk{display:none} :root[data-theme="dark"] .brand .lt{display:none} :root[data-theme="dark"] .brand .dk{display:block}
.links{position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);display:flex;gap:34px;width:max-content;white-space:nowrap}   /* 28 → 34(사장 2026-10-02) — 랜딩 머리와 같은 값이어야 페이지를 옮길 때 메뉴가 움직이지 않는다 */
.links a{font:500 14px/1 var(--font);color:var(--ink-72);transition:color .12s} .links a:hover,.links a.on{color:var(--ink)} .links a.on{font-weight:600}
.right{display:flex;align-items:center;gap:6px} .login{font:600 13px/1 var(--font);color:var(--ink-72);padding:8px 10px} .login:hover{color:var(--ink)}
.ib{width:38px;height:38px;border:0;background:transparent;color:var(--ink-72);display:inline-flex;align-items:center;justify-content:center;cursor:pointer;border-radius:10px} .ib:hover{color:var(--ink)} .ib svg{width:20px;height:20px;fill:none;stroke:currentColor;stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round}
.menu{display:none}
@media (max-width:820px){.links,.login,.right .acct,.right .acct.show{display:none} .menu{display:inline-flex}}  /* 휴대폰은 햄버거 메뉴 안(#mauth)에 설정·로그아웃이 있어 아바타를 겹쳐 두지 않는다. 뒤에 오는 .acct.show{inline-flex} 보다 세게(.right 를 붙여) 적어야 로그인 뒤에도 숨는다 */
/* 휴대폰 메뉴 — ☰ 를 누르면 헤더 아래를 페이지색 한 장이 다 덮는다. 큰 글자 다섯 · 계정 · 맨 아래 작은 링크.
   (9/26 사장: 헤더에서 내려오던 목록이 안 예쁘다 — 그건 기능만 있던 자리였다.) nav 바깥에 둔다: .nav.scrolled 의
   backdrop-filter 가 fixed 의 기준이 되어 안에 두면 내린 뒤 여는 순간 높이가 0 이 된다. */
.menu .x{display:none} .nav.menu-open .menu .ham{display:none} .nav.menu-open .menu .x{display:block}
.mmenu{display:none;position:fixed;top:calc(60px + var(--kos-bar-h,0px));left:0;right:0;bottom:0;z-index:49;background:var(--bg);flex-direction:column;box-sizing:border-box;padding:22px var(--pad) max(28px,env(safe-area-inset-bottom));overflow:auto;overscroll-behavior:contain;-webkit-overflow-scrolling:touch}
@media (max-width:820px){.mmenu.open{display:flex;animation:mmIn .18s ease-out}} @keyframes mmIn{from{opacity:0;transform:translateY(-6px)}to{opacity:1;transform:none}} @media (prefers-reduced-motion:reduce){.mmenu.open{animation:none}}
.mm-links{display:flex;flex-direction:column} .mm-links a{display:block;padding:10px 0;font:600 28px/36px var(--font);letter-spacing:-.02em;color:var(--ink-72);text-decoration:none} .mm-links a.on{color:var(--ink);font-weight:700}
.mmenu .sep{height:1px;background:var(--hair);margin:20px 0 22px}
.mm-auth{display:flex;flex-wrap:wrap;align-items:center;gap:12px 24px} .mm-auth a,.mm-auth button{border:0;background:none;padding:0;font:600 16px/24px var(--font);color:var(--ink);text-decoration:none;cursor:pointer}
.mm-foot{margin-top:auto;padding-top:32px;display:flex;flex-wrap:wrap;gap:6px 18px} .mm-foot a{font:400 13px/20px var(--font);color:var(--ink-62);text-decoration:none}
/* 계정(로그인 상태) — 이메일 첫 글자 동그라미와 작은 메뉴. 시안은 ?user=이메일 로 켠다 */
.acct{position:relative;display:none;align-items:center} .acct.show{display:inline-flex} .right.user .login{display:none}
.avatar{width:30px;height:30px;border-radius:50%;background:var(--ink);color:var(--bg);font:600 13px/1 var(--font);display:inline-flex;align-items:center;justify-content:center;border:0;cursor:pointer;padding:0;margin:0 4px}
.acct-menu{display:none;position:absolute;right:0;top:calc(100% + 10px);min-width:220px;background:var(--surface);border:1px solid var(--hair);border-radius:12px;padding:6px 0;box-shadow:0 8px 24px rgba(20,20,20,.08);z-index:60}
.acct.open .acct-menu{display:block} .acct-menu .em{padding:8px 16px 10px;font:400 12px/16px var(--font);color:var(--ink-62);border-bottom:1px solid var(--hair);margin-bottom:4px;word-break:break-all}
.acct-menu a,.acct-menu button{display:block;width:100%;box-sizing:border-box;text-align:left;border:0;background:none;padding:9px 16px;font:500 14px/20px var(--font);color:var(--ink-72);cursor:pointer;text-decoration:none} .acct-menu a:hover,.acct-menu button:hover{background:var(--surface-2);color:var(--ink)}
/* 단추 */
/* 활성 표시선(kosInd) — 목차 세로선·밑줄 탭·쪽 번호가 쓴다. 움직임은 IND_JS 의 animate() */
.ind{position:absolute;left:0;top:0;background:var(--ink);pointer-events:none;will-change:transform} .ind-v{width:2px} .ind-h{height:2px}
.btn{display:inline-flex;align-items:center;gap:8px;height:40px;padding:0 18px;border-radius:999px;border:0;font:600 14px/1 var(--font);cursor:pointer;transition:background-color .12s,color .12s} .btn.ico{padding-left:14px}
.btn svg{width:16px;height:16px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round}
.btn-ink,.btn-primary{background:var(--ink);color:var(--bg)} .btn-ink:hover,.btn-primary:hover{opacity:.9}
/* 키보드 포커스 — 먹색 2px 윤곽을 2px 띄워 두른다(브라우저 기본 고리는 파랑·이중선이라 옷과 따로 논다). 마우스로 누를 땐 안 나온다(:focus-visible).
   가로로 넘기는 띠(.chips·.tabs·.seg·.sorts·설정 탭·표 틀) 안에서는 윤곽이 잘리므로 안쪽에 그린다. 밑줄 입력칸·검색창은 원래 밑줄이 먹색으로 바뀌는데, 거기에 1px 을 더해 2px 로 굵게 한다. */
:is(a,button,summary,select,[tabindex],[role=tab],[role=button],[role=radio],input[type=checkbox],input[type=radio]):focus-visible{outline:2px solid var(--ink);outline-offset:2px}
:is(.chips,.tabs,.seg,.sorts,.ks-nav,.tbl-wrap,.fchips) :focus-visible{outline-offset:-2px}
:is(.fld input:not([type=checkbox]):not([type=radio]),.fld textarea,.range-inputs input,.dlg textarea,.dlg input.type,.ks-dlg-d,.wd-detail,.wd-type):focus-visible,.search:focus-within{box-shadow:0 1px 0 0 var(--ink)}
/* 로그인 가림창 — auth-guard.js 가 그리는 .kg-* . 모듈은 실사이트와 같아야 해서(auth-table.test) 손대지 않고 옷만 여기서 덮는다.
   모듈이 <style id=kosGateCss> 를 나중에 꽂고 다크 규칙이 :root[data-theme=dark] .kg-*(0,3,0)라, :root[data-theme] body …(0,3,1)로 적어야 라이트·다크 모두 이긴다. 덮개는 헤더 아래부터 페이지색으로
   덮고(z 40 — 헤더 50·휴대폰 메뉴 49 아래라 메뉴·테마 단추가 그대로 산다), 자물쇠는 먹색 선, 단추는 알약이다. */
:root[data-theme] body .kg-overlay{top:calc(60px + var(--kos-bar-h,0px));left:0;right:0;bottom:0;z-index:40;align-items:flex-start;padding:clamp(56px,14vh,128px) var(--pad) 40px;
  background:var(--bg);-webkit-backdrop-filter:none;backdrop-filter:none}
:root[data-theme] body .kg-overlay.kg-dismiss{background:var(--bg)}
:root[data-theme] body .kg-card{width:min(100%,400px);padding:0;border-radius:0;background:transparent;border:0;box-shadow:none;text-align:center}
:root[data-theme] body .kg-ico{width:auto;height:auto;margin:0 0 22px;border-radius:0;background:none;display:block}
:root[data-theme] body .kg-ico svg{width:30px;height:30px;stroke:var(--ink);stroke-width:1.4;fill:none}
:root[data-theme] body .kg-title{margin:0 0 10px;font:600 24px/32px var(--font);letter-spacing:-.01em;color:var(--ink)}
:root[data-theme] body .kg-sub{margin:0 0 28px;font:400 15px/24px var(--font);color:var(--ink-62)}
:root[data-theme] body .kg-btns{display:flex;flex-direction:column;gap:10px;max-width:320px;margin:0 auto}
:root[data-theme] body .kg-btn{display:flex;align-items:center;justify-content:center;height:48px;padding:0 20px;border-radius:999px;border:1px solid var(--line);
  background:transparent;color:var(--ink);font:600 15px/1 var(--font);text-decoration:none;box-shadow:none;cursor:pointer}
:root[data-theme] body .kg-btn:hover{background:var(--surface-2)}
:root[data-theme] body .kg-primary,:root[data-theme] body .kg-primary:hover{background:var(--ink);border-color:var(--ink);color:var(--bg)}
:root[data-theme] body .kg-primary:hover{opacity:.9}
:root[data-theme] body .kg-home{display:inline-block;margin-top:24px;font:400 14px/20px var(--font);color:var(--ink-62);text-decoration:underline;text-underline-offset:3px;text-decoration-color:var(--line)}
:root[data-theme] body .kg-home:hover{color:var(--ink)}
:root[data-theme] body .kg-x{position:fixed;top:calc(66px + var(--kos-bar-h,0px));right:calc(var(--pad) - 10px);width:44px;height:44px;border:0;border-radius:22px;background:none;
  color:var(--ink-62);font-size:22px;line-height:44px;text-align:center;cursor:pointer}
:root[data-theme] body .kg-x:hover{color:var(--ink)}
.btn-soft{background:var(--surface-2);color:var(--ink)} .btn-soft:hover{background:var(--line)}
/* 절 제목 · 더보기 링크 */
.sec-h{display:flex;align-items:baseline;gap:14px;margin:0 0 22px}
.sec-h .num{font:600 13px/20px var(--font);color:var(--ink-62)}
.sec-h h2{margin:0;font:700 24px/32px var(--font);letter-spacing:-.02em}
.sec-h .more{margin-left:auto;display:inline-flex;align-items:center;gap:6px;font:500 14px/20px var(--font);color:var(--ink-72);white-space:nowrap} .sec-h .more:hover{color:var(--ink)}
.sec-h .more svg{width:14px;height:14px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
/* 표 — 틀 없이 줄로만 */
.tbl-wrap{overflow-x:auto}
.tbl{width:100%;border-collapse:collapse}
.tbl caption{text-align:left;padding:0 0 10px} .tbl .cap{display:flex;justify-content:space-between;align-items:baseline;font:500 13px/20px var(--font);color:var(--ink-72)} .tbl .cap .u{font-weight:400;color:var(--ink-62)}
.tbl th,.tbl td{padding:11px 12px;font:400 14px/20px var(--font);text-align:right;white-space:nowrap;border-top:1px solid var(--hair)}
.tbl thead th{font:500 12px/16px var(--font);color:var(--ink-62);border-top:0;border-bottom:1px solid var(--line);padding-top:0}
.tbl th:first-child,.tbl td:first-child{text-align:left;padding-left:0;font-weight:500} .tbl th:last-child,.tbl td:last-child{padding-right:0}
.tbl tbody th{font-weight:500}
/* 푸터 */
.foot{margin-top:96px;border-top:1px solid var(--hair);padding:56px 0 48px}
.foot .brand img{height:13px}
.fgrid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:28px;max-width:560px;margin-top:32px}
.fcol{display:flex;flex-direction:column;gap:9px} .fcol h4{margin:0 0 4px;font:600 12px/16px var(--font);color:var(--ink-62)} .fcol a{font:400 14px/20px var(--font);color:var(--ink-72)} .fcol a:hover{color:var(--ink)}
.biz{margin-top:40px;padding-top:24px;border-top:1px solid var(--hair);display:flex;flex-wrap:wrap;gap:4px 16px;font:400 12px/18px var(--font);color:var(--ink-62)} .copy{margin-top:32px;font:400 12px/18px var(--font);color:var(--ink-62)}
/* 휴대폰 사파리 상태바·주소창 뒤 색 — 페이지색 띠 (CLAUDE.md 2026-09-24) */
#kosEdgeTop,#kosEdgeBot{display:none}
@media (hover:none) and (pointer:coarse){#kosEdgeTop,#kosEdgeBot{display:block;position:fixed;left:0;right:0;height:12px;z-index:60;pointer-events:none;opacity:.2;background:var(--bg)} #kosEdgeTop{top:0} #kosEdgeBot{bottom:0}}'''

# 휴대폰 공통 — 여백 20px · 헤더는 불투명 두 줄 구조(목차 띠가 들어올 수 있게) · 표는 옆으로 넘기고 첫 열 고정
MOBILE_CSS = '''@media (max-width:820px){
  :root{--pad:20px}
  .nav{display:block;height:60px;padding:0} .nav-in{height:60px;padding:0 var(--pad)}
  .nav,.nav.scrolled{background:var(--bg);-webkit-backdrop-filter:none;backdrop-filter:none}
  .sec-h h2{font-size:22px;line-height:28px}
  .tbl th,.tbl td{padding:10px 10px;font-size:13px} .tbl th:first-child,.tbl td:first-child{position:sticky;left:0;background:var(--bg)}
}'''

PAGES_LIVE = [('/Home.html', '홈'), ('/Reports.html', '리포트'), ('/industry.html', '업종 분석'), ('/Watchlist.html', '관심종목'), ('/brief.html', '모닝브리핑')]
PAGES_STAGING = [('/Home.html', '홈'), ('/Reports.html', '리포트'), ('/industry.html', '업종 분석'), ('/Watchlist.html', '관심종목'), ('/pricing.html', '멤버십'), ('/brief.html', '모닝브리핑')]
PAGES = PAGES_LIVE

# 템플릿은 실사이트 주소(/Reports.html · /data/… · /assets/…)로 쓴다. 모드에 따라 links()/finish() 가 바꾼다.
# preview: 시안끼리 이어지게(9/26 사장: 시안에서 로그인해도 설정으로 못 갔다). staging: 상대 주소(스테이징 파일 이름은 대소문자 그대로).
LIVE2PREVIEW = {'/': '/preview/home.html', '/Home.html': '/preview/home.html', '/Reports.html': '/preview/reports.html', '/industry.html': '/preview/industry.html',
                '/Watchlist.html': '/preview/watchlist.html', '/brief.html': '/preview/brief.html', '/About.html': '/preview/about.html', '/Contact.html': '/preview/contact.html',
                '/Feedback.html': '/preview/feedback.html', '/Terms.html': '/preview/terms.html', '/Privacy.html': '/preview/privacy.html', '/Login.html': '/preview/login.html',
                '/Signup.html': '/preview/signup.html', '/Settings.html': '/preview/settings.html', '/Consent.html': '/preview/consent.html', '/auth-action.html': '/preview/auth-action.html',
                '/Notice.html': '/preview/notice.html', '/Notice-delay.html': '/preview/notice-delay.html'}
LIVE2STAGING = {'/': './', '/Home.html': 'Home.html', '/Reports.html': 'Reports.html', '/industry.html': 'industry.html', '/Watchlist.html': 'Watchlist.html',
                '/brief.html': 'brief.html', '/pricing.html': 'pricing.html', '/checkout.html': 'checkout.html', '/billing.html': 'billing.html', '/About.html': 'About.html',
                '/Contact.html': 'Contact.html', '/Feedback.html': 'Feedback.html', '/Terms.html': 'Terms.html', '/Privacy.html': 'Privacy.html', '/Login.html': 'Login.html',
                '/Signup.html': 'Signup.html', '/Settings.html': 'Settings.html', '/Consent.html': 'Consent.html', '/auth-action.html': 'auth-action.html', '/stock.html': 'stock.html',
                '/Notice.html': 'Notice.html', '/Notice-delay.html': 'Notice-delay.html', '/Terms-2027.html': 'Terms.html', '/Privacy-2027.html': 'Privacy.html'}
# 시안 안에서 쓴 /preview/… 주소 → 스테이징 이름 (finish 가 바꾼다)
PREVIEW2STAGING = {v: LIVE2STAGING[k] for k, v in LIVE2PREVIEW.items() if k in LIVE2STAGING}

# 스테이징 페이지마다 끝에 붙는 실제 모듈(순서대로). stamp_assets.py 가 ?v= 를 붙인다.
# 실사이트는 LIVE_PAGE_SCRIPTS — 같은 목록에서 멤버십 모듈(paywall · checkout)과 멤버십 페이지를 뺀 것.
PAGE_SCRIPTS = {
    'Home.html': ['auth-state.js'], 'Reports.html': ['auth-guard.js', 'watchlist.js', 'auth-state.js'], 'industry.html': ['auth-guard.js', 'auth-state.js'],
    'stock.html': ['paywall.js', 'auth-guard.js', 'watchlist.js', 'auth-state.js'], 'Watchlist.html': ['auth-guard.js', 'watchlist.js', 'auth-state.js'],
    'pricing.html': ['auth-state.js'], 'checkout.html': ['checkout.js', 'auth-state.js'], 'Login.html': ['auth-state.js'], 'Signup.html': ['auth-state.js'],
    'Contact.html': ['auth-state.js', 'submit-form.js'], 'Feedback.html': ['auth-state.js', 'submit-form.js'],
    'About.html': ['auth-state.js'], 'Privacy.html': ['auth-state.js'], 'Terms.html': ['auth-state.js'], 'brief.html': ['auth-state.js'],
    'Notice.html': ['auth-state.js'], 'Notice-delay.html': ['auth-state.js'], 'Terms-2027.html': ['auth-state.js'], 'Privacy-2027.html': ['auth-state.js'], 'Notice-access.html': ['auth-state.js'],
    'Settings.html': ['auth-state.js'], 'Consent.html': ['auth-state.js'], 'auth-action.html': ['auth-state.js'],
}

MEMBERSHIP_JS = ('paywall.js', 'checkout.js', 'subscription-api.js', 'payment-config.js', 'demo-backend.js')
MEMBERSHIP_PAGES = ('pricing.html', 'checkout.html', 'billing.html')
LIVE_PAGE_SCRIPTS = {k: [m for m in v if m not in MEMBERSHIP_JS] for k, v in PAGE_SCRIPTS.items() if k not in MEMBERSHIP_PAGES}
# 실사이트 종목 페이지 — 회원 전용 구간(실적 분석 ~ 종합 의견)은 공개 파일에 없어 로그인 회원이면 서버에서 받는다(report-access.js ·
# 2026-12-03 CLAUDE.md '회원 전용 구간을 공개 파일에서 뺐다'). 스테이징은 paywall.js 가 같은 일을 한다.
LIVE_PAGE_SCRIPTS['stock.html'] = ['report-access.js'] + LIVE_PAGE_SCRIPTS['stock.html']

# STAGING 띠 — 맨 위에 붙어 있고(sticky) 높이를 --kos-bar-h 로 넘긴다. 헤더(50)·메뉴(49) 위, 확인 창(80) 아래. staging/tests/layout.test.mjs 가 잰다.
STAGING_BAR = '''<div class="kos-staging-bar">
  <b>STAGING</b><span><em class="long">미리보기입니다. 결제는 모의 결제이며 실제로 돈이 오가지 않습니다.</em><em class="short">모의 결제 · 돈이 오가지 않습니다</em><em class="tiny">모의 결제</em></span>
  <a href="#" id="kosDemoReset">구독 초기화</a>
  <a href="../">실제 사이트로</a>
</div>
<style>.kos-staging-bar{position:sticky;top:0;z-index:60;display:flex;flex-wrap:wrap;align-items:center;gap:12px;padding:9px 16px;background:#b4341f;color:#fff;font:600 12.5px var(--font),system-ui,sans-serif}
.kos-staging-bar b{font-weight:800;letter-spacing:.05em} .kos-staging-bar span{margin-right:auto} .kos-staging-bar em{font-style:normal} .kos-staging-bar .short,.kos-staging-bar .tiny{display:none} .kos-staging-bar a{color:#fff;text-decoration:underline;text-underline-offset:2px}
@media (max-width:640px){.kos-staging-bar{gap:10px;padding:8px 16px;font-size:12px}.kos-staging-bar .long{display:none}.kos-staging-bar .short{display:inline}}
@media (max-width:400px){.kos-staging-bar .short{display:none}.kos-staging-bar .tiny{display:inline}}</style>
<script>(function(){var bar=document.querySelector('.kos-staging-bar');if(!bar)return;
  function measure(){document.documentElement.style.setProperty('--kos-bar-h',bar.offsetHeight+'px')}
  measure();addEventListener('resize',measure);addEventListener('load',measure);if(window.ResizeObserver)new ResizeObserver(measure).observe(bar);})();
document.addEventListener('click',function(e){var a=e.target.closest&&e.target.closest('#kosDemoReset');if(!a)return;e.preventDefault();
  try{if(window.KOSDemo&&KOSDemo.reset)KOSDemo.reset();else['kos-demo-sub','kos-demo-reads','kos-demo-pays','kos-demo-reasons'].forEach(function(k){localStorage.removeItem(k)})}catch(x){}location.reload()});</script>
'''


# 유사투자자문업자 법정 표시(자본시장법 제101조의3 — 개별 투자상담 · 자금운용 불가, 원금 손실과 그 귀속, 금융투자업자가 아닌
# 유사투자자문업자). 신고서 첨부 3 사업계획서가 '신고 수리 후 모든 페이지 하단, 요금 안내와 결제 화면, 광고에 표시'를 약속했다.
LEGAL_NOTE_KO = ('KOSAI는 금융투자업자가 아닌 유사투자자문업자로, 개별적인 투자상담과 자금운용을 하지 않습니다. '
                 '투자에는 원금 손실이 발생할 수 있으며, 그 손실은 투자자에게 귀속됩니다.')


LEGAL_NOTE_CSS = '\n.foot .legal-note{margin:12px 0 0;max-width:720px;font:400 12px/18px var(--font);color:var(--ink-62)}'


def notice_on():
    """약관 개정 공지를 보이는가 — 스테이징은 늘, 실사이트는 NOTICE_LIVE 일 때."""
    return MODE == 'staging' or (MODE == 'live' and NOTICE_LIVE)


def signup_sub():
    """가입 화면 소개 문장 — 실사이트는 리포트 열람 방법 변경 시행일 정리(ACCESS_GATE) 뒤 리포트 열람을 앞세운다."""
    return SIGNUP_SUB_GATE if (access_on() and ACCESS_GATE) else SIGNUP_SUB


def access_on():
    """리포트 열람 방법 변경 공지(꼬리 링크 · 공지 페이지)를 보이는가 — 실사이트만(ACCESS_NOTICE). 스테이징은 유료화 뒤 모습이라 싣지 않는다."""
    return MODE == 'live' and ACCESS_NOTICE


def simil_on():
    """유사투자자문업자 법정 표시를 보이는가 — 스테이징은 늘, 실사이트는 신고 수리 뒤(SIMIL_LIVE)."""
    return MODE == 'staging' or (MODE == 'live' and SIMIL_LIVE)


def sell_on(mode=None):
    """통신판매 사업자 표시(통신판매업 신고 · 대표전화 · 호스팅서비스)를 보이는가 — 스테이징은 늘, 실사이트는 유료 시행일(PAID_LIVE)부터."""
    mode = mode or MODE
    return mode == 'staging' or (mode == 'live' and PAID_LIVE)


def sell_spans(mode=None):
    """꼬리 사업자 정보 뒤에 붙는 통신판매 표시(patch_biz_footer.SELL). 값이 빈 칸이면 스테이징은 '(… 후 기재)' 로 비워 두고,
    실사이트는 만들지 않고 멈춘다 — 신고번호 · 전화번호 없이 결제를 여는 길을 막는다(전자상거래법 제10조 · 제13조)."""
    mode = mode or MODE
    if not sell_on(mode):
        return ''
    out = []
    for k, v, _en, v_en in _biz.SELL:
        if not v:
            if mode == 'live':
                raise SystemExit(f'PAID_LIVE 를 켜기 전에 scripts/patch_biz_footer.py 의 SELL 에서 "{k}" 값을 채워야 합니다'
                                 '(전자상거래법 제10조 · 제13조 — functions/index.js 의 MAIL_ORDER_NO · ADVISORY_NO · BIZ_PHONE 도 같은 값으로).')
            v = _sell_tbd(k)[0]
        elif mode == 'live' and re.search('[가-힣]', v) and not v_en:
            raise SystemExit(f'scripts/patch_biz_footer.py 의 SELL 에서 "{k}" 값에 한글이 있어 영어 값(넷째 칸)을 채워야 합니다'
                             ' — 비워 두면 영어 화면 꼬리에 한글이 남습니다.')
        out.append(f'<span>{k} {v}</span>')
    return ''.join(out)


def _sell_tbd(label):
    """통신판매 표시의 값이 아직 없을 때 스테이징에 적는 말(한국어, 영어)."""
    if '유사투자자문업' in label:
        return '(수리 후 기재)', '(to be added once accepted)'
    if '신고' in label:
        return '(신고 후 기재)', '(to be added after registration)'
    return '(개통 후 기재)', '(to be added)'


def footer_html(tpl):
    return (tpl.replace('{NOTICE_LINK}', ('<a href="/Notice.html">약관 개정 안내</a>' if notice_on() else '')
                                         + ('<a href="/Notice-access.html">리포트 열람 안내</a>' if access_on() else ''))
               .replace('{BIZ_SELL}', sell_spans())
               .replace('{LEGAL_NOTE}', f'\n  <p class="legal-note">{LEGAL_NOTE_KO}</p>' if simil_on() else ''))


def set_mode(mode):
    """'preview' | 'staging' | 'live'. 빌더를 부르기 전에 한 번."""
    global MODE, PAGES, FOOTER, JS, CSS
    assert mode in ('preview', 'staging', 'live'), mode
    MODE = mode
    # 실사이트에는 STAGING 띠가 없다 — 띠의 전환 이름 규칙도 뺀다(reports-filter.test 가 실사이트 글에 'kos-staging-bar' 가 없는지 본다)
    CSS = CSS_ALL.replace('.kos-staging-bar{view-transition-name:kos-bar} ', '') if mode == 'live' else CSS_ALL
    if simil_on():   # 꼬리의 법정 표시 문구 — 표시할 때만 싣는다(실사이트 옷은 SIMIL_LIVE 를 켤 때까지 그대로)
        CSS += LEGAL_NOTE_CSS
    PAGES = PAGES_STAGING if mode == 'staging' else PAGES_LIVE
    FOOTER = links(footer_html(FOOTER_T if mode != 'staging' else FOOTER_T.replace('<a href="/Watchlist.html">관심종목</a>', '<a href="/Watchlist.html">관심종목</a><a href="/pricing.html">멤버십</a>')))
    JS = links(JS_T + (JS_DEMO if mode == 'preview' else '') + '\n})();')


def title(name):
    """문서 제목(브라우저 탭 이름). '— 디자인 시안' 은 시안(preview)에만 붙인다 — 스테이징 · 실사이트 탭에 남지 않게(2026-10-03 문구 점검)."""
    return f'{name} — 디자인 시안 | KOSAI' if MODE == 'preview' else f'{name} | KOSAI'


def links(html):
    """헤더·푸터·메뉴의 실사이트 주소를 모드에 맞게."""
    if MODE == 'live':
        return html
    table = LIVE2PREVIEW if MODE == 'preview' else LIVE2STAGING
    for live, to in table.items():
        html = html.replace(f'href="{live}"', f'href="{to}"')
    return html


# ── 영어(한국어 ⇄ 영어) — 2026-10-03 사장 "스테이징 사이트에 언어 설정 넣어주고 다 제대로 맞게 번역해" ──────────────
# 9월 26일 새 디자인으로 옮기며 실사이트의 번역(KOSi18n)이 빠져 설정 화면의 '언어' 줄까지 사라졌다. 엔진은 staging/i18n.js,
# 사전은 scripts/i18n/*.json(정규화한 한국어 → 영어 · 키의 '#' 은 아무 숫자). 페이지마다 그 페이지 글과 그 페이지가 부르는 모듈에
# 나오는 문구만 골라 맨 끝에 JSON 으로 넣는다 — 한국어로 보는 사람은 읽지 않는다. common.json 은 자료에서 오는 말(업종 · 시장 등)이라
# 늘 넣는다. staging.json(STAGING 띠 · 멤버십 메뉴)은 스테이징에만 늘 넣고 실사이트에는 넣지 않는다. 빠진 번역은
# staging/tests/english.test.mjs 가 영어 화면에서 잡는다.
I18N_DIR = Path(__file__).resolve().parent / 'i18n'
_I18N = {}


def _i18n_norm(s):
    return re.sub(r'\s+', ' ', s or '').strip()


def i18n_table():
    """{'common': {...}, 'stg': {...}, 'all': {...}, 'always': {페이지: {...}}} — 사전 파일을 한 번 읽어 둔다.
    파일에 "//always": "stock.html" 처럼 페이지를 적으면 그 파일의 문구는 그 페이지에 늘 싣는다 — 페이지 글이 아니라
    자료에서 오는 문구(리포트의 밸류에이션 기준 줄 등)는 페이지를 훑어서는 찾을 수 없다."""
    if not _I18N:
        allp, common, stg, always, paid, others = {}, {}, {}, {}, {}, {}
        for p in sorted(I18N_DIR.glob('*.json')):
            raw = json.loads(p.read_text(encoding='utf-8'))
            d = {_i18n_norm(k): v for k, v in raw.items() if not k.startswith('//')}
            allp.update(d)
            if p.stem == 'common':
                common.update(d)
            elif p.stem == 'staging':
                stg.update(d)
            elif p.stem == 'paid':   # 유료판 약관 · 공지에만 쓰는 말 — 실사이트는 공지 · 유료판을 싣는 날부터(i18n_block)
                paid.update(d)
            if p.stem != 'paid':
                others.update(d)
            for pg in str(raw.get('//always', '')).split(','):
                if pg.strip():
                    always.setdefault(pg.strip(), set()).update(d)
        # 꼬리의 통신판매 표시(patch_biz_footer.SELL) — 이름만 영어로 바꾸고 값(신고번호 · 전화번호 · 회사 이름)은 그대로 둔다.
        # 값을 채워도 사전 파일을 따로 고치지 않게 여기서 만든다.
        for k, v, en, v_en in _biz.SELL:
            ko_v, en_v = (v, v_en or v) if v else _sell_tbd(k)
            allp[_i18n_norm(f'{k} {ko_v}')] = f'{en} {en_v}'
        # 다른 사전에도 있는 말은 유료판 사전의 빗장(i18n_block)에 걸지 않는다 — 리포트 열람 공지(access.json)의 '공지' 등(2026-11-26)
        paid = {k: v for k, v in paid.items() if k not in others}
        _I18N['all'], _I18N['common'], _I18N['stg'], _I18N['always'], _I18N['paid'] = allp, common, stg, always, paid
    return _I18N


def _i18n_corpus(html, page):
    """이 페이지에서 화면에 나올 수 있는 글 — 페이지 HTML(글 · 속성 · 인라인 스크립트)과 그 페이지가 부르는 모듈
    (스테이징은 staging/ 의 모듈, 실사이트는 루트 모듈 — 실사이트에 없는 멤버십 문구가 사전에 실리지 않게)."""
    import html as _h
    # 태그를 띄어쓰기로 바꾼 글과 그냥 지운 글 둘 다 — '<a>문의하기</a>로' 처럼 안쪽 요소에 붙은 말은 덩어리째 찾는다(<br> 은 띄어쓰기)
    srcs = [html, _h.unescape(re.sub(r'<[^>]+>', ' ', html)), _h.unescape(re.sub(r'<[^>]+>', '', re.sub(r'<br\b[^>]*>', ' ', html)))]
    live = MODE == 'live'
    stg = Path(__file__).resolve().parent.parent / ('' if live else 'staging')
    scripts = (LIVE_PAGE_SCRIPTS if live else PAGE_SCRIPTS).get(page, ['auth-state.js'])
    for m in set(re.findall(r'src="([\w.-]+\.js)', html)) | set(scripts) | {'settings-panel.js', 'consent.js', 'auth-util.js', 'social-login.js'}:
        f = stg / m
        if f.exists():
            srcs.append(f.read_text(encoding='utf-8'))
    return _i18n_norm(' '.join(srcs))


# 실사이트 화면에는 나올 수 없는 멤버십 낱말 — 모듈 주석 · 코드('구독 관리' 주석, 탈퇴 오류의 '환불' 판별 등)에 걸려 사전에 실리던 것.
# 주석을 통째로 빼고 훑는 방법은 쓰지 않는다 — 자료에서 그리는 글('업종 내 주요 종목' 등)이 주석 덕에 실려 있어 함께 빠진다
# (2026-10-03 english.test 가 잡았다). 그래서 이 넷만 뺀다. STAGING 띠 · 멤버십 메뉴는 staging.json 이 맡는다.
LIVE_DICT_DROP = {'구독', '구독 관리', '결제 내역', '환불'}


def i18n_block(html, page):
    tb = i18n_table()
    corpus = _i18n_corpus(html, page)
    pick = dict(tb['common'])
    if MODE != 'live':
        pick.update(tb['stg'])   # STAGING 띠 · 멤버십 메뉴 — 스테이징 모든 페이지
    pick.update({k: tb['all'][k] for k in tb['always'].get(page, ())})
    # paid.json — 유료판 약관 · 공지의 말 가운데 지금 실사이트 글에도 든 낱말('공지' · '문의' · '시행일' …). 실사이트에는 공지 ·
    # 유료판을 싣는 날부터 싣는다 — 그 전에 실으면 실사이트 페이지 사전이 바뀌고, 그날 손으로 옮기게 두면 잊는다.
    paid_off = MODE == 'live' and not (NOTICE_LIVE or PAID_LIVE)
    for k, v in tb['all'].items():
        if k in pick or (MODE == 'live' and (k in tb['stg'] or k in LIVE_DICT_DROP)) or (paid_off and k in tb['paid']):
            continue
        if '#' in k or '@' in k:   # 숫자(#) · 날짜(@) 자리 — 나머지 조각이 모두 페이지에 있으면
            parts = [x.strip() for x in re.split(r'[#@]', k) if x.strip()]
            if parts and all(x in corpus for x in parts):
                pick[k] = v
        elif k in corpus:
            pick[k] = v
    body = json.dumps(dict(sorted(pick.items())), ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/')
    return f'<script type="application/json" data-kos-i18n>{body}</script>\n<script>window.KOSi18n&&KOSi18n.load()</script>\n'


# 시안 안에서 쓴 /preview/… 주소 → 실사이트 주소 (live 의 finish 가 바꾼다). '/preview/home.html' 은 '/' 와 '/Home.html' 둘에서
# 오는데, 뒤의 것(/Home.html)이 남는다 — 스테이징(PREVIEW2STAGING)과 같은 규칙
PREVIEW2LIVE = {v: k for k, v in LIVE2PREVIEW.items()}


# 실사이트 종목 링크 — 종목마다 미리 만든 페이지(/stock/005930.html · scripts/build_stock_static.py · 2026-10-03).
# 생성기들은 시안 · 스테이징과 같은 글(/stock.html?ticker=…)을 쓰고 실사이트만 여기서 바꾼다 — 스테이징은 유료 구간 잠금 때문에
# 종목 화면이 껍데기 한 장(stock.html?ticker=)이다. 자바스크립트 식('/stock.html?ticker='+d.ticker+'"…)과 정적 링크(href="/stock.html?ticker=005930")
# 두 모양을 본다. 옛 주소로 가도 껍데기가 새 주소로 넘기지만, 한 번 더 거치지 않게 처음부터 새 주소로 둔다.
_STOCK_JS = re.compile(r"""/stock\.html\?ticker='\+(encodeURIComponent\([A-Za-z_$][\w$.]*\)|[A-Za-z_$][\w$.]*)(\+')?""")
_STOCK_HTML = re.compile(r'(href=")/stock\.html\?ticker=([0-9A-Za-z]{6})(")')


def live_stock_links(html):
    html = _STOCK_JS.sub(lambda m: f"/stock/'+{m.group(1)}+'.html" + ('' if m.group(2) else "'"), html)
    return _STOCK_HTML.sub(r'\1/stock/\2.html\3', html)


def finish(html, page):
    """페이지 하나를 내기 직전에. staging: 절대 경로를 상대로, 시안 주소를 스테이징 이름으로, 꼬리 모듈을 붙인다.
    live: 시안 주소를 실사이트 주소로, 검색 노출 머리(LIVE_SEO)와 꼬리(번역 사전 · 루트 모듈 · 휠 스크롤)를 붙인다.
    404.html 은 없는 주소 어디에서나 열려 상대 주소가 깨지므로 아무것도 붙이지 않는다(옛 실사이트 404 와 같다)."""
    if MODE == 'live':
        if page == '404.html':
            return html
        for pv, lv in sorted(PREVIEW2LIVE.items(), key=lambda x: -len(x[0])):
            html = html.replace(pv, lv)
        if page != 'stock.html':   # 옛 주소 껍데기 자신은 그대로(없는 종목 안내만 그린다)
            html = live_stock_links(html)
        if '<link rel="canonical"' not in html:   # 머리를 생성기가 직접 쓴 페이지(종목 · 첫 화면)는 그대로
            import html as _h
            desc, robots = LIVE_SEO[page]
            m = re.search(r'<title>(.*?)</title>\n', html, re.S)
            assert m, page
            html = html.replace(m.group(0), m.group(0) + seo_tags(f'{SITE}/{page}', _h.unescape(m.group(1)), desc, robots), 1)
        tail = i18n_block(html, page)
        if page != 'stock.html':   # 사전 값(영어 문단)의 종목 링크도 — JSON 안이라 따옴표가 \" 로 적혀 있다
            tail = re.sub(r'href=\\"/?stock\.html\?ticker=([0-9A-Za-z]{6})\\"', r'href=\\"/stock/\1.html\\"', tail)
        tail += ''.join(f'<script type="module" src="{m}"></script>\n' for m in LIVE_PAGE_SCRIPTS.get(page, ['auth-state.js']))
        tail += '<script src="lenis.js"></script>\n<script src="smooth-scroll.js"></script>\n'
        assert html.count('</body>') == 1, page
        return html.replace('</body>', tail + '</body>')
    if MODE != 'staging':
        return html
    for pv, st in PREVIEW2STAGING.items():
        html = html.replace(pv, st)
    for a, b in (('"/data/', '"../data/'), ("'/data/", "'../data/"), ('"/assets/', '"../assets/'), ("'/assets/", "'../assets/"),
                 ('url("/fonts/', 'url("../fonts/'), ('href="/fonts/', 'href="../fonts/'), ('"/stock.html', '"stock.html'), ("'/stock.html", "'stock.html")):
        html = html.replace(a, b)
    tail = i18n_block(html, page)   # 영어 사전 — 이 페이지에 나오는 문구만(staging/i18n.js 가 영어일 때만 읽는다)
    tail += ''.join(f'<script type="module" src="{m}"></script>\n' for m in PAGE_SCRIPTS.get(page, ['auth-state.js']))
    tail += '<script src="lenis.js"></script>\n<script src="smooth-scroll.js"></script>\n'  # 휠 스크롤을 부드럽게 — 실사이트와 같은 방식, 스테이징 사본은 0.6초
    assert html.count('</body>') == 1, page
    return html.replace('</body>', tail + '</body>')


def live_stamp(html):
    """실사이트 페이지의 모듈 주소에 ?v=해시(루트 *.js 의 지금 내용) — stamp_assets.py 와 같은 규칙. 아침 브리핑처럼
    한 장만 다시 쓸 때도 도장이 맞게 쓰기 전에 찍는다."""
    import stamp_assets
    root = Path(__file__).resolve().parent.parent
    hashes = {p.name: stamp_assets.digest(p.read_text(encoding='utf-8')) for p in root.glob('*.js')}
    return stamp_assets.stamp(html, hashes)[0]


def emit(out_path, html):
    """빌더는 이걸로 쓴다 — finish() 를 거쳐야 스테이징 경로가 맞는다. 실사이트는 ?v= 도장까지 찍어 쓴다."""
    from pathlib import Path as _P
    out = _P(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    html = finish(html, out.name)
    if MODE == 'live':
        html = live_stamp(html)
    out.write_text(html, encoding='utf-8')


def nav(active):
    lk = ''.join(f'<a href="{h}" class="on">{t}</a>' if t == active else f'<a href="{h}">{t}</a>' for h, t in PAGES)
    bar = STAGING_BAR if MODE == 'staging' else ''
    return bar + links(f'''<div id="kosEdgeTop" aria-hidden="true"></div><div id="kosEdgeBot" aria-hidden="true"></div>
<nav class="nav" id="nav"><div class="nav-in">
  <a class="brand" href="/"><img class="lt" src="/assets/kosai-wordmark-black.png" alt="KOSAI"><img class="dk" src="/assets/kosai-wordmark-white.png" alt="KOSAI"></a>
  <div class="links">{lk}</div>
  <div class="right" id="navRight"><a class="login" href="/Login.html">로그인</a><div class="acct" id="acct"></div>
    <button class="ib" id="themeBtn" aria-label="테마 전환"><svg viewBox="0 0 24 24" id="themeIcon"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg></button>
    <button class="ib menu" id="menuBtn" aria-label="메뉴" aria-expanded="false" aria-controls="mmenu"><svg class="ham" viewBox="0 0 24 24"><path d="M4 7h16M4 12h16M4 17h16"/></svg><svg class="x" viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg></button></div>
</div>
</nav>
<div class="mmenu" id="mmenu"><div class="mm-links">{lk}</div><div class="sep"></div><div class="mm-auth" id="mauth"><a href="/Login.html">로그인</a><a href="/Signup.html">회원가입</a></div>
<div class="mm-foot"><a href="/About.html">회사 소개</a><a href="/Contact.html">문의하기</a><a href="/Feedback.html">피드백</a><a href="/Terms.html">이용약관</a><a href="/Privacy.html">개인정보 처리방침</a></div></div>''')


# 사업자 정보는 scripts/patch_biz_footer.py 의 BIZ 하나가 원본이다(옛 푸터 34장도 같은 곳에서 나온다) — 여기서 베끼지 않는다
import patch_biz_footer as _biz  # noqa: E402
import stamp_counts as _sc  # noqa: E402   — 저작권 연도(copy_year · 한국 시간의 올해)의 원본
BIZ_SPANS = ''.join(f'<span>{k} {v}</span>' for k, v, _en in _biz.BIZ)

FOOTER_T = '''<footer class="foot"><div class="wrap">
  <a class="brand" href="/"><img class="lt" src="/assets/kosai-wordmark-black.png" alt="KOSAI"><img class="dk" src="/assets/kosai-wordmark-white.png" alt="KOSAI"></a>
  <div class="fgrid">
    <div class="fcol"><h4>서비스</h4><a href="/Home.html">홈</a><a href="/Reports.html">리포트</a><a href="/industry.html">업종 분석</a><a href="/Watchlist.html">관심종목</a><a href="/brief.html">모닝브리핑</a></div>
    <div class="fcol"><h4>회사</h4><a href="/About.html">회사 소개</a><a href="/Contact.html">문의하기</a><a href="/Feedback.html">피드백</a></div>
    <div class="fcol"><h4>정책</h4><a href="/Terms.html">이용약관</a><a href="/Privacy.html">개인정보 처리방침</a>{NOTICE_LINK}</div>
  </div>
  <div class="biz">{BIZ_SPANS}{BIZ_SELL}</div>{LEGAL_NOTE}
  <div class="copy">© {COPY_YEAR} KOSAI</div>
</div></footer>'''.replace('{BIZ_SPANS}', BIZ_SPANS).replace('{COPY_YEAR}', str(_sc.copy_year()))


# 헤더 띠(내리면 배경) · 테마 전환. 페이지가 스크롤마다 할 일이 있으면 window.kosOnScroll 에 넣는다.
JS_T = '''(function(){
  var nav=document.getElementById('nav'),tick=false;
  function upd(){tick=false;nav.classList.toggle('scrolled',window.scrollY>32);if(window.kosOnScroll)window.kosOnScroll()}
  addEventListener('scroll',function(){if(!tick){tick=true;requestAnimationFrame(upd)}},{passive:true});upd();
  var sun='<path d="M12 4V2M12 22v-2M4.9 4.9 3.5 3.5M20.5 20.5l-1.4-1.4M4 12H2M22 12h-2M4.9 19.1l-1.4 1.4M20.5 3.5l-1.4 1.4"/><circle cx="12" cy="12" r="4"/>',moon='<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/>';
  var root=document.documentElement,icon=document.getElementById('themeIcon');function paint(){icon.innerHTML=root.getAttribute('data-theme')==='dark'?sun:moon}paint();window.__kosPaintTheme=paint;
  document.getElementById('themeBtn').addEventListener('click',function(){var t=root.getAttribute('data-theme')==='dark'?'light':'dark';root.setAttribute('data-theme',t);try{localStorage.setItem('kos-theme',t)}catch(e){}paint();});
  /* 휴대폰 메뉴 */
  var mb=document.getElementById('menuBtn'),mm=document.getElementById('mmenu');
  function setMenu(on){nav.classList.toggle('menu-open',on);mm.classList.toggle('open',on);mb.setAttribute('aria-expanded',on?'true':'false');document.documentElement.style.overflow=on?'hidden':'';if(window.KOSSmoothScroll){on?window.KOSSmoothScroll.stop():window.KOSSmoothScroll.start()}}  /* html 에 건다 — body 에 걸면 sticky 헤더가 사라진다(html 이 overflow-x:hidden 이라 body 가 스크롤 상자가 됨) */
  mb.addEventListener('click',function(){setMenu(!nav.classList.contains('menu-open'))});
  document.addEventListener('keydown',function(e){if(e.key==='Escape'&&nav.classList.contains('menu-open'))setMenu(false)});
  window.matchMedia('(min-width:821px)').addEventListener('change',function(e){if(e.matches)setMenu(false)});'''
# 시안 전용 — 로그인 상태 흉내(?user=1 또는 ?user=이메일). 스테이징·실사이트는 auth-state.js 가 Firebase 세션으로 같은 자리를 채운다.
# 값은 글자로만 넣는다(textContent) — 주소창 값을 innerHTML 에 이으면 같은 도메인의 XSS 가 된다.
JS_DEMO = '''
  var qs=new URLSearchParams(location.search),u=qs.get('user');
  if(u){var email=(u==='1'||u==='')?'you@example.com':u,init=(email.charAt(0)||'K').toUpperCase(),acct=document.getElementById('acct');
    document.getElementById('navRight').classList.add('user');acct.classList.add('show');
    acct.innerHTML='<button type="button" class="avatar" id="acctBtn" aria-haspopup="true" aria-expanded="false" aria-label="계정 메뉴"></button><div class="acct-menu" role="menu"><div class="em"></div><a href="/Settings.html">설정</a><button type="button" id="signOut">로그아웃</button></div>';
    document.getElementById('acctBtn').textContent=init;acct.querySelector('.em').textContent=email;
    var ab=document.getElementById('acctBtn');ab.addEventListener('click',function(e){e.stopPropagation();var on=!acct.classList.contains('open');acct.classList.toggle('open',on);ab.setAttribute('aria-expanded',on?'true':'false')});
    document.addEventListener('click',function(e){if(!acct.contains(e.target)){acct.classList.remove('open');ab.setAttribute('aria-expanded','false')}});
    document.getElementById('mauth').innerHTML='<a href="/Settings.html">설정</a><button type="button" id="signOutM">로그아웃</button>';  /* 이메일·동그라미 줄은 뺐다(9/26 사장) — 헤더의 동그라미가 이미 로그인 상태를 말한다 */
    var out=function(){var url=new URL(location.href);url.searchParams.delete('user');location.href=url.pathname+(url.search||'')};document.getElementById('signOut').addEventListener('click',out);document.getElementById('signOutM').addEventListener('click',out);
    /* 미리보기끼리 오갈 때 로그인 상태(?user=)를 같이 들고 간다 — 시안에서만 */
    document.querySelectorAll('a[href^="/preview/"]').forEach(function(a){var h=a.getAttribute('href');if(h.indexOf('user=')<0)a.setAttribute('href',h+(h.indexOf('?')<0?'?':'&')+'user='+encodeURIComponent(email))});}'''
FOOTER = ''
JS = ''
set_mode('preview')

# 상장 전에 게시한 리포트의 종목 — 리포트 색인(reports-index.js)의 ipo 칸(ipo_listings.index_entries · 이름 · 시장 · 업종 · 상장일 · 공모가)을
# 목록 · 검색이 쓰는 종목 꼴로. 시세 자료(stocks.js)에 이미 있는 종목은 건너뛴다 — 상장일 장 마감 뒤 시세가 들어오면 평소 줄이 된다.
# 시세 칸은 비우고 ipo 를 단다(가격 칸에 '공모가'를 그린다). 홈 · 리포트 목록이 쓰고, 첫 화면 검색(landing.SEARCH_JS)은 같은 칸을 따로 읽는다.
# 이것이 없을 때는 상장 전 리포트가 종목 페이지에만 있고 검색 · 목록에는 나오지 않았다(2026-11-24 엠비디 · 사장 "엠비디 리포트 왜 없냐").
IPO_JS = r'''function kosIpo(live){var IPO=(window.KOS_REPORTS&&KOS_REPORTS.ipo)||{},have={};(live||[]).forEach(function(s){have[s.ticker]=1});
  var out=Object.keys(IPO).filter(function(tk){return !have[tk]}).map(function(tk){var e=IPO[tk]||{};
    return {ticker:tk,name:e.name||tk,name_en:e.name_en||'',market:e.market||'',sector:e.sector||'기타',categories:e.categories||[],price:null,change:null,mcap:null,
      trading_value:null,ipo:{list_date:e.list_date||'',offer_price:e.offer_price==null?null:e.offer_price,shares:e.shares==null?null:e.shares}}});
  if(window.KOSi18n&&KOSi18n.names)KOSi18n.names(out);   // 영어 화면의 종목명 — 시세 자료의 종목은 번역 엔진이 스스로 싣는다
  return out}
/* 가격 칸 — 공모가가 있으면 '공모가 N원', 없으면 '상장일 YYYY-MM-DD'(종목 페이지 ipoLine 과 같은 규칙 · 영어는 사전의 '공모가 #원' · '상장일 #-#-#').
   공모 없이 상장하는 코넥스 종목(에이치스틸 2026-11-27)은 공모가가 없다 — '공모가 —'로 그리면 공모가가 있는데 모르는 것처럼 읽히고 영어 사전에도 없다. */
function kosIpoPrice(o,won){o=o||{};return o.offer_price?'공모가 '+won(o.offer_price):(o.list_date?'상장일 '+o.list_date:'—')}
'''


# 폼 — 밑줄 입력(검색과 같은 문법) · 구분 탭 · 체크 · 오류 글. 문의·피드백·로그인·회원가입·리포트 필터 창이 쓴다
FORM_CSS = """.fld{display:block;margin:0 0 26px} .fld>label,.fld .lbl{display:block;font:500 12px/16px var(--font);color:var(--ink-62);margin-bottom:4px} .fld .opt{font-weight:400;color:var(--ink-30)}
.fld input:not([type=checkbox]):not([type=radio]),.fld textarea{display:block;width:100%;box-sizing:border-box;border:0;border-bottom:1px solid var(--line);border-radius:0;background:transparent;font:400 16px/24px var(--font);color:var(--ink);padding:8px 0;outline:0;transition:border-color .15s;-webkit-appearance:none;appearance:none}
.fld input:focus,.fld textarea:focus{border-bottom-color:var(--ink)} .fld input::placeholder,.fld textarea::placeholder{color:var(--ink-62)} .fld textarea{min-height:120px;resize:vertical}
.fld.err input,.fld.err textarea{border-bottom-color:var(--up)} .fld .msg{display:none;margin-top:6px;font:400 12px/16px var(--font);color:var(--up)} .fld.err .msg{display:block}
.seg{position:relative;display:flex;gap:22px;border-bottom:1px solid var(--hair);overflow-x:auto;scrollbar-width:none} .seg::-webkit-scrollbar{display:none}
.seg button{flex:none;border:0;background:none;padding:0;font:500 13px/40px var(--font);color:var(--ink-62);cursor:pointer;transition:color .12s;white-space:nowrap} .seg button:hover{color:var(--ink)} .seg button.on{color:var(--ink);font-weight:600}
.check{display:flex;align-items:center;gap:12px;padding:9px 0;font:400 14px/20px var(--font);color:var(--ink);cursor:pointer;border-bottom:1px solid var(--hair);user-select:none} .check:last-child{border-bottom:0}
.check .box{width:18px;height:18px;border:1px solid var(--line);border-radius:5px;display:inline-flex;align-items:center;justify-content:center;flex:none;color:var(--bg);transition:background-color .12s,border-color .12s}
.check .box svg{width:12px;height:12px;fill:none;stroke:currentColor;stroke-width:3;stroke-linecap:round;stroke-linejoin:round;opacity:0} .check.on .box{background:var(--ink);border-color:var(--ink)} .check.on .box svg{opacity:1}
.check .count{margin-left:auto;font:400 12px/16px var(--font);color:var(--ink-62)}
.submit{display:flex;align-items:center;gap:20px;margin-top:8px;flex-wrap:wrap} .form-note{margin:0;font:400 13px/20px var(--font);color:var(--ink-62)}
.btn:disabled{opacity:.35;cursor:default}
/* 경고 글 — 상자·선 없이 붉은 글 한 줄, 단추 바로 위. 칸 하나에 매인 오류는 .fld .msg 로 그 칸 밑에 (2026-09-26 사장: "빨간 줄이 왜 있어?") */
.alert{display:none;margin:0 0 18px;font:400 13px/20px var(--font);color:var(--up)} .alert.show{display:block}
.tbtn{border:0;background:none;padding:0;font:500 13px/1 var(--font);color:var(--ink-72);cursor:pointer;transition:color .12s} .tbtn:hover{color:var(--ink)} .tbtn.danger{color:var(--up)}
.sent{padding:8px 0 24px;max-width:520px} .sent h2{margin:0;font:700 22px/30px var(--font);letter-spacing:-.02em} .sent p{margin:12px 0 24px;font:400 15px/24px var(--font);color:var(--ink-72)}"""

# 글 — 약관·방침·소개처럼 읽는 페이지. 720px 단, 16/28
PROSE_CSS = """.prose{font:400 16px/28px var(--font);color:var(--ink)} .prose p{margin:0 0 18px} .prose p:last-child{margin-bottom:0}
.prose ul,.prose ol{margin:0 0 18px;padding-left:20px} .prose li{margin:0 0 6px} .prose li::marker{color:var(--ink-30)}
.prose h3,.prose h4{margin:26px 0 8px;font:600 16px/24px var(--font)} .prose b{font-weight:600}
.prose a{color:inherit;text-decoration:underline;text-underline-offset:3px;text-decoration-color:var(--line)} .prose a:hover{text-decoration-color:var(--ink)}
.prose.lead{font-size:17px;color:var(--ink-72)}
.page-hero{padding:44px 0 0;max-width:720px} .page-hero .crumb{font:500 13px/20px var(--font);color:var(--ink-62)} .page-hero h1{margin:12px 0 0;font:700 44px/52px var(--font);letter-spacing:-.025em} .page-hero .sub{margin:16px 0 0;font:400 17px/28px var(--font);color:var(--ink-72)}
.page-hero .meta{margin:20px 0 0;font:400 13px/20px var(--font);color:var(--ink-62)}
.page-body{padding:40px 0 64px;max-width:720px}
.hr{height:1px;background:var(--hair);margin:8px 0 32px}
@media (max-width:820px){.page-hero{padding-top:20px} .page-hero h1{font-size:32px;line-height:38px} .page-hero .sub{font-size:15px;line-height:24px} .prose{font-size:15px;line-height:26px} .page-body{padding:28px 0 48px}}"""

# 계정 — 로그인·회원가입·약관 동의·계정 인증·설정. 400px 한 단
# .sbtn.naver 는 네이버 로그인 버튼 사용 가이드를 따른다 — 지정 녹색 #03A94D · N 로고 16px(글자 14px 보다 크게) · 로고와 글자 사이 8px
# (2026-10-04 · build_auth_comp.N_SVG 의 공식 로고와 짝. staging/tests/naver-button.test.mjs 가 실제 화면에서 잰다).
AUTH_CSS = """.auth{max-width:400px;padding:44px 0 72px} .auth .crumb{font:500 13px/20px var(--font);color:var(--ink-62)} .auth h1{margin:12px 0 0;font:700 32px/40px var(--font);letter-spacing:-.02em} .auth .sub{margin:12px 0 0;font:400 15px/24px var(--font);color:var(--ink-72)}
.social{display:flex;flex-direction:column;gap:10px;margin-top:32px}
.sbtn{display:flex;align-items:center;justify-content:center;gap:10px;height:44px;border:1px solid var(--line);border-radius:999px;background:transparent;font:600 14px/1 var(--font);color:var(--ink);cursor:pointer;transition:border-color .12s} .sbtn:hover{border-color:var(--ink)} .sbtn svg{width:18px;height:18px;flex:none}
.sbtn.kakao{background:#FEE500;border-color:#FEE500;color:#191600} .sbtn.naver{background:#03A94D;border-color:#03A94D;color:#fff;gap:8px} .sbtn.naver svg{width:16px;height:16px}
.divider{display:flex;align-items:center;gap:12px;margin:26px 0 22px;font:400 12px/16px var(--font);color:var(--ink-62)} .divider::before,.divider::after{content:"";flex:1;height:1px;background:var(--hair)}
.auth .btn{width:100%;justify-content:center;height:44px;font-size:14px}
.auth .row-r{display:flex;justify-content:flex-end;margin:-14px 0 22px} .auth .row-r a{font:400 13px/20px var(--font);color:var(--ink-62);text-decoration:underline;text-underline-offset:3px;text-decoration-color:var(--line)} .auth .row-r a:hover{color:var(--ink)}
.auth-foot{margin:24px 0 0;font:400 13px/20px var(--font);color:var(--ink-62);text-align:center} .auth-foot a{color:var(--ink);text-decoration:underline;text-underline-offset:3px;text-decoration-color:var(--line)}
.auth-note{margin:28px 0 0;padding-top:16px;border-top:1px solid var(--hair);font:400 12px/18px var(--font);color:var(--ink-62)}
.spin{width:22px;height:22px;border:2px solid var(--line);border-top-color:var(--ink);border-radius:50%;animation:kspin .8s linear infinite;margin:12px 0} @keyframes kspin{to{transform:rotate(360deg)}}
@media (prefers-reduced-motion:reduce){.spin{animation:none}}
@media (max-width:820px){.auth{padding-top:20px} .auth h1{font-size:28px;line-height:36px}}"""

# 본문 두 단 — 왼쪽 붙박이 목차 · 오른쪽 절. 절은 <section class="sec" id="sNN"> · 목차는 #toc a[href=#sNN] · 휴대폰 탭은 #chips a
TOC_CSS = '''.body{display:grid;grid-template-columns:200px minmax(0,1fr);gap:64px;padding:56px 0 0}
.toc{position:sticky;top:calc(84px + var(--kos-bar-h,0px));align-self:start;display:flex;flex-direction:column;gap:2px}
.toc a{display:flex;gap:10px;align-items:baseline;padding:7px 0 7px 12px;border-left:2px solid transparent;font:500 13px/18px var(--font);color:var(--ink-62);transition:color .12s}
.toc a .n{font-weight:500;font-size:11px;color:var(--ink-62);min-width:18px}
.toc a:hover{color:var(--ink)} .toc a.on{color:var(--ink);font-weight:600} .toc a.on .n{color:var(--ink-62)}
.chips-bar,.chips-mark{display:none}
.content{min-width:0}
.sec{max-width:720px;padding:0 0 88px} .sec.wide{max-width:880px}'''

# 휴대폰: 목차는 헤더 아래 밑줄 탭. 표식(#chipsMark)이 헤더 아래로 지나가면 탭 띠를 헤더 안으로 옮겨 붙인다(TOC_JS).
TOC_MOBILE_CSS = '''@media (max-width:820px){
  .body{display:block;padding-top:8px} .toc{display:none}
  .chips-mark{display:block;height:0}
  .chips-bar{display:block;background:var(--bg);margin:0 calc(-1 * var(--pad)) 12px;border-bottom:1px solid var(--hair)}
  .nav .chips-bar{position:absolute;top:60px;left:0;right:0;margin:0}
  .nav.menu-open .chips-bar{display:none}  /* 헤더 안에 붙은 탭 띠는 헤더(z 50)와 함께 메뉴(z 49) 위에 그려진다 — 메뉴가 열린 동안은 숨긴다 */
  html{scroll-padding-top:calc(116px + var(--kos-bar-h,0px))}
  .chips{position:relative;display:flex;gap:22px;height:44px;padding:0 var(--pad);overflow-x:auto;overflow-y:hidden;scrollbar-width:none;touch-action:pan-x;overscroll-behavior-x:contain} .chips::-webkit-scrollbar{display:none}
  .chips a{flex:none;position:relative;font:500 13px/44px var(--font);color:var(--ink-62);transition:color .12s} .chips a.on{color:var(--ink);font-weight:600}
  .sec{padding-bottom:64px}
}'''

# 헤더 안으로 옮겨 붙이기(pin) · 현재 절 표시(spy). 절을 나중에 그리는 페이지는 그린 뒤 window.kosTocInit() 을 다시 부른다.
TOC_JS = '''window.kosTocInit=function(){
  var nav=document.getElementById('nav'),mark=document.getElementById('chipsMark'),bar=document.getElementById('chipsBar'),mq=window.matchMedia('(max-width:820px)');
  if(!mark||!bar){window.kosOnScroll=null;window.__kosSpy=null;return}
  function pin(){var inNav=bar.parentNode===nav;
    if(!mq.matches){if(inNav){mark.after(bar);mark.style.height=''}return}
    var top=mark.getBoundingClientRect().top-(parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--kos-bar-h'))||0);
    if(!inNav&&top<=60){mark.style.height=(bar.offsetHeight+12)+'px';nav.appendChild(bar);void bar.offsetHeight}
    else if(inNav&&top>60){mark.after(bar);mark.style.height='';void bar.offsetHeight}}
  window.kosOnScroll=pin;
  var links=[].slice.call(document.querySelectorAll('#toc a, #chips a')),secs=[].slice.call(document.querySelectorAll('section.sec'));
  var mvT=window.kosInd(document.getElementById('toc'),'y'),mvC=window.kosInd(document.getElementById('chips'),'x');
  // 목차 클릭 — 앵커 이동은 해시마다 방문 기록을 쌓아 뒤로가기가 이전 목차로 간다. 스크롤만 하고 주소는 replaceState 로 바꾼다.
  links.forEach(function(a){if(a.__tocBound)return;a.__tocBound=true;a.addEventListener('click',function(e){var id=(a.getAttribute('href')||'').slice(1),s=id&&document.getElementById(id);if(!s)return;e.preventDefault();
    var pad=parseFloat(getComputedStyle(document.documentElement).scrollPaddingTop)||0;var to=s.getBoundingClientRect().top+window.scrollY-pad;e.stopPropagation();if(window.KOSSmoothScroll)window.KOSSmoothScroll.scrollTo(to);else window.scrollTo({top:to,behavior:'smooth'});
    try{history.replaceState(null,'','#'+id)}catch(x){}})});
  function spy(){if(!secs.length)return;var y=window.scrollY+window.innerHeight*.3,cur=secs[0];secs.forEach(function(s){if(s.offsetTop<=y)cur=s});links.forEach(function(a){var on=a.getAttribute('href')==='#'+cur.id;if(on&&!a.classList.contains('on')&&a.parentNode.id==='chips'){a.parentNode.scrollTo({left:Math.max(0,a.offsetLeft-20),behavior:'smooth'})}a.classList.toggle('on',on)});mvT();mvC()}
  if(!window.__kosSpyBound){addEventListener('scroll',function(){if(window.__kosSpy)requestAnimationFrame(window.__kosSpy)},{passive:true});window.__kosSpyBound=true}
  window.__kosSpy=spy;spy();pin();
};
window.kosTocInit();'''
