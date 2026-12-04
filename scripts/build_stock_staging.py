#!/usr/bin/env python3
"""스테이징 종목 페이지(staging/stock.html) — 새 디자인 · 브라우저가 그리는 껍데기 한 장 · 유료 구간 잠금.

    python3 scripts/build_stock_staging.py                # staging/stock.html 을 다시 만든다
    python3 scripts/build_stock_staging.py --out /tmp/x   # 다른 폴더에 내 본다(검사·비교용 · 파일 이름은 stock.html)
    python3 scripts/build_stock_staging.py --check        # 만든 결과가 저장소와 같은지만 본다

무엇인가
  · 실사이트 stock.html 처럼 2,682 종목이 같이 쓰는 껍데기다. ?ticker= 로 종목을 받아 data/reports_v2/{tk}.json 을
    받고, 없으면 data/reports/{tk}.json(옛 형식 v1), 그것도 없으면 '리포트 준비 중' 안내를 그린다. 시세·지표는
    data/stocks.js · valuation.js 에서 온다.
  · 옷은 scripts/stock_page.py 의 PAGE_CSS 그대로다. 그 모듈이 파이썬으로 그리는 DOM(히어로 · 지표 · 목차 · 절 · 표 · 차트)을
    여기 자바스크립트가 같은 클래스·id 로 만든다 — 그래서 미리 만든 종목 페이지(preview/stock/)와 이 페이지가 같아 보인다.
    옷을 고칠 때는 stock_page.PAGE_CSS 한 곳만 고친다. 여기서는 잠금 카드·미리보기 옷(LOCK_CSS)만 보탠다.
  · 문단 자르기는 실사이트 stock.html 의 splitSentences · chunkPara · ps 를 빌드할 때 그 파일에서 떼어 와 그대로 넣는다.
    staging/tests/same-paragraphs.test.mjs 가 글자 하나까지 같은지 본다(CLAUDE.md 2026-09-14). 파이썬 chunk() 는 쓰지 않는다 —
    그래서 이 페이지의 문단은 실사이트와 같고, stock_page.render() 와는 문장 경계 규칙만큼 다르다.
  · 유료 구간(실적 분석 ~ 종합 의견)은 잠긴 첫 절의 첫머리 미리보기 + 잠금 카드. 열고 닫는 것은 paywall.js(실제) · demo-backend.js(모의)의
    window.KOSPaywall 이다. ?paywall=0 이면 잠그지 않는다. 옛 형식(v1)은 잠그지 않는다.
  · 스테이징 경로(../data · 모듈 꼬리 스크립트 · STAGING 띠)는 comp_common.set_mode('staging') + emit() 이 맡는다.
"""
import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import comp_common as C  # noqa: E402
import stock_page as S  # noqa: E402

# 모드는 부르는 쪽이 정한다 — build_staging.py 는 staging, build_live.py 는 live, 이 파일을 바로 돌리면 main() 이 staging.
# (전에는 읽는 순간 staging 으로 바꿔, 실사이트 생성 도중에 모드가 몰래 바뀌었다.)

TITLE = '종목 리포트 | KOSAI'
DESC = '종목별 AI 분석 리포트 — 핵심 지표, 실적 추이, 밸류에이션, 강세·약세 요인과 리스크.'
LIVE_FUNCS = ('function splitSentences(', 'function chunkPara(', 'function ps(')


# ── 실사이트의 문단 규칙을 그대로 떼어 온다 ──────────────────────────────────
def grab(src, head):
    """여는 중괄호부터 짝이 맞는 닫는 중괄호까지 — same-paragraphs.test.mjs 의 grab 과 같은 규칙."""
    i = src.find(head)
    if i < 0:
        return None
    j = src.find('{', i)
    depth = 0
    for k in range(j, len(src)):
        c = src[k]
        if c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0:
                return src[i:k + 1]
    return None


PARAGRAPHS = ROOT / 'scripts' / 'content' / 'stock-paragraphs.js'


def live_paragraph_code():
    """문단 자르기 함수 셋(splitSentences · PARA_KO/EN · chunkPara · ps). 원래 실사이트 stock.html 에서 떼어 왔는데, 실사이트 stock.html 도
    이 생성기의 결과가 된 뒤로(2026-10-03) 원본은 scripts/content/stock-paragraphs.js 다. 실사이트 · 스테이징이 같은 글을 받는다."""
    src = PARAGRAPHS.read_text(encoding='utf-8')
    parts = []
    for head in LIVE_FUNCS:
        code = grab(src, head)
        if not code:
            raise SystemExit(f'{PARAGRAPHS.name} 에서 {head} 를 찾지 못했다 — 문단 규칙 원본을 확인할 것')
        parts.append(code)
    m = re.search(r'var PARA_KO=\d+,\s*PARA_EN=\d+;', src)
    if not m:
        raise SystemExit(f'{PARAGRAPHS.name} 에 PARA_KO·PARA_EN 이 없다')
    return '\n'.join([parts[0], m.group(0), parts[1], parts[2]])


# ── 잠금 카드 · 미리보기 · 목차 자물쇠 (이 페이지만의 옷) ─────────────────
LOCK_CSS = '''/* 유료 구간 — 잠긴 첫 절의 제목과 앞 문단들을 실제 글 그대로 보여 주고, 두 줄 아래부터 바탕으로 옅어지게 한 뒤 잠금 카드.
   흐림은 쓰지 않는다 — 상자째 흐리는 filter:blur 도, 글자마다 그림자만 남기는 채움 글자(color:transparent + text-shadow)도.
   글자를 흐리면 줄마다 회색 막대가 되어 네모난 모자이크로 보였다(2026-10-03 사장 "모자이크 부분이 어색" →
   "모자이크가 딱 네모낳게 저렇게 티가 난다는 게 어색"). 해외 경제지의 유료 기사와 같은 방식이다.
   창은 열두 줄이다 — 두 줄은 또렷하고, 열 줄에 걸쳐 천천히 옅어진다(다섯째 줄 무렵 60% · 여덟째 줄 30% · 열두째 줄에 사라짐).
   옅은 꼬리가 길어야 글이 아래로 이어지는 것으로 읽힌다. 네 줄로 짧게 끊었을 때는 "분량이 없는 것 같잖아. 리포트가 그냥
   끝난 것 같기도 하고"(같은 날 사장). 범위는 줄 높이(28px · 휴대폰 27px)의 배수로 잰다.
   상자·유리 없이 가는 선 하나로 나눈다(인쇄된 리서치 리포트). */
.tz{max-width:880px;padding:0 0 88px}
.tz-peek{pointer-events:none;user-select:none;-webkit-user-select:none}
.tz-peek .sec{padding-bottom:0}
.tz-fade{max-height:336px;overflow:hidden;-webkit-mask-image:linear-gradient(to bottom,#000 0,#000 56px,rgba(0,0,0,.6) 126px,rgba(0,0,0,.3) 224px,transparent 336px);mask-image:linear-gradient(to bottom,#000 0,#000 56px,rgba(0,0,0,.6) 126px,rgba(0,0,0,.3) 224px,transparent 336px)}
.lockwrap{max-width:720px}
.lockwrap.pending{visibility:hidden}
.lock{border-top:2px solid var(--ink);padding:32px 0;margin:24px 0 0}
.lock h3{margin:0;font:700 22px/30px var(--font);letter-spacing:-.02em;word-break:keep-all;text-wrap:balance}
.lock-sub{margin:8px 0 0;font:400 14px/22px var(--font);color:var(--ink-72)}
.lock-rows{list-style:none;margin:18px 0 0;padding:0;border-top:1px solid var(--line)}
.lock-rows li{display:grid;grid-template-columns:34px 136px minmax(0,1fr);align-items:baseline;padding:11px 0;border-bottom:1px solid var(--hair);font:500 15px/22px var(--font);color:var(--ink)}
:root[lang="en"] .lock-rows li{grid-template-columns:34px 160px minmax(0,1fr)}
.lock-rows .n{font:600 13px/20px var(--font);color:var(--ink-62)}
.lock-rows .d{font:400 14px/22px var(--font);color:var(--ink-62);word-break:keep-all;overflow-wrap:anywhere}
.lock-rows .hd{display:flex;flex-direction:column;gap:4px;color:var(--ink-72)}
.lock-cta{display:flex;flex-wrap:wrap;gap:10px;margin-top:22px}
.lock-note{margin:14px 0 0;font:400 12px/18px var(--font);color:var(--ink-62)}
.lock-err{display:none;margin:12px 0 0;font:400 13px/20px var(--font);color:var(--up)} .lock-err.show{display:block}
/* 목차의 자물쇠 — 잠긴 절 */
.toc a .lk{width:11px;height:11px;flex:none;margin-left:auto;align-self:center;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;opacity:.55}
.chips a .lk{display:inline-block;width:11px;height:11px;vertical-align:-1px;margin-left:5px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;opacity:.55}
.pending p a{text-decoration:underline;text-underline-offset:3px;text-decoration-color:var(--line)} .pending p a:hover{text-decoration-color:var(--ink)}
@media (max-width:820px){.lock-rows li,:root[lang="en"] .lock-rows li{grid-template-columns:34px minmax(0,1fr)} .lock-rows .d{grid-column:2;margin-top:3px;font-size:13px;line-height:20px} .lock-rows .hd{gap:2px}
 .tz{padding-bottom:64px} .tz-fade{max-height:324px;-webkit-mask-image:linear-gradient(to bottom,#000 0,#000 54px,rgba(0,0,0,.6) 122px,rgba(0,0,0,.3) 216px,transparent 324px);mask-image:linear-gradient(to bottom,#000 0,#000 54px,rgba(0,0,0,.6) 122px,rgba(0,0,0,.3) 216px,transparent 324px)}}'''

# 실사이트 옛 주소 — stock.html?ticker=005930 은 검색 · 공유 · 즐겨찾기로 퍼져 있다. 종목마다 미리 만든 페이지(/stock/005930.html ·
# scripts/build_stock_static.py)로 넘긴다. GitHub Pages 는 서버 쪽 이동(301)을 못 해서 머리 맨 앞의 스크립트로 넘긴다 — 번역 · 통계
# 스크립트보다 먼저(통계가 옛 주소로 한 번 더 세지 않게 KOS_LEAVING 을 단다). 나머지 쿼리(utm 등)와 #절은 그대로 실어 간다.
# 넘기는 것은 페이지가 있는 종목뿐이다(목록 stock/assets/pages.js — 종목 페이지 생성기가 같이 쓴다). 없는 종목코드 · 모양이 아닌 값은
# 넘기지 않고 이 껍데기가 '종목을 찾을 수 없습니다'를 그린다 — 옛 화면과 같은 안내(영어 화면 포함)다. 목록을 못 받으면 넘긴다.
# 넘기기 전에 원래 출처(document.referrer — 검색 결과 등)를 kos-fwd-ref 에 남긴다. 넘어간 페이지의 출처 자리는 이 껍데기가 차지하므로,
# 남기지 않으면 검색 유입이 '직접 · 내부'로 잡힌다(analytics.js 가 읽는다 · 독립 검토 2026-10-03).
FWD_JS = '''<script src="/stock/assets/pages.js"></script>
<script>(function(){try{var q=location.search,m=q.match(/[?&]ticker=([^&#]*)/);if(!m)return;var t=decodeURIComponent(m[1]).replace(/[^0-9A-Za-z]/g,'').toUpperCase();if(!/^[0-9A-Z]{6}$/.test(t))return;
var L=window.KOS_STOCK_PAGES;if(typeof L==='string'&&(','+L+',').indexOf(','+t+',')<0)return;
window.KOS_LEAVING=1;try{sessionStorage.setItem('kos-fwd-ref',document.referrer||'')}catch(e){}location.replace('/stock/'+t+'.html'+q.replace(/[?&]ticker=[^&#]*/,'').replace(/^&/,'?')+location.hash)}catch(e){}})();</script>'''

# 종목별 canonical 을 받자마자 맞춘다 — 뒤의 setSEO() 가 제목·설명·JSON-LD 를 마저 채운다.
CANON_JS = '''<script>(function(){try{var m=location.search.match(/[?&]ticker=([^&]+)/);if(!m)return;var t=decodeURIComponent(m[1]).replace(/[^0-9A-Za-z]/g,'');if(!t)return;
var u='https://kosai.kr/stock.html?ticker='+t;function set(sel,attr,val){var e=document.querySelector(sel);if(e)e.setAttribute(attr,val)}set('link[rel=canonical]','href',u);set('meta[property="og:url"]','content',u)}catch(e){}})();</script>'''

# ── 페이지 스크립트 ─────────────────────────────────────────────────────────
# stock_page.render() 와 같은 DOM 을 만든다. 좌표·비율·배수는 파이썬 '{:,.1f}' 규칙(정확히 반이면 짝수로 · pyf),
# 돈·주식 수는 실사이트 stock.html 의 포매터 그대로(딱 반이면 올림 · fwon·mcap·amt·shN)다.
PAGE_JS = r'''/* ===== 종목 페이지 — 데이터로 그린다 (stock_page.render 와 같은 DOM) ===== */
(function(){
'use strict';
__CONST__
var LIVE=(window.KOS_LIVE_DATA&&KOS_LIVE_DATA.stocks)||[];
var DATA_DATE=String((window.KOS_LIVE_DATA&&KOS_LIVE_DATA.dataDate)||'');
var REPORTS=(window.KOS_REPORTS&&KOS_REPORTS.reports)||{};
var VALS=(window.KOS_VALUATION&&KOS_VALUATION.stocks)||{};
/* 종목 페이지의 대표 주소 — 실사이트는 종목마다 미리 만든 페이지(stock/005930.html · scripts/build_stock_static.py)다.
   옛 주소(stock.html?ticker=)는 그리로 넘긴다. 없는 종목코드만 옛 주소 그대로 둔다. */
function stockUrl(t){ return 'https://kosai.kr/stock/'+encodeURIComponent(t)+'.html'; }
function stockUrlEn(t){ return 'https://kosai.kr/en/stock/'+encodeURIComponent(t)+'.html'; }   /* 영어 페이지(검색 · 인공지능 로봇이 읽는 영어판) */
/* 미리 그린 글의 지문 — 노드로 미리 그린 글(scripts/prerender_stock.mjs)과 브라우저가 그린 글이 같은지 견준다(FNV-1a 32비트) */
window.kosHash=function(s){ var x=0x811c9dc5; for(var k=0;k<s.length;k++){ x^=s.charCodeAt(k); x=Math.imul(x,0x01000193); } return ('0000000'+(x>>>0).toString(16)).slice(-8); };
/* 영어 화면(staging/i18n.js) — 리포트 본문은 자료의 영어 쪽(pk), 라벨은 아래 T, 나머지 한국어 문구는 사전이 바꾼다. */
var I18=window.KOSi18n; function EN(){ return !!(I18&&I18.lang==='en'); }
var T_EN={ watch:'Add to Watchlist', watched:'In Watchlist', peers:'Other reports in this industry', peersMore:'View industry analysis',/*@paid*/
  lockTitle:'The full report is available to members', lockSub:'Membership ₩__PRICE__ a month', lockSubN:'{s} sections, about {m} min read, Membership ₩__PRICE__ a month',
  cta:'See membership', ctaLogin:'Sign in to keep reading', ctaOpen:'Continue reading', loading:'Loading…',
  note:'Already a member? Please sign in.',
  burstT:'You opened too many reports in a short time, so viewing is paused for a while.', burstS:'Please try again shortly.',
  errNone:'The members-only sections for this stock are not ready yet.', errFail:'Could not load. Please try again shortly.'/*@/paid*/ };
var T={ watch:'관심종목 추가', watched:'관심종목 추가됨', peers:'같은 업종의 다른 리포트', peersMore:'업종 분석 보기',/*@paid*/
  lockTitle:'리포트 전체는 구독 회원에게 제공됩니다', lockSub:'멤버십 월 __PRICE__원', lockSubN:'{s}개 항목, 약 {m}분 분량, 멤버십 월 __PRICE__원',
  cta:'멤버십 보기', ctaLogin:'로그인하고 이어 보기', ctaOpen:'이어서 읽기', loading:'불러오는 중…',
  note:'이미 구독 중이시라면 로그인하여 주시기 바랍니다.',
  burstT:'짧은 시간에 리포트를 너무 많이 열어 열람이 잠시 제한되었습니다.', burstS:'잠시 후 다시 이용하여 주시기 바랍니다.',
  errNone:'이 종목은 유료 구간이 아직 준비되지 않았습니다.', errFail:'불러오지 못했습니다. 잠시 후 다시 시도하여 주시기 바랍니다.'/*@/paid*/ };
/* 리포트 열람 방법 변경(2026-12-03 시행) — 시행 전 실사이트에서만 실적 분석 앞에 안내 한 줄을 둔다(comp_common.ACCESS_NOTICE · page_js 가 채운다) */
/* 리포트 열람 방법 변경(실사이트 · 2026-12-03 0시 시행) — GATE 면 실적 분석 ~ 종합 의견을 로그인한 회원에게만 그린다. 시행 시각(GATE_AT)이
   지나면 브라우저 · 미리 그리기가 같은 시계로 스스로 켜고, 시행 전 안내 한 줄(ACCESS_NOTE)을 걷는다. 스테이징은 false · null · '' 다. */
var GATE=__ACCESS_GATE__, GATE_AT=__ACCESS_GATE_AT__;
if(!GATE&&GATE_AT!=null&&Date.now()>=GATE_AT) GATE=true;
var ACCESS_NOTE=GATE?'':__ACCESS_NOTE__;
var LOCK_SVG='<svg class="lk" viewBox="0 0 24 24" aria-hidden="true"><rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/></svg>';
function qp(n){ return new URLSearchParams(location.search).get(n); }

/* 미리 만든 페이지는 종목코드(data-tk)와 미리 그린 글의 지문(data-pre)을 본문 자리에 달고 온다. 옛 껍데기(stock.html)는 ?ticker= 로 받는다. */
var PG=document.getElementById('page'), PRE=PG&&PG.getAttribute('data-pre');
var PRE_TIER=PG&&PG.getAttribute('data-pre-tier'), PRE_KNOWN=!!(PG&&PG.getAttribute('data-pre-known')==='1');   /* 미리 그릴 때의 리포트 형식 · 시세 유무 */
/* 미리 그린 글의 말 — 영어 페이지(/en/stock/)는 'en'(번역까지 마친 글), 한국어 페이지는 없음(한국어). 그 페이지의 대표 주소도 이것으로 정한다 */
var PRE_LANG=(PG&&PG.getAttribute('data-pre-lang'))||'ko';
function preOk(){ return !!PRE&&(EN()?PRE_LANG==='en':PRE_LANG!=='en'); }   /* 미리 그린 글이 지금 보이는 말과 같은가 — 같을 때만 그대로 둔다 */
/* 영어 페이지인데 번역 엔진(i18n.js)을 못 받았으면(검색 로봇이 렌더링하다 파일 하나를 건너뛴 경우 등) 미리 그린 영어 글을 그대로 둔다 —
   다시 그리면 라벨이 한국어로 남은 글로 덮인다 */
function keepEn(){ return PRE_LANG==='en'&&!EN(); }
if(EN()||PRE_LANG==='en') T=T_EN;
var TK=String((PG&&PG.getAttribute('data-tk'))||qp('ticker')||'').replace(/[^0-9A-Za-z]/g,'');
if(!TK){ var ks=Object.keys(REPORTS); TK=ks[0]||(LIVE[0]&&LIVE[0].ticker)||'005930'; }
var STOCK=null,i; for(i=0;i<LIVE.length;i++){ if(LIVE[i].ticker===TK){ STOCK=LIVE[i]; break; } }
var REP=null, TIER='none', KNOWN=!!STOCK, LOADED=false, _gated=null;

/* ── 글자·숫자 (stock_page.py 의 esc·fwon·fmcap·famt·fshares·pct·fdate·pk 와 같은 결과) ── */
function esc(x){ return String(x==null?'':x).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;'); }
/* 파이썬 '{:,.Nf}' 와 같은 글자. 정확히 반인 값(12.25)은 파이썬처럼 짝수로 붙인다 — toFixed 는 올려 버린다(12.3). */
function pyf(v,f,grp){
  v=+v; var a=Math.abs(v), s=a.toFixed(25), tail=s.slice(s.indexOf('.')+1+f), out;
  if(/^50*$/.test(tail)){ var p=Math.pow(10,f), lo=Math.floor(a*p); if(lo%2)lo+=1; out=(lo/p).toFixed(f); }
  else out=a.toFixed(f);
  if(grp){ var q=out.split('.'); q[0]=q[0].replace(/\B(?=(\d{3})+(?!\d))/g,','); out=q.join('.'); }
  return (v<0?'-':'')+out;
}
function pyround(x,n){ return Number(pyf(x,n)); }   /* 파이썬 round(x, n) */
/* 돈·주식 수 — 실사이트 stock.html 의 fwon·mcap·amt·shN(한국어 쪽) 그대로다. 빈 값만 '—'. 값마다 조·억·만을 붙인다:
   '조원' 하나로 고정했더니 작은 회사는 표·차트가 0.0, 시가총액이 0.4조원, 주식 수가 0.3억주로 나왔다(2026-09-26).
   반올림도 실사이트처럼 toFixed·Math.round(딱 반이면 올림)다. 셋이 같은지 staging/tests/same-units.test.mjs 가 본다. */
function fwon(v){ if(v==null)return '—'; v=+v; var sg=v<0?'-':''; var a=Math.abs(v);
  if(a>=1e12)return sg+(a/1e12).toFixed(1)+'조'; if(a>=1e8)return sg+Math.round(a/1e8).toLocaleString('en-US')+'억'; return sg+Math.round(a).toLocaleString('en-US')+'원'; }
/* 차트 값 라벨 — 1억 이상은 fwon 그대로, 1억 미만은 만 단위('6,245만' · 2026-11-26 사장 결정 — '62,447,000원'이 좁은 칸에서 옆 막대에
   닿아 차트 위쪽까지 떠올랐다). 1만 미만은 원 그대로. 표는 fwon(원 단위까지). stock_page.cwon 과 같다 */
function cwon(v){ if(v==null)return '—'; v=+v; var a=Math.abs(v), m=Math.round(a/1e4);
  if(a>=1e8||a<1e4)return fwon(v); return (v<0?'-':'')+(m>=1e4?'1억':m.toLocaleString('en-US')+'만'); }
function mcap(v){ if(v==null)return '—'; v=+v;
  if(v>=1){ var n=v.toLocaleString('en-US',{maximumFractionDigits:1}); return n+'조원'; }
  return Math.round(v*10000).toLocaleString('ko-KR')+'억원'; }
function amt(v){ if(v==null)return '—'; v=+v;
  if(v>=1e12)return (v/1e12).toFixed(1)+'조원'; if(v>=1e8)return Math.round(v/1e8).toLocaleString('en-US')+'억원'; return Math.round(v).toLocaleString('en-US')+'원'; }
function shN(v){ if(v==null)return '—'; v=+v;
  if(v>=1e8)return (v/1e8).toFixed(1)+'억주'; if(v>=1e4)return Math.round(v/1e4).toLocaleString('en-US')+'만주'; return v.toLocaleString('en-US')+'주'; }
function pct(v,signed){ if(v==null)return '—'; var s=(signed?(v<0?'':'+')+pyf(v,2):pyf(v,1))+'%'; return s.replace(/-/g,'−'); }
function fdate(d){ d=String(d==null?'':d); return /^\d{8}$/.test(d)?d.slice(0,4)+'-'+d.slice(4,6)+'-'+d.slice(6):d; }
function pk(o){ if(o==null)return ''; if(typeof o==='object')return (EN()&&o.en)||o.ko||o.en||''; return o||''; }
function pad(x){ return x<10?'0'+x:''+x; }

/* ── 문단 — 실사이트 stock.html 의 것을 그대로(빌드할 때 떼어 온다). 손으로 고치지 말 것 ── */
__LIVE_FUNCS__
function prose(o){ var t=pk(o); var out=[]; String(t).split(/\n\n+/).forEach(function(p){ chunkPara(p.trim()).forEach(function(c){ if(c)out.push(c); }); }); return '<div class="prose">'+out.map(function(p){return '<p>'+esc(p)+'</p>';}).join('')+'</div>'; }
function factors(arr,cls){ return (arr||[]).map(function(f){return '<article class="fc '+cls+'"><h4><i class="dot"></i>'+esc(pk(f.title))+'</h4>'+ps(pk(f.body))+'</article>';}).join(''); }
function risksH(arr){ return '<div class="rks">'+(arr||[]).map(function(r){return '<div class="rk"><div class="rk-c">'+esc(pk(r.cat))+'</div><div class="rk-b">'+ps(pk(r.body))+'</div></div>';}).join('')+'</div>'; }
function cpsH(arr){ return '<ol class="cps">'+(arr||[]).map(function(c){return '<li><span class="when">'+esc(pk(c.when))+'</span><p>'+esc(pk(c.what))+'</p></li>';}).join('')+'</ol>'; }
function verdictH(){ return '<div class="prose verdict wrapup">'+ps(REP.verdict?pk(REP.verdict.body):'')+'</div>'; }
function kpH(){ return '<ol class="kp">'+(REP.keypoints||[]).map(function(k,i){return '<li><span class="n">'+(i+1)+'</span><p>'+esc(pk(k))+'</p></li>';}).join('')+'</ol>'; }
function abstractH(){ return '<div class="abstract"><h3 class="ab-title">'+esc(pk(REP.title))+'</h3><p class="ab-lead">'+esc(pk(REP.lead))+'</p>'+kpH()+'</div>'; }
function host(u){ return String(u).replace(/^https?:\/\//,'').split('/')[0].replace(/^www\./,''); }
function sourcesH(rep){
  var srcs=((rep&&rep.sources)||[]).filter(function(s){ return typeof s==='string'; });
  var li=PRIMARY_SRC.map(function(s){ return '<li><a href="'+esc(s[1])+'" target="_blank" rel="noopener">'+esc(s[0])+'</a></li>'; }).join('');
  if(!srcs.length) return '<ol class="srcs">'+li+'</ol>';
  var more=srcs.map(function(u){ return '<li><a href="'+esc(u)+'" target="_blank" rel="noopener nofollow">'+esc(host(u))+'</a></li>'; }).join('');
  return '<ol class="srcs">'+li+'</ol><details class="srcmore"><summary>기사·자료 '+srcs.length+'건 더 보기</summary><ol class="srcs">'+more+'</ol></details>';
}
/* 절 — 본문은 <section>(목차 따라가기가 본다), 흐린 미리보기 안은 <div>(같은 옷 · 따라가기는 건너뜀) */
function secH(i,title,inner,wide,quiet,tag){ tag=tag||'section'; var n=pad(i); return '<'+tag+' class="sec'+(wide?' wide':'')+'" id="s'+n+'"><div class="sec-h'+(quiet?' sec-h-quiet':'')+'"><span class="num">'+n+'</span><h2>'+esc(title)+'</h2></div>'+inner+'</'+tag+'>'; }

/* ── 차트 (stock_page.bar_chart 과 같은 좌표·표기) ── */
function barChart(groups){
  var w=520,h=220,padL=8,padR=8,top=28,bottom=28,n=groups.length; if(!n) return '';
  var vals=[]; groups.forEach(function(g){ [g[1],g[2]].forEach(function(v){ if(v!=null) vals.push(v); }); });
  var mx=Math.max.apply(null,[0].concat(vals)), mn=Math.min.apply(null,[0].concat(vals)); if(mx===mn) mx=1;
  var extra=mn<0?20:0, H=h+extra, plotH=h-top-bottom, rng=mx-mn, y0=top+plotH*mx/rng;
  var gw=(w-padL-padR)/n, bw=Math.min(22,gw*0.24), gap=6;
  var svg='<svg viewBox="0 0 '+w+' '+H+'" preserveAspectRatio="none" aria-hidden="true">'
    +'<line x1="'+padL+'" y1="'+pyf(y0,1)+'" x2="'+(w-padR)+'" y2="'+pyf(y0,1)+'" class="ch-base" vector-effect="non-scaling-stroke"/>';
  var labs='';
  groups.forEach(function(g,i){
    var cx=padL+gw*i+gw/2, marks=[];
    [[g[1],'ch-rev'],[g[2],'ch-op']].forEach(function(b,j){
      var val=b[0]; if(val==null) return;
      var x=(j===0)?cx-bw-gap/2:cx+gap/2, bh=plotH*Math.abs(val)/rng;
      if(val){ bh=Math.max(1.5,bh); var y=val>0?y0-bh:y0;
        svg+='<rect class="'+b[1]+'" x="'+pyf(x,1)+'" y="'+pyf(y,1)+'" width="'+pyf(bw,1)+'" height="'+pyf(bh,1)+'"/>'; }
      var up=val>=0, lft=(j===1&&up);   /* 영업이익 흑자 라벨은 막대 왼쪽 끝에서 오른쪽으로 — 옆 매출 막대를 덮지 않게 */
      marks.push([lft?x:x+bw/2, up?(y0-bh-5):(y0+bh+5), up, cwon(val), lft]);
    });
    if(marks.length===2 && marks[0][2]===marks[1][2] && Math.abs(marks[0][1]-marks[1][1])<14){
      var a=marks[0], c=marks[1];
      if(a[2]){ var hi=a[1]<=c[1]?a:c, lo=hi===a?c:a; hi[1]=lo[1]-14; }
      else { var deep=a[1]>=c[1]?a:c, sh=deep===a?c:a; deep[1]=sh[1]+14; }
    }
    marks.forEach(function(m){ labs+='<span class="ch-val'+(m[2]?'':' dn')+(m[4]?' l':'')+'" style="left:'+pyf(m[0]/w*100,2)+'%;top:'+pyf(m[1],1)+'px">'+m[3]+'</span>'; });
    labs+='<span class="ch-lab" style="left:'+pyf(cx/w*100,2)+'%;top:'+(H-20)+'px">'+esc(g[0])+'</span>';
  });
  return '<div class="ch" role="img" aria-label="매출·영업이익 막대그래프" style="height:'+H+'px">'+svg+'</svg>'+labs+'</div>';
}

/* ── 히어로 · 지표 (stock_page.render · _stats) ── */
function heroH(st){
  var name=st.name||TK, price=st.price, chg=st.change||0;
  var cls=chg>0?'up':(chg<0?'down':'flat'), arrow=chg>0?'▲':(chg<0?'▼':'');
  var ph=(price!=null)
    ?'<span class="p">'+pyf(price,0,true)+'원</span><span class="c '+cls+'">'+arrow+' '+pct(Math.abs(chg),true).replace(/^\+/,'')+'</span><span class="d">'+fdate(DATA_DATE)+' 장마감</span>'
    :(st.ipo&&st.ipo.list_date)?'<span class="d">'+ipoLine(st.ipo)+'</span>'
    :'<span class="d">시세 없음</span>';
  if(EN()&&I18&&I18.name) name=I18.name(st)||name;   /* 영어 화면은 영문명(자료의 name_en 을 다듬은 것) — 상장 폐지로 시세 자료에 없는 종목도 리포트의 영문명으로 */
  return '<div><div class="eyebrow"><b>'+esc(st.market||'')+'</b><span>'+esc(st.sector||'')+'</span><span>'+TK+'</span></div><h1 class="name">'+esc(name)+'</h1><div class="price">'+ph+'</div>'
    +'<div class="actions"><button type="button" class="btn btn-ink ico" id="watchBtn" aria-pressed="false"><svg class="wb-add" viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg><svg class="wb-on" viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg><span id="watchTxt">'+T.watch+'</span></button></div></div>';
}
/* 상장 전에 게시한 신규 상장 종목(리포트의 ipo · scripts/ipo_reports.py · 2026-11-18) — 시세 자료에 오르기 전에는 시세 대신 공모가 · 상장일 */
function ipoLine(o){ return (o.offer_price?'공모가 '+pyf(o.offer_price,0,true)+'원 · ':'')+'상장일 '+fdate(o.list_date); }
function statsH(st){
  var price=st.price, per,pbr,eps,div,dps,win,note;
  if(TIER==='v2'){ var val=(REP.quant&&REP.quant.valuation)||{}; per=val.per; pbr=val.pbr; eps=val.eps; div=val.div; dps=val.dps; win=val.ttm_window; }
  else{
    var v=VALS[st.ticker]||{}, bps=v.bps; eps=v.eps; dps=v.dps;
    per=(eps&&eps>0&&price)?pyround(price/eps,1):null;
    pbr=(bps&&bps>0&&price)?pyround(price/bps,2):null;
    div=(dps!=null&&price)?pyround(dps/price*100,2):null; win=null;
  }
  function f(x,fn){ return x==null?'—':fn(x); }
  var rows=[
    ['시가총액', mcap(st.mcap)],
    ['거래대금', amt(st.trading_value)],
    ['거래량', shN(st.volume)],
    ['상장주식수', shN(st.shares)],
    ['PER', f(per,function(x){ return pyf(x,1)+'배'; })],
    ['PBR', f(pbr,function(x){ return pyf(x,1)+'배'; })],
    ['EPS', f(eps,function(x){ return pyf(x,0,true)+'원'; })],
    ['배당수익률', f(div,function(x){ return pyf(x,2)+'%'; })]];
  var html=rows.map(function(r){ return '<div class="st"><div class="st-k">'+esc(r[0])+'</div><div class="st-v">'+esc(r[1])+'</div></div>'; }).join('');
  /* 산출 기간(ttm_window)이 빈 리포트(6편)는 괄호를 쓰지 않는다 — '최근 4개 분기() 기준'으로 빈 괄호가 보였다 */
  if(TIER==='v2') note='PER·EPS·PBR·BPS는 최근 4개 분기'+(win?'('+esc(win)+')':'')+' 기준 자체 산출'+(dps!=null?' · 배당수익률은 주당 '+pyf(dps,0,true)+'원 기준':'');
  else note='PER·PBR·배당수익률은 최근 확정 실적(EPS·BPS·주당배당금)과 현재 주가로 산출';
  return {html:html, note:note};
}

/* ── 본문 v2 — 13개 절. 앞 셋과 참고 출처는 무료, 04~12 는 회원 전용 구간(scripts/report_store.py 의 GATED_KEYS — 공개 파일에 없다 · 2026-12-03) ── */
function v2Parts(){
  var q=REP.quant||{}, val=q.valuation||{};
  var annual=(q.annual||[]).slice().sort(function(a,b){ return a.year-b.year; }), quarterly=q.quarterly||[];
  var qChart=barChart(quarterly.map(function(x){ return [String(x.q).slice(2,4)+'Q'+String(x.q).slice(-1), x.rev, x.op]; }));
  /* 결산월이 12월이 아닌 회사(q.fy_end_month)는 연도에 결산월을 붙인다 — 3월 결산의 2026 = 2025년 4월~2026년 3월('2026.03' · 네이버와 같은 꼴) */
  var fm=q.fy_end_month, ylab=function(y){ return (fm&&fm!==12)?y+'.'+(fm<10?'0':'')+fm:String(y); };
  var aChart=barChart(annual.map(function(a){ return [ylab(a.year), a.rev, a.op]; }));
  var annRows=annual.map(function(a){ return '<tr><th scope="row">'+ylab(a.year)+'</th><td>'+fwon(a.rev)+'</td><td>'+fwon(a.op)+'</td><td>'+fwon(a.np_owner)+'</td><td>'+pct(a.opm)+'</td><td>'+pct(a.roe)+'</td><td>'+pct(a.debt_ratio)+'</td></tr>'; }).join('');
  var qtrRows=quarterly.map(function(x){ return '<tr><th scope="row">'+esc(x.q)+'</th><td>'+fwon(x.rev)+'</td><td>'+fwon(x.op)+'</td><td>'+((x.rev&&x.op!=null)?pct(x.op/x.rev*100):'—')+'</td></tr>'; }).join('');
  var lg='<div class="lg"><i class="l-rev"></i>매출액<i class="l-op"></i>영업이익</div>';
  var fin='<div class="tiles"><figure class="tile"><figcaption>분기 매출 · 영업이익</figcaption>'+qChart+lg+'</figure><figure class="tile"><figcaption>연간 매출 · 영업이익</figcaption>'+aChart+lg+'</figure></div>'
    +'<div class="tbl-wrap"><table class="tbl"><caption><div class="cap"><span>분기 실적 · 최근 '+quarterly.length+'분기</span></div></caption><thead><tr><th>분기</th><th>매출액</th><th>영업이익</th><th>영업이익률</th></tr></thead><tbody>'+qtrRows+'</tbody></table></div>'
    +'<div class="tbl-wrap"><table class="tbl"><caption><div class="cap"><span>연간 실적</span></div></caption><thead><tr><th>연도</th><th>매출액</th><th>영업이익</th><th>지배주주 순이익</th><th>영업이익률</th><th>ROE</th><th>부채비율</th></tr></thead><tbody>'+annRows+'</tbody></table></div>'
    +'<p class="note">연결 기준(자회사 실적을 합친 재무제표) · DART 공시 확정치 · 순이익은 지배주주 기준 · 데이터 '+esc(q.asOf)+'</p>';
  function vv(key,fn){ var x=val[key]; return x==null?'—':fn(x); }
  var mul=function(x){ return pyf(x,1)+'배'; }, won=function(x){ return pyf(x,0,true)+'원'; };
  var vstrip='<div class="vstrip"><div class="st"><div class="st-k">PER</div><div class="st-v">'+vv('per',mul)+'</div></div><div class="st"><div class="st-k">PBR</div><div class="st-v">'+vv('pbr',mul)+'</div></div><div class="st"><div class="st-k">ROE</div><div class="st-v">'+vv('roe_ttm',function(x){ return pyf(x,1)+'%'; })+'</div></div><div class="st"><div class="st-k">EPS</div><div class="st-v">'+vv('eps',won)+'</div></div><div class="st"><div class="st-k">BPS</div><div class="st-v">'+vv('bps',won)+'</div></div><div class="st"><div class="st-k">주당배당금</div><div class="st-v">'+vv('dps',won)+'</div></div></div>';
  var vnote='<p class="note">'+esc(val.basis)+' · 기준 '+esc(q.asOf)+'</p>';
  return {
    free:[[1,'리포트 개요',abstractH(),false,true],[2,'사업 구조',prose(REP.business),false,false],[3,'실적 추이',fin,true,false]],
    paid:[[4,'실적 분석',prose(REP.earnings),false,false],[5,'산업 분석',prose(REP.industry),false,false],[6,'전망',prose(REP.outlook),false,false],
          [7,'밸류에이션',vstrip+prose(REP.valuation_comment)+vnote,true,false],[8,'강세 요인','<div class="fcs">'+factors(REP.bull,'bull')+'</div>',false,false],
          [9,'약세 요인','<div class="fcs">'+factors(REP.bear,'bear')+'</div>',false,false],[10,'리스크 요인',risksH(REP.risks),true,false],
          [11,'다음 체크포인트',cpsH(REP.checkpoints),false,false],[12,'종합 의견',verdictH(),false,false]],
    tail:[[13,'참고 출처',sourcesH(REP),false,false]],
    vstrip:vstrip, vnote:vnote
  };
}
function bodyV2(){
  /* wait — 로그인 회원인데 회원 전용 구간이 아직 없다(공개 파일에 없다 · 서버에서 받는 중이거나 받지 못함). 미리보기와 안내 카드를 둔다 */
  var P=v2Parts(), locked=paywalled(), wait=!locked&&needGated();
  var sec=function(s){ return secH(s[0],s[1],s[2],s[3],s[4]); };
  var html=P.free.map(sec).join('');
  if(locked) html+=lockBlock(teaserPane(P));
  else if(wait) html+=waitBlock(teaserPane(P));
  else html+=ACCESS_NOTE+P.paid.map(sec).join('');
  html+=P.tail.map(sec).join('');
  if(wait) setTimeout(getGated,0);
  return {titles:SECTIONS_V2, html:html, gate:locked, locked:(locked||wait)?P.paid.map(function(s){ return s[0]-1; }):[]};
}
/* 옛 형식(v1) — 재무 수치·체크포인트가 없다. 있는 절만 그린다(stock_page._body_v1). 잠그지 않는다. */
function bodyV1(){
  var items=[['리포트 개요',abstractH(),false,true],['사업 구조',prose(pk(REP.business)||pk(REP.desc)),false,false]];
  if(pk(REP.recent)) items.push(['최근 동향',prose(REP.recent),false,false]);
  items.push(['전망',prose(REP.outlook),false,false],['강세 요인','<div class="fcs">'+factors(REP.bull,'bull')+'</div>',false,false],
    ['약세 요인','<div class="fcs">'+factors(REP.bear,'bear')+'</div>',false,false],['리스크 요인',risksH(REP.risks),true,false],
    ['종합 의견',verdictH(),false,false],['참고 출처',sourcesH(REP),false,false]);
  return {titles:items.map(function(t){ return t[0]; }), html:items.map(function(it,i){ return secH(i+1,it[0],it[1],it[2],it[3]); }).join(''), locked:[]};
}

/*@paid*//* ── 유료 구간 잠금 ─────────────────────────────────────────
   정적 파일에는 무료 구간만 담기고 hasPaid:true 가 붙는다. 유료 구간은 서버(Firestore)에만 있고
   KOSPaywall.fetchPaid 가 받아온다. 전환 전 데이터에는 hasPaid 가 없어 실사이트에서는 그대로 다 보인다.
   스테이징은 기본이 잠금(FORCE_LOCK) — ?paywall=0 으로 끈다. */
var PAID=null, _lockOff=null, _lockWait=false, FORCE_LOCK=(qp('paywall')!=='0');
function paywalled(){ return TIER==='v2' && !PAID && (FORCE_LOCK || (REP&&REP.hasPaid===true)); }
function needGated(){ return false; } function waitBlock(){ return ''; } function getGated(){}   /* 구독 잠금이 받는다(wireLock · fetchPaid) */
function nextParam(){ var page=location.pathname.split('/').pop()||'stock.html'; return encodeURIComponent(page+(location.search||'')); }/*@/paid*/

/* 미리보기 — 잠긴 첫 절의 제목과 앞 문단들만 실제 글로 보여 준다(.tz-fade 가 열두 줄에서 자르고 옅어지게 한다).
   서버가 내려 줄 것은 teaser(절마다 문단 · 항목의 글자 수 — 잠금 카드의 읽는 시간)와 첫 절의 앞부분(lead · 세 문단 예산만큼)뿐이다.
   나머지 본문은 내려보내지 않는다. 흐린 채움 글자는 쓰지 않는다 — 줄마다 회색 막대가 되어 네모난 모자이크로 보였다
   (2026-10-03 사장 "모자이크가 딱 네모낳게 저렇게 티가 난다는 게 어색"). */
var TZ_KEYS=['earnings','industry','outlook','valuation_comment','bull','bear','risks','checkpoints','verdict'];
var TZ_NUM={earnings:4,industry:5,outlook:6,valuation_comment:7,bull:8,bear:9,risks:10,checkpoints:11,verdict:12};
var TZ_PROSE=['earnings','industry','outlook','valuation_comment'];
function tzLens(v){ return v==null ? [] : (v.length===undefined ? [v] : v); }
function tzSum(v){ var t=0; tzLens(v).forEach(function(L){ t+=L; }); return t; }
/* 잠긴 절 하나의 글자 수 — 문단 길이(산문 · 종합 의견)와 항목의 머리 + 본문 길이(요인 · 리스크 · 일정)를 더한다 */
function tzChars(t){
  var n=0; if(!t) return 0;
  (t.paras||[]).forEach(function(L){ n+=L; });
  (t.items||[]).forEach(function(it){ n+=it[0]+tzSum(it[1]); });
  return n;
}
/* publish_paid.py 를 아직 안 돌린 동안에는 정적 파일에 본문이 그대로 있다. 그때도 잠금 카드의 읽는 시간을 셀 수 있게
   같은 뼈대(문단별 글자 수)를 여기서 만든다. 서버가 teaser 를 주기 시작하면 쓰이지 않는다. */
function deriveTeaser(){
  function paras(o){ var t=pk(o); if(!t) return []; var out=[]; String(t).split(/\n\n+/).forEach(function(b){ chunkPara(b.trim()).forEach(function(c){ if(c) out.push(c.length); }); }); return out; }
  function items(arr,a,b,split){ return (arr||[]).map(function(x){ return [pk(x[a]).length, split?paras(x[b]):pk(x[b]).length]; }); }
  /* 항목의 머리 글(강세 · 약세 요인 제목, 리스크 분류) — 잠금 카드 목록에 보인다(2026-12-04 사장 2안 · report_store.py _heads 와 같다) */
  function heads(arr,a){ return (arr||[]).map(function(x){ return String(pk(x&&typeof x==='object'?x[a]:null)); }); }
  var out=[];
  function add(k,t,v,hd){ if(v&&v.length){ var o={k:k,t:t,paras:(t==='prose'||t==='wrapup')?v:null,items:(t==='prose'||t==='wrapup')?null:v}; if(hd) o.heads=hd; out.push(o); } }
  add('earnings','prose',paras(REP.earnings));
  add('industry','prose',paras(REP.industry));
  add('outlook','prose',paras(REP.outlook));
  add('valuation_comment','prose',paras(REP.valuation_comment));
  add('bull','factors',items(REP.bull,'title','body',true),heads(REP.bull,'title'));
  add('bear','factors',items(REP.bear,'title','body',true),heads(REP.bear,'title'));
  add('risks','pairs',items(REP.risks,'cat','body',true),heads(REP.risks,'cat'));
  add('checkpoints','pairs',items(REP.checkpoints,'when','what'));
  add('verdict','wrapup',REP.verdict?paras(REP.verdict.body):[]);
  return out;
}
/* 미리보기에 보일 글 — 서버가 준 lead, 없으면 정적 파일에 남은 본문(publish_paid.py 전). 잠금을 풀었을 때와 같은 자르기
   (prose · chunkPara)의 첫 문단부터 세 문단 예산(PARA_KO · PARA_EN 의 세 배)이 찰 때까지 — 열두 줄 창이 끝까지 차서 글이 아래로
   이어지는 것으로 읽힌다(첫 문단이 '연간 흐름은 뚜렷하다.' 처럼 한 줄이어도). 본문에서 가져올 때는 절의 마지막 문단을 늘 남긴다 —
   실적 분석이 짧은 리포트(600자대 · 26편)가 미리보기에 통째로 실리지 않게. 산문 절만 — 요인 · 리스크 · 일정은 쓰지 않는다. */
function tzLead(key,t){
  if(t&&Array.isArray(t.lead)) return t.lead.slice();   /* 봉인한 리포트 — 공개 파일에 화면과 같은 자르기로 미리 잘라 둔 앞 문단(scripts/report_store.py teaser) */
  var own=!(t&&t.lead), txt=String(pk(own?(TZ_PROSE.indexOf(key)<0?'':REP[key]):t.lead));
  var all=[], out=[], n=0, budget=3*(/[가-힣]/.test(txt)?PARA_KO:PARA_EN);
  txt.split(/\n\n+/).forEach(function(b){ chunkPara(b.trim()).forEach(function(c){ if(c) all.push(c); }); });
  if(own && all.length>1) all.pop();
  for(var i=0;i<all.length && n<budget;i++){ out.push(all[i]); n+=all[i].length; }
  return out;
}
/* 잠긴 절 04~12 중 첫 절 하나만 그린다. 절 번호는 열렸을 때와 같아야 목차가 흔들리지 않는다. */
function teaserPane(P){
  var tz=REP.teaser; if(tz&&!Array.isArray(tz)) tz=tz[EN()?'en':'ko'];   /* 공개 파일의 teaser 는 말마다 따로다(글자 수가 말마다 다르다) */
  if(!tz||!tz.length) tz=deriveTeaser();
  var byKey={}; (tz||[]).forEach(function(t){ byKey[t.k]=t; });
  var h='', chars=0, rows=[];
  P.paid.forEach(function(s){
    var key=TZ_KEYS[s[0]-4], t=byKey[key], lead;
    chars+=tzChars(t); rows.push([s[0],s[1],key,t]);
    if(!h && (lead=tzLead(key,t)).length) h=secH(s[0],s[1],'<div class="tz-fade"><div class="prose">'+lead.map(function(c){ return '<p>'+esc(c)+'</p>'; }).join('')+'</div></div>',s[3],s[4],'div');
  });
  /* 미리보기 글이 없으면(서버가 lead 를 주지 않은 경우 등) 첫 절의 제목만 — 흐린 글자로 메우지 않는다 */
  if(!h && P.paid.length){ var f=P.paid[0]; h=secH(f[0],f[1],'',f[3],f[4],'div'); }
  /* 묵독 분당 500자 — 영어는 같은 글이 한국어의 2.1배 길이라(리포트 104편 중앙값 · 2026-11-26) 분당 1,070자로 센다(두 말의 분량이 같게) */
  return {html:h, secs:P.paid.length, rows:rows, mins:Math.max(1,Math.round(chars/(EN()?1070:500)))};
}
/* 잠금 카드의 항목 목록 — 절 번호와 이름을 한 줄에 하나씩 세로로(2026-12-04 사장 "항목을 세로로 나열하면 안되나?" · 가운뎃점 없이 —
   "아래아 좀 안 쓸 수 없나? ai 티 나"). 리포트 목차와 같은 번호다. 두 카드(실사이트 로그인 · 스테이징 구독)가 같이 쓴다.
   이름 옆에는 그 절이 다루는 것 — 강세 요인 · 약세 요인 · 리스크 요인은 이 리포트의 실제 제목과 분류(공개 파일 teaser 의 heads),
   다음 체크포인트는 일정 수, 나머지는 절마다 같은 설명 한 줄(2026-12-04 사장 "2안이 좋다 … 빨간색, 파란색 점들은 빼줘. 그냥 글로만").
   제목의 가운뎃점은 쉼표로 바꿔 보인다. 점 · 색 표시를 붙이지 말 것. */
var TZ_DESC={ko:{earnings:'실적 변동의 원인',industry:'시장 구조와 경쟁 환경',outlook:'향후 실적을 좌우할 변수',valuation_comment:'주요 투자지표의 해석',
                 bull:'실적과 사업에 우호적인 요인',bear:'이미 드러난 약점과 그 원인',risks:'앞으로 발생할 수 있는 위험',checkpoints:'다음에 확인할 공시와 일정',
                 verdict:'분석 내용의 종합 정리',cpN:'확인할 공시와 일정 {n}건',cpN1:'확인할 공시와 일정 1건'},
             en:{earnings:'What drove the results',industry:'Market structure and competition',outlook:'The variables that will shape results',valuation_comment:'Reading the key valuation metrics',
                 bull:'Factors working in favor of the business',bear:'Weaknesses already visible, and their causes',risks:'Risks that may emerge',checkpoints:'Filings and dates to watch next',
                 verdict:'A summary of the analysis',cpN:'{n} filings and dates to watch',cpN1:'1 filing or date to watch'}};
function lockDetail(key,t){
  var L=TZ_DESC[EN()?'en':'ko'], hd=((t&&t.heads)||[]).map(function(x){ return String(x||'').replace(/\s*[·ㆍ・]\s*/g,', ').trim(); }).filter(Boolean);
  if(hd.length) return '<span class="d hd">'+hd.map(function(x){ return '<span>'+esc(x)+'</span>'; }).join('')+'</span>';
  var n=key==='checkpoints'&&t&&t.items?t.items.length:0;
  if(n) return '<span class="d">'+esc(n===1?L.cpN1:L.cpN.replace('{n}',n))+'</span>';
  return L[key]?'<span class="d">'+esc(L[key])+'</span>':'';
}
function lockRows(tz){
  var rows=(tz&&tz.rows&&tz.rows.length)?tz.rows:[[4,'실적 분석'],[5,'산업 분석'],[6,'전망'],[7,'밸류에이션'],[10,'리스크 요인'],[12,'종합 의견']];
  return '<ol class="lock-rows">'+rows.map(function(r){
    return '<li><span class="n">'+pad(r[0])+'</span><span class="nm">'+esc(r[1])+'</span>'+lockDetail(r[2]||TZ_KEYS[r[0]-4],r[3])+'</li>';
  }).join('')+'</ol>';
}
/*@paid*//* 잠금 카드. 두 번째 단추는 스크립트가 못 떠도 죽지 않도록 링크로 두고, wireLock() 이 로그인·구독 상태에 맞는 동작을 얹는다. */
function lockBlock(tz){
  var sub=tz?T.lockSubN.replace('{s}',tz.secs).replace('{m}',tz.mins):T.lockSub;
  return '<div class="tz" id="tz">'+(tz&&tz.html?'<div class="tz-peek" aria-hidden="true">'+tz.html+'</div>':'')
    +'<div class="lockwrap"><div class="lock" id="lockCard">'
    +'<h3>'+esc(T.lockTitle)+'</h3><p class="lock-sub">'+esc(sub)+'</p>'
    +lockRows(tz)
    +'<div class="lock-cta"><a class="btn btn-ink" href="pricing.html">'+esc(T.cta)+'</a><a class="btn btn-soft" id="lockBtn" href="Login.html?next='+nextParam()+'">'+esc(T.ctaLogin)+'</a></div>'
    +'<p class="lock-note">'+esc(T.note)+'</p><div class="lock-err" id="lockErr"></div>'
    +'</div></div></div>';
}
/* 잠금 카드의 단추 — 로그인·구독 상태에 따라 문구와 동작이 달라진다. render() 마다 다시 건다. */
function wireLock(){
  var btn=document.getElementById('lockBtn'), err=document.getElementById('lockErr'), card=document.getElementById('lockCard');
  if(_lockOff){ _lockOff(); _lockOff=null; }   /* 이전 리스너부터 뗀다 — 잠금이 풀려 단추가 사라진 뒤에도 남으면 안 된다 */
  if(!btn) return;
  var P=window.KOSPaywall;
  /* 본문은 같은 도메인 JSON 하나로 그려지는데 paywall 모듈은 파이어베이스 묶음까지 받아야 뜬다 — 거의 늘 본문이 먼저다.
     모듈이 자리를 잡으면 알려 주니(kos-paywall-ready) 그때 다시 건다. 끝내 안 뜨면 링크 그대로(로그인 페이지). */
  if(!P){ if(!_lockWait){ _lockWait=true; document.addEventListener('kos-paywall-ready',function(){ _lockWait=false; wireLock(); },{once:true}); } return; }
  function show(msg){ err.textContent=msg; err.classList.add('show'); }
  var note=card&&card.querySelector('.lock-note'), wrapEl=card&&card.parentNode;
  /* 로그인·구독을 기억하면(P.peek — 모의 결제에만 있다) 확인이 끝날 때까지 카드를 자리만 잡고 숨긴다 */
  if(wrapEl&&P.peek&&P.ready&&P.ready.then){ var pv=P.peek(); if(pv&&pv.provisional&&pv.active){ wrapEl.classList.add('pending'); P.ready.then(function(){ wrapEl.classList.remove('pending'); }); } }
  _lockOff=P.onChange(function(st){
    if(!st.user){ btn.style.display=''; btn.textContent=T.ctaLogin; if(note) note.style.display=''; }          /* 비로그인 */
    else if(st.active){ btn.style.display=''; btn.textContent=T.ctaOpen; if(note) note.style.display='none'; } /* 구독 중 */
    else{ btn.style.display='none'; if(note) note.style.display='none'; }                                     /* 로그인 · 구독 없음 — 멤버십 보기 하나면 된다 */
    if(st.user&&st.active&&!PAID&&!btn.dataset.busy) open();   /* 구독이 확인되면 누르지 않아도 연다(결제 직후 돌아온 경우) */
  });
  async function open(ev){
    if(ev) ev.preventDefault();
    var st=P.state();
    if(!st.user){ location.href='Login.html?next='+nextParam(); return; }
    if(!st.active){ location.href='pricing.html'; return; }
    btn.dataset.busy='1'; btn.disabled=true; btn.textContent=T.loading;
    try{
      var r=await P.fetchPaid(TK);
      if(!r||!r.paid||!Object.keys(r.paid).length){ var e0=new Error('빈 응답'); e0.code='not-found'; throw e0; }   /* 빈 응답으로 풀면 텅 빈 절이 열린다 */
      PAID=r.paid;
      Object.keys(PAID).forEach(function(key){ REP[key]=PAID[key]; });
      render();
    }catch(e){
      btn.disabled=false; delete btn.dataset.busy; btn.textContent=T.ctaOpen;
      if(e.code==='resource-exhausted'){
        /* 자동 수집 제한(약관 제9조③ · 2026-11-24) — 짧은 시간에 새 종목을 너무 많이 연 구독자다. 하루 한도는 없다.
           카드 머리의 요금 안내와 '멤버십 보기'는 맞는 말이 아니다 — 제한 안내로 바꿔 달고, 잠시 뒤 다시 누를 수 있게
           '이어서 읽기'는 남긴다(창에서 빠지면 다시 열린다 · 오늘 이미 연 종목은 언제나 열린다). */
        var h3=card&&card.querySelector('h3'), sb=card&&card.querySelector('.lock-sub'), buy=card&&card.querySelector('.lock-cta .btn-ink');
        if(h3) h3.textContent=T.burstT;
        if(sb) sb.textContent=T.burstS;
        if(buy) buy.style.display='none';
      }
      else if(e.code==='not-found') show(T.errNone);
      else if(e.code==='unauthenticated') location.href='Login.html?next='+nextParam();
      else if(e.code==='permission-denied') location.href='pricing.html';
      else show(T.errFail);
    }
  }
  btn.addEventListener('click',open);
}/*@/paid*//*@live
/* 실사이트 — 유료 구간 잠금이 없다. 리포트 열람 방법 변경(GATE · 2026-12-03 시행)부터 실적 분석 ~ 종합 의견은 로그인한 회원에게만 그린다
   (무료 · CLAUDE.md '리포트 열람 방법 변경'). 로그인 여부는 auth-state.js 가 알린다(window.KOS_SIGNED · kos-auth 이벤트) — 알리기 전에는
   기억 값(kos-signed)으로 먼저 그린다. 잠근 절의 글은 페이지에 넣지 않는다 — 앞 문단 미리보기(teaserPane)와 로그인 카드만 둔다
   (글을 넣고 화면에서만 가리면 검색 엔진이 숨긴 글로 볼 소지가 있다). 카드의 영어는 여기 둔다(번역 사전을 거치지 않는다). */
var _lockOff=null;
var GATE_T={ko:{title:'이어지는 내용은 로그인\u00a0후 확인하실 수\u00a0있습니다', subN:'{s}개 항목, 약 {m}분 분량',
                join:'회원가입', login:'로그인',
                loading:'리포트 전체를 불러오고 있습니다', fail:'리포트를 불러오지 못했습니다', failSub:'잠시 후 다시 시도하여 주시기 바랍니다.',
                busy:'열람이 잠시 제한되었습니다', busySub:'짧은 시간에 리포트를 너무 많이 열어 열람이 잠시 제한되었습니다. 잠시 후 다시 이용하여 주시기 바랍니다.',
                retry:'다시 시도'},
            en:{title:'Sign in to read the rest of this report', subN:'{s} sections, about {m} min read',
                join:'Sign up', login:'Sign in',
                loading:'Loading the full report', fail:'Could not load the report', failSub:'Please try again shortly.',
                busy:'Viewing is paused for a while', busySub:'You opened too many reports in a short time, so viewing is paused for a while. Please try again shortly.',
                retry:'Try again'}};
function GT(k){ return GATE_T[EN()?'en':'ko'][k]; }
function signedIn(){ if(typeof window.KOS_SIGNED==='boolean') return window.KOS_SIGNED; try{ return localStorage.getItem('kos-signed')==='1'; }catch(e){ return false; } }
function paywalled(){ return !!GATE && TIER==='v2' && (!signedIn()||(GET_ERR==='unauthenticated'&&!GOT)); }
/* 로그인 · 가입 뒤 이 페이지로 — 하위 폴더까지(stock/005930.html · en/stock/005930.html · auth-util NEXT_OK) */
function nextParam(){ return encodeURIComponent(location.pathname.replace(/^\/+/,'')+(location.search||'')); }
function lockBlock(tz){
  var sub=tz?GT('subN').replace('{s}',tz.secs).replace('{m}',tz.mins):'';
  return '<div class="tz" id="tz">'+(tz&&tz.html?'<div class="tz-peek" aria-hidden="true">'+tz.html+'</div>':'')
    +'<div class="lockwrap"><div class="lock" id="gateCard">'
    +'<h3>'+esc(GT('title'))+'</h3>'+(sub?'<p class="lock-sub">'+esc(sub)+'</p>':'')
    +lockRows(tz)
    +'<div class="lock-cta"><a class="btn btn-ink" href="/Signup.html?next='+nextParam()+'">'+esc(GT('join'))+'</a>'
    +'<a class="btn btn-soft" href="/Login.html?next='+nextParam()+'">'+esc(GT('login'))+'</a></div>'
    +'</div></div></div>';
}
function wireLock(){}
/* 회원 전용 구간은 공개 파일에 없다(2026-12-03 — scripts/report_store.py 가 봉인하고 서버 사본을 함수 getReport 가 회원에게 준다).
   로그인 회원이면 report-access.js(window.KOSReport)로 받아 REP 에 채우고 다시 그린다. 받는 동안 · 받지 못하면 미리보기와 안내 카드를 둔다.
   받지 못한 사정이 로그인이면(세션 만료 · 메일 미인증) 로그인 카드를 그린다. */
var GOT=null, _getting=false, _waitR=null, GET_ERR=null;
function needGated(){ return !!(GATE&&REP&&REP.gated&&TIER==='v2'&&!GOT&&GET_ERR!=='unauthenticated'); }
function getGated(){
  if(GOT||_getting||!needGated()||GET_ERR) return;
  _getting=true;   /* 모듈을 기다리는 동안도 받는 중이다 — 그사이 로그인 알림이 와도 다시 그리지 않는다 */
  var go=function(){
    clearTimeout(_waitR);
    window.KOSReport.fetch(TK,EN()?'en':'ko').then(function(r){
      var p=r&&r.paid; if(!p||!Object.keys(p).length){ var e0=new Error('빈 응답'); e0.code='not-found'; throw e0; }
      _getting=false; GOT=p; TZ_KEYS.forEach(function(k){ if(p[k]!=null) REP[k]=p[k]; });
      render();
    }).catch(function(e){ _getting=false; GET_ERR=(e&&e.code)||'internal'; render(); });
  };
  if(window.KOSReport) go();
  else{
    document.addEventListener('kos-report-ready',go,{once:true});
    /* 모듈을 끝내 못 받으면(통신이 끊김 · 막힘) 기다리게 두지 않는다 — 다시 시도 단추를 둔다 */
    _waitR=setTimeout(function(){ if(!window.KOSReport){ document.removeEventListener('kos-report-ready',go); _getting=false; GET_ERR='unavailable'; render(); } },15000);
  }
}
function waitBlock(tz){
  var e=GET_ERR, busy=e==='resource-exhausted';
  var t=e?(busy?GT('busy'):GT('fail')):GT('loading'), sub=e?(busy?GT('busySub'):GT('failSub')):'';
  return '<div class="tz" id="tz">'+(tz&&tz.html?'<div class="tz-peek" aria-hidden="true">'+tz.html+'</div>':'')
    +'<div class="lockwrap"><div class="lock" id="gateWait" aria-live="polite">'
    +'<h3>'+esc(t)+'</h3>'+(sub?'<p class="lock-sub">'+esc(sub)+'</p>':'')
    +(e?'<div class="lock-cta"><a class="btn btn-soft" id="gateRetry" href="#">'+esc(GT('retry'))+'</a></div>':'')
    +'</div></div></div>';
}
document.addEventListener('click',function(ev){
  var a=ev.target.closest&&ev.target.closest('#gateRetry'); if(!a) return;
  ev.preventDefault(); GET_ERR=null; render();
});
/* 로그인 상태가 정해지거나 바뀌었을 때 — 잠금 여부가 달라질 때만 다시 그린다(같으면 읽던 자리 · 펼친 출처를 그대로 둔다).
   다시 로그인했으면 받지 못한 사정(로그인)을 지우고 다시 받는다 */
window.addEventListener('kos-auth',function(){
  if(GET_ERR==='unauthenticated'&&signedIn()) GET_ERR=null;
  if(GATE&&LOADED&&REP&&TIER==='v2'&&(paywalled()!==_gated||(!paywalled()&&needGated()&&!_getting&&!GET_ERR))) render();
});
@*/

/* ── 목차 · 페이지 ── */
function tocH(titles,locked){
  var lk={}; locked.forEach(function(i){ lk[i]=1; });
  var toc=titles.map(function(t,i){ var n=pad(i+1); return '<a href="#s'+n+'"'+(lk[i]?' data-lock="1"':'')+'><span class="n">'+n+'</span>'+esc(t)+(lk[i]?LOCK_SVG:'')+'</a>'; }).join('');
  var chips=titles.map(function(t,i){ var n=pad(i+1); return '<a href="#s'+n+'"'+(lk[i]?' data-lock="1"':'')+'>'+n+' '+esc(t)+(lk[i]?LOCK_SVG:'')+'</a>'; }).join('');
  return {toc:toc, chips:chips};
}
function pendingH(){
  var li=PRIMARY_SRC.map(function(s){ return '<li><a href="'+esc(s[1])+'" target="_blank" rel="noopener">'+esc(s[0])+'</a></li>'; }).join('');
  return '<div class="pending"><h2>이 종목의 리포트는 준비 중입니다</h2><p>새로 상장된 종목은 상장 직후 리포트를 작성합니다. 시세·시가총액·PER·PBR 같은 지표는 매 거래일 저녁에 갱신됩니다.</p><ol class="srcs">'+li+'</ol><p class="disc">'+DISC+'</p></div>';
}
function notFoundH(){   // 종목코드가 문장 안에 들어가 사전으로는 못 바꾼다 — 영어 화면은 여기서 바로
  if(EN()) return '<div class="pending"><h2>Stock not found</h2><p>No stock matches the ticker you requested ('+esc(TK)+'). Please look it up again in the <a href="__ROOT__Reports.html">report list</a>.</p></div>';
  return '<div class="pending"><h2>종목을 찾을 수 없습니다</h2><p>요청하신 종목코드('+esc(TK)+')에 해당하는 종목이 없습니다. <a href="__ROOT__Reports.html">리포트 목록</a>에서 종목을 다시 찾아 주시기 바랍니다.</p></div>';
}
/* ── 같은 업종의 다른 리포트 — 리포트 끝(면책 문장 다음)에 같은 대표 업종에서 시가총액이 가까운 리포트 다섯 편과 업종 분석 링크
   (2026-10-06 사장 "같은 업종의 다른 리포트 부분만 실사이트랑 스테이징에 적용해줘"). 고르는 규칙: 대표 업종(sector)이 같고, 자기 자신이
   아니고, 시가총액과 리포트가 있는 종목을 시가총액 차이가 작은 순으로 — 거래대금 · 조회수는 쓰지 않는다. '기타'는 한 업종이 아니라
   두지 않는다(분석 글도 없다). 미리 만든 페이지(stock/ · en/stock/)는 리포트 색인(reports-index.js)을 받지 않으므로 미리 그릴 때 고른
   목록(제목 · 날짜까지)을 페이지에 싣고(window.KOS_PEERS — scripts/build_stock_static.py) 그것으로 그린다 — 브라우저가 다시 그려도
   글이 같아 지문이 맞는다. 스테이징 · 옛 주소 껍데기는 색인을 받으므로 여기서 고른다. ── */
var PEER_N=5;
window.kosPeers=[];   /* 미리 그리기(prerender_stock.mjs)가 종목마다 읽어 페이지에 싣는다 */
__PEER_HREF__
function secHref(s){ return '__ROOT__industry.html?sector='+encodeURIComponent(s).replace(/[!'()*]/g,function(c){ return '%'+c.charCodeAt(0).toString(16).toUpperCase(); }); }   /* 사이트맵과 같은 글자(urllib.parse.quote) */
function peerPick(st){
  if(Array.isArray(window.KOS_PEERS)) return window.KOS_PEERS;
  if(!st||!st.sector||st.sector==='기타'||st.mcap==null) return [];
  var c=[];
  for(var k=0;k<LIVE.length;k++){
    var s=LIVE[k], r=REPORTS[s.ticker];
    if(s.ticker===st.ticker||s.sector!==st.sector||s.mcap==null||!r||!r.title) continue;
    c.push({d:Math.abs(s.mcap-st.mcap), k:k, s:s, r:r});
  }
  c.sort(function(a,b){ return (a.d-b.d)||(a.k-b.k); });
  return c.slice(0,PEER_N).map(function(x){ return [x.s.ticker, x.r.title.ko||'', x.r.title.en||'', x.r.reportDate||'']; });
}
function peersH(st){
  var list=peerPick(st), by={}, rows=[];
  window.kosPeers=list;
  LIVE.forEach(function(s){ by[s.ticker]=s; });
  list.forEach(function(p){
    var s=by[p[0]]; if(!s) return;
    var nm=s.name||p[0]; if(EN()&&I18&&I18.name) nm=I18.name(s)||nm;
    var ti=(EN()&&p[2])?p[2]:(p[1]||p[2]);
    /* 이름 칸은 div — span 안에 span 만 있으면 번역 엔진(i18n.js autoBlock)이 덩어리째 글자로 바꿔 이름과 종목코드가 한 줄로 붙는다 */
    rows.push('<a class="pr" href="'+esc(peerHref(p[0]))+'"><div class="pr-n"><div class="pr-name">'+esc(nm)+'</div><div class="pr-meta">'+esc(p[0])+' · '+esc(s.market||'')+'</div></div>'
      +'<span class="pr-title">'+esc(ti)+'</span><span class="pr-date">'+esc(p[3])+'</span></a>');
  });
  if(!rows.length) return '';
  return '<section class="peers" aria-labelledby="peers-h"><div class="sec-h"><h2 id="peers-h">'+esc(T.peers)+'</h2></div><div class="pr-rows">'+rows.join('')+'</div>'
    +'<a class="pr-more" href="'+esc(secHref(st.sector))+'">'+esc(T.peersMore)+' <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6"/></svg></a></section>';
}
var RANK={none:0,v1:1,v2:2};
function render(){
  if(keepEn()){
    var km=document.getElementById('page'); if(LOADED&&PRE){ PRE=null; km.removeAttribute('data-pre'); km.setAttribute('data-tier',PRE_TIER||'none'); }
    if(window.kosFitCharts) window.kosFitCharts(); if(window.kosTocInit) window.kosTocInit(); syncWatch(); return;
  }
  /* 미리 만든 페이지 — 받은 자료가 미리 그린 때보다 모자라면(리포트 파일 · 시세를 못 받았으면 — 통신이 끊긴 휴대폰, 검색 로봇의 렌더링)
     미리 그린 글과 머리를 그대로 둔다. 그리면 다 있던 리포트가 '준비 중' · '찾을 수 없습니다'로 바뀐다(독립 검토 2026-10-03).
     새 리포트가 생긴 경우(준비 중 → 리포트)는 아래에서 새로 그린다. 미리 그린 글이 지금 말과 다르면(한국어 페이지를 영어로 보는 사람)
     처음부터 다시 그리므로 해당 없다. */
  if(preOk()&&LOADED&&((RANK[REP?TIER:'none']||0)<(RANK[PRE_TIER]||0)||(PRE_KNOWN&&!KNOWN))){
    var pm=document.getElementById('page'); PRE=null; pm.removeAttribute('data-pre'); pm.setAttribute('data-tier',PRE_TIER||'none');
    if(window.kosFitCharts) window.kosFitCharts(); if(window.kosTocInit) window.kosTocInit(); syncWatch(); return;
  }
  var ipo=(!STOCK&&REP&&REP.ipo&&REP.ipo.list_date)?REP.ipo:null;   /* 시세 자료에 오르기 전의 신규 상장 종목 */
  var st=STOCK||{ticker:TK, name:(REP&&REP.name)||TK, name_en:(REP&&REP.name_en)||'', market:(REP&&REP.market)||'', sector:(REP&&REP.sector)||'', price:null, change:0, shares:ipo?(ipo.shares||null):null, ipo:ipo};
  var stats=statsH(st);
  var h='<header class="hero">'+heroH(st)+'</header><section class="stats" aria-label="핵심 지표">'+stats.html+'</section><p class="stats-note">'+(ipo?'시세와 지표는 상장일 장 마감 후 반영':stats.note+' · 시세 '+fdate(DATA_DATE)+' 장마감')+'</p>';
  var locked=false;
  if(LOADED){
    if(REP){
      var b=(TIER==='v2')?bodyV2():bodyV1(), t=tocH(b.titles,b.locked);
      locked=b.locked.length>0; _gated=!!b.gate;
      h+='<div class="body"><aside class="toc" id="toc">'+t.toc+'</aside><div class="content"><div class="chips-mark" id="chipsMark"></div><div class="chips-bar" id="chipsBar"><nav class="chips" id="chips">'+t.chips+'</nav></div>'
        +b.html+'<p class="rdate">리포트 작성 '+esc(REP.reportDate)+' · 데이터 기준 '+fdate(REP.dataDate)+'</p><p class="disc">'+DISC+'</p>'+peersH(st)+'</div></div>';
    }
    else h+=KNOWN?pendingH():notFoundH();
  }
  var main=document.getElementById('page');
  /* 미리 만든 페이지 — 자료를 받아 그린 글이 미리 그린 글과 같으면(지문이 같으면) 그대로 둔다. 다시 넣으면 읽던 자리의
     펼친 출처 · 고른 글이 풀린다. 자료가 그사이 바뀌었거나 미리 그린 글과 말이 다르면 그린다. 영어 페이지의 지문은 번역 엔진이
     바꾸기 전의 글(이 스크립트가 영어 화면에서 그리는 h)로 잰다 — 같으면 번역까지 마친 미리 그린 글을 그대로 둔다. */
  var same=!!(preOk()&&LOADED&&kosHash(h)===PRE);
  if(!same){
    /* 휴대폰 목차 띠가 헤더 안에 붙어 있으면(pin) 본문 밖에 있다 — 새로 그리기 전에 뗀다. 안 그러면 id 가 둘이 된다. */
    var old=document.getElementById('chipsBar'); if(old) old.parentNode.removeChild(old);
    main.innerHTML=h;
  }
  if(PRE){ PRE=null; main.removeAttribute('data-pre'); }   /* 한 번 견주면 끝 — 한국어 페이지를 영어로 볼 때의 가림(data-pre)도 여기서 걷힌다 */
  if(window.kosFitCharts) window.kosFitCharts();   /* 차트 값 라벨이 옆 막대·라벨에 닿으면 비켜 세운다(stock_page.CHART_FIT_JS) */
  if(LOADED) main.setAttribute('data-tier',REP?TIER:(KNOWN?'none':'unknown'));
  if(window.kosTocInit) window.kosTocInit();
  syncWatch();
  if(locked) wireLock();
  else if(_lockOff){ _lockOff(); _lockOff=null; }   /* 열렸으면 잠금 카드의 구독 리스너를 뗀다 — 사라진 단추를 붙들고 있지 않게 */
  if(LOADED) setSEO(locked);
}

/* 잠긴 절의 목차 항목 — 미리보기 속으로 들어가지 않고 잠긴 구간이 시작하는 자리(잠금 카드)로 간다. 스테이징 구독 잠금과 실사이트 로그인 잠금이 같이 쓴다 */
document.addEventListener('click',function(e){
  var a=e.target.closest&&e.target.closest('#toc a[data-lock], #chips a[data-lock]'); if(!a) return;
  var tz=document.getElementById('tz'); if(!tz) return;
  e.preventDefault(); e.stopPropagation();
  var padTop=parseFloat(getComputedStyle(document.documentElement).scrollPaddingTop)||0;
  window.scrollTo({top:tz.getBoundingClientRect().top+window.scrollY-padTop,behavior:'smooth'});
  try{ history.replaceState(null,'',a.getAttribute('href')); }catch(x){}
},true);

/* 관심종목 단추 — KOSWatch(Firestore)가 켜고 끈다. 새로 그릴 때마다 단추가 바뀌므로 문서에 한 번만 건다. */
var watched=false;
function syncWatch(){
  watched=!!(window.KOSWatch&&window.KOSWatch.has(TK));
  var b=document.getElementById('watchBtn'), tx=document.getElementById('watchTxt');
  if(b){ b.classList.toggle('on',watched); b.setAttribute('aria-pressed',watched?'true':'false'); }
  if(tx) tx.textContent=watched?T.watched:T.watch;
}
window.addEventListener('koswatch:change',syncWatch);
document.addEventListener('click',function(e){
  var b=e.target.closest&&e.target.closest('#watchBtn'); if(!b||!window.KOSWatch) return;
  if(window.KOSWatch.has(TK)) window.KOSWatch.remove(TK); else window.KOSWatch.add(TK);
  syncWatch();
});

/* 제목 · 설명 · canonical · OG · JSON-LD — stock_page.render() 와 같은 내용을 종목이 정해진 뒤 채운다 */
function setSEO(locked){
  try{
    /* 대표 주소는 페이지의 말로 — 영어 페이지는 영어 주소, 한국어 페이지는 영어로 보는 사람에게도 한국어 주소(그 페이지 자신)다 */
    var url=(REP||KNOWN)?(PRE_LANG==='en'?stockUrlEn(TK):stockUrl(TK)):'https://kosai.kr/stock.html?ticker='+encodeURIComponent(TK), name=(STOCK&&STOCK.name)||(REP&&REP.name)||TK, rt=REP?pk(REP.title):'', ttl, dsc;
    /* 다듬은 영문명 — 시세 자료(name_en)에서, 시세 자료에 없는 종목은 리포트의 영문명에서. 없으면 빈 값 */
    var en0=(STOCK&&STOCK.name_en)||(REP&&REP.name_en)||'', ne=(en0&&I18&&I18.cleanEn)?I18.cleanEn(en0):'';
    if(EN()){ ne=ne||name;
      if(REP){ ttl=ne+' ('+TK+') Report'+(rt?' — '+rt:'')+' | KOSAI'; dsc=String(pk(REP.lead)||pk(REP.desc)).replace(/\s+/g,' ').slice(0,158); }
      else if(KNOWN){ ttl=ne+' ('+TK+') — Report in preparation | KOSAI'; dsc=ne+' ('+TK+') price, market cap, P/E and P/B. Reports for newly listed stocks are written right after listing.'; }
      else{ ttl=TK+' — Stock not found | KOSAI'; dsc='No stock matches the requested code.'; }
    }
    else if(REP){ ttl=rt?name+'('+TK+') 리포트 — '+rt+' | KOSAI':name+'('+TK+') 리포트 | KOSAI'; dsc=String(pk(REP.lead)||pk(REP.desc)).replace(/\s+/g,' ').slice(0,158); }
    else if(KNOWN){ ttl=name+'('+TK+') 종목 — 리포트 준비 중 | KOSAI'; dsc=name+'('+TK+') 시세·시가총액·PER·PBR. AI 분석 리포트는 상장 직후 작성됩니다.'; }
    else{ ttl=TK+' — 종목을 찾을 수 없습니다 | KOSAI'; dsc='요청하신 종목코드에 해당하는 종목이 없습니다.'; }
    function setMeta(sel,attr,val){ var el=document.querySelector(sel); if(el) el.setAttribute(attr,val); }
    document.title=ttl;
    setMeta('link[rel=canonical]','href',url);
    setMeta('meta[name=description]','content',dsc);
    setMeta('meta[property="og:title"]','content',ttl);
    setMeta('meta[property="og:description"]','content',dsc);
    setMeta('meta[property="og:url"]','content',url);
    /* 회사 — 보이는 말의 이름이 name, 다른 말의 이름이 alternateName(옛 로봇용 사본 r/ 에 있던 영문명. 영어로 묻는 검색이 회사를 잇는 끈) */
    var en=EN(), cn=en?ne:name, alt=en?(name!==ne?name:''):(ne&&ne!==name?ne:'');
    var corp={'@type':'Corporation','name':cn}; if(alt) corp.alternateName=alt;
    corp.legalName=en0||name; corp.tickerSymbol=TK;
    var ld={'@context':'https://schema.org','@type':'Article',
      'headline':(REP&&rt)?cn+' ('+TK+') — '+rt:cn+' ('+TK+')',
      'datePublished':(REP&&REP.reportDate)||fdate(DATA_DATE),'dateModified':fdate(DATA_DATE),
      'inLanguage':en?'en':'ko','isAccessibleForFree':!locked,'mainEntityOfPage':url,
      'author':{'@type':'Organization','name':'KOSAI','url':'https://kosai.kr'},
      'about':corp};
    var s=document.getElementById('kos-jsonld');
    if(!s){ s=document.createElement('script'); s.type='application/ld+json'; s.id='kos-jsonld'; document.head.appendChild(s); }
    s.textContent=JSON.stringify(ld);
  }catch(e){}
}

/* ── 리포트 본문은 종목별 파일에서 그때 받는다(전체 리포트 v2 → 옛 형식 v1) ── */
function getJson(u){ return fetch(u,{cache:'no-cache'}).then(function(r){ return r.ok?r.json():null; }).catch(function(){ return null; }); }
/* 히어로·지표는 바로 — 본문은 받은 뒤. 미리 만든 페이지의 글이 지금 말과 같으면 그대로 두고 자료를 받은 뒤 한 번만 견준다
   (한국어 페이지를 영어로 보는 사람에게는 바로 영어로 그린다) */
if(preOk()||keepEn()) syncWatch(); else render();
getJson('/data/reports_v2/'+encodeURIComponent(TK)+'.json').then(function(r){
  if(r){ REP=r; TIER='v2'; return; }
  return getJson('/data/reports/'+encodeURIComponent(TK)+'.json').then(function(r1){ if(r1){ REP=r1; TIER='v1'; } });
}).then(function(){
  LOADED=true; render();
  /* 리포트 열람(report_view)은 측정 코드(analytics.js)가 페이지를 여는 순간 한 번 보낸다 — 여기서 또 보내면 한 번 열 때
     두 건이 된다(9/13 ~ 11/1 이 그랬다 · 2026-11-02 고침). 리포트가 없는 종목(준비 중)만 stock_view 로 따로 알린다 */
  if(window.KOSA && !REP) KOSA.track('stock_view',{ticker:TK, name:(STOCK&&STOCK.name)||TK});
  /* 최근 본 종목(검색창 드롭다운용) — 기기에만 둔다 */
  try{
    var RK='kos-recent', rc=JSON.parse(localStorage.getItem(RK)||'[]').filter(function(x){ return x&&x.t&&x.t!==TK; });
    if(STOCK||REP){ rc.unshift({t:TK, n:(STOCK&&STOCK.name)||(REP&&REP.name)||TK}); localStorage.setItem(RK, JSON.stringify(rc.slice(0,8))); }
  }catch(e){}
});
})();'''


# 유료 구간(멤버십)만의 코드 — /*@paid*/ … /*@/paid*/ 로 감쌌다. 스테이징은 표시만 지우고(글자 그대로), 실사이트는 통째로 뺀다.
# /*@live … @*/ 는 그 반대 — 실사이트에만 들어간다(잠금이 없다는 것을 말하는 한 줄). 실사이트에 멤버십 문구 · pricing.html · paywall 이
# 실리지 않게 한다(사장 2026-10-03 "실사이트에는 멤버십 페이지가 없잖아. 그런 거 잘 고려해서 옮겨줘").
_PAID = re.compile(r'/\*@paid\*/(.*?)/\*@/paid\*/', re.S)
_LIVE = re.compile(r'/\*@live\n(.*?)\n@\*/', re.S)


def for_mode(js):
    if C.MODE == 'live':
        js = _LIVE.sub(lambda m: m.group(1), _PAID.sub('', js))
    else:
        js = _LIVE.sub('', _PAID.sub(lambda m: m.group(1), js))
    assert '/*@' not in js and '@*/' not in js
    return js


# 리포트 열람 방법 변경 공지(2026-11-26 공고 · 12-03 시행) — 시행 전 실사이트 리포트 화면의 안내 한 줄. 실적 분석 바로 앞(잠글 절들이 시작하는 자리)에
# 둔다. 영어는 scripts/i18n/access.json. 시행 시각(comp_common.ACCESS_GATE_AT)이 지나면 페이지 스크립트가 안내를 걷고 그 자리에 로그인 잠금이 온다
# (시행일 정리 때 ACCESS_GATE 를 켜면 안내 코드도 빠진다).
ACCESS_NOTE_KO = ('<p class="access-note">2026년 12월 3일부터 실적 분석부터 종합 의견까지는 로그인한 회원에게 제공합니다. 회원가입은 무료입니다. '
                  '<a href="/Notice-access.html">자세히 보기</a></p>')
ACCESS_CSS = ('.access-note{margin:0 0 56px;padding:12px 16px;border-left:2px solid var(--ink);font:400 14px/22px var(--font);color:var(--ink)}\n'
              '.access-note a{color:inherit;text-decoration:underline;text-underline-offset:3px;text-decoration-color:var(--line)}')


def access_note():
    """리포트 화면의 열람 방법 변경 안내 — 실사이트 · 공고일부터 시행일 전까지만(comp_common.ACCESS_NOTICE · ACCESS_GATE)."""
    return ACCESS_NOTE_KO if (C.access_on() and not C.ACCESS_GATE) else ''


def access_css():
    """안내 한 줄의 옷 — 안내를 싣는 동안만(스테이징 · 시안 옷은 그대로)."""
    return ACCESS_CSS + '\n' if access_note() else ''


def gate_on():
    """실사이트 로그인 잠금을 지금 켠다(comp_common.ACCESS_GATE — 시험 · 시행일 정리)."""
    return C.access_on() and C.ACCESS_GATE


def gate_at():
    """실사이트 로그인 잠금이 스스로 켜지는 시각(밀리초 · comp_common.ACCESS_GATE_AT). 공지 기간에만 — 이미 켰거나 스테이징이면 None."""
    if not C.access_on() or C.ACCESS_GATE:
        return None
    from datetime import datetime
    return int(datetime.fromisoformat(C.ACCESS_GATE_AT).timestamp() * 1000)


def lock_css():
    """미리보기 · 잠금 카드의 옷 — 스테이징(구독 잠금)은 늘, 실사이트는 공지 기간부터(시행 시각에 스크립트가 스스로 잠그므로 옷이 먼저 있어야 한다)."""
    return LOCK_CSS + '\n' if (C.MODE != 'live' or C.access_on()) else ''


def page_js():
    const = ('var DISC=' + json.dumps(S.DISC, ensure_ascii=False) + ', PRIMARY_SRC=' + json.dumps(S.PRIMARY_SRC, ensure_ascii=False)
             + ', SECTIONS_V2=' + json.dumps(S.SECTIONS_V2, ensure_ascii=False) + ';')
    root = '/' if C.MODE == 'live' else ''   # 실사이트는 맨 위부터 쓴 주소(종목 페이지가 /stock/ 아래에 있다) · 스테이징은 제 폴더 안
    # 다른 종목 리포트로 가는 주소 — 실사이트는 종목마다 미리 만든 페이지(영어 페이지에서는 영어 페이지로), 스테이징은 껍데기 한 장(유료 구간 잠금 때문)
    peer_href = ("function peerHref(t){ return (PRE_LANG==='en'?'/en/stock/':'/stock/')+encodeURIComponent(t)+'.html'; }" if C.MODE == 'live'
                 else "function peerHref(t){ return 'stock.html?ticker='+encodeURIComponent(t); }")
    js = (for_mode(PAGE_JS).replace('__CONST__', const).replace('__LIVE_FUNCS__', live_paragraph_code())
          .replace('__PEER_HREF__', peer_href).replace('__ROOT__', root).replace('__ACCESS_NOTE__', json.dumps(access_note(), ensure_ascii=False))
          .replace('__ACCESS_GATE__', 'true' if gate_on() else 'false').replace('__ACCESS_GATE_AT__', json.dumps(gate_at())))
    if '__PRICE__' in js:   # 잠금 카드의 요금(유료 구간 · 스테이징만) — 요금제 화면 · 결제 화면과 같은 값(staging/payment-config.js PLANS)
        import build_pricing
        js = js.replace('__PRICE__', f"{build_pricing.member()['price']:,}")
    return js


def build_html():
    live = C.MODE == 'live'
    extra = (f'<meta name="description" content="{S.esc(DESC)}">\n'
             '<link rel="canonical" href="https://kosai.kr/stock.html">\n'
             f'<meta property="og:title" content="{S.esc(TITLE)}">\n<meta property="og:description" content="{S.esc(DESC)}">\n'
             '<meta property="og:url" content="https://kosai.kr/stock.html">\n<meta property="og:type" content="article">\n'
             # 실사이트 — 공유 그림 · 사이트 이름 · 아이콘(옛 실사이트 stock.html 과 같은 값). 제목 · 설명 · canonical 은 setSEO() 가 종목별로 바꾼다
             + ('<meta property="og:site_name" content="KOSAI">\n<meta property="og:locale" content="ko_KR">\n'
                f'<meta property="og:image" content="{C.OG_IMAGE}">\n<meta property="og:image:width" content="1200">\n<meta property="og:image:height" content="630">\n'
                f'<meta name="twitter:card" content="summary_large_image">\n<meta name="twitter:image" content="{C.OG_IMAGE}">\n'
                '<link rel="icon" type="image/svg+xml" href="/assets/kosai-icon-dark.svg?v=k2">\n<link rel="apple-touch-icon" href="/assets/apple-touch-icon.png?v=k2">\n'
                if live else '')
             + CANON_JS + '\n'
             '<style>\n' + C.CSS + '\n' + S.PAGE_CSS + '\n' + lock_css() + access_css() + '</style>\n')
    head = C.head(TITLE, extra=extra)
    if live:   # 옛 주소 넘김 — 머리 맨 앞(번역 · 통계 스크립트보다 먼저)
        assert head.count('<meta charset="utf-8">\n') == 1
        head = head.replace('<meta charset="utf-8">\n', '<meta charset="utf-8">\n' + FWD_JS + '\n', 1)
    return f'''{head}
</head>
<body>
{C.nav('리포트')}
<main class="wrap" id="page"></main>
{C.FOOTER}
<script src="/data/stocks.js"></script>
<script src="/data/valuation.js"></script>
<script src="/data/reports-index.js"></script>
<script>
{C.TOC_JS}
{C.JS}
{S.CHART_FIT_JS}
{page_js()}
</script>
</body>
</html>'''


def build(out_dir):
    out = Path(out_dir) / 'stock.html'
    html = build_html()
    C.emit(str(out), html)
    return out


def unstamped(s):
    """모듈 주소의 ?v=해시를 뗀 글 — stamp_assets.py 가 붙인 도장은 생성기 결과와 비교할 때 뺀다."""
    return re.sub(r'\?v=[0-9a-f]{8}', '', s)


def main():
    C.set_mode('staging')   # 이 파일을 바로 돌리면 스테이징(staging/stock.html)
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=str(ROOT / 'staging'), help='내보낼 폴더 (파일 이름은 stock.html)')
    ap.add_argument('--check', action='store_true')
    a = ap.parse_args()
    if a.check:
        with tempfile.TemporaryDirectory() as td:
            made = build(td).read_text(encoding='utf-8')
            cur = ROOT / 'staging/stock.html'
            same = cur.exists() and unstamped(cur.read_text(encoding='utf-8')) == unstamped(made)
            print('✅ staging/stock.html = 생성기 결과' if same else '❌ staging/stock.html 이 생성기와 다르다 → python3 scripts/build_stock_staging.py')
            sys.exit(0 if same else 1)
    out = build(a.out)
    if out.resolve() == (ROOT / 'staging/stock.html').resolve():
        subprocess.run([sys.executable, str(ROOT / 'scripts/stamp_assets.py')], check=True)   # 모듈 주소에 ?v=해시 (build_staging.py 와 같다)
    print(f'✅ {out} · {out.stat().st_size:,}바이트')


if __name__ == '__main__':
    main()
