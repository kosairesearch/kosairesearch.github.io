"""랜딩 시안 5판 — 스테이징 옷 그대로, 절마다 '큰 제목 · 짧은 서브 · 그림' 하나씩.

    python3 scripts/concepts/landing.py      # → preview/concepts/landing/index.html · landing.css

  · 3판은 사장 피드백(2026-09-27)대로 줄였다 — 리포트 카드 · 최근 목록 · 업종 칸 · 요금 · 질문 · 브리핑 카드를 빼고,
    멤버십은 머리·꼬리 메뉴에서도 뺐다(가격 문구는 유료화 법정 절차 뒤 — CLAUDE.md).
  · 5판(같은 날 사장 "AI가 씁니다는 싸구려 · 이름 띠는 구리다 · 판단은 읽는 분의 몫도 구리다 · 대기업 말투로 ·
    강세·약세를 왜 바로 보여 주나 · 플리토 출처는 왜 · 특정 종목 예시는 왜"):
      - 첫 화면은 이름 띠 대신 행성 하나 — 뒤에서 올라오는 빛에 윤곽이 드러난다(점의 자리와 수는 ORB_JS 의 grid).
      - 문구는 대기업 말투(끝까지 쓴 합쇼체 서브, 꾸밈 없는 사실). 첫 화면 서브에 'AI' 없음.
      - 둘째 절은 얻는 것(한 편에 담은 기업 분석)으로 열고 강세·약세 요인은 그 근거로만.
      - 특정 종목은 어디에도 없다 — 예시 링크 · 칩 · 검색창 안내의 '예: 삼성전자'까지 뺐다.
  · 절 순서: 첫 화면 → 숫자 하나(증권사 리포트가 없는 상장사 — 첫 화면 제목의 증거) → 리포트 → 태도(가운데 선언) → 원칙 셋 → 갱신 →
    업종 → 모닝브리핑(어두운 띠) → 마지막. 절마다 앞 절이 남긴 질문에 답한다(보고서 5부). 2026-10-01 사장 승인으로 원칙을 갱신 앞으로,
    업종을 브리핑 앞으로 옮겼다 — 이음말이 '그리고'로만 이어지던 자리를 없앴다: 태도 → 그 근거(원칙) → 발행 뒤에도(갱신) → 업종으로
    넓히면 → 시장으로 넓히면(브리핑) → 다시 내 종목으로(검색).
  · 문구는 copy_text() 한 곳에 모았다. 제목은 명사형을 기본으로 절마다 모양을 바꾸고, 서브는 합쇼체. 해요체 평서문과
    쉼표로 가른 'A, B' 제목은 쓰지 않는다. 근거와 규칙은 reports/카피라이팅과 랜딩페이지 구성 이론 총정리.md 와 노트 16–20.
  · 그림 자리 넷을 모두 채웠다(사진 · 영상 · 3D 는 쓰지 않는다) — 리포트 절과 업종 절은 실제 화면을 찍어 상자 없이 두고
    (landing_art.py · shot()), 갱신 절은 공휴일 자료로 그린 1년 공시 시계(cyc() · CYC_JS — 셋 다 2026-10-01 사장), 브리핑 띠는 점과
    빛으로 그린 개장 전 여의도의 새벽이다(DAWN_JS — 2026-10-02 사장). 첫 화면의 행성도 그림이 아니라 data/ 로 그린 캔버스다.
  · 숫자는 전부 data/ 에서 계산한다 — 손으로 적은 숫자·날짜 없음.
  · 스테이징(2026-10-02 사장 "일단 우리가 만든 랜딩페이지 새 디자인을 스테이징 사이트로 옮겨줘") — build_staging.py 가 build_staging()
    으로 staging/index.html 을 낸다. 옷 · 문구 · 그림은 시안과 같고, 스테이징에서만 붙는 것은: STAGING 띠, 실제 페이지로 가는 머리 ·
    꼬리 · '…보기' 링크, 작동하는 검색(자동완성 — 처음 누를 때 종목 자료를 받는다), 로그인 상태(auth-state), 휠 스크롤(lenis).
    매일 바뀌는 값(리포트 수 · 업종 수 · 출처 평균 · 호수 · 행성 · 공시 시계의 해)은 data-live 로 표시해 생성기 비교(--check)에서 뺀다 —
    아침 브리핑 작업이 날마다 스테이징을 다시 만들어 맞춘다. 실사이트 파일은 건드리지 않는다.
"""
import datetime
import os
import re
import sys

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(1, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # scripts/ — 스테이징 출력이 comp_common 을 쓴다
from data import ROOT, BY, STOCKS, INDEX, esc, brief, now_date  # noqa: E402
from common import g  # noqa: E402
# 매일 바뀌는 값의 정의는 stamp_counts 한 곳에 있다 — 실사이트 첫 화면을 30분마다 고치는 스크립트와 이 생성기가 같은 값을 낸다
from stamp_counts import sector_count, report_count, brief_no, gap_when, orb_json, GAP, ORB_SEED  # noqa: E402,F401
import stamp_counts as SC  # noqa: E402

OUT = os.path.join(ROOT, "preview", "concepts", "landing")
ASSETS = "../../../assets"
FONTS = "../../../fonts"
# 어디에 내나 — 'preview'(preview/concepts/landing/) · 'staging'(staging/index.html · build_staging() 가 바꾼다) ·
# 'live'(실사이트 index.html · build_live() 가 바꾼다 — 멤버십 없음, 절대 주소, 검색 노출 머리)
MODE = "preview"
# 스테이징에서 링크가 가는 곳(staging/ 안의 상대 주소). 시안은 '#'(머리의 리포트 · 업종 분석 · 모닝브리핑은 같은 페이지의 절)
HREF = {"홈": "Home.html", "리포트": "Reports.html", "업종 분석": "industry.html", "관심종목": "Watchlist.html", "멤버십": "pricing.html", "모닝브리핑": "brief.html",
        "회사 소개": "About.html", "문의하기": "Contact.html", "피드백": "Feedback.html", "이용약관": "Terms.html", "개인정보 처리방침": "Privacy.html", "약관 개정 안내": "Notice.html",
        "리포트 열람 안내": "Notice-access.html",
        "로그인": "Login.html", "회원가입": "Signup.html", "brand": "./",
        "hero_link": "Reports.html", "trust_link": "About.html#s03", "brief_link": "brief.html", "sectors_link": "industry.html"}


def real():
    """실제 페이지로 내는가(스테이징 · 실사이트) — 링크 · 로그인 상태 · 검색 · 영어판 그림이 붙는다. 시안은 아니다."""
    return MODE in ("staging", "live")


def href(key, preview="#"):
    """링크가 가는 곳. 스테이징은 staging/ 안의 상대 주소, 실사이트는 절대 주소(/Home.html · /About.html#s03 · 로고는 /)."""
    if MODE == "live":
        v = HREF[key]
        return "/" if v == "./" else "/" + v
    return HREF[key] if MODE == "staging" else preview
BASE = datetime.date.fromisoformat(f"{now_date()[:4]}-{now_date()[4:6]}-{now_date()[6:8]}")   # 데이터의 '오늘'
# 범위는 '국내 상장'으로 묶는다(사장 2026-10-01 — 첫 화면 서브의 '코스피, 코스닥, 코넥스' 나열 대신). 세 시장이 다 들어가는 말이라
# 정확하다(상장 2,685 = 코스피 831 · 코스닥 1,747 · 코넥스 107). 시장 이름을 따로 쓸 때는 셋 다 쓴다 — 둘만 쓰면 틀린 말이 된다
SCOPE = "국내 상장"
# 증권사 리포트가 없는 상장사(GAP) — 우리 데이터가 아니라 바깥 통계라 출처 줄을 단다(사장 2026-10-01 "첫 화면 말고 스크롤했을 때").
# 한국IR협의회 기업리서치센터가 해마다 2월쯤 전년 집계를 낸다 — 그때 scripts/stamp_counts.py 의 GAP 넷을 고친다(첫 화면의 '지난해'도 거기서 센다).

# 스크롤 등장 — .rv 가 화면 높이 90% 선 위로 들어오면 한 번 올라온다(CSS .rv-on .rv · 애플의 시작점 't - 90vh'). 같은 순간 함께 들어온 글끼리만
# 0.08초씩 차례를 두고(최대 0.4초), 이미 지나간 글(앵커·되돌아온 스크롤 자리)은 곧바로 보인다. 어디서든 실패하면 숨김을 풀어 글을 살린다
# 숫자 카운트(.cnt — 58.8% 하나만, 사장 2026-10-01): 나타나는 순간 0에서 최종값까지 1초, 올라오는 움직임과 같은 곡선.
# 원래 글에서 글자마다 시작 자리를 재어(Range — 커닝 · 자간 포함) 그 간격대로 칸을 고정하므로 세는 동안 줄이 흔들리지 않는다.
# 끝나도 원래 글로 되돌리지 않는다 — 되돌리면 사파리가 글자 간격을 다시 계산해 '%'가 끝에서 움직였다(사장 휴대폰 2026-10-01).
# 칸 폭은 em 이라 화면 크기가 바뀌어도 같이 커진다. 세기 시작하면 제목에 aria-label(최종값)을 달고 숫자 칸은 읽는 프로그램에서
# 숨긴다(칸이 한 글자씩 읽히지 않게). 지나친 숫자 · 움직임 줄임 · 글꼴을 받기 전에는 세지 않는다
RV_JS = (
    "(function(){var r=document.documentElement;if(!r.classList.contains('rv-on'))return;"
    "function bz(x){var lo=0,hi=1,t=x,u;for(var i=0;i<24;i++){t=(lo+hi)/2;u=1-t;if(3*u*u*t*.2+3*u*t*t*.2+t*t*t<x)lo=t;else hi=t}"
    "u=1-t;return 3*u*u*t*.7+3*u*t*t+t*t*t}"   # cubic-bezier(.2,.7,.2,1)
    r"function cnt(el,d){var s=el.textContent,m=s.match(/^(\d+)(?:\.(\d+))?(\D*)$/),tn=el.firstChild;"
    "if(!m||!tn||(document.fonts&&document.fonts.status!=='loaded'))return;"
    "var hd=el.parentNode,ip=m[1],fp=m[2]||'',to=parseFloat(ip+(fp?'.'+fp:'')),dp=fp.length,ch=s.split(''),h='',i,b,x=[],"
    "fs=parseFloat(getComputedStyle(el).fontSize),rg=document.createRange();"
    "for(i=0;i<ch.length;i++){rg.setStart(tn,i);rg.setEnd(tn,i+1);b=rg.getBoundingClientRect();x.push([b.left,b.width])}"
    "hd.setAttribute('aria-label',hd.textContent);el.setAttribute('aria-hidden','true');el.style.whiteSpace='nowrap';"
    "for(i=0;i<ch.length;i++)h+='<span>'+ch[i]+'</span>';el.innerHTML=h;var sp=el.children;"
    "for(i=0;i<sp.length;i++)sp[i].style.cssText='display:inline-block;text-align:center;width:'+((i<sp.length-1?x[i+1][0]-x[i][0]:x[i][1])/fs).toFixed(4)+'em';"
    "function show(v){var a=v.toFixed(dp).split('.'),n=ip.length,k;for(i=0;i<n;i++){k=a[0].length-n+i;sp[i].textContent=k>=0?a[0].charAt(k):''}"
    "for(i=0;i<dp;i++)sp[n+1+i].textContent=(a[1]||'').charAt(i)}"
    "show(0);var t0=null;function f(ts){if(t0===null)t0=ts+d*1000;var p=Math.max(0,Math.min(1,(ts-t0)/1000));"
    "if(p<1){show(to*bz(p));requestAnimationFrame(f)}else for(i=0;i<sp.length;i++)sp[i].textContent=ch[i]}"
    "requestAnimationFrame(f)}"
    "try{var io=new IntersectionObserver(function(es){var j=0;for(var k=0;k<es.length;k++){var e=es[k],t=e.target;"
    "if(e.isIntersecting){var d=Math.min(j++,5)*.08;t.style.setProperty('--d',d+'s');t.classList.add('in');io.unobserve(t);"
    "var c=t.querySelector('.cnt');if(c)cnt(c,d)}"
    "else if(e.boundingClientRect.top<0){t.classList.add('in');io.unobserve(t)}}},{rootMargin:'0px 0px -10% 0px'});"
    "var rv=document.querySelectorAll('.rv');for(var k=0;k<rv.length;k++)io.observe(rv[k])}catch(x){r.classList.remove('rv-on')}})();"
)

ORB_JS = r"""(function(){
var cv=document.getElementById('orb');if(!cv||!cv.getContext)return;
var D=JSON.parse(document.getElementById('orbData').textContent),N=D.n,RS=null,i;
/* 모양 — 축을 뒤로 0.3 눕혀 북극이 윗변 너머에 숨는다(경선은 그쪽으로 모이고, 위선은 지평선과 나란한 호가 된다).
   반지름은 PC 화면 폭의 0.64배(최대 1240), 휴대폰은 폭의 1.4배 */
var TL=-.3,ct=Math.cos(TL),st=Math.sin(TL);
var ctx=cv.getContext('2d'),P=null,NP=0,sp=document.createElement('canvas');sp.width=sp.height=32;
var sx=sp.getContext('2d'),g=sx.createRadialGradient(16,16,0,16,16,16);
g.addColorStop(0,'rgba(248,247,244,1)');g.addColorStop(.45,'rgba(248,247,244,.85)');g.addColorStop(1,'rgba(248,247,244,0)');sx.fillStyle=g;sx.fillRect(0,0,32,32);
var G=document.createElement('canvas'),gx=G.getContext('2d');
var root=document.documentElement,W=0,H=0,dpr=1,rad=0,cx=0,cy=0,SZ=1,PD=47,band='#141414',ang=.9,last=0,t0=0,on=false,rz=0,
    red=matchMedia('(prefers-reduced-motion: reduce)').matches,pt=0,pv=0;
function col(){band=getComputedStyle(root).getPropertyValue('--band').trim()||'#141414'}
function rgba(hx,a){var h=hx.replace('#','');if(h.length===3)h=h.replace(/(.)/g,'$1$1');var n=parseInt(h,16);return 'rgba('+(n>>16&255)+','+(n>>8&255)+','+(n&255)+','+a+')'}
/* 규칙적인 점 — 지구본의 경위선처럼 경선 M개와 위선 L개가 만나는 자리마다 점 하나. 경선은 360°를 같은 간격으로, 위선은
   화면에 보이는 위도 띠(lo~hi)를 같은 간격으로 나눈다. 경선이 극 쪽으로 모이고 위선이 둥글게 휘어 구의 입체가 드러난다.
   점의 수는 종목 수가 아니라 간격에서 나온다(사장 2026-10-01 "점 수를 종목 수만큼 넣을 필요는 없어 … 너무 촘촘해 … 점들 사이의
   간격이 완벽한 비율로"). 첫 화면에서 눈이 머무는 빛 띠의 가운데(정면에서 60° 기운 곳, z=.5)에서 이웃한 점이 가로·세로 모두
   시각도 0.9° 떨어지게 M 과 L 을 고른다.
   · 0.9° — 점 사이가 약 1°보다 좁으면 눈은 점을 하나하나 보지 않고 결(texture)로 뭉쳐 본다. 경계는 점 지름 0.25°에서 0.96°,
     0.58°에서 1.05°로 점이 작을수록 조금 좁다(Anobile 외 2015, J Vis 15(5):4). 여기 점은 지름 약 0.05°라 직선으로 늘려 잡아 0.9°.
   · 가로=세로 — 두 방향 간격이 1.5배 넘게 벌어지면 가까운 쪽으로 줄이 져 점이 아니라 선으로 읽힌다(Kubovy 외 1998, 근접성의 법칙).
     빛 띠에서 아래로 내려오면 간격이 조금씩 넓어지고 윤곽 쪽은 좁아진다 — 곡면이 멀어지며 결이 촘촘해지는 것(결의 기울기)이
     구의 입체를 만드니 그대로 둔다.
   · 각도를 픽셀로: 1° = PC 47px(CSS 기준 픽셀이 팔 길이에서 0.0213°) · 휴대폰 34px(웹을 볼 때 눈과 화면 32cm, Bababekova 외 2011) */
function grid(lo,hi){
  var band=hi-lo,gs=.9*PD,M=Math.max(24,Math.round(2*Math.PI*rad*Math.cos(Math.PI/3+TL)/gs)),L=Math.max(4,Math.round(band*rad*.5/gs)),k,j,n=0;
  NP=M*L;P=new Float32Array(NP*3);cv.setAttribute('data-grid',M+'x'+L);
  RS=new Uint8Array(NP);D.r.slice(0,Math.round(NP*D.r.length/N)).forEach(function(r){RS[r%NP]=1});
  for(k=0;k<L;k++){var ph=lo+(k+.5)*band/L,cp=Math.cos(ph),s1=Math.sin(ph);
    for(j=0;j<M;j++,n++){var th=2*Math.PI*j/M;P[n*3]=cp*Math.cos(th);P[n*3+1]=s1;P[n*3+2]=cp*Math.sin(th)}}
}
/* 빛 — 크기가 바뀔 때 한 번만 그려 둔다. 뒤에서 올라오는 새벽빛, 가장자리가 빛 속으로 풀리는 몸, 가장자리를 가운데로
   안팎으로 번지는 대기(선 없음 — 위쪽이 가장 밝고 옆으로 내려가며 옅어진다) */
function light(){
  G.width=cv.width;G.height=cv.height;gx.setTransform(dpr,0,0,dpr,0,0);gx.clearRect(0,0,W,H);
  var top=cy-rad,A=Math.PI*2;
  var b=gx.createRadialGradient(cx,top+rad*.06,0,cx,top+rad*.06,rad*.95);
  b.addColorStop(0,'rgba(255,255,255,.13)');b.addColorStop(.3,'rgba(255,255,255,.05)');b.addColorStop(1,'rgba(255,255,255,0)');
  gx.fillStyle=b;gx.fillRect(0,0,W,H);
  var re=rad*1.025,bd=gx.createRadialGradient(cx,cy,0,cx,cy,re);
  bd.addColorStop(0,rgba(band,1));bd.addColorStop(rad*.9/re,rgba(band,1));bd.addColorStop(1,rgba(band,0));
  gx.fillStyle=bd;gx.beginPath();gx.arc(cx,cy,re,0,A);gx.fill();
  var R=document.createElement('canvas');R.width=G.width;R.height=G.height;var rx=R.getContext('2d');rx.setTransform(dpr,0,0,dpr,0,0);
  var r0=rad*.82,r1=rad*1.3,a=rx.createRadialGradient(cx,cy,r0,cx,cy,r1);
  function at(r,al){a.addColorStop((r-r0)/(r1-r0),'rgba(246,245,242,'+al+')')}
  at(r0,0);at(rad*.93,.045);at(rad*.97,.11);at(rad,.19);at(rad*1.03,.13);at(rad*1.08,.06);at(rad*1.16,.022);at(r1,0);
  rx.fillStyle=a;rx.fillRect(0,0,W,H);
  rx.globalCompositeOperation='destination-in';
  var v=rx.createLinearGradient(0,top-rad*.08,0,top+rad*.85);
  v.addColorStop(0,'rgba(0,0,0,1)');v.addColorStop(.4,'rgba(0,0,0,.6)');v.addColorStop(1,'rgba(0,0,0,.18)');
  rx.fillStyle=v;rx.fillRect(0,0,W,H);
  gx.setTransform(1,0,0,1,0,0);gx.drawImage(R,0,0);
}
/* 한 장 — 빛을 깔고 점을 찍는다. 점은 가장자리에 가까울수록 빛 속으로 사라지고(경계를 만들지 않는다), 윤곽 쪽과 위쪽이 조금 더 밝다.
   최근 14일 안에 새로 쓴 리포트의 비율만큼 점이 천천히 밝아졌다 어두워진다 */
function draw(t){
  if(!t0)t0=t;var e=red?1:Math.min(1,(t-t0)/1800);e=1-Math.pow(1-e,3);
  var oy=(1-e)*50,c=cy+oy;
  ctx.setTransform(1,0,0,1,0,0);ctx.clearRect(0,0,cv.width,cv.height);
  ctx.globalAlpha=e;ctx.drawImage(G,0,Math.round(oy*dpr));ctx.globalAlpha=1;ctx.setTransform(dpr,0,0,dpr,0,0);
  pv+=(pt-pv)*.05;var qq=ang+pv,ca=Math.cos(qq),sa=Math.sin(qq);
  for(i=0;i<NP;i++){
    var x=P[i*3],y=P[i*3+1],z=P[i*3+2],x1=x*ca-z*sa,z1=x*sa+z*ca,y2=y*ct-z1*st,z2=y*st+z1*ct;
    if(z2<=0)continue;var px=cx+x1*rad,py=c-y2*rad;if(py<-4||py>H+4||px<-4||px>W+4)continue;
    var f=1-z2,s=Math.min(1,z2/.32),fade=s*s*(3-2*s),al=Math.min(1,(.3+.45*f*f)*(.55+.45*(y2+1)/2)*fade*e*1.25);
    if(RS[i])al=Math.min(1,al+.3*(.5+.5*Math.sin(t*.0014+i*1.7))*fade*e);
    if(al<.01)continue;ctx.globalAlpha=al;ctx.drawImage(sp,px-SZ,py-SZ,SZ*2,SZ*2)
  }
  ctx.globalAlpha=1
}
function fit(){
  var bx=cv.getBoundingClientRect(),V=cv.parentNode.getBoundingClientRect().height;dpr=Math.min(window.devicePixelRatio||1,2);
  W=bx.width;H=bx.height;cv.width=Math.round(W*dpr);cv.height=Math.round(H*dpr);var EX=H-V,T;
  if(W>820){rad=Math.min(W*.64,1240);T=100;SZ=1.2;PD=47}else{rad=W*1.4;T=64;SZ=1.05;PD=34}
  cx=W/2;cy=EX+T+rad;
  /* 보이는 위도 — 캔버스 아래쪽(92%)에서 보이는 가장 낮은 위도부터, 꼭대기 너머로 넘어가는 위도까지 */
  var vmin=Math.max(-1,Math.min(1,(cy-H*.92)/rad));
  grid(Math.max(-Math.PI/2,Math.asin(vmin)+TL-.03),Math.min(Math.PI/2,Math.PI/2+TL+.03));col();light();draw(performance.now())
}
function tick(t){if(!on)return;if(!last||t-last>=32){ang+=(last?Math.min(t-last,64):32)*.00004;last=t;draw(t)}requestAnimationFrame(tick)}
function go(v){if(red||v===on)return;on=v;last=0;if(v)requestAnimationFrame(tick)}
fit();addEventListener('resize',function(){cancelAnimationFrame(rz);rz=requestAnimationFrame(fit)});
new MutationObserver(function(){col();light();if(!on)draw(performance.now())}).observe(root,{attributes:true,attributeFilter:['data-theme']});
/* 마우스가 있으면 행성이 손을 따라 아주 조금 돈다 */
if(matchMedia('(pointer:fine)').matches)addEventListener('mousemove',function(ev){pt=(ev.clientX/innerWidth-.5)*.5},{passive:true});
if('IntersectionObserver' in window)new IntersectionObserver(function(en){go(en[0].isIntersecting&&!document.hidden)}).observe(cv);else go(true);
document.addEventListener('visibilitychange',function(){go(!document.hidden&&cv.getBoundingClientRect().bottom>0)})
})();"""

# 갱신 절 그림 — 1년 공시 시계(cyc() 가 자리와 자료를 두고 여기서 그린다). 오늘은 방문자 화면이 한국 시간(UTC+9, 서머타임 없음)으로
# 정하므로 1월 1일 0시가 지나면 저절로 다음 해 시계가 된다. 페이지를 연 채 자정을 넘겨도 다시 그린다(다음 자정에 맞춘 타이머 · 탭으로
# 돌아올 때). 그해 자료가 없으면(페이지를 다섯 해 넘게 다시 만들지 않았을 때) 가장 가까운 해를 오늘 표시와 기한 날짜 없이 그린다.
# 크기는 상자 폭에서 나온다(420px 아래는 작은 판). 색은 글자색 하나의 농도뿐이라 테마를 바꿔도 다시 그리지 않는다. 움직이지 않는다
CYC_JS = r"""(function(){
var fg=document.getElementById('cyc'),box=document.getElementById('cycBox'),el=document.getElementById('cycData');if(!fg||!box||!el)return;
var A=JSON.parse(el.textContent),Y=A.years,ks=Object.keys(Y).sort(),D=null,ti=-1,day='';
/* 영어 화면(staging/i18n.js)이면 처음부터 영어로 그린다 — 그린 뒤 바꾸면 fit() 이 잰 글자 폭이 어긋난다 */
var EN=!!(A.te&&window.KOSi18n&&KOSi18n.lang==='en'),T=EN?A.te:A.t,MN=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
function wn(k,w){return EN?A.te.wins[k]:w[0]}
function fill(s,o){return s.replace(/\{(\w+)\}/g,function(m,k){return k in o?o[k]:k==='M'&&'m' in o?MN[o.m-1]:m})}
function pick(){var k=new Date(Date.now()+324e5),y=k.getUTCFullYear(),s=String(y),c;
  if(Y[s]){D=Y[s];ti=Math.round((Date.UTC(y,k.getUTCMonth(),k.getUTCDate())-Date.UTC(y,0,1))/864e5)}
  else{D=Y[y>+ks[ks.length-1]?ks[ks.length-1]:ks[0]];ti=-1}
  c=D.y+':'+ti;if(c===day)return false;day=c;return true}
function f(v){return v.toFixed(2)}
function tx(c,x,y,sz,wt,op,al,s,mid){return '<text'+(c?' class="'+c+'"':'')+' x="'+f(x)+'" y="'+f(y)+'" font-size="'+sz+'" font-weight="'+wt+'"'+
  (op<1?' fill-opacity="'+op+'"':'')+' text-anchor="'+al+'"'+(mid?' dominant-baseline="central"':'')+'>'+s+'</text>'}
function side(dx,out){return Math.abs(dx)<.3?'middle':((dx>0)===out?'start':'end')}   // 원 바깥 글은 바깥으로, 안쪽 글은 안쪽으로 뻗는다
function draw(){
  var S=box.clientWidth;if(!S||!D)return;
  var sm=S<420,cx=S/2,cy=S/2,R=S/2-(sm?22:28),rw=R*.8,h='',i,k,p,q,an=0,nx=-1;
  function a(d){return d/D.n*2*Math.PI-Math.PI/2}
  function px(r,t){return [cx+r*Math.cos(t),cy+r*Math.sin(t)]}
  /* 바깥 원 — 한 해의 길. 같은 간격의 점이고 자료가 아니다(거래일을 그렸다가 뺐다 — 사장 2026-10-01 "필요한 정보도 아닌데").
     점의 말투는 첫 화면 행성과 같다. 간격은 컴퓨터 8px · 휴대폰 6px(어느 쪽이든 160개 안팎) — 더 좁히면 점이 아니라 점선으로 읽힌다.
     오늘까지는 진하게, 남은 날 쪽은 옅게 */
  var dr=sm?.95:1.15,N=Math.round(2*Math.PI*R/(sm?6:8)),past='',fut='';
  for(i=0;i<N;i++){var u=(i+.5)/N;p=px(R,u*2*Math.PI-Math.PI/2);
    var c='<circle cx="'+f(p[0])+'" cy="'+f(p[1])+'" r="'+dr+'"/>';if(ti>=0&&u*D.n<ti+.5)past+=c;else fut+=c}
  h+='<g fill="currentColor" fill-opacity=".72">'+past+'</g><g fill="currentColor" fill-opacity=".22">'+fut+'</g>';
  /* 달 이름 — 분기 첫 달 넷만. 제출 기간이 모두 이 달 1일에 시작한다(사장 2026-10-01 — 1월, 4월, 7월, 10월) */
  var MS=[0,31,59,90,120,151,181,212,243,273,304,334],lp=D.n===366?1:0;
  [0,3,6,9].forEach(function(m){var t=a(MS[m]+(m>1?lp:0));p=px(R+(sm?13:16),t);
    h+=tx('',p[0],p[1],sm?10.5:11.5,500,.62,side(Math.cos(t),true),fill(T.mon,{m:m+1}),1)});
  /* 정기보고서 제출 기간 — 선과 기한의 점. 지난 기간은 옅게 이름만, 다가오는 기한 하나만 날짜를 단다 */
  var fl=sm?10.5:12,fd=sm?11.5:13.5;
  if(ti>=0)for(k=0;k<D.win.length;k++)if(D.win[k][2]>=ti){nx=k;break}
  D.win.forEach(function(w,k){var a0=a(w[1]),a1=a(w[2]+1),p0=px(rw,a0),p1=px(rw,a1),done=ti>=0&&w[2]<ti,anc=Math.cos(a1)>0?'end':'start';
    h+='<path d="M'+f(p0[0])+' '+f(p0[1])+'A'+f(rw)+' '+f(rw)+' 0 0 1 '+f(p1[0])+' '+f(p1[1])+'" fill="none" stroke="currentColor"'+(done?' stroke-opacity=".3"':'')+' stroke-width="'+(sm?1.5:1.8)+'"/>';
    h+='<circle cx="'+f(p1[0])+'" cy="'+f(p1[1])+'" r="'+(sm?2.8:3.3)+'" fill="currentColor"'+(done?' fill-opacity=".3"':'')+' class="ring"/>';
    q=px(rw-(sm?11:14),a1);
    if(k===nx)h+=tx('n1',q[0],q[1]-fd*.38,fl,500,.62,anc,wn(k,w))+tx('n2',q[0],q[1]+fd*.98,fd,600,1,anc,fill(T.due,{m:w[3],d:w[4]}));
    else h+=tx('',q[0],q[1],fl,500,done?.45:.62,anc,wn(k,w),1)});
  /* 오늘 — 점 하나와 글자. 글자는 원 바깥, 달 이름과 같은 줄에 둔다(사장 2026-10-03 — 안쪽과 바깥 중 나은 쪽을 판단해 정하라는 지시).
     오늘은 바깥 원(한 해의 길) 위의 한 점이라, 같은 원의 표지인 달 이름처럼 바깥에 둬야 '바깥은 날짜, 안쪽은 제출 기간'으로 읽힌다.
     안쪽에 두면 제출 기간 선의 머리에 붙어 그 선의 이름처럼 읽혔고, 한국어는 넓은 화면에서 안쪽 · 휴대폰에서 바깥으로 오갔다 */
  if(ti>=0){an=a(ti+.5);p=px(R,an);
    h+='<circle cx="'+f(p[0])+'" cy="'+f(p[1])+'" r="'+(sm?3.4:4)+'" fill="currentColor" class="ring"/>';
    q=px(R+(sm?13:16),an);h+=tx('td',q[0],q[1],sm?10.5:11.5,600,1,side(Math.cos(an),true),T.today,1)}
  /* 가운데 — 해 */
  h+='<text x="'+f(cx)+'" y="'+f(cy)+'" font-size="'+(sm?22:30)+'" font-weight="400" text-anchor="middle" dominant-baseline="central" letter-spacing="-.02em">'+D.y+'</text>';
  box.innerHTML='<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 '+S+' '+S+'" aria-hidden="true">'+h+'</svg>';
  try{fit(box.firstChild,cx,cy,R,an,sm)}catch(e){}
  /* 읽는 프로그램의 설명도 그해 것으로 */
  fg.setAttribute('aria-label',fill(T.label,{y:D.y})+(nx>=0?' '+fill(T.next,{w:wn(nx,D.win[nx]),m:D.win[nx][3],d:D.win[nx][4]}):''))
}
/* 자리 다듬기 — 그린 뒤 글자의 실제 크기를 재어, 다가오는 기한의 글(.n1 .n2)과 '오늘'(.td)이 다른 글자, 점, 선과 닿으면 닿지 않는
   가장 가까운 자리로 옮긴다. 기한의 글은 작은 휴대폰에서 주로 움직이고, '오늘'은 분기 첫날 무렵 달 이름을 비켜 움직인다
   (두 해 모든 날 × 폭 12가지 × 한국어 · 영어로 잼 — 닿는 날 · 화면 밖 0) */
function fit(sv,cx,cy,R,an,sm){
  var ob=[],n1=sv.querySelector('.n1'),n2=sv.querySelector('.n2'),td=sv.querySelector('.td'),k;
  function bb(e,m){var r=e.getBBox();m=m||0;return [r.x-m,r.y-m,r.x+r.width+m,r.y+r.height+m]}
  /* 화면 양 끝(4px 안쪽)을 넘는 자리는 쓰지 않는다 — 그림 상자 밖(달 이름이 걸치는 여백)은 괜찮지만 화면 밖은 잘린다
     (영어 'Today' 가 작은 휴대폰에서 왼쪽 끝에 걸렸다). 그림은 1:1 크기라 화면 거리를 그대로 쓴다 */
  var sr=sv.getBoundingClientRect(),lo=4-sr.left,hi=2*cx+(document.documentElement.clientWidth-sr.right)-4;
  function ok(b){if(b[0]<lo||b[2]>hi)return false;
    for(var j=0;j<ob.length;j++){var o=ob[j];if(b[0]<o[2]&&o[0]<b[2]&&b[1]<o[3]&&o[1]<b[3])return false}return true}
  [].forEach.call(sv.querySelectorAll('circle'),function(c){var r=+c.getAttribute('r')+(c.getAttribute('class')?2.25:.5),x=+c.getAttribute('cx'),y=+c.getAttribute('cy');ob.push([x-r,y-r,x+r,y+r])});
  [].forEach.call(sv.querySelectorAll('path'),function(p){var n=p.getTotalLength(),w=+p.getAttribute('stroke-width')/2+1;
    for(var l=0;l<=n;l+=2){var q=p.getPointAtLength(l);ob.push([q.x-w,q.y-w,q.x+w,q.y+w])}});
  var tb=[];   // 글자 상자 — '오늘'은 옆 글자와 가로로 한 글자 가까이 띄운다(붙으면 '1월 오늘' · '오늘 7월'이 한 덩이로 읽혔다)
  [].forEach.call(sv.querySelectorAll('text'),function(t){if(t!==n1&&t!==n2&&t!==td){var b=bb(t,2);ob.push(b);tb.push(b)}});
  if(n1){var u=bb(n1),v=bb(n2),b=[Math.min(u[0],v[0]),Math.min(u[1],v[1]),Math.max(u[2],v[2]),Math.max(u[3],v[3])],best=null;
    if(!ok(b)){var sy=(b[1]+b[3])/2<cy?-1:1,sx=(b[0]+b[2])/2<cx?1:-1,bd=1e9,dx,dy,d;
      for(dx=-30;dx<=30;dx+=2)for(dy=-60;dy<=60;dy+=2){d=dx*dx+dy*dy+(dy*sy<0?.5:0)+(dx*sx<0?.25:0);   // 같은 거리면 가운데의 해에서 멀어지는 쪽
        if(d<bd&&ok([b[0]+dx,b[1]+dy,b[2]+dx,b[3]+dy])){bd=d;best=[dx,dy]}}
      if(best){[n1,n2].forEach(function(t){t.setAttribute('x',f(+t.getAttribute('x')+best[0]));t.setAttribute('y',f(+t.getAttribute('y')+best[1]))});
        b=[b[0]+best[0],b[1]+best[1],b[2]+best[0],b[3]+best[1]]}}
    ob.push([b[0]-2,b[1]-2,b[2]+2,b[3]+2]);tb.push(ob[ob.length-1])}
  if(td){var t0=bb(td),w=t0[2]-t0[0],y0=+td.getAttribute('y'),o0=t0[1]-y0,o1=t0[3]-y0,ri=R-(sm?11:14),ro=R+(sm?13:16),s=(sm?15:16)/R,c=[];
    function at(r,t,out){return [cx+r*Math.cos(t),cy+r*Math.sin(t),side(Math.cos(t),out)]}
    c.push(at(ro,an,true));   // 바깥(처음 자리) → 바깥에서 달 이름을 비켜 위아래로 → 바깥이 막히면(달 이름 · 화면 끝) 안쪽
    for(k=1;k<=5;k++)c.push(at(ro,an-k*8/ro,true),at(ro,an+k*8/ro,true));
    for(k=1;k<=6;k++)c.push(at(ri,an-k*s,false),at(ri,an+k*s,false));
    for(k=0;k<=4;k++)c.push(at(R*.8-(sm?11:14),an-k*s,false),at(R*.8-(sm?11:14),an+k*s,false));   // 마지막으로 제출 기간 선 안쪽(4월 초 작은 화면 — 바깥은 달 이름과 화면 끝, 그 사이는 선에 막힌다)
    var g=sm?7:8;
    function far(b){for(var j=0;j<tb.length;j++){var o=tb[j];if(b[0]-g<o[2]&&o[0]<b[2]+g&&b[1]<o[3]&&o[1]<b[3])return false}return true}
    /* 바깥 자리(c[0]~c[10])가 화면 끝을 넘으면 넘는 만큼 화면 안으로 당겨 본다 — 원의 점 · 달 이름과 닿으면 ok 가 거른다
       (영어 'Today' 가 폭 414px 의 4월 2일 · 10월 1일에 화면 끝에 막혀 안쪽으로 들어갔다) */
    var mv=false;
    for(k=0;k<c.length;k++){var q=c[k],x0=q[2]==='end'?q[0]-w:q[2]==='middle'?q[0]-w/2:q[0],
        sh=k<11?(x0<lo?lo-x0:x0+w>hi?hi-x0-w:0):0,b1=[x0+sh,q[1]+o0,x0+sh+w,q[1]+o1];
      if(ok(b1)&&far(b1)){if(sh){c[k]=[q[0]+sh,q[1],q[2]];mv=true}break}}
    if(k===c.length)k=11;   // 어디에도 안 맞으면 안쪽 첫 자리 c[11](바깥은 화면 끝에서 잘릴 수 있다)
    if(k||mv){q=c[k];td.setAttribute('x',f(q[0]));td.setAttribute('y',f(q[1]));td.setAttribute('text-anchor',q[2])}}
}
function wait(){return 864e5-(Date.now()+324e5)%864e5+500}
function tick(){if(pick())draw();setTimeout(tick,wait())}
pick();draw();setTimeout(tick,wait());
if('ResizeObserver' in window)new ResizeObserver(function(){draw()}).observe(box);else addEventListener('resize',draw);
if(document.fonts&&document.fonts.addEventListener)document.fonts.addEventListener('loadingdone',function(){draw()});   // 글꼴이 늦게 오면 다시 잰다
document.addEventListener('visibilitychange',function(){if(!document.hidden&&pick())draw()})
})();"""

# 브리핑 띠 그림 — 개장 전 여의도의 새벽(사장 2026-10-02). 처음 시안(점묘)을 사장이 다시 골라 "여기서 발전시키되 선보다는 점" 이라 해
# 그 판을 바탕으로 다시 그렸다 — 그 사이의 규칙 점 + 띠 색 실루엣 판, 헤드컷 선 판은 버렸다. 강북에서 남쪽으로 본 여의도이고, 해는 아직
# 지평선 아래, 높은 층에만 첫 햇빛이 닿은 몇 분이다. 모두 점이다(선 없음 — 안테나와 지붕선도 점을 늘어놓았다). 하늘과 강물은 고르게 흩어진
# 점(포아송 원판 + 세 번 펴기 · 밝을수록 촘촘), 건물은 재료마다 결이 다른 격자 점(유리 탑 세로줄 · 63빌딩과 전경련회관 가로줄 · LG 고른 격자)이고
# 밝을수록 점이 크다. 점은 펜으로 찍은 듯한 또렷한 원이다 — 부드러운 점은 손가락으로 키우면 번져 'AI 티'로 읽혔다(확대 배율로 다시 그린다).
# 덧붙인 것은 두지 않는다 — 산 능선 · 나무 줄 · 가로등 · 임의로 켠 창(사장 "관악산, 나무 이런 걸 집어넣는 게 디테일이 아니야").
# 디테일은 건물마다 실제 외관에서 — 63빌딩 2단 철탑 · 꼭대기 띠 · 피난층 두 줄 · 해 쪽 좁은 면, 파크원 지붕 위로 솟는 틀 기둥과 꼭대기 판,
# 쓰리 IFC 접힌 면의 밝기 차와 원반 지붕, 원 IFC 비스듬한 지붕, LG 트윈타워 계단 어깨, 전경련회관 톱니 모서리, TP 타워 넓어지는 모자.
# 63빌딩만 금빛 유리라 물에 밝게 비친다. 해 자리의 아주 옅은 빛(5%)은 첫 화면 행성 뒤의 빛과 같은 방식이고 건너편 둑에서 끊긴다.
# 금빛 비교안(63빌딩과 그 반사만 230,205,165)은 강조색이라 사장이 정하기 전에는 넣지 않는다(디자인 헌장).
# 띠가 화면 가까이 올 때 처음 그리고(첫 화면을 여는 데 시간을 쓰지 않는다), 계산을 네 작업으로 나눠 한 번에 오래 멈추지 않으며(처리 속도
# 1/4 휴대폰에서 가장 긴 멈춤 0.05초), 다 그린 뒤 한 번에 바꾼다. 크기 · 배율이 바뀔 때만 다시 그리고 움직이지 않는다. 테마는 그림에 쓰지
# 않는다(띠는 두 테마 모두 어둡다). 14가지 화면 크기 × 라이트 · 다크에서 글과 겹친 화소 0
DAWN_JS = r"""(function(){
var cv=document.getElementById('dawn');if(!cv||!cv.getContext)return;
var ctx=cv.getContext('2d'),one=matchMedia('(max-width:820px)'),W=0,H=0,dpr=1,L=null,last='';
function sm(a,b,x){var t=Math.max(0,Math.min(1,(x-a)/(b-a)));return t*t*(3-2*t)}
function hh(a,b){var x=(a*374761393+b*668265263)|0;x=Math.imul(x^(x>>>13),1274126177);x^=x>>>16;return (x>>>0)/4294967296}   // 고정 해시 — 늘 같은 그림
function rnd(s){return function(){s=s+0x6D2B79F5|0;var t=Math.imul(s^s>>>15,1|s);t=t+Math.imul(t^t>>>7,61|t)^t;return((t^t>>>14)>>>0)/4294967296}}
function vn(x,y,s){var i=Math.floor(x),j=Math.floor(y),fx=x-i,fy=y-j;fx=fx*fx*(3-2*fx);fy=fy*fy*(3-2*fy);var o=s*7919;
  var a=hh(i+o,j),b=hh(i+1+o,j),c=hh(i+o,j+1),d=hh(i+1+o,j+1);return 2*((a+(b-a)*fx)*(1-fy)+(c+(d-c)*fx)*fy)-1}   // 부드러운 잡음(-1~1, 고정)

/* ── 찍기 ── 점은 또렷한 원 — 펜으로 찍은 점처럼 가장자리만 부드럽다. 밝기(1/48)별로 모아 한 경로로 한 번에 채운다(같은 밝기의 점이
   겹치면 덮인 자리만 남는다). 반지름은 부드러운 점과 같은 빛의 양이 되게 0.69배 */
var DS={},NDOT=0;
function dot(x,y,r,a){if(a<.03||r<=0)return;var k=Math.max(1,Math.min(48,Math.round(a*48)));(DS[k]||(DS[k]=[])).push(x,y,r*.69);NDOT++}
function paint(){ctx.fillStyle='rgb(248,247,244)';for(var k in DS){var s=DS[k];ctx.globalAlpha=k/48;ctx.beginPath();for(var i=0;i<s.length;i+=3){ctx.moveTo(s[i]+s[i+2],s[i+1]);ctx.arc(s[i],s[i+1],s[i+2],0,6.2832)}ctx.fill()}ctx.globalAlpha=1}

/* ── 자리 ── 넓은 화면은 63빌딩 왼쪽 끝을 글 단 오른쪽 끝 + 48 밖에 두고 띠가 낮으면 배율을 0.75까지 줄인다.
   한 열은 배율 0.85 × 폭 ÷ 390(최대 1)으로 63빌딩 왼쪽 끝을 글 왼쪽 선에 맞춘다(오른쪽 탑은 잘려도 된다). 물가는 띠 아래 끝에서 96 위 —
   #brief>.w 의 아래 여백(52 + 305 × 배율)이 그 위에 가장 높은 탑과 글과의 틈 28 을 남긴다. 띠가 한 화면 높이라 더 길면(태블릿 세로)
   그림은 아래에 붙고 남는 자리는 하늘이 된다 */
function layout(t,b){
  var o={},tr=t?t.right-b.left:0,tl=t?t.left-b.left:20,tb=t?t.bottom-b.top:0;
  if(!one.matches){o.yw=H-140;o.s=Math.max(.75,Math.min(1,(o.yw-120)/305));o.dx=Math.max((W-1440)/2,tr+48-640*o.s);o.R0=1.2;o.sp=3.2;o.tr=tr+24}
  else{o.s=Math.min(1,.85*W/390);o.dx=tl-640*o.s;o.yw=Math.max(H-96,tb+28+305*o.s);o.R0=1;o.sp=2.8;o.tr=W}
  o.X=function(x){return o.dx+x*o.s};o.h=function(v){return v*o.s};o.k=Math.sqrt(o.s);o.sx=o.X(560);o.tb=tb;
  return o;
}

/* ── 하늘 ── 지평선 전체에 낮게 깔린 빛, 해가 오를 자리의 둥근 빛, 얇은 구름 띠 셋(해 위로 길게, 양 끝이 가늘어지고 살짝 휜다) */
var CL=[[-330,380,34,5.5,.62,.3],[-200,170,63,3,.45,1.7],[120,520,21,3.2,.4,2.6]];
function skyT(x,z){if(z<=0)return 0;var s=L.s,dx=x-L.sx,e1=dx/(270*s),e2=dx/(520*s),e3=dx/(700*s),
  T=.62*Math.exp(-e1*e1-z/(34*s))+.18*Math.exp(-e2*e2-z/(50*s))+.30*(1+.30*Math.exp(-e3*e3))*Math.exp(-z/(62*s)),i;
  for(i=0;i<CL.length;i++){var c=CL[i],u=(dx-c[0]*s)/((c[1]-c[0])*s);if(u<0||u>1)continue;
    var yc=c[2]*s+2.2*s*Math.sin(u*3.1+c[5])+1.5*s*Math.sin(u*9.3+c[5]*2),w=c[3]*s*Math.pow(Math.sin(Math.PI*u),.7)+.01;T*=1-c[4]*Math.exp(-Math.pow((z-yc)/w,2))}
  return Math.min(1,T*(.62+.38*sm(-60*s,300*s,x)))}

/* ── 건물 ── 윤곽(앞 건물은 어둡게 비운다 · 먼 건물은 하늘의 점을 성기게) */
var B=[],CB=[],CH=[];   // B {x0,x1,zt(x),haze,rv(x,z)} · CB/CH 세로 1px 칸마다 그 칸에 걸친 건물(앞 건물부터) · 먼 건물
function reg(b){var c=b.haze?CH:CB,i0=Math.max(0,Math.floor(b.x0-1)),i1=Math.min(c.length-1,Math.floor(b.x1+1));for(var i=i0;i<=i1;i++)c[i].push(b)}
function colAt(c,x){var i=Math.floor(x);return i>=0&&i<c.length?c[i]:[]}
function inB(x,z,m){var c=colAt(CB,x);for(var i=0;i<c.length;i++){var b=c[i];if(x>b.x0-m&&x<b.x1+m&&z<b.zt(x)+m)return b}return null}
function hazeAt(x,z){var c=colAt(CH,x),f=1;for(var i=0;i<c.length;i++){var b=c[i];if(x>b.x0&&x<b.x1&&z<b.zt(x))f=Math.min(f,b.haze)}return f}
function hid(x,z,me){var c=colAt(CB,x);for(var i=0;i<c.length;i++){var b=c[i];if(b===me)return false;if(x>b.x0-.4&&x<b.x1+.4&&z<b.zt(x)+.4)return true}return false}   // 앞(먼저 넣은) 건물에 가렸나

/* 격자 점 — 결 방향 'h'(가로줄: 점은 촘촘, 줄은 성기게) · 'v'(세로줄) · 'g'(고른 격자). tone(x,z) → 투명도 */
function face(x0,x1,z0,z1,st,tone,me,o){o=o||{};var yw=L.yw,k=L.k,R=L.R0,a,x,z,i,j,xs=[],zs=[];
  var p1=st==='h'?Math.max(2.5,2.6*k):st==='v'?Math.max(4,4.6*k):Math.max(2.8,(o.cs||4.6)*k),   // 가로 간격
      p2=st==='h'?Math.max(3.6,4.1*k):st==='v'?Math.max(2.5,2.7*k):Math.max(2.7,(o.rs||4)*k);    // 세로 간격
  if(o.p1)p1=o.p1;if(o.p2)p2=o.p2;
  var nx=Math.max(1,Math.round((x1-x0)/p1)),dxx=(x1-x0)/nx;for(i=0;i<nx;i++)xs.push(x0+(i+.5)*dxx);
  for(z=z0+p2*.6;z<z1;z+=p2)zs.push(z);
  for(j=0;j<zs.length;j++)for(i=0;i<xs.length;i++){x=xs[i];z=zs[j];if(o.zt&&z>o.zt(x)-p2*.3)continue;a=tone(x,z,i,j,xs.length);if(a<.035)continue;if(hid(x,z,me))continue;
    dot(x,yw-z,R*(o.z||1)*(.86+.18*Math.min(1,a)),Math.min(1,a))}
  return {xs:xs,zs:zs}}
/* 그물판 점 — 넓이가 밝기에 비례(반지름 ∝ √밝기). 가장 작은 점(최대의 0.4배) 아래로는 크기 대신 옅어진다 */
function hd(x,y,a,z){a=Math.min(1,a);var rm=L.R0*1.12*(z||1),r=rm*Math.sqrt(a),r0=rm*.4;if(r<r0){dot(x,y,r0,.92*a/.16);return}dot(x,y,r,.92)}
function col1(x,z0,z1,step,tone,me,z){for(var q=z0;q<=z1+1e-6;q+=step){var a=tone(q);if(a<.035||hid(x,q,me))continue;hd(x,L.yw-q,a,z||.9)}}   // 세로로 늘어선 점 한 줄
function row1(x0,x1,z,step,tone,me,zz){var n=Math.max(1,Math.round((x1-x0)/step));for(var i=0;i<=n;i++){var x=x0+(x1-x0)*i/n,a=tone(x);if(a<.035||hid(x,z,me))continue;hd(x,L.yw-z,a,zz||.9)}}

/* 높이에 따른 첫 햇빛 — 위층부터(start 위에서 밝아진다) */
function lit(light,start,hy){return light*Math.pow(sm(start,1,hy),1.3)}

/* 탑 하나 — 처음 판과 같은 결: 'v' 유리 탑은 세로줄(줄 사이 4.6, 줄 안의 점 2.7), 'h' 63빌딩은 가로줄, 'g' 창이 뚫린 탑은 고른 격자.
   양 끝 줄이 곧 윤곽이다. 왼쪽 끝 줄은 해 쪽 모서리라 먼저 빛난다(rim) */
function tower(o){var x0=L.X(o.x0),x1=L.X(o.x1),Ht=L.h(o.h),k=L.k,yw=L.yw,xs=[],zs=[],i,j,nx,me;
  me={x0:x0,x1:x1,zt:o.zt?function(x){return o.zt(x,x0,x1,Ht)}:function(){return Ht},haze:0};
  if(o.st==='h'){var ls=Math.max(3.6,4.1*k),st=Math.max(2.5,2.6*k);nx=Math.max(2,Math.round((x1-x0-1)/st));for(i=0;i<nx;i++)xs.push(x0+.5+(i+.5)*(x1-x0-1)/nx);for(var z=ls*.7;z<Ht+L.h(30);z+=ls)zs.push(z)}
  else if(o.st==='g'){var cs=Math.max(2.8,(o.cs||4.6)*k),rs=Math.max(2.7,(o.rs||4)*k);nx=Math.max(1,Math.round((x1-x0-1)/cs));for(i=0;i<nx;i++)xs.push(x0+.5+(i+.5)*(x1-x0-1)/nx);for(var z2=rs*.8;z2<Ht+L.h(30);z2+=rs)zs.push(z2)}
  else{var ls2=Math.max(4,4.6*k),st2=Math.max(2.5,2.7*k);nx=Math.max(2,Math.round((x1-x0-1.8)/ls2)+1);for(i=0;i<nx;i++)xs.push(x0+.9+(x1-x0-1.8)*i/(nx-1));for(var z3=st2*.6;z3<Ht+L.h(30);z3+=st2)zs.push(z3)}
  for(j=0;j<zs.length;j++)for(i=0;i<xs.length;i++){var x=xs[i],zz=zs[j];if(zz>me.zt(x)-.6)continue;var hy=Math.min(1,zz/Ht),u=(x-x0)/Math.max(1,x1-x0),a=o.tone?o.tone(u,hy,i,j,x,zz):lit(o.light,o.start,hy);
    if(o.rim&&i===0)a=Math.max(a,o.rim*Math.pow(sm(o.start-.2,1,hy),1.1));
    if(a<.035||hid(x,zz,me))continue;hd(x,yw-zz,a,o.zd)}
  me.rv=function(x,z){var hy=Math.min(1,z/Ht),u=Math.max(0,Math.min(1,(x-x0)/Math.max(1,x1-x0)));if(o.mirror)return o.mirror*Math.max(0,o.tone(u,hy,1,0,x,z));return o.refl!=null?o.refl:.45*(o.tone?o.tone(.3,hy,1,0,x,z):lit(o.light,o.start,hy))+.015};
  B.push(me);if(o.after)o.after(x0,x1,Ht,me,xs,zs);reg(me);return me}
function haze(x0u,x1u,hu,f,zt){var x0=L.X(x0u),x1=L.X(x1u),Ht=L.h(hu),b={x0:x0,x1:x1,zt:zt?function(x){return zt(x,x0,x1,Ht)}:function(){return Ht},haze:f};B.push(b);reg(b)}

/* 장면 — 강북에서 남쪽으로 본 여의도(왼쪽이 동쪽). 처음 판의 배치와 순서를 따르고, 앞에 선 건물부터 넣는다(뒤 건물의 점은 가려진다) */
function scene(){var Q=[];
  /* 63빌딩 — 금빛 유리, 가로줄. 밑동부터 꼭대기까지 밝아지고 오른쪽 끝은 그늘. 해 쪽(왼쪽) 좁은 면은 홈 둘이 있는 세로 띠로
     가장 밝고, 피난층 둘(.30 · .60)과 꼭대기 간판 띠는 한 줄씩 어둡다. 지붕 위 낮은 기계실과 2단 철탑, 끝의 항공등 */
  tower({x0:640,x1:692,h:230,st:'h',refl:.62,tone:function(u,hy){if(hy>.932&&hy<.968)return 0;var a=(.14+.78*Math.pow(hy,.95))*(1.08-.22*u)*(1+.13*Math.sin((u*.55+hy*2.1)*6.283*1.6+.8)+.06*vn(u*5,hy*14,4));
      if(Math.abs(hy-.30)<.012||Math.abs(hy-.60)<.012)a*=.3;if(u>.84)a*=.55;if(u<.27){if((u>.075&&u<.115)||(u>.16&&u<.2))return 0;a=Math.max(a,Math.pow(sm(.2,1,hy),1.1))*1.04}return a},
    after:function(x0,x1,Ht,me){var gd=[x0,x1];L.gold=gd;var mx0=x0+(x1-x0)*.12,mx1=x0+(x1-x0)*.86,st=Math.max(2.4,2.6*L.k);
      row1(mx0,mx1,Ht+L.h(3),st,function(x){return .5-.22*(x-mx0)/(mx1-mx0)},null,.8);
      var c=x0+(x1-x0)*.3,zb=Ht+L.h(3.4),Mh=L.h(22),z1=zb+Mh*.5,q;
      for(q=0;q<=1.0001;q+=.2){var zz=zb+(z1-zb)*q,w=L.h(1.5)*(1-q)+L.h(.45)*q;dot(c-w,L.yw-zz,L.R0*.66,.72);dot(c+w,L.yw-zz,L.R0*.66,.46)}
      for(q=.2;q<.95;q+=.2)dot(c,L.yw-(z1+Mh*.5*q),L.R0*(.68-.2*q),.8-.25*q);
      L.lights.push([c,L.yw-(z1+Mh*.5+L.h(1)),1])}});
  /* 파크원 B · A — 유리는 세로줄, 붉은 틀 넷(양 끝과 가운데 둘)은 밑동부터 꼭대기 너머까지 촘촘히 늘어선 점(해 쪽이 밝다).
     꼭대기는 닫힌 상자 위의 넓은 판 */
  function parc(x0,x1,h,light,start,box,plate,lamp){tower({x0:x0,x1:x1,h:h,st:'v',light:light,start:start,rim:0,
    tone:function(u,hy){var c=Math.abs(u-.5);if(c<.07)return 0;return lit(light,start,hy)*(1-.15*u)},
    after:function(X0,X1,Ht,me){var rs=Math.max(1.9,2.1*L.k),w=X1-X0,cm=X0+w*.5,fx=[X0+L.h(.8),cm-w*.05,cm+w*.05,X1-L.h(.8)];
      fx.forEach(function(x,k){col1(x,rs*.5,Ht+L.h(2),rs,function(z){var hy=Math.min(1,z/Ht);return (k===0||k===2?.66:.38)*(.18+.82*Math.pow(sm(.25,1,hy),1.2))},me,.88)});
      var bw=w*box,pw=w*plate,cb=X0+w*.5,bh=L.h(6);
      for(var z=Ht+L.h(2.2);z<Ht+bh;z+=Math.max(2.3,2.5*L.k))row1(cb-bw/2,cb+bw/2,z,Math.max(2.3,2.6*L.k),function(x){return .42-.2*(x-(cb-bw/2))/bw},null,.8);
      row1(cb-pw/2,cb+pw/2,Ht+bh+L.h(1),Math.max(2.1,2.4*L.k),function(x){return .62-.3*(x-(cb-pw/2))/pw},null,.84);
      me.zt=function(x){return Ht+(Math.abs(x-cb)<pw/2?bh+L.h(2):0)};
      if(lamp)L.lights.push([cb+pw/2-L.h(1),L.yw-(Ht+bh+L.h(3.4)),.95])}})}
  parc(902,948,226,.5,.40,.38,.9,0);
  parc(962,1016,292,.56,.38,.42,.94,1);
  /* 콘래드 — 어두운 유리, 늦게 밝아진다 */
  tower({x0:1096,x1:1142,h:182,st:'v',light:.26,start:.55,rim:.5});
  /* 원 IFC — 지붕이 오른쪽으로 비스듬히 내려간다 */
  tower({x0:1150,x1:1188,h:156,st:'v',light:.34,start:.45,rim:.6,zt:function(x,x0,x1,Ht){return Ht-L.h(16)*(x-x0)/(x1-x0)},
    after:function(x0,x1,Ht,me){var n=Math.max(8,Math.round((x1-x0)/Math.max(2.3,2.5*L.k)));for(var i=0;i<=n;i++){var x=x0+(x1-x0)*i/n;dot(x,L.yw-me.zt(x)-L.h(.8),L.R0*.8,.42-.2*i/n)}}});
  /* 모자 탑(TP) — 꼭대기가 넓어지는 역사다리꼴 모자 */
  tower({x0:1318,x1:1362,h:188,st:'v',light:.3,start:.5,rim:.5,
    after:function(x0,x1,Ht,me){var w=x1-x0,cw=w*1.32,c=(x0+x1)/2,ch=L.h(14),q,st=Math.max(2.3,2.5*L.k);
      for(q=.25;q<1;q+=.33){var ww=w+(cw-w)*q;row1(c-ww/2,c+ww/2,Ht+ch*q,st,function(x){return .34-.14*(x-(c-ww/2))/ww},null,.8)}
      me.zt=function(x){var d=Math.abs(x-c)-w/2;return Ht+(d<=0?ch:Math.max(0,ch-d*ch/((cw-w)/2)))};me.x0=c-cw/2;me.x1=c+cw/2}});
  /* 뒷줄 — 쓰리 IFC(매끈한 면은 세로줄, 접힌 면은 결을 바꿔 가로줄 · 위 접힌 면은 하늘을 향해 밝다), 원반과 깔때기 */
  tower({x0:1052,x1:1104,h:246,st:'v',light:.48,start:.42,rim:.75,
    tone:function(u,hy){var a=lit(.48,.42,hy);if(hy>.64&&u>.18-.05*(hy-.64)/.36&&u<.56+.07*(hy-.64)/.36)return Math.min(1,a*1.32+.03);
      if(hy<.645&&hy>.30&&u>.5-.25*(hy-.3)/.345&&u<.62+.35*(hy-.3)/.345)return a*.62;if(hy<=.30&&u>.5&&u<.64)return a*.62;return a*(u<.5?1.12:.92)},
    after:function(x0,x1,Ht,me){var w=x1-x0,k=L.k,z;
      var c=x0+w*.47,dw=L.h(64)/2,rise=L.h(11),zt0=Ht+rise,n=Math.max(10,Math.round(2*dw/Math.max(2.3,2.6*k))),i,t;
      for(i=0;i<=n;i++){t=i/n;var xx=c-dw+2*dw*t,ey=Math.sin(Math.PI*t);dot(xx,L.yw-(zt0-L.h(.6)*ey),L.R0*.84,.56-.22*t);dot(xx,L.yw-(zt0+L.h(1)*ey),L.R0*.7,.26-.1*t)}
      var bw=w*.36;for(z=Ht+L.h(2.6);z<zt0-L.h(1.5);z+=Math.max(2.4,2.6*k)){var f=(z-Ht)/rise,ww=bw+(2*dw*.8-bw)*f;row1(c-ww/2,c+ww/2,z,Math.max(2.6,3*k),function(){return .3},null,.76)}
      L.lights.push([c+dw-L.h(1.5),L.yw-(zt0+L.h(2.6)),.95]);me.zt=function(x){return Ht+(Math.abs(x-c)<dw?rise+L.h(1.5):0)}}});
  /* 전경련회관 — 접힌 가로 띠라 가로줄, 띠 끝이 모서리 밖으로 한 점씩 엇갈려 톱니가 된다. 지붕은 평평하다 */
  tower({x0:1226,x1:1270,h:214,st:'h',light:.42,start:.45,rim:.7,tone:function(u,hy){return lit(.42,.45,hy)*(u<.5?1.25:.8)},
    after:function(x0,x1,Ht,me,xs,zs){zs.forEach(function(z,j){if(j%2||z>Ht)return;var a=lit(.42,.45,z/Ht);if(a<.05)return;dot(x0-L.h(1.3),L.yw-z,L.R0*.8,a*.9);dot(x1+L.h(1.3),L.yw-z,L.R0*.8,a*.45)})}});
  /* LG 트윈타워 — 창이 뚫린 돌벽이라 고른 격자. 바깥 모서리는 곡면이라 칸이 좁아지고 어둡다. 꼭대기 바깥 어깨는 다섯 단 */
  function lg(x0u,x1u,sd){tower({x0:x0u,x1:x1u,h:120,st:'g',cs:4.6,rs:4,light:.30,start:.5,rim:sd<0?.62:0,
    zt:function(x,x0,x1,Ht){var w=x1-x0,fp=Ht/34,z8=Ht-8*fp,d=sd<0?x-x0:x1-x;for(var k=5;k>=1;k--)if(d<w*.35*(1-Math.sqrt(Math.max(0,1-Math.pow(k/5,2)))))return z8+(k-1)*8*fp/5;return Ht},
    tone:function(u,hy){var d=sd<0?u:1-u;return lit(.30,.5,hy)*(d<.25?.7:1)}})}
  lg(752,800,-1);lg(818,866,1);
  /* 강가의 낮은 건물 — 탑 밑동을 잇는다(어둡고 위층에만 옅은 격자) */
  [[628,640,30],[692,708,26],[708,752,46],[800,818,36],[866,902,56],[948,962,40],[1016,1052,62],[1142,1150,44],[1188,1226,70],[1270,1318,52],[1362,1440,46]].forEach(function(t){
    tower({x0:t[0],x1:t[1],h:t[2],st:'g',cs:4.6,rs:4.2,light:.10,start:.6,rim:.25,refl:.02})});
  /* 먼 건물 — 안개 너머(하늘의 점이 그 자리에서만 성겨진다) */
  [[700,728,70],[728,746,54],[866,892,92],[1020,1046,104],[1138,1160,120],[1196,1222,96],[1272,1300,112],[1300,1318,84],[1372,1404,98],[1404,1440,76]].forEach(function(t){haze(t[0],t[1],t[2],.42)});
  [[-30,40,16],[40,96,24],[96,150,12],[150,230,20],[230,300,27],[300,352,17],[352,420,24],[420,470,14],[470,520,21],[520,570,29],[570,610,20],[610,640,26]].forEach(function(t){haze(t[0],t[1],t[2],.58)});
}

/* ── 고르게 흩어진 점 ── 밝기 T 에서 점의 투명도 a(어두운 곳만 옅어진다)와 촘촘함 D = T/a 를 정하고,
   이웃과의 거리가 1/√D 에 비례하게 점을 놓는다(포아송 원판 — 손으로 찍은 듯 고르되 줄이 서지 않는다) */
var FADE=.22;
function stip(x0,y0,x1,y1,T,seed){
  var R=rnd(seed),r0=L.sp*.92,cs=r0/Math.SQRT2,gw=Math.max(1,Math.ceil((x1-x0)/cs)),gh=Math.max(1,Math.ceil((y1-y0)/cs)),G=new Int32Array(gw*gh).fill(-1),
      PX=[],PY=[],PR=[],PA=[],act=[];
  function prm(x,y){var t=T(x,y);if(t<.006)return null;var a=Math.pow(Math.min(1,t/FADE),.8);if(a<.12)return null;return [r0/Math.sqrt(Math.min(1,t/a)),a]}
  function ok(x,y,r){var gx=Math.floor((x-x0)/cs),gy=Math.floor((y-y0)/cs),n=Math.ceil(r/cs),i,j;
    for(j=Math.max(0,gy-n);j<=Math.min(gh-1,gy+n);j++)for(i=Math.max(0,gx-n);i<=Math.min(gw-1,gx+n);i++){var p=G[j*gw+i];if(p<0)continue;var dx=PX[p]-x,dy=PY[p]-y;if(dx*dx+dy*dy<r*r*.98)return false}return true}
  function add(x,y,q){var gx=Math.floor((x-x0)/cs),gy=Math.floor((y-y0)/cs);if(G[gy*gw+gx]>=0)return false;G[gy*gw+gx]=PX.length;PX.push(x);PY.push(y);PR.push(q[0]);PA.push(q[1]);act.push(PX.length-1);return true}
  var sd=r0*6,x,y,q;
  for(y=y0+sd*.5;y<y1;y+=sd)for(x=x0+sd*.5;x<x1;x+=sd){var jx=x+(R()-.5)*sd*.8,jy=y+(R()-.5)*sd*.8;if(jx<x0||jx>=x1||jy<y0||jy>=y1)continue;q=prm(jx,jy);if(q&&ok(jx,jy,q[0]))add(jx,jy,q)}
  while(act.length){var ai=Math.floor(R()*act.length),p=act[ai],found=false;
    for(var k=0;k<14;k++){var an=R()*6.28318,dd=PR[p]*(1+R()*.9),cx=PX[p]+Math.cos(an)*dd,cy=PY[p]+Math.sin(an)*dd;if(cx<x0||cx>=x1||cy<y0||cy>=y1)continue;
      q=prm(cx,cy);if(!q)continue;if(ok(cx,cy,Math.max(q[0],PR[p]*.85))&&add(cx,cy,q)){found=true;break}}
    if(!found){act[ai]=act[act.length-1];act.pop()}}
  return {x0:x0,y0:y0,x1:x1,y1:y1,T:T,r0:r0,PX:PX,PY:PY,PR:PR,PA:PA}}
/* 고르게 펴기 — 가까운 이웃끼리 조금씩 밀어 낸다(세 번). 건물 윤곽 안이나 범위 밖으로는 옮기지 않는다 */
function relax(S){var x0=S.x0,y0=S.y0,x1=S.x1,y1=S.y1,T=S.T,PX=S.PX,PY=S.PY,PR=S.PR,r0=S.r0;
  var n=PX.length,it,i,j,c2=r0*2.4,w2=Math.max(1,Math.ceil((x1-x0)/c2)),h2=Math.max(1,Math.ceil((y1-y0)/c2));
  for(it=0;it<3;it++){var G2=new Int32Array(w2*h2).fill(-1),NX=new Int32Array(n).fill(-1);
    for(i=0;i<n;i++){var c=Math.floor((PY[i]-y0)/c2)*w2+Math.floor((PX[i]-x0)/c2);if(c>=0&&c<G2.length){NX[i]=G2[c];G2[c]=i}}
    var MX=new Float32Array(n),MY=new Float32Array(n);
    for(i=0;i<n;i++){var r=PR[i]*1.45,gx=Math.floor((PX[i]-x0)/c2),gy=Math.floor((PY[i]-y0)/c2),m=Math.ceil(r/c2),fx=0,fy=0;
      for(var yy=Math.max(0,gy-m);yy<=Math.min(h2-1,gy+m);yy++)for(var xx=Math.max(0,gx-m);xx<=Math.min(w2-1,gx+m);xx++)for(j=G2[yy*w2+xx];j>=0;j=NX[j]){if(j===i)continue;var dx=PX[i]-PX[j],dy=PY[i]-PY[j],dd=Math.sqrt(dx*dx+dy*dy);if(dd>=r||dd<1e-6)continue;var f=(r-dd)/r;fx+=dx/dd*f;fy+=dy/dd*f}
      MX[i]=fx*PR[i]*.2;MY[i]=fy*PR[i]*.2}
    for(i=0;i<n;i++){var nx2=PX[i]+MX[i],ny2=PY[i]+MY[i];if(nx2<x0||nx2>=x1||ny2<y0||ny2>=y1)continue;if(T(nx2,ny2)<.006)continue;PX[i]=nx2;PY[i]=ny2}}
}
function emit(S){for(var i=0;i<S.PX.length;i++)dot(S.PX[i],S.PY[i],L.R0,S.PA[i])}

/* ── 강물 ── 거울처럼 비추되 물결이 옆으로 흔들고 가로로 끊는다. 물가 바로 아래는 지평선 빛의 얇은 띠, 해 아래는 반짝이는 길,
   63빌딩 아래는 금빛 기둥. 띠 아래 끝으로 갈수록 사그라진다 */
function shore(x){return L.h(7)+L.h(1.6)*vn(x/(60*L.s),.5,9)}
function reflect(x,z){if(z<shore(x))return 0;var b=inB(x,z,0);if(b)return b.rv?b.rv(x,z):.02;return skyT(x,z)*hazeAt(x,z)}
function waterT(x,y){var d=y-L.yw;if(d<=.8)return 0;var s=L.s,Lx=(26+.55*d)*s,vv=Math.log(1+.055*d/1.6)/(.055*s),
    n1=vn(x/Lx,vv,11),n2=vn(x/(Lx/.6),vv*.5,12),amp=(.6+.05*d)*s,ux=x+amp*n2,zm=d*.93+(.3+.02*d)*n1*s,
    R=reflect(ux,zm),calm=Math.exp(-d/(8*s)),rip=calm+(1-calm)*Math.max(0,Math.min(1.2,.5+.75*n1)),
    att=.55*Math.exp(-d/(34*s))+.10*Math.exp(-d/(170*s)),Tw=R*att*rip,
    sig=(16+.32*d)*s,path=.86*Math.exp(-Math.pow((ux-L.sx)/sig,2))*Math.max(0,Math.min(1.25,.2+1.15*n1))*Math.exp(-d/(170*s));
  if(L.gold){var g0=L.gold[0],g1=L.gold[1],bx=sm(g0-2,g0+3,ux)*(1-sm(g1-3,g1+2,ux));path=Math.max(path,.5*bx*Math.max(0,Math.min(1.2,.35+.9*n1))*Math.exp(-d/(110*s)))}
  return Math.min(1,Math.max(Tw,path)*sm(H-1,H-70*s,y)*(.62+.38*sm(-60*s,300*s,x)))}

/* 강물 점 — 가로줄. 줄 간격은 물가에서 촘촘하고 아래로 넓어진다. 줄 안에서는 밝기를 쌓아 1이 넘을 때마다 점 하나(밝을수록 촘촘),
   어두운 곳은 점이 옅어진다. 줄은 느리게 출렁이고 점마다 아주 조금 어긋난다 */
function rows(y0,y1){var s=L.s,v=2.4,k=0,sp=L.sp*1.05;
  while(L.yw+v<y1){var y=L.yw+v,acc=hh(k,3),x;
    for(x=0;x<W;x+=1){var t=waterT(x,y);if(t<.006){acc=Math.min(acc,.5);continue}var a=Math.pow(Math.min(1,t/FADE),.8);if(a<.12)continue;
      var st=Math.sqrt(t/a)/sp*(.8+.4*hh(Math.floor(x),k+9));acc+=st;if(acc>=1){var fr=(acc-1)/st;acc-=1;var px=x-fr,wob=(vn(px/(34*s),k*.31,5)*1.3+vn(px/(11*s),k*.7,6)*.45)*(1+.025*v)*s;dot(px+(hh(k,Math.floor(x))-.5)*.6,y+wob,L.R0,a)}}
    v+=Math.max(3,(3.3+.06*v)*Math.sqrt(s));k++}}
/* 해 자리의 아주 옅은 빛 — 첫 화면 행성 뒤의 빛과 같은 방식(점이 아닌 부드러운 빛). 건너편 둑에서 끊기고, 강물에는 30%만 비쳐
   아래로 사그라진다. 부드러운 빛이라 1/4 크기로 그려 늘인다 */
var GC=null;
function glow(){var q=4,gw=Math.ceil(W/q)+1,gh=Math.ceil(H/q)+1,g,i,rg,lg,rx=340*L.s/q,ry=95*L.s/q,yw=L.yw/q,sh=L.h(7)/q,fd=L.h(24)/q;
  GC=GC||document.createElement('canvas');GC.width=gw;GC.height=gh;g=GC.getContext('2d');
  g.save();g.translate(L.sx/q,yw);g.scale(rx/ry,1);rg=g.createRadialGradient(0,0,0,0,0,ry*2.2);
  for(i=0;i<=10;i++){var t=i/10,u=t*2.2;rg.addColorStop(t,'rgba(248,247,244,'+(.05*Math.exp(-u*u)).toFixed(4)+')')}
  g.fillStyle=rg;g.fillRect(-ry*2.3,-ry*2.3,ry*4.6,ry*4.6);g.restore();
  function o(y){return Math.max(0,Math.min(1,y/gh))}
  lg=g.createLinearGradient(0,0,0,gh);lg.addColorStop(0,'rgba(0,0,0,1)');lg.addColorStop(o(yw-sh-fd),'rgba(0,0,0,1)');lg.addColorStop(o(yw-sh),'rgba(0,0,0,0)');
  lg.addColorStop(o(yw+.25),'rgba(0,0,0,0)');lg.addColorStop(o(yw+.75),'rgba(0,0,0,.3)');lg.addColorStop(o(yw+L.h(60)/q),'rgba(0,0,0,0)');lg.addColorStop(1,'rgba(0,0,0,0)');
  g.globalCompositeOperation='destination-in';g.fillStyle=lg;g.fillRect(0,0,gw,gh);g.globalCompositeOperation='source-over';
  ctx.globalCompositeOperation='destination-over';ctx.drawImage(GC,0,0,gw*q,gh*q);ctx.globalCompositeOperation='source-over'}
var job=0,done='',cache=null;
function draw(){
  var b=cv.getBoundingClientRect();if(!b.width||!b.height||!cv.parentNode)return;
  var tx=cv.parentNode.querySelector('.tx'),t=tx?tx.getBoundingClientRect():null,vv=window.visualViewport,d=Math.min(6,(window.devicePixelRatio||1)*Math.max(1,vv?vv.scale:1));
  if(b.width*b.height*d*d>167e5)d=Math.sqrt(167e5/(b.width*b.height));
  var key=[b.width,b.height,one.matches,t?t.left-b.left:0,t?t.right-b.left:0,t?t.bottom-b.top:0].join(),pk=key+'/'+d;
  if(pk===done)return;
  var my=++job,steps=[],S;
  if(key!==last||!cache)steps.push(
    function(){W=b.width;H=b.height;L=layout(t,b);B=[];NDOT=0;DS={};L.lights=[];L.gold=null;CB=[];CH=[];for(var i=0;i<Math.ceil(W)+2;i++){CB.push([]);CH.push([])}scene()},
    function(){var yw=L.yw;S=stip(0,Math.max(0,L.tb+10),W,yw-1,function(x,y){var z=yw-y;if(z<shore(x))return 0;if(inB(x,z,.6))return 0;var T=skyT(x,z)*hazeAt(x,z);if(x<L.tr&&y<L.tb+40)T*=sm(L.tb+8,L.tb+40,y);return T},7)},
    function(){relax(S)},
    function(){S&&emit(S);rows(L.yw+2,H);L.lights.forEach(function(p){dot(p[0],p[1],L.R0,p[2])});cache={DS:DS,L:L,W:W,H:H,n:NDOT};last=key});
  steps.push(function(){var c=cache;DS=c.DS;L=c.L;W=c.W;H=c.H;dpr=d;
    cv.width=Math.round(W*dpr);cv.height=Math.round(H*dpr);ctx.setTransform(dpr,0,0,dpr,0,0);ctx.clearRect(0,0,W,H);paint();glow();done=pk;window.__dawnDots=c.n});
  (function run(){if(my!==job)return;steps.shift()();if(steps.length)setTimeout(run,0)})();
}
var on=false;function go(){if(on)return;on=true;draw();
  if('ResizeObserver' in window)new ResizeObserver(function(){draw()}).observe(cv);
  addEventListener('resize',function(){draw()});
  if(window.visualViewport){var zt=0;visualViewport.addEventListener('resize',function(){clearTimeout(zt);zt=setTimeout(draw,150)})}}
try{var io=new IntersectionObserver(function(es){if(es[0].isIntersecting){io.disconnect();go()}},{rootMargin:'100% 0px'});io.observe(cv)}catch(e){go()}   // 지켜보기가 없거나 실패하면 바로 그린다
})();"""

CSS = r"""
:root{
  --bg:#f9f8f6; --surface:#fff; --surface-2:#f1efeb;
  --ink:#141414; --ink-72:rgba(20,20,20,.72); --ink-62:rgba(20,20,20,.62); --ink-30:rgba(20,20,20,.3);
  --hair:rgba(20,20,20,.08); --line:rgba(20,20,20,.14); --shot-edge:rgba(20,20,20,.09); --shot-sh1:rgba(20,20,20,.05); --shot-sh2:rgba(20,20,20,.13);
  --band:#141414; --band-ink:#f2f1ee; --band-62:rgba(242,241,238,.62);
  --font:"Pretendard",-apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo","Segoe UI",sans-serif;
  --wrap:1120px; --pad:32px; --gap:24px; --sec:216px; --nav-bar:rgba(249,248,246,.72);
  color-scheme:light;
}
:root[data-theme="dark"]{
  --bg:#0d0d0e; --surface:#161617; --surface-2:#1e1e20;
  --ink:#ececea; --ink-72:rgba(236,236,234,.72); --ink-62:rgba(236,236,234,.62); --ink-30:rgba(236,236,234,.3);
  --hair:rgba(255,255,255,.08); --line:rgba(255,255,255,.14); --shot-edge:rgba(255,255,255,.12); --shot-sh1:rgba(0,0,0,.4); --shot-sh2:rgba(0,0,0,.6);
  --band:#1c1c1e; --band-ink:#ececea; --band-62:rgba(236,236,234,.62);
  --nav-bar:rgba(13,13,14,.72);
  color-scheme:dark;
}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%;scroll-behavior:smooth;scroll-padding-top:84px;overflow-x:clip}
@media (prefers-reduced-motion:reduce){html{scroll-behavior:auto}}
body{margin:0;background:var(--bg);color:var(--ink);font-family:var(--font);-webkit-font-smoothing:antialiased;font-variant-numeric:tabular-nums lining-nums;
  word-break:keep-all;overflow-wrap:anywhere}
::selection{background:rgba(20,20,20,.14)} :root[data-theme="dark"] ::selection{background:rgba(255,255,255,.22)}
/* 어두운 무대(.dz — 첫 화면 · 브리핑 띠)에서는 라이트 모드에서도 밝은 선택 색. 반투명 검정은 어두운 바탕에서 보이지 않아
   첫 화면 검색창에서 더블클릭 · 드래그로 고른 글이 안 고른 것처럼 보였다(사장 2026-10-01). 선택과 지우기 자체는 늘 됐다 */
.dz ::selection{background:rgba(255,255,255,.22)}
a{color:inherit;text-decoration:none}
h1,h2,h3,h4,p,ul,ol,figure{margin:0}
ul,ol{padding:0;list-style:none}
button,input{font:inherit;color:inherit}
.w{max-width:var(--wrap);margin:0 auto;padding:0 var(--pad)}
.nw{white-space:nowrap}
:focus-visible{outline:2px solid var(--ink);outline-offset:3px}
.band :focus-visible,.hero :focus-visible{outline-color:var(--band-ink)}
svg.i{width:16px;height:16px;fill:none;stroke:currentColor;stroke-width:2;stroke-linecap:round;stroke-linejoin:round;flex:none}

/* 머리 — 스테이징 그대로(60px · 맨 위 투명 · 내리면 흐린 띠) */
.nav{position:sticky;top:0;z-index:50;height:60px;display:flex;align-items:center;transition:background-color .2s,box-shadow .2s}
.nav.scrolled{background:var(--nav-bar);box-shadow:0 1px 0 var(--hair);-webkit-backdrop-filter:blur(16px);backdrop-filter:blur(16px)}
.nav-in{width:100%;max-width:var(--wrap);margin:0 auto;padding:0 var(--pad);display:flex;align-items:center;justify-content:space-between;position:relative}
.brand{display:flex;align-items:center;min-height:44px}
.brand img{height:14px;display:block} .brand .dk{display:none} :root[data-theme="dark"] .brand .lt{display:none} :root[data-theme="dark"] .brand .dk{display:block}
.links{position:absolute;left:50%;top:50%;transform:translate(-50%,-50%);display:flex;gap:34px;width:max-content;white-space:nowrap}   /* 28 → 34(사장 2026-10-02 "조금만 더 벌려줘") — comp_common 머리와 같은 값 */
.links a{padding:15px 0;font:500 14px/1 var(--font);color:var(--ink-72);transition:color .12s} .links a:hover{color:var(--ink)}
.nav.on-band{--nav-bar:rgba(20,20,20,.72);--ink:#f2f1ee;--ink-72:rgba(242,241,238,.72);--hair:rgba(255,255,255,.1)}
.nav.on-band .brand .lt{display:none} .nav.on-band .brand .dk{display:block}
:root[data-theme="dark"] .nav.on-band{--nav-bar:rgba(28,28,30,.72)}
.right{display:flex;align-items:center;gap:6px}
.login{font:600 13px/1 var(--font);color:var(--ink-72);padding:15px 10px} .login:hover{color:var(--ink)}
.ib{width:44px;height:44px;border:0;background:transparent;color:var(--ink-72);display:inline-flex;align-items:center;justify-content:center;cursor:pointer;border-radius:10px} .ib:hover{color:var(--ink)}
.ib svg{width:20px;height:20px;fill:none;stroke:currentColor;stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round}
.menu{display:none} .menu .x{display:none} .nav.menu-open .menu .ham{display:none} .nav.menu-open .menu .x{display:block}
.mmenu{display:none;position:fixed;top:60px;left:0;right:0;bottom:0;z-index:49;background:var(--bg);flex-direction:column;padding:22px var(--pad) max(28px,env(safe-area-inset-bottom));overflow:auto;overscroll-behavior:contain}
.mm-links{display:flex;flex-direction:column} .mm-links a{display:block;padding:10px 0;font:600 28px/36px var(--font);letter-spacing:-.02em;color:var(--ink-72)}
.mmenu .sep{height:1px;background:var(--hair);margin:20px 0 22px}
.mm-auth{display:flex;flex-wrap:wrap;gap:12px 24px} .mm-auth a{font:600 16px/24px var(--font);color:var(--ink);padding:10px 0}
.mm-foot{margin-top:auto;padding-top:32px;display:flex;flex-wrap:wrap;gap:0 18px} .mm-foot a{font:400 13px/20px var(--font);color:var(--ink-62);padding:12px 0}
#kosEdgeTop,#kosEdgeBot{display:none}
@media (hover:none) and (pointer:coarse){#kosEdgeTop,#kosEdgeBot{display:block;position:fixed;left:0;right:0;height:12px;z-index:60;pointer-events:none;opacity:.2;background:var(--bg)} #kosEdgeTop{top:0} #kosEdgeBot{bottom:0}
  html.band-top #kosEdgeTop,html.band-bot #kosEdgeBot{background:var(--band)}}

/* 단추 · 링크 · 검색 — 스테이징 부품 */
.btn{display:inline-flex;align-items:center;justify-content:center;gap:8px;height:44px;padding:0 20px;border-radius:999px;border:0;
  font:600 14px/1 var(--font);white-space:nowrap;cursor:pointer;transition:opacity .12s,background-color .12s}
.btn-ink{background:var(--ink);color:var(--bg)} .btn-ink:hover{opacity:.9}
.more{display:inline-flex;align-items:center;gap:6px;min-height:44px;font:600 15px/1 var(--font);color:var(--ink)}
.more svg.i{width:15px;height:15px;transition:transform .2s}
.more:hover svg.i{transform:translateX(3px)}
.more:focus-visible{border-radius:6px}
.search{display:flex;align-items:center;gap:12px;height:60px;border-bottom:1px solid var(--line);transition:border-color .15s,box-shadow .15s}
.search:focus-within{border-bottom-color:var(--ink);box-shadow:0 1px 0 0 var(--ink)}
.search svg{width:20px;height:20px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;color:var(--ink-62);flex:none}
.search input{flex:1;min-width:0;align-self:stretch;border:0;background:transparent;font:400 17px/24px var(--font);color:var(--ink);outline:0;padding:0}
.search input::placeholder{color:var(--ink-62)}
.search .btn{height:40px;padding:0 18px}

/* 리포트 절 그림 — 상자 없이 실제 리포트 화면만(scripts/concepts/landing_art.py 가 찍는다 · 2026-10-01 사장 "이미지 박스를 없애고
   리포트만"). 넓은 화면은 데스크톱 화면 한 장이 오른쪽 끝까지 이어지고, 한 열에서는 휴대폰 화면 두 장이 나란히 선다. 가장자리는
   얇은 선과 옅은 그림자뿐이고 아래는 바탕으로 풀린다 — 그림자까지 풀리게 마스크는 여백을 둔 figure 에 건다. 그림이라 움직이지 않는다 */
main{overflow-x:hidden;overflow-x:clip}   /* 오른쪽 끝까지 이어지는 화면이 가로 스크롤을 만들지 않게(clip 을 모르는 옛 브라우저는 hidden) */
.shot{position:relative;grid-column:7/13;grid-row:1;margin:-48px calc(-1 * (max(0px,(100vw - var(--wrap)) / 2) + var(--pad))) -48px -48px;padding:48px 0 48px 48px;
  -webkit-mask-image:linear-gradient(to bottom,#000 60%,transparent 94%);mask-image:linear-gradient(to bottom,#000 60%,transparent 94%)}
.shot .scr{position:relative;overflow:hidden;background:var(--bg);box-shadow:0 0 0 1px var(--shot-edge),0 1px 3px var(--shot-sh1),0 24px 56px -20px var(--shot-sh2)}
.shot img{display:block;width:100%;height:auto}
.shot .dk{display:none} :root[data-theme="dark"] .shot .lt{display:none} :root[data-theme="dark"] .shot .dk{display:block}
.shot .desk{width:880px;border-radius:12px}
.shot .m1,.shot .m2{display:none}
@media (max-width:1180px){.shot .desk{width:780px}}
/* 한 열(리포트도 한 열로 보이는 폭) — 휴대폰 화면 두 장(01 개요 · 03 실적 추이), 오른쪽은 조금 아래. 두 틀의 아래 끝이 같으므로
   왼쪽 화면은 오른쪽이 내려선 만큼 길게 찍어 틀을 꼭 채운다(SHOT · landing_art.py) — 같은 길이였을 때는 왼쪽 틀 아래가 비었다 */
@media (max-width:820px){
  .shot{margin:40px calc(-1 * var(--pad)) -40px;padding:16px var(--pad) 40px;display:flex;gap:4%}
  .shot .desk{display:none}
  .shot .m1,.shot .m2{display:block;flex:1 1 0;min-width:0;border-radius:18px}
  .shot .m2{margin-top:12%}
}
@media (max-width:720px){.shot{margin-top:28px} .shot .m1,.shot .m2{border-radius:14px}}
/* 업종 절 그림 — 실제 업종 분석 화면(2026-10-01 사장 "업종 분석해준다는 걸 이야기 못하는 것 같아 … 히트맵으로 정리해놓는다는 식으로밖에
   안 들려"). 리포트 절과 같은 옷이되, 넓은 화면은 데스크톱 화면 한 장을 본문 폭 그대로 둔다 — 제목 아래에 쌓는 절이라 오른쪽으로 잇지
   않는다. 한 열은 리포트 절처럼 휴대폰 화면 두 장(01 업종 개요 · 05 리스크 요인).
   흐려지는 범위는 리포트 절과 같다 — 위아래 여백(48px)과 마스크를 .shot 그대로 써서 그림 아래쪽 약 39%가 풀린다(사장 2026-10-01 "컴퓨터
   화면에서 흐려지는 범위가 리포트 절이랑 업종 절이 왜 달라??" — 한때 업종 절만 아래 여백 64px 로 줄여 두 절이 달랐다). 데스크톱 화면은
   01 업종 개요가 끝난 여백에서 끊겨 있어(landing_art.py) 다음 절 제목이 흐리게 비치지 않는다(사장 "글씨가 살짝 보이는데 저거 거슬리네") */
.shot.full{margin:24px -48px -48px;padding:48px}
.shot.full .desk{width:auto}
@media (max-width:820px){.shot.full{margin:40px calc(-1 * var(--pad)) -40px;padding:16px var(--pad) 40px}}
@media (max-width:720px){.shot.full{margin-top:28px}}

/* 갱신 절 그림 — 1년 공시 시계(CYC_JS 가 그린다 · 상자 없음 · 사장 2026-10-01). 바깥 원은 한 해의 길(같은 간격의 점), 안쪽 선이
   정기보고서 제출 기간. 상자는 정사각으로 자리를 미리 잡는다(그리기 전후로 밀리지 않게). 범례는 제출 기간 하나 */
.cyc{grid-column:1/7;grid-row:1;display:flex;flex-direction:column;align-items:center;color:var(--ink)}
.cyc-box{width:min(100%,460px);aspect-ratio:1/1}
.cyc-box svg{display:block;width:100%;height:100%;overflow:visible}
.cyc text{fill:currentColor;font-family:var(--font);font-variant-numeric:tabular-nums}
.cyc .ring{stroke:var(--bg);stroke-width:2.5px;paint-order:stroke}
.cyc-lg{margin-top:18px;display:flex;flex-wrap:wrap;justify-content:center;gap:8px 26px;font:500 13px/1.4 var(--font)}
.cyc-lg>span{display:inline-flex;align-items:center;gap:9px}
.cyc-lg em{font-style:normal;font-weight:400;color:var(--ink-62);margin-left:6px}
.cyc-lg .g-ar{position:relative;width:18px;height:2px;background:currentColor}
.cyc-lg .g-ar::after{content:"";position:absolute;right:-3px;top:-2.5px;width:7px;height:7px;border-radius:50%;background:currentColor}
@media (max-width:820px){.cyc{margin-top:48px} .cyc-box{width:min(100%,420px)}}
@media (max-width:720px){.cyc{margin-top:36px} .cyc-lg{font-size:12px;gap:6px 18px}}

/* 첫 화면 — 어두운 무대 · 큰 제목 · 검색 · 아래에서 떠오르는 종목의 행성(그림 없이 데이터로) */
.hero{--orb-v:clamp(320px,62vh,640px);--orb-x:280px;
  position:relative;isolation:isolate;margin-top:-60px;min-height:100vh;min-height:100svh;display:flex;flex-direction:column;
  background:var(--band);color:var(--band-ink);overflow:hidden}
.hero::before{content:"";position:absolute;z-index:-1;left:50%;top:-18%;width:min(1280px,130vw);height:78%;transform:translateX(-50%);
  background:radial-gradient(closest-side,rgba(255,255,255,.06),rgba(255,255,255,0));pointer-events:none}
.hero-in{position:relative;width:100%;padding-top:calc(60px + 104px);text-align:center}
.hero h1{margin:0 auto;max-width:1120px;font:600 clamp(46px,7.6vw,116px)/1.06 var(--font);letter-spacing:-.05em;text-wrap:balance}
.lede{margin-top:30px;max-width:540px;font:400 19px/1.65 var(--font);color:var(--ink-62);text-wrap:pretty}
.lede .s,.sub .s{display:inline-block}
.hero .lede{margin:32px auto 0;max-width:620px;color:var(--band-62)}
.hero .search{margin:44px auto 0;max-width:560px;text-align:left;border-bottom-color:rgba(255,255,255,.24)}
.hero .search:focus-within{border-bottom-color:var(--band-ink);box-shadow:0 1px 0 0 var(--band-ink)}
.hero .search svg,.hero .search input::placeholder{color:var(--band-62)}
.hero .search input{color:var(--band-ink)}
.hero .btn-ink{background:var(--band-ink);color:var(--band)}
.hero .alt{margin-top:8px}
.hero .more{color:var(--band-ink)}
/* 행성 — 경위선 격자의 점(ORB_JS). 뒤에서 올라오는 빛에 윤곽만 밝게 드러나는 행성.
   캔버스는 글 뒤로 --orb-x 만큼 올라가 빛이 잘리지 않게 번진다 */
.orb-box{position:relative;margin-top:auto;height:var(--orb-v);pointer-events:none}
.orb{position:absolute;left:0;right:0;bottom:0;z-index:-1;display:block;width:100%;height:calc(100% + var(--orb-x));
  -webkit-mask-image:linear-gradient(to bottom,transparent 0,#000 16%,#000 66%,transparent 100%);mask-image:linear-gradient(to bottom,transparent 0,#000 16%,#000 66%,transparent 100%)}
/* 처음 열 때 — 글이 먼저 올라오고 행성의 빛이 뒤따라 밝아진다(움직임 줄임이면 없음) */
@keyframes rise{from{opacity:0;transform:translateY(14px)}to{opacity:1;transform:none}}
@media (prefers-reduced-motion:no-preference){
  .hero-in>*{animation:rise .9s cubic-bezier(.2,.7,.2,1) both}
  .hero-in>.lede{animation-delay:.12s} .hero-in>.search{animation-delay:.22s} .hero-in>.alt{animation-delay:.3s}
}
/* 스크롤 등장 — 첫 화면 아래의 글이 아래에서 위로 조용히 올라온다(사장 2026-10-01 "애플이나 Valley AI 처럼, 화려하지 않고 과하지 않게").
   거리는 애플(--content-offset-y-distance 24px), 빠르기는 Valley AI(0.6초 ease-out — 90%까지 0.41초)와 같다: 24px · 1초 강한
   ease-out(90%까지 0.44초, 0.59초면 1px 안). Valley 의 50px 는 쓰지 않는다(과하지 않게). 한 번만. 한꺼번에 들어온 글끼리만
   0.08초씩 차례로(RV_JS 가 --d 를 준다 — 혼자 들어온 글은 기다리지 않는다).
   스크립트가 켤 때만 숨기고(html.rv-on — 스크립트가 안 돌거나 실패하면 처음부터 보인다), 움직임 줄임이면 켜지 않는다.
   그림 자리는 움직이지 않는다 */
.rv-on .rv{opacity:0;transform:translate3d(0,24px,0);transition:opacity 1s cubic-bezier(.2,.7,.2,1) var(--d,0s),transform 1s cubic-bezier(.2,.7,.2,1) var(--d,0s)}
.rv-on .rv.in{opacity:1;transform:none}
@media print,(prefers-reduced-motion:reduce){.rv-on .rv{opacity:1;transform:none;transition:none}}

/* 절 — 작은 이름표 · 큰 제목 · 짧은 서브 · 그림 */
.sec{padding-top:var(--sec)}
#report,#sectors{scroll-margin-top:calc(-1*var(--sec) + 24px)}
.eyebrow{margin-bottom:22px;font:600 13px/1 var(--font);color:var(--ink)}
.h2{font:600 clamp(36px,4.6vw,62px)/1.16 var(--font);letter-spacing:-.038em;text-wrap:balance}
.h2 br.m{display:none}
.sub{margin-top:24px;max-width:440px;font:400 18px/1.7 var(--font);color:var(--ink-62);text-wrap:pretty}
.tx .more{margin-top:22px}
.split{display:grid;grid-template-columns:repeat(12,minmax(0,1fr));column-gap:var(--gap);align-items:center}
.split>.tx{grid-column:1/6;grid-row:1}
.split.rev>.tx{grid-column:8/13}
/* 태도 절 — 그림 없는 선언 한 줄은 가운데에(빈 반쪽이 그림 빠진 자리처럼 보이지 않게) */
.solo{text-align:center} .solo .h2{margin:0 auto;max-width:900px} .solo .sub{margin-left:auto;margin-right:auto;max-width:560px}
/* 숫자 하나 — 첫 화면 제목('증권사가 다루지 않는 종목까지')의 증거라 첫 화면 바로 다음 절(사장 2026-10-01). 제목이 숫자를 설명하고
   (다른 절 제목과 같은 크기) 큰 숫자가 그 아래에 선다 — 숫자가 그림 몫이다. 바깥 통계라 출처 줄을 단다 */
.stat-h{margin:0} .stat-h .h2{display:block}
.stat-n{display:inline-block;vertical-align:top;margin-top:14px;font:600 clamp(72px,9vw,132px)/1 var(--font);letter-spacing:-.05em}   /* 글 폭만큼(세는 칸의 폭 = 원래 글 폭) */
.stat .sub{margin-top:28px}
.src{margin-top:16px;font:400 13px/1.6 var(--font);color:var(--ink-62)}
/* 근거 절 — 믿을 근거 셋(짧은 이름 + 한두 문장) */
.proof{margin-top:56px;display:grid;grid-template-columns:repeat(3,minmax(0,1fr));column-gap:var(--gap)}
.proof li{padding-top:22px;border-top:1px solid var(--line)}
.proof h3{margin:0;font:600 19px/1.4 var(--font);letter-spacing:-.01em}
.proof p{margin-top:10px;max-width:330px;font:400 16px/1.7 var(--font);color:var(--ink-62);text-wrap:pretty}
.trust>.more{margin-top:40px}

/* 모닝브리핑 — 어두운 띠 하나 */
.band{margin-top:var(--sec);min-height:calc(100vh - 60px);min-height:calc(100svh - 60px);display:flex;align-items:center;padding:96px 0;background:var(--band);color:var(--band-ink);scroll-margin-top:-24px}
.band>.w{width:100%}
:root[data-theme="dark"] .band{box-shadow:inset 0 1px 0 var(--hair),inset 0 -1px 0 var(--hair)}
.band .eyebrow{color:var(--band-ink)} .band .sub{color:var(--band-62)}
.band .more{color:var(--band-ink)}
/* 브리핑 띠 그림 — 개장 전 여의도의 새벽(DAWN_JS 가 띠 전체에 그린다 · 사장 2026-10-02). 글은 띠 위쪽에 두고 그림은 그 아래와 오른쪽에.
   한 열에서는 글 아래에 그림 자리를 비워 둔다 — 탑의 가장 높은 곳(설계 305 × 배율)에 글과의 틈 28 과 물가 아래 96 을 더하고
   띠의 아래 안쪽 여백 72 를 뺀 만큼(52 + 305 × 배율). 배율이나 가장 높은 탑을 바꾸면 #brief>.w 의 아래 여백도 같이 고친다 */
#brief{position:relative;align-items:flex-start}
#brief>.w{position:relative;z-index:1}
#brief .dawn{position:absolute;left:0;top:0;width:100%;height:100%;display:block;pointer-events:none}

/* 마무리 — 질문 하나 · 같은 검색창(특정 종목 칩은 두지 않는다) */
.end{padding-top:var(--sec);text-align:center}
.end .h2{margin:0 auto;max-width:820px;font-size:clamp(40px,5.8vw,80px);line-height:1.1;letter-spacing:-.045em}
.end .search{margin:48px auto 0;max-width:560px;text-align:left}

/* 꼬리 — 스테이징 옷. 로고 아래 소개 문장은 두지 않는다 — 바로 아래 '서비스' 목록과 같은 말이고, 명사만 늘어놓은 줄은 한국어로
   메뉴처럼 읽힌다(사장 2026-10-01 "카피 이론을 잘 활용하는 건 중요하지. 근데 한국어로 자연스럽게").
   개인정보 처리방침은 옆 링크보다 한 단계만 굵게(500, 색은 같게) — 표준 개인정보 보호지침 제20조①의 '다른 고지사항과 구분'.
   굵기는 법 의무가 아니라 위원회 권장 기준(법 제12조)이고, 국내 6곳 실측도 구분은 하되 컬리 · 카카오페이는 한 단계만이었다 */
.foot{margin-top:var(--sec);border-top:1px solid var(--hair);padding:56px 0 48px}
.foot .brand{display:inline-flex;min-height:44px} .foot .brand img{height:13px}
.fgrid{display:grid;grid-template-columns:auto auto auto;justify-content:start;column-gap:72px;margin-top:32px}
.fcol{display:flex;flex-direction:column}
.fcol h4{margin:0 0 6px;font:600 12px/16px var(--font);color:var(--ink-62)}
.fcol a{font:400 14px/20px var(--font);color:var(--ink-72);padding:6px 0;white-space:nowrap} .fcol a:hover{color:var(--ink)}
.fcol a.pp{font-weight:500}
.biz{margin-top:40px;padding-top:24px;border-top:1px solid var(--hair);display:flex;flex-wrap:wrap;gap:4px 16px;font:400 12px/18px var(--font);color:var(--ink-62)}
.copy{margin-top:28px;font:400 12px/18px var(--font);color:var(--ink-62)}

/* 낮은 노트북 창 — 첫 화면 끝에 다음 그림이 걸치게(가짜 바닥 막기) */
@media (min-width:821px) and (max-height:820px){
  .hero-in{padding-top:calc(60px + 56px)}
  .hero h1{font-size:clamp(46px,min(7.6vw,12vh),116px)}
  .hero .lede{margin-top:22px}
  .hero .search{margin-top:32px}
}
/* 태블릿·작은 노트북 */
@media (max-width:1060px){
  .split>.tx{grid-column:1/7} .split.rev>.tx{grid-column:7/13}
}
/* 한 열 — 스테이징과 같은 820px 에서 접는다 */
@media (max-width:820px){
  :root{--pad:24px; --sec:168px}
  .links,.login{display:none} .menu{display:inline-flex}
  .nav,.nav.scrolled{background:var(--bg);-webkit-backdrop-filter:none;backdrop-filter:none}
  .mmenu.open{display:flex}
  .split{display:block}
  #brief>.w{padding-bottom:calc(52px + min(66.474vw, 305px))}   /* 배율 0.85 × 폭 ÷ 390(최대 1) × 305 — DAWN_JS 의 한 열 배율과 같다 */
  .nav.on-band,.nav.on-band.scrolled{background:var(--band)}
  .nav.on-band:not(.scrolled){background:transparent}   /* 첫 화면 맨 위에서는 무대의 빛이 머리 뒤까지 이어지게 */
  .proof{grid-template-columns:1fr;row-gap:28px;margin-top:40px}
  .proof p{max-width:none}
}
/* 휴대폰 */
@media (max-width:720px){
  :root{--pad:20px; --sec:136px}
  html{scroll-padding-top:72px}
  .hero-in{padding-top:calc(60px + 56px)}
  .hero h1 br.m,.h2 br.m{display:inline}
  .hero h1{font-size:min(44px,calc((100vw - 40px) / 8));line-height:1.16;letter-spacing:-.04em}   /* 첫 줄 폭 = 글자 크기 × 7.8 — 두 줄을 지킨다 */
  .lede{margin-top:22px;font-size:17px}
  .hero .lede{margin-top:22px}
  .hero .search{margin-top:32px}
  .hero{--orb-v:clamp(300px,58vh,520px);--orb-x:180px}
  .search input{font-size:16px}
  .search .btn{height:44px;padding:0 16px}
  .eyebrow{margin-bottom:16px}
  .h2{font-size:32px;line-height:1.25;letter-spacing:-.03em}
  .end .h2{font-size:36px;line-height:1.2}
  .sub{margin-top:18px;font-size:16px}
  .solo{text-align:left} .solo .h2,.solo .sub{margin-left:0}   /* 한 열에서는 빈 반쪽이 없으니 다른 절처럼 왼쪽 정렬 */
  .stat-n{margin-top:10px}
  .stat .sub{margin-top:20px}
  .band{padding:72px 0}
  .end .search{margin-top:36px}
  .fgrid{grid-template-columns:auto auto auto;justify-content:space-between;column-gap:16px}
  .fcol a{padding:12px 0}
  .foot{padding-top:44px}
}
"""

# 스테이징에서만 덧붙는 옷(staging/index.html). 시안의 옷(CSS)은 그대로 두고 그 뒤에 붙인다
STAGING_CSS = r"""
/* ── 스테이징(staging/index.html)에서만 ── */
/* 페이지 전환 — 다른 스테이징 페이지와 같은 문서 간 크로스페이드. STAGING 띠만 제자리에 두고 나머지는 바뀐다 */
@view-transition{navigation:auto}
.kos-staging-bar{view-transition-name:kos-bar}
/* 영어 화면(i18n.js) — 리포트 · 업종 그림은 그 말의 화면으로. i18n.js 가 html lang 을 바꾸고, 이 규칙은 그것이 늦거나 없어도 한국어를 지킨다 */
html:not([lang="en"]) .shot [data-lang="en"],html[lang="en"] .shot [data-lang="ko"]{display:none!important}
/* STAGING 띠(맨 위 · sticky · 높이를 --kos-bar-h 로 넘긴다) 밑으로 머리와 휴대폰 메뉴를 내린다. 첫 화면과 브리핑 띠의 '한 화면'도 띠만큼 줄인다 */
html{scroll-padding-top:calc(84px + var(--kos-bar-h,0px))}
.nav{top:var(--kos-bar-h,0px)}
.mmenu{top:calc(60px + var(--kos-bar-h,0px))}
.hero{min-height:calc(100vh - var(--kos-bar-h,0px));min-height:calc(100svh - var(--kos-bar-h,0px))}
.band{min-height:calc(100vh - 60px - var(--kos-bar-h,0px));min-height:calc(100svh - 60px - var(--kos-bar-h,0px))}
/* 로그인 상태 — staging/auth-state.js 가 #acct 에 머리글자 동그라미와 작은 메뉴를 그린다(다른 스테이징 페이지와 같은 옷 · comp_common) */
.acct{position:relative;display:none;align-items:center} .acct.show{display:inline-flex} .right.user .login{display:none}
.avatar{width:30px;height:30px;border-radius:50%;background:var(--ink);color:var(--bg);font:600 13px/1 var(--font);display:inline-flex;align-items:center;justify-content:center;border:0;cursor:pointer;padding:0;margin:0 4px}
.acct-menu{display:none;position:absolute;right:0;top:calc(100% + 10px);min-width:220px;background:var(--surface);border:1px solid var(--hair);border-radius:12px;padding:6px 0;box-shadow:0 8px 24px rgba(20,20,20,.08);z-index:60}
.acct.open .acct-menu{display:block} .acct-menu .em{padding:8px 16px 10px;font:400 12px/16px var(--font);color:var(--ink-62);border-bottom:1px solid var(--hair);margin-bottom:4px;word-break:break-all}
.acct-menu a,.acct-menu button{display:block;width:100%;text-align:left;border:0;background:none;padding:9px 16px;font:500 14px/20px var(--font);color:var(--ink-72);cursor:pointer}
.acct-menu a:hover,.acct-menu button:hover{background:var(--surface-2);color:var(--ink)}
.mm-auth button{border:0;background:none;padding:10px 0;font:600 16px/24px var(--font);color:var(--ink);cursor:pointer}
/* 머리가 어두운 무대 위일 때(.on-band) — 동그라미는 무대 글자색으로 뒤집고, 펼친 메뉴는 페이지 색 그대로 둔다 */
.nav.on-band .avatar{background:var(--band-ink);color:var(--band)}
.nav.on-band .acct-menu{--ink:#141414;--ink-72:rgba(20,20,20,.72);--ink-62:rgba(20,20,20,.62);--hair:rgba(20,20,20,.08)}
:root[data-theme="dark"] .nav.on-band .acct-menu{--ink:#ececea;--ink-72:rgba(236,236,234,.72);--ink-62:rgba(236,236,234,.62);--hair:rgba(255,255,255,.08)}
@media (max-width:820px){.right .acct,.right .acct.show{display:none}}   /* 휴대폰은 메뉴 안(#mauth)에 설정 · 로그아웃이 있다 */
/* 검색 자동완성 — 입력칸 바로 아래에 뜨는 판(홈 검색과 같은 규칙). 어두운 무대 안에서도 판은 페이지 색이다.
   첫 화면의 글은 떠오르는 움직임(rise) 때문에 저마다 쌓임 맥락을 가져, 검색창을 한 칸 위로 올리지 않으면 뒤에 오는 '전체 리포트 보기'가
   판 위에 비친다. 첫 화면은 행성을 자르느라 overflow:hidden 이라 판이 첫 화면 끝에서 잘리지 않게 SEARCH_JS 가 높이를 맞춘다 */
.search{position:relative;z-index:2}
.ac{display:none;position:absolute;left:0;right:0;top:calc(100% + 8px);z-index:30;max-height:min(360px,46vh);overflow:auto;overscroll-behavior:contain;
  background:var(--surface);border:1px solid var(--hair);border-radius:12px;padding:6px 0;box-shadow:0 12px 32px rgba(20,20,20,.14);text-align:left;color:var(--ink)}
.ac.show{display:block}
.ac-item{display:flex;align-items:center;gap:14px;padding:10px 16px;font:400 15px/20px var(--font);color:var(--ink)}
.ac-item:hover,.ac-item.on{background:var(--surface-2)}
.ac-tk{flex:none;width:56px;font:500 12px/16px var(--font);color:var(--ink-62)}
.ac-nm{flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis} .ac-nm mark{background:none;color:inherit;font-weight:600}
.ac-sec{flex:none;font:400 12px/16px var(--font);color:var(--ink-62)}
.ac-empty{padding:12px 16px;font:400 14px/20px var(--font);color:var(--ink-62)}
.hero .ac :focus-visible{outline-color:var(--ink)}
.dz .ac ::selection{background:rgba(20,20,20,.14)} :root[data-theme="dark"] .dz .ac ::selection{background:rgba(255,255,255,.22)}
"""

# 실사이트(index.html)에 붙는 옷 — 스테이징 옷에서 STAGING 띠의 전환 이름 규칙만 뺀 것(띠가 없다). 띠 높이(--kos-bar-h)를 쓰는 규칙은
# 값이 없으면 0 이라 그대로 둔다.
LIVE_CSS = re.sub(r"/\*.*?\*/\n?", "", STAGING_CSS.replace(".kos-staging-bar{view-transition-name:kos-bar}\n", ""), flags=re.S)   # 주석(스테이징 설명)도 뺀다
assert ".kos-staging-bar" not in LIVE_CSS and "STAGING" not in LIVE_CSS
# 첫 화면만의 검색 노출 머리 — 옛 실사이트 index.html 의 값 그대로(네이버 서치어드바이저 소유확인 · 구조화 데이터). 바꾸면 소유확인이 풀린다
NAVER_VERIFY = "f8f4b5b432258c81a7635ea2fabc0ab0f967b885"
LD_JSON = ('\n{"@context":"https://schema.org","@graph":[\n {"@type":"Organization","@id":"https://kosai.kr/#org","name":"KOSAI",\n'
           '  "url":"https://kosai.kr/","logo":"https://kosai.kr/assets/favicon.png",\n'
           '  "contactPoint":{"@type":"ContactPoint","email":"hello@kosai.kr","contactType":"customer support"}},\n'
           ' {"@type":"WebSite","@id":"https://kosai.kr/#website","name":"KOSAI",\n  "alternateName":"코사이","url":"https://kosai.kr/",\n'
           '  "description":"국내 상장 종목 AI 분석 리포트",\n  "publisher":{"@id":"https://kosai.kr/#org"},"inLanguage":"ko"}\n]}\n')

# 스테이징 검색 — 홈(build_home_comp)과 같은 찾기 규칙: 이름 앞 · 종목코드 앞 · 이름 속 · 종목코드 속 · 업종 순, 같은 순위는 가나다순, 8개까지.
# 종목 자료(../data/stocks.js · 1.1MB)는 첫 화면을 무겁게 하지 않도록 검색창을 처음 누를 때 받는다.
# '리포트 찾기'는 종목이 하나로 정해질 때(고른 후보 · 결과 하나 · 이름이나 종목코드가 꼭 맞음)만 그 리포트로 가고, 여럿이면 후보를 펼친다.
# 엔터는 홈처럼 고른 후보, 없으면 첫 후보로 간다(실사이트와 같음)
SEARCH_JS = r"""(function(){
var forms=[].slice.call(document.querySelectorAll('form.search'));if(!forms.length)return;
var IDX=null,busy=false,wait=[];
/* 영어 화면(staging/i18n.js) — 영문명으로도 찾고, 후보는 영문명으로 보인다 */
var I=window.KOSi18n, EN=function(){return !!(I&&I.lang==='en')};
function esc(s){return String(s==null?'':s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;')}
/* 종목은 시세 자료(stocks.js)에서, 상장 전에 게시한 리포트의 종목은 리포트 색인(reports-index.js)의 ipo 칸에서 읽는다 — 시세 자료에는
   상장일 장 마감 뒤에야 종목이 오른다(2026-11-24 엠비디). 둘을 함께 받고 둘 다 온 뒤 찾는다 — 시세 자료만으로 먼저 찾으면 '엠비디'가
   '아이엠비디엑스' 하나로 정해져 그 리포트로 간다. 색인을 못 받으면 시세 자료만으로 찾는다 */
function load(cb){if(IDX){cb();return}wait.push(cb);if(busy)return;busy=true;
  var left=2,bad=false;
  function done(){if(--left)return;if(bad){busy=false;wait=[];return}
    var d=window.KOS_LIVE_DATA,ip=(window.KOS_REPORTS&&KOS_REPORTS.ipo)||{},seen={};IDX=[];
    ((d&&d.stocks)||[]).forEach(function(s){if(seen[s.ticker])return;seen[s.ticker]=1;IDX.push({t:s.ticker,n:s.name,e:I?I.nameEn(s):'',s:s.sector||''})});
    Object.keys(ip).forEach(function(t){var x=ip[t]||{};if(seen[t])return;seen[t]=1;IDX.push({t:t,n:x.name||t,e:I?I.nameEn({name:x.name||t,name_en:x.name_en||''}):'',s:x.sector||''})});
    var w=wait;wait=[];w.forEach(function(f){f()})}
  function get(src,ready,must){if(ready){done();return}var sc=document.createElement('script');sc.src=src;sc.onload=done;sc.onerror=function(){if(must)bad=true;done()};document.head.appendChild(sc)}
  get('../data/stocks.js',window.KOS_LIVE_DATA,1);get('../data/reports-index.js',window.KOS_REPORTS,0)}
function find(q){var t=q.trim().toLowerCase();if(!t||!IDX)return[];
  return IDX.map(function(s){var nm=s.n.toLowerCase(),ne=(s.e||'').toLowerCase(),sc=-1;
    if(nm.indexOf(t)===0||ne.indexOf(t)===0)sc=0;else if(s.t.toLowerCase().indexOf(t)===0)sc=1;else if(nm.indexOf(t)>=0||ne.indexOf(t)>=0)sc=2;else if(s.t.toLowerCase().indexOf(t)>=0)sc=3;else if(s.s.toLowerCase().indexOf(t)>=0)sc=4;
    return {s:s,sc:sc}}).filter(function(x){return x.sc>=0}).sort(function(a,b){return a.sc-b.sc||a.s.n.localeCompare(b.s.n,'ko')}).slice(0,8).map(function(x){return x.s})}
function hl(name,q){var t=q.trim(),i=name.toLowerCase().indexOf(t.toLowerCase());if(!t||i<0)return esc(name);return esc(name.slice(0,i))+'<mark>'+esc(name.slice(i,i+t.length))+'</mark>'+esc(name.slice(i+t.length))}
function go(t){location.href='stock.html?ticker='+encodeURIComponent(t)}
forms.forEach(function(f){
  var input=f.querySelector('input'),btn=f.querySelector('button'),ac=f.querySelector('.ac'),items=[],act=-1;if(!input||!btn||!ac)return;
  function close(){ac.classList.remove('show');input.setAttribute('aria-expanded','false');act=-1}
  function render(){var q=input.value;if(!q.trim()){close();return}if(!IDX){load(render);return}items=find(q);act=-1;
    ac.innerHTML=items.length?items.map(function(s,i){return '<a class="ac-item" role="option" href="stock.html?ticker='+encodeURIComponent(s.t)+'" data-i="'+i+'"><span class="ac-tk">'+esc(s.t)+'</span><span class="ac-nm">'+hl(EN()&&s.e?s.e:s.n,q)+'</span><span class="ac-sec">'+esc(s.s)+'</span></a>'}).join('')
      :'<div class="ac-empty">'+(EN()?'No results for “'+esc(q.trim())+'”':'“'+esc(q.trim())+'” 검색 결과가 없습니다')+'</div>';
    ac.classList.add('show');input.setAttribute('aria-expanded','true');fit()}
  function fit(){ac.style.maxHeight='';var h=f.closest('.hero');if(!h)return;var a=ac.getBoundingClientRect(),room=h.getBoundingClientRect().bottom-a.top-16;
    if(room<a.height)ac.style.maxHeight=Math.max(132,room)+'px'}   // 첫 화면 끝에서 잘리지 않게 — 넘치는 후보는 판 안에서 내려 본다
  function mark(n){var els=ac.querySelectorAll('.ac-item');if(!els.length)return;act=(n+els.length)%els.length;els.forEach(function(el,i){el.classList.toggle('on',i===act)});els[act].scrollIntoView({block:'nearest'})}
  input.addEventListener('focus',function(){load(function(){if(input.value.trim())render()})});
  input.addEventListener('input',render);
  input.addEventListener('keydown',function(e){var composing=e.isComposing||e.keyCode===229;
    if(e.key==='Enter'){if(!composing)e.preventDefault();load(function(){var pick=(act>=0&&items[act])?items[act]:find(input.value)[0];if(pick)go(pick.t);else if(input.value.trim())render()});return}
    if(composing&&e.key!=='Escape')return;if(!ac.classList.contains('show'))return;
    if(e.key==='ArrowDown'){e.preventDefault();mark(act+1)}else if(e.key==='ArrowUp'){e.preventDefault();mark(act-1)}else if(e.key==='Escape')close()});
  btn.addEventListener('click',function(){var q=input.value.trim();if(!q){input.focus();return}
    load(function(){if(act>=0&&items[act]){go(items[act].t);return}
      var rs=find(q),ex=rs.filter(function(s){return s.n===q||s.t===q})[0];if(ex||rs.length===1){go((ex||rs[0]).t);return}
      render();input.focus()})});
  document.addEventListener('click',function(e){if(!f.contains(e.target))close()});
  addEventListener('pageshow',function(e){if(e.persisted)close()});   // 뒤로 가기로 돌아온 페이지에 펼친 판이 남지 않게
});
})();"""

I = {
    "arrow": '<svg class="i" viewBox="0 0 24 24"><path d="M5 12h14M13 6l6 6-6 6"/></svg>',
    "search": '<svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="M21 21l-3.5-3.5"/></svg>',
    "moon": '<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/>',
    "ham": '<svg class="ham" viewBox="0 0 24 24"><path d="M4 7h16M4 12h16M4 17h16"/></svg>',
    "x": '<svg class="x" viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg>',
}
LINKS = [("홈", "#"), ("리포트", "#report"), ("업종 분석", "#sectors"), ("관심종목", "#"), ("모닝브리핑", "#brief")]   # 시안 — 멤버십 없음(랜딩은 KOSAI 소개)


def nav_links():
    """머리 · 휴대폰 메뉴의 링크. 스테이징은 다른 스테이징 페이지 머리(comp_common.PAGES_STAGING)와 같은 자리 — 관심종목 다음 — 에 멤버십을 둔다
    (사장 2026-10-02 "스테이징 랜딩페이지 헤더에는 멤버십 버튼도 넣어야지" · "꼬리에도 당연히 넣어야지"). 꼬리 '서비스' 목록도 이 목록을 쓴다. 시안에는 넣지 않았다."""
    if MODE != "staging":   # 시안 · 실사이트 — 멤버십 없음(실사이트에는 유료 서비스가 없다)
        return LINKS
    i = [t for t, _ in LINKS].index("관심종목") + 1
    return LINKS[:i] + [("멤버십", "#")] + LINKS[i:]


def sents(text):
    """문장마다 한 덩어리(.s = inline-block) — 줄은 문장 사이에서만 바뀐다. 한 문장이 칸보다 길면 그 안에서 바뀐다."""
    return " ".join(f'<span class="s">{g(x)}</span>' for x in re.split(r"(?<=[.?!])\s+", text) if x)


# 리포트 절 · 업종 절 그림 — landing_art.py 가 찍는 실제 화면. 이름: (가로, 세로) — img 의 width · height(자리를 미리 잡아 밀림이 없게).
# 왼쪽 휴대폰 화면(m1)은 오른쪽(m2)보다 폭의 25%(900 → 225) 길다 — 오른쪽이 그만큼 내려서고(.m2{margin-top:12%} ÷ 화면 폭 48%)
# 두 틀의 아래 끝이 같아서다. 같은 길이였을 때는 왼쪽 틀 아래가 비었다
SHOT = {"report": {"desk": (1840, 1413), "m1": (900, 1702), "m2": (900, 1477)},
        "sector": {"desk": (2112, 1040), "m1": (900, 1702), "m2": (900, 1477)}}


def webp_size(path):
    """WebP 그림의 가로 · 세로 — 파일 머리만 읽는다(손실 VP8 · 무손실 VP8L · 확장 VP8X)"""
    b = open(path, "rb").read(30)
    kind = b[12:16]
    if kind == b"VP8 ":
        return int.from_bytes(b[26:28], "little") & 0x3FFF, int.from_bytes(b[28:30], "little") & 0x3FFF
    if kind == b"VP8L":
        v = int.from_bytes(b[21:25], "little")
        return 1 + (v & 0x3FFF), 1 + ((v >> 14) & 0x3FFF)
    if kind == b"VP8X":
        return 1 + int.from_bytes(b[24:27], "little"), 1 + int.from_bytes(b[27:30], "little")
    return None


def en_shots(kind):
    """영어판 그림(…-en.webp, landing_art.py)이 다 있는가 — 스테이징 랜딩만 쓴다"""
    return all(os.path.exists(os.path.join(OUT, "img", f"{kind}-{n}-{t}-en.webp")) for n in SHOT[kind] for t in ("light", "dark"))


def shot(kind, label, cls="shot"):
    """실제 화면 그림 — 상자 없이 화면만. 넓은 화면은 데스크톱 화면 한 장, 한 열(820px 이하)은 휴대폰 화면 두 장.
    테마와 폭에 맞는 그림만 받는다(loading=lazy · display:none). 그림마다 alt 를 비우고 이름은 figure 가 갖는다.
    리포트 절(.shot)은 데스크톱 화면이 오른쪽 끝까지 이어지고, 업종 절(.shot.full)은 본문 폭 그대로다.
    스테이징은 영어판 그림도 함께 둔다(data-lang — 지금 말이 아닌 쪽은 숨겨 받지도 않는다). 영어 데스크톱 업종 화면은 글 길이가 달라
    높이가 한국어와 다르므로 크기를 그림 파일에서 읽는다"""
    en = real() and en_shots(kind)

    def two(n, sfx=""):
        w, h = webp_size(os.path.join(OUT, "img", f"{kind}-{n}-light{sfx}.webp")) if sfx else SHOT[kind][n]
        dl = (' data-lang="en"' if sfx else ' data-lang="ko"') if en else ""
        return "".join(f'<img class="{c}" src="img/{kind}-{n}-{t}{sfx}.webp" width="{w}" height="{h}" alt=""{dl} loading="lazy" decoding="async">'
                       for c, t in (("lt", "light"), ("dk", "dark")))
    return (f'<figure class="{cls}" role="img" aria-label="{esc(label)}">'
            + "".join(f'<div class="scr {n}">{two(n)}{two(n, "-en") if en else ""}</div>' for n in SHOT[kind]) + "</figure>")


# 갱신 절 그림 — 1년 공시 시계(사장 2026-10-01: 1안 → 단순화 → 달 이름은 1월, 4월, 7월, 10월 → 거래일은 뺀다). 한 해를 원 하나로 —
# 바깥 원은 한 해의 길, 안쪽 선이 12월 결산 법인의 정기보고서 제출 기간이다. 제출 기한은 사업연도가 끝난 뒤 90일(사업보고서), 분기와 반기가
# 끝난 뒤 45일이고(자본시장법 제159조 · 제160조), 마지막 날이 토요일 · 공휴일이면 다음 날이다(민법 제161조). 날로 세므로 윤년에는 사업보고서
# 기한이 3월 30일이다(2020년이 그랬다 — 서울신문 2020-02-27). 공휴일은 브리핑의 개장 판정(market_data.open_today)과 같은 공휴일 패키지.
# 처음에는 바깥 원에 거래일(점 하나가 하루)을 그렸다 — 임시공휴일이 지정될 때마다 다시 만들어야 맞아서 뺐다(사장 "매일 셀 수도 없고").
# 이제 공휴일이 닿는 곳은 기한 넷이 토요일 · 공휴일과 겹쳐 하루씩 밀리는 자리뿐이다
CYC_DUE = ((12, 31, -1, 90), (3, 31, 0, 45), (6, 30, 0, 45), (9, 30, 0, 45))   # 기간 끝(월, 일, 해 차이)과 그 뒤 날 수 — 이름은 copy_text 의 cyc.wins 순서


def cyc_data(wins):
    """공시 시계의 자료 — 기준 해(데이터의 오늘)부터 다섯 해. 해마다 날 수(n)와 제출 기간 [이름, 시작 날 번호, 기한 날 번호, 기한 월,
    기한 일](날 번호는 1월 1일이 0). 다섯 해를 담아 두므로 1월 1일마다 저절로 넘어가고, 페이지를 다시 만들면 기준 해가 데이터의 오늘을
    따라간다. 기한이 공휴일에 닿아 밀리는 경우만 공휴일 자료를 쓴다 — 기한 당일이 나중에 임시공휴일로 지정되면(2015년 8월 14일,
    그해 반기보고서 기한일) 다시 만들어야 하루 밀린 날짜가 들어간다."""
    import holidays as H
    out = {}
    for y in range(BASE.year, BASE.year + 5):
        kr = H.country_holidays("KR", years=[y - 1, y, y + 1])
        d0 = datetime.date(y, 1, 1)
        n = (datetime.date(y + 1, 1, 1) - d0).days
        win = []
        for name, (m, d, dy, k) in zip(wins, CYC_DUE):
            end = datetime.date(y + dy, m, d)
            due = end + datetime.timedelta(k)
            while due.weekday() >= 5 or due in kr:
                due += datetime.timedelta(1)
            win.append([name, (end + datetime.timedelta(1) - d0).days, (due - d0).days, due.month, due.day])
        out[str(y)] = {"y": y, "n": n, "win": win}
    return out


# 공시 시계의 영어 글자(스테이징 영어 화면). 그림 안 글자는 CYC_JS 가 그릴 때 고른다 — 사전으로 나중에 바꾸면 자리 다듬기가 어긋난다
CYC_EN = {
    "label": "The year {y} shown as a circle. The inner lines mark the periodic report filing windows for companies with a December fiscal year-end.",
    "next": "Next deadline: {w}, {M} {d}.",
    "mon": "{M}", "due": "Due {M} {d}", "today": "Today",
    "wins": ["Annual report", "Q1 report", "Half-year report", "Q3 report"],
}


def cyc(T):
    """갱신 절 그림 — 공시 시계의 자리, 범례, 자료. 그림은 CYC_JS 가 방문자 화면에서 그린다(오늘이 날마다 바뀌므로). 여기 적는 설명은
    기준 해의 것이고, 해가 바뀌면 CYC_JS 가 그해 것으로 고친다."""
    import json
    data = cyc_data(T["wins"])
    y0 = data[str(BASE.year)]
    t = {k: T[k] for k in ("label", "next", "mon", "due", "today")}
    d = {"years": data, "t": t}
    if real():   # 영어 화면 — {M} 은 달 약자(Jan …). 보고서 이름은 wins 와 같은 차례
        d["te"] = CYC_EN
    blob = json.dumps(d, ensure_ascii=False, separators=(",", ":"))
    label = T["label"].format(y=y0["y"])
    return (f'<figure class="cyc" id="cyc" role="img" aria-label="{esc(label)}"><div class="cyc-box" id="cycBox"></div>'
            f'<figcaption class="cyc-lg"><span><i class="g-ar"></i>{esc(T["lg_ar"])}<em>{esc(T["lg_em"])}</em></span></figcaption>'
            f'<script type="application/json" id="cycData">{blob}</script></figure>')


def more(label, href="#"):
    """'…보기' 링크. 글은 span 하나로 감싼다 — 링크가 inline-flex 라 글 사이에 요소(스테이징의 data-live 호수)가 끼면 조각마다 6px 씩
    벌어지고, 영어 화면도 글을 한 덩어리로 바꿀 수 있어야 한다('제32호 읽기' → 'Read issue 32')"""
    return f'<a class="more" href="{href}"><span>{label}</span> {I["arrow"]}</a>'


def nav():
    """머리 · 휴대폰 메뉴. 스테이징 · 실사이트는 실제 페이지로 가고, 로그인 상태(auth-state.js)가 찾는 자리(#navRight · #acct · #mauth)를 둔다."""
    stg = real()
    lk = "".join(f'<a href="{href(t, h)}">{t}</a>' for t, h in nav_links())
    a = lambda t: f'<a href="{href(t)}">{t}</a>'
    return ('<div id="kosEdgeTop" aria-hidden="true"></div><div id="kosEdgeBot" aria-hidden="true"></div>'
            f'<nav class="nav on-band" id="nav"><div class="nav-in"><a class="brand" href="{href("brand")}"><img class="lt" src="{ASSETS}/kosai-wordmark-black.png" alt="KOSAI">'
            f'<img class="dk" src="{ASSETS}/kosai-wordmark-white.png" alt="KOSAI"></a><div class="links">{lk}</div>'
            + ('<div class="right" id="navRight">' if stg else '<div class="right">')
            + f'<a class="login" href="{href("로그인")}">로그인</a>' + ('<div class="acct" id="acct"></div>' if stg else '')
            + f'<button class="ib" id="themeBtn" aria-label="테마 전환"><svg viewBox="0 0 24 24" id="themeIcon">{I["moon"]}</svg></button>'
            f'<button class="ib menu" id="menuBtn" aria-label="메뉴" aria-expanded="false" aria-controls="mmenu">{I["ham"]}{I["x"]}</button></div></div></nav>'
            f'<div class="mmenu" id="mmenu"><div class="mm-links">{lk}</div><div class="sep"></div>'
            + ('<div class="mm-auth" id="mauth">' if stg else '<div class="mm-auth">') + a("로그인") + a("회원가입") + '</div>'
            '<div class="mm-foot">' + "".join(a(t) for t in ("회사 소개", "문의하기", "피드백", "이용약관", "개인정보 처리방침")) + '</div></div>')


def foot():
    a = lambda t, cls="": f'<a{cls} href="{href(t)}">{t}</a>'
    notice = legal = ''
    if real():   # 사업자 정보의 원본은 patch_biz_footer.BIZ 하나다(comp_common.BIZ_SPANS — 다른 스테이징 · 실사이트 페이지와 같은 글)
        import comp_common
        biz = comp_common.BIZ_SPANS + comp_common.sell_spans(MODE)   # 통신판매 표시 — 스테이징은 늘, 실사이트는 PAID_LIVE 부터
        # 약관 개정 공지 · 유사투자자문업자 법정 표시 — 다른 페이지 꼬리(comp_common.footer_html)와 같은 스위치 · 같은 글
        if MODE == "staging" or comp_common.NOTICE_LIVE:
            notice = a("약관 개정 안내")
        if MODE == "live" and comp_common.ACCESS_NOTICE:   # 리포트 열람 방법 변경 공지(2026-12-03 시행) — 다른 페이지 꼬리와 같은 스위치(comp_common.access_on)
            notice += a("리포트 열람 안내")
        if MODE == "staging" or comp_common.SIMIL_LIVE:
            legal = (f'<p class="legal-note">{comp_common.LEGAL_NOTE_KO}</p>'
                     '<style>.foot .legal-note{margin:12px 0 0;max-width:720px;font:400 12px/18px var(--font);color:var(--ink-62)}</style>')
    else:
        biz = ('<span>상호 코사이</span><span>대표 임범준</span><span>사업자등록번호 380-25-02019</span>'
               '<span>주소 서울시 양천구 목동동로12길 50, 동성빌딩 4층 459호</span><span>이메일 hello@kosai.kr</span>')
    return (f'<footer class="foot"><div class="w"><a class="brand" href="{href("brand")}"><img class="lt" src="{ASSETS}/kosai-wordmark-black.png" alt="KOSAI">'
            f'<img class="dk" src="{ASSETS}/kosai-wordmark-white.png" alt="KOSAI"></a>'
            '<div class="fgrid"><div class="fcol"><h4>서비스</h4>' + "".join(a(t) for t, _ in nav_links()) + '</div>'   # 머리와 같은 목록 — 스테이징은 멤버십까지(다른 스테이징 페이지 꼬리와 같음)
            '<div class="fcol"><h4>회사</h4>' + "".join(a(t) for t in ("회사 소개", "문의하기", "피드백")) + '</div>'
            '<div class="fcol"><h4>정책</h4>' + a("이용약관") + a("개인정보 처리방침", ' class="pp"') + notice + '</div></div>'
            f'<div class="biz">{biz}</div>{legal}'
            f'<div class="copy">© {SC.copy_year()} KOSAI</div></div></footer>')   # 해는 한국 시간의 올해(stamp_counts.copy_year)


def search_box(ph="종목명 또는 종목코드", sid=""):
    """검색창 — 안내에 특정 종목 예시를 넣지 않는다(사장 "예시로 특정 종목을 왜 보여주나"). 스테이징 · 실사이트는 자동완성 판(.ac)을 안에 둔다(SEARCH_JS)."""
    if real():
        return (f'<form class="search" role="search" onsubmit="return false">{I["search"]}<input placeholder="{ph}" aria-label="종목 검색" autocomplete="off"'
                f' role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="{sid}">'
                f'<button class="btn btn-ink" type="button">리포트 찾기</button><div class="ac" id="{sid}" role="listbox"></div></form>')
    return (f'<form class="search" role="search" onsubmit="return false">{I["search"]}<input placeholder="{ph}" aria-label="종목 검색" autocomplete="off">'
            '<button class="btn btn-ink" type="button">리포트 찾기</button></form>')


def orb_data():
    """첫 화면의 행성 — 점은 모두 같은 크기로 경위선 격자의 교차점에 놓이고, 점의 수는 종목 수가 아니라 간격에서 나온다(ORB_JS 의
    grid — 눈에 보이는 간격 0.9°. 사장 2026-10-01 "점 수를 종목 수만큼 넣을 필요는 없어"). 여기서 넘기는 것은 반짝임의 몫뿐이다 —
    최근 14일 안에 새로 쓴 리포트(r)가 전체 종목(n)에서 차지하는 비율만큼 점이 천천히 밝아졌다 어두워진다. 종목 순서는 고정 씨앗으로
    섞어 빌드마다 같다. 계산은 stamp_counts.orb_json — 실사이트 첫 화면을 30분마다 고치는 스크립트와 같은 함수다.
    5판 뒤 구 다듬기(사장 2026-09-27 "점이 불규칙하게 위치해 있어서 규칙적으로") — 피보나치 배치와 시가총액 크기를 버렸다."""
    return orb_json(BASE)


def sources_avg():
    """화면에 나오는 리포트(새 형식, 없으면 옛 형식)의 출처 수 평균 — 소수 첫째 자리까지. 정의는 stamp_counts.sources_avg."""
    return SC.sources_avg()


def copy_text(n_rep, n_sec, brief_no, src_avg):
    """랜딩 문구 전부 — 5판(2026-09-27 사장 "AI 말투를 없애고 대기업 말투를 적용해"):
    서브는 조각 없이 끝까지 쓴 합쇼체 문장으로, 말장난·대구·'~의 몫' 같은 꾸밈 없이 사실을 담담하게. 주어가 필요하면 'KOSAI'.
    제목은 명사구 중심, 합쇼체 단언 하나(태도), 요청 하나(마지막). 가운뎃점 없음 · 기준일 없음 · 특정 종목 예시 링크 없음.
    첫 화면 서브에서 'AI가 씁니다'를 뺐다(사장 "싸구려 느낌") — AI 는 원칙 절에서 한 번, 무엇을 AI 가 하지 않는지로 말한다.
    둘째 절은 '좋게 볼 이유와 조심할 이유'가 아니라 방문자가 얻는 것(한 편에 담은 기업 분석)으로 연다 — 강세·약세 요인은 그 근거로.
    첫 화면 다음에는 숫자 하나(2026-10-01 사장) — 제목 '증권사가 다루지 않는 종목까지'의 증거다. 숫자 절 끝의
    'KOSAI는 해당 기업에 대해서도 분석 리포트를 제공합니다'(2026-10-01 사장 승인)가 숫자와 리포트 절 사이의 '그래서'를 드러낸다 — 리포트가 없는
    상장사가 2026년 9월 신규 상장 2개사뿐임을 확인한 문장이다(보고서 4-8). 리포트가 빠진 상장사가 늘면 다시 확인할 것.
    처음 문장 '이들 기업의 리포트도 발행합니다'는 '기업이 낸 보고서'로도 읽히고 앞 문장의 '보고서 · 발간'과 말이 엇갈려(사장 "어색하다")
    '해당 기업에 대해서도'(무엇에 관한 리포트인지 분명) · '제공합니다'(첫 화면 서브와 같은 동사)로 고쳤다."""
    pct = f"{GAP['none'] / GAP['total'] * 100:.1f}"
    when = gap_when(BASE)   # 집계가 묵으면 '지난해'가 틀린 말이 된다(stamp_counts.gap_when)
    return {
        "h1": "증권사가 다루지\u00a0않는<br>종목까지",
        "h1_plain": "증권사가 다루지 않는 종목까지",
        "lede": f"{SCOPE} {n_rep:,}개 종목의 기업\u00a0분석\u00a0리포트를 제공합니다.",
        # '10곳 중 6곳'은 60%라 부풀린 말이 된다 — 정확한 비율로. 총수(2,674)는 첫 화면의 종목 수와 헷갈리니 출처 줄에만
        # 대기업 말투 — '나오다'(구어) 대신 '발간', '한 건도' 같은 강조 없이, 회사 수는 '개사'(사장 2026-10-01 "대기업 말투 좀 써")
        # 제목이 숫자를 설명한다 — 큰 숫자만 두면 '58.8%가 뭔데?'가 되고, 아래 문장은 기업 수라 비율과 바로 이어지지 않았다(사장 2026-10-01
        # "메인 카피로 설명할 수는 없을까" → 권장안 승인). 제목은 쉬운 말('증권사 리포트'), 서브는 정확한 정의와 기업 수 — 제목과 같은 말을
        # 되풀이하지 않게 서브의 '국내 상장사는'을 '기업은'으로. 첫 화면 제목과 같이 '증권사'로 시작해 주장과 근거가 이어진다
        "gap_h": "증권사 리포트가 없는<br class=\"m\"> 국내\u00a0상장사",
        "gap": (f"{pct}%", f"{when} 증권사 기업분석 보고서가 발간되지\u00a0않은 기업은 {GAP['none']:,}개사입니다. "
                           "KOSAI는 해당 기업에 대해서도 분석\u00a0리포트를\u00a0제공합니다.",
                f"자료: {GAP['src']}, {GAP['year']}년 상장사 {GAP['total']:,}개사 집계"),
        "report": ("리포트", "한 편에 담은<br>기업 분석",
                   "사업 구조와 실적, 업황, 전망, 리스크를 차례로 정리합니다. 강세 요인과 약세 요인을 함께 제시해 어느\u00a0한쪽으로\u00a0치우치지\u00a0않습니다."),
        "report_shot": "KOSAI 기업 분석 리포트의 실제 화면. 목차와 리포트 개요, 사업 구조, 실적 추이가 차례로 보입니다.",
        # '목표주가도 없습니다'는 틀린 말 — 새 형식 2,563편 중 616편이 증권사 목표주가를 출처와 함께 인용한다. KOSAI 가 제시하지 않을 뿐('자체')
        "stance": ("", "매수도 매도도<br>권하지 않습니다",
                   "KOSAI는 자체 투자의견과 목표주가를 제시하지 않습니다. 투자 판단에 필요한 사실과 근거를 정리하는 데 집중합니다."),
        "fresh": ("", "공시와 함께<br>갱신되는 리포트",
                  "분기보고서와 반기보고서, 사업보고서가 공시되면 리포트를\u00a0새로\u00a0작성합니다. 주가와 밸류에이션 지표는 거래일마다 반영합니다."),
        # 갱신 절 그림(공시 시계) — 그림 안 글자와 읽는 프로그램의 설명. {y} 해 · {w} 보고서 · {m}월 {d}일(CYC_JS 가 채운다)
        "cyc": {
            "label": "{y}년 한 해를 원으로 나타낸 그림입니다. 안쪽 선은 12월 결산 법인의 정기보고서 제출 기간입니다.",
            "next": "{w} 제출 기한은 {m}월 {d}일입니다.",
            "mon": "{m}월", "due": "{m}월 {d}일까지", "today": "오늘",
            "lg_ar": "정기보고서 제출 기간", "lg_em": "12월 결산 법인 기준",
            "wins": ["사업보고서", "1분기보고서", "반기보고서", "3분기보고서"],
        },
        # 원칙 셋 — 코드로 확인한 사실만(보고서 4부 사실 장부). '숫자는 AI가 만들지 않는다'처럼 넓히지 않는다(AI 해석 문장의 숫자는 검증 밖)
        "trust": ("", "리포트의<br>세 가지 원칙", ""),
        "trust_points": [
            ("공시 원본 수치", "실적 표와 차트의 수치는 금융감독원 전자공시\u2060(DART) 원본에서 가져오며, AI가\u00a0생성하지\u00a0않습니다."),
            ("출처 공개", f"분석의 근거가 된 자료를 리포트마다 출처로\u00a0공개합니다. 한\u00a0편당 평균\u00a0{src_avg}건입니다."),
            ("발행 전 검수", "투자 권유로 읽힐 수 있는 표현은 발행\u00a0전에 자동으로 검수해\u00a0수정합니다."),
        ],
        "trust_link": "작성 방식 자세히 보기",
        "hero_link": "전체 리포트 보기",
        "brief": ("모닝브리핑", "개장 전에 읽는<br>시장 브리핑",
                  "전일 국내 증시와 간밤의 해외 시장, 주요\u00a0일정을\u00a0정리합니다. 발행 시각은 거래일 오전\u00a07시\u00a030분 전후입니다."),
        # 업종 절 — '흐름'과 '정리합니다'는 업종 분석을 제공한다는 말로 들리지 않았다(사장 2026-10-01 "히트맵으로 정리해놓는다는 식으로밖에
        # 안 들려"). 제목에 '분석 리포트', 서브에는 업종 화면의 실제 목차 항목(산업 구조 · 최근 동향 · 향후 전망 · 리스크 요인)
        "sectors": ("업종 분석", f"{n_sec}개 업종의<br>분석 리포트",
                    "업종마다 산업 구조와 최근 동향, 향후 전망, 리스크\u00a0요인을 분석합니다. 개별 기업을 산업 전체의 맥락에서 살펴볼 수 있습니다."),
        "sectors_shot": "KOSAI 업종 분석의 실제 화면. 업종 요약과 목차, 업종 개요, 리스크 요인이 차례로 보입니다.",
        "end": "궁금한 종목의<br>리포트를 확인하세요",
        "brief_link": f"제{brief_no}호 읽기",
        "sectors_link": "전체 업종 보기",
        # 문서 제목 · 검색 설명 · 공유 설명 — 상호로 시작하고 바뀌는 숫자를 넣지 않는다(2026-10-04 사장 승인). 네이버 웹마스터 가이드: 메인 페이지
        # 제목은 브랜드명으로 쓰고, 검색 노출을 위해 메인 페이지 제목 · 설명을 자주 바꾸면 불이익을 받을 수 있다. 종목 수를 넣었을 때는 수가 바뀔
        # 때마다 제목이 바뀌었고 설명에는 상호가 없었다 — 네이버 'kosai' 검색에서 회사 소개 페이지가 첫 화면보다 앞에 나왔다
        "title": "KOSAI — 기업 분석 리포트",
        "og_title": "KOSAI — 증권사가 다루지 않는 종목까지",
        "desc": f"KOSAI는 {SCOPE} 종목의 기업 분석 리포트와 모닝브리핑, 업종 분석을 제공합니다.",
        "og_desc": f"{SCOPE} 종목의 기업 분석 리포트",
    }


def live(v, name):
    """매일 바뀌는 값 — 스테이징 · 실사이트에서는 data-live="이름" 으로 감싼다. 생성기 비교(build_staging · build_live --check)는
    그 자리를 빼고 견주고(mask), 실사이트는 stamp_counts.py 가 그 이름으로 찾아 값을 고친다. 시안은 그대로."""
    return f'<span data-live="{name}">{v}</span>' if real() else v


def mask(html):
    """생성기 비교에서 뺄 자리 — data-live 로 표시한 매일 바뀌는 값(리포트 수 · 업종 수 · 출처 평균 · 호수 · 행성 · 공시 시계 자료 · '지난해')과
    공시 시계 설명의 해. 아침 브리핑 작업이 날마다 스테이징을 다시 만들어 맞추므로, 낮 동안 자료가 바뀌어도 비교가 깨지지 않게 한다."""
    html = re.sub(r'(<(span|script|title)\b[^>]*\sdata-live\b[^>]*>).*?(</\2>)', r'\1\3', html, flags=re.S)
    # 페이지 끝 번역 사전의 숫자로 시작하는 항목('1개 종목' 등)도 뺀다. 사전은 페이지 글에 나오는 말만 싣는데, 매일 바뀌는 숫자
    # ('국내 상장 2,681개 종목')의 끝자리에 따라 실리고 빠진다 — stamp_counts 는 숫자만 고치고 사전은 고치지 않아, 종목 수가
    # 2,682 → 2,681 로 바뀐 날 비교가 깨졌다(2026-10-19).
    html = re.sub(r'"\d[^"]*":"[^"]*",?', '', html)
    return re.sub(r'(<figure class="cyc" id="cyc" role="img" aria-label=")[^"]*', r'\1', html)


def page():
    stg = real()   # 스테이징 · 실사이트 — 매일 바뀌는 값에 data-live 표시
    # 리포트 수 — 리포트가 있는 상장 종목(상장 종목 ∩ 색인). 색인 항목 수를 그대로 쓰면 상장폐지 종목이 남은 동안 많게 나온다
    n_rep = report_count()
    src = sources_avg()
    # 업종 수 — 분석 글이 있는 대표 업종만(테마 둘과 '기타' 는 빼고). 분류(categories)를 세면 테마가 업종으로 들어가 30 이 됐다(2026-10-02 → 28)
    # 브리핑 호수 — 발행한 브리핑 수(발행하지 않은 원고는 세지 않는다 · 10/2 실측 파일 32 · 발행 31)
    C = copy_text(n_rep, live(sector_count(), "sec"), live(brief_no(), "brief"), src)

    def head_block(key, link=""):   # .rv — 스크롤 등장(RV_JS)
        eb, h, sub = C[key]
        return ((f'<p class="eyebrow rv">{eb}</p>' if eb else "") + f'<h2 class="h2 rv">{h}</h2><p class="sub rv">{sents(sub)}</p>'
                + link.replace('class="more"', 'class="more rv"', 1))

    num = f"{n_rep:,}"
    dl = ' data-live="rep"' if stg else ""
    dorb = ' data-live="orb"' if stg else ""
    lede = g(C["lede"]).replace(num, f'<span class="num"{dl}>{num}</span>', 1)   # 실사이트는 stamp_counts.py 가 30분마다 맞추는 자리
    # 첫 화면 — 어두운 무대(.dz: 머리·사파리 가장자리 띠가 어두운 색을 따른다) · 큰 제목 · 검색 · 아래에서 떠오르는 종목의 구
    hero = (f'<header class="hero dz" id="hero"><div class="hero-in w"><h1>{C["h1"]}</h1><p class="lede"><span class="s">{lede}</span></p>'
            + search_box(sid="acHero")
            + f'<div class="alt">{more(C["hero_link"], href("hero_link"))}</div></div>'
            f'<div class="orb-box" aria-hidden="true"><canvas class="orb" id="orb"></canvas></div>'
            f'<script type="application/json" id="orbData"{dorb}>{orb_data()}</script></header>')
    # 숫자 하나 — 첫 화면 제목의 증거라 바로 다음 절. 제목이 숫자를 설명하고(무엇) 큰 숫자가 그 아래(얼마). 숫자 칸(.cnt)은 h2 바로
    # 아래 두어야 RV_JS 의 cnt() 가 h2 에 읽는 프로그램용 이름(제목 + 최종값)을 단다. data-i18n-skip — 영어 화면(i18n.js)이 제목 덩어리를
    # 통째로 바꾸면서 세는 칸을 지우지 않게(제목 글만 바뀐다)
    gp, gs, gsrc = C["gap"]
    sec_gap = (f'<section class="sec w solo stat" id="gap"><h2 class="stat-h rv"><span class="h2">{C["gap_h"]}</span> <span class="cnt stat-n" data-i18n-skip>{esc(gp)}</span></h2>'
               f'<p class="sub rv">{sents(gs)}</p><p class="src rv">{g(gsrc)}</p></section>')
    if stg:   # '지난해'는 데이터의 해가 바뀌면 '2025년'이 된다(copy_text · stamp_counts.gap_when)
        when = gap_when(BASE)
        assert sec_gap.count(f"{when} 증권사") == 1, when
        sec_gap = sec_gap.replace(f"{when} 증권사", f"{live(when, 'when')} 증권사", 1)
    sec_report = (f'<section class="sec w" id="report"><div class="split"><div class="tx">{head_block("report")}</div>'
                  + shot("report", C["report_shot"]) + '</div></section>')
    sec_fresh = (f'<section class="sec w" id="fresh"><div class="split rev"><div class="tx">{head_block("fresh")}</div>'
                 + cyc(C["cyc"]) + '</div></section>')
    if stg:
        sec_fresh = sec_fresh.replace('<script type="application/json" id="cycData">', '<script type="application/json" id="cycData" data-live="cyc">', 1)
    pts = "".join(f'<li class="rv"><h3>{g(t)}</h3><p>{sents(d)}</p></li>' for t, d in C["trust_points"])
    if stg:   # 출처 평균 — 문장은 글자로 다듬어 들어가므로(sents) 다 만든 뒤에 감싼다
        assert pts.count(f"{src}건") == 1, src
        pts = pts.replace(f"{src}건", f"{live(src, 'src')}건", 1)
    sec_trust = (f'<section class="sec w trust"><h2 class="h2 rv">{C["trust"][1]}</h2><ul class="proof">{pts}</ul>'
                 + more(C["trust_link"], href("trust_link")).replace('class="more"', 'class="more rv"', 1) + '</section>')   # 링크는 작성 방식(회사 소개) — 특정 종목 예시는 두지 않는다(사장)
    sec_brief = (f'<section class="band dz" id="brief"><canvas class="dawn" id="dawn" aria-hidden="true"></canvas>'
                 f'<div class="w split"><div class="tx">{head_block("brief", more(C["brief_link"], href("brief_link")))}</div></div></section>')   # 그림은 DAWN_JS
    sec_sectors = (f'<section class="sec w stack" id="sectors">{head_block("sectors", more(C["sectors_link"], href("sectors_link")))}'
                   + shot("sector", C["sectors_shot"], "shot full") + '</section>')
    sec_stance = f'<section class="sec w solo">{head_block("stance")}</section>'
    sec_end = (f'<section class="end w"><h2 class="h2 rv">{C["end"]}</h2>'
               + f'<div class="rv">{search_box(sid="acEnd")}</div></section>')   # 검색창은 밑줄 transition 이 있어 감싼 상자를 올린다

    orb_js = "<script>" + ORB_JS + "</script>"
    rv_js = "<script>" + RV_JS + "</script>"   # 다른 스크립트와 따로 — 저쪽이 실패해도 글이 숨은 채로 남지 않게
    cyc_js = "<script>" + CYC_JS + "</script>"   # 공시 시계도 따로 — 실패해도 다른 것은 돈다
    dawn_js = "<script>" + DAWN_JS + "</script>"   # 브리핑 띠 그림도 따로
    js = ("<script>(function(){"
          "var root=document.documentElement,nav=document.getElementById('nav'),zs=[].slice.call(document.querySelectorAll('.dz')),"
          "meta=document.querySelector('meta[name=\"theme-color\"]'),tick=false;"
          "function over(y){for(var i=0;i<zs.length;i++){var b=zs[i].getBoundingClientRect();if(b.top<=y&&b.bottom>=y)return true}return false}"
          "function upd(){tick=false;nav.classList.toggle('scrolled',scrollY>32);"
          "var open=nav.classList.contains('menu-open'),H=innerHeight,top=!open&&over(6);"
          "var nb=nav.getBoundingClientRect();nav.classList.toggle('on-band',!open&&over(nb.top+nb.height/2));root.classList.toggle('band-top',top);root.classList.toggle('band-bot',!open&&over(H-6));"
          "var cs=getComputedStyle(root);meta.setAttribute('content',(top?cs.getPropertyValue('--band'):cs.getPropertyValue('--bg')).trim())}"
          "function req(){if(!tick){tick=true;requestAnimationFrame(upd)}}"
          "addEventListener('scroll',req,{passive:true});addEventListener('resize',req);upd();"
          "var sun='<path d=\"M12 4V2M12 22v-2M4.9 4.9 3.5 3.5M20.5 20.5l-1.4-1.4M4 12H2M22 12h-2M4.9 19.1l-1.4 1.4M20.5 3.5l-1.4 1.4\"/><circle cx=\"12\" cy=\"12\" r=\"4\"/>',"
          "moon='" + I["moon"] + "';"
          "var icon=document.getElementById('themeIcon');function paint(){icon.innerHTML=root.getAttribute('data-theme')==='dark'?sun:moon}paint();"
          "document.getElementById('themeBtn').addEventListener('click',function(){var t=root.getAttribute('data-theme')==='dark'?'light':'dark';root.setAttribute('data-theme',t);"
          "try{localStorage.setItem('kos-theme',t)}catch(e){}paint();upd()});"
          "var mb=document.getElementById('menuBtn'),mm=document.getElementById('mmenu'),mn=document.querySelector('main'),ft=document.querySelector('footer');"
          "function setMenu(on){nav.classList.toggle('menu-open',on);mm.classList.toggle('open',on);mb.setAttribute('aria-expanded',on?'true':'false');root.style.overflow=on?'hidden':'';mn.inert=on;ft.inert=on;if(window.KOSSmoothScroll){on?KOSSmoothScroll.stop():KOSSmoothScroll.start()}upd()}"
          "mb.addEventListener('click',function(){setMenu(!nav.classList.contains('menu-open'))});"
          "mm.addEventListener('click',function(e){if(e.target.closest('a'))setMenu(false)});"
          "document.addEventListener('keydown',function(e){if(e.key==='Escape'&&nav.classList.contains('menu-open')){setMenu(false);mb.focus()}});"
          "matchMedia('(min-width:821px)').addEventListener('change',function(e){if(e.matches)setMenu(false)})"
          "})();</script>")
    # 첫 화면이 어두운 무대라 처음 색은 무대 색 — 내리면 upd() 가 페이지 색으로 바꾼다
    theme = ("<script>(function(){var t='light';try{t=localStorage.getItem('kos-theme')||'light'}catch(e){}var r=document.documentElement;"
             "r.setAttribute('data-theme',t);r.classList.add('band-top');"
             "if('IntersectionObserver' in window&&!matchMedia('(prefers-reduced-motion: reduce)').matches)r.classList.add('rv-on');"
             "document.querySelector('meta[name=\"theme-color\"]').setAttribute('content',t==='dark'?'#1c1c1e':'#141414')})();</script>")
    main = f"<main>{hero}{sec_gap}{sec_report}{sec_stance}{sec_trust}{sec_fresh}{sec_sectors}{sec_brief}{sec_end}</main>"
    if MODE == "live":
        # 실사이트 — 멤버십 · STAGING 띠 · 모의 결제 없음. 검색 노출 머리는 옛 실사이트 첫 화면에서 지키던 것을 그대로 둔다:
        # canonical https://kosai.kr/ · 네이버 소유확인 · 구조화 데이터(Organization + WebSite) · 공유 그림. 문서 제목 · 설명 · 공유 설명은
        # copy_text 의 것이고 바뀌는 숫자가 없다(상호로 시작하는 고정 문구 · check_seo 7번이 지킨다).
        # 번역 엔진 · 통계는 머리, 로그인 상태 · 휠 스크롤 모듈과 번역 사전은 comp_common.finish 가 꼬리에 붙인다
        import comp_common as CC
        head = ('<!doctype html><html lang="ko"><head><meta charset="utf-8">\n' + CC.LIVE_HEAD
                + '<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><meta name="format-detection" content="telephone=no">\n'
                f'<meta name="theme-color" content="#141414"><title>{esc(C["title"])}</title>\n'
                + CC.seo_tags(CC.SITE + "/", C["title"], C["desc"], og_title=C["og_title"], og_desc=C["og_desc"])
                + f'<meta name="naver-site-verification" content="{NAVER_VERIFY}">\n<script type="application/ld+json">{LD_JSON}</script>\n'
                f'<link rel="icon" href="{ASSETS}/favicon.png?v=k2"><link rel="stylesheet" href="{FONTS}/pretendard-subset.css">'
                f'<style>\n{CSS.strip()}\n{LIVE_CSS.strip()}\n</style>{theme}</head><body>')
        return (head + nav() + main + foot() + rv_js + cyc_js + dawn_js + orb_js + js
                # 종목 링크는 맨 위부터 쓴 옛 모양으로 두면 comp_common.finish 가 종목마다 만든 페이지(/stock/005930.html)로 바꾼다
                + "<script>" + SEARCH_JS.replace("'../data/stocks.js'", "'/data/stocks.js'").replace("'../data/reports-index.js'", "'/data/reports-index.js'")
                .replace("'stock.html?ticker='", "'/stock.html?ticker='")
                .replace('href="stock.html?ticker=', 'href="/stock.html?ticker=') + "</script>\n</body></html>")
    if stg:
        # 스테이징 — 다른 스테이징 페이지와 같은 머리 스크립트(모의 결제 · 통계 끔) · 전화번호 자동인식 끔 · 아이콘. 옷은 한 장에 담는다(생성기 비교가
        # html 만 보므로). 설명 · 공유 메타는 두지 않는다(noindex). STAGING 띠는 머리 위, 로그인 상태 · 휠 스크롤 모듈은 comp_common.finish 가 붙인다
        import comp_common as CC
        head = ('<!doctype html><html lang="ko" data-staging><head><meta charset="utf-8">\n' + CC.STAGING_HEAD
                + '<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><meta name="format-detection" content="telephone=no">'
                f'<meta name="robots" content="noindex,nofollow"><meta name="theme-color" content="#141414"><title>{esc(C["title"])}</title>'
                f'<link rel="icon" href="{ASSETS}/favicon.png?v=k2"><link rel="stylesheet" href="{FONTS}/pretendard-subset.css">'
                f'<style>\n{CSS.strip()}\n{STAGING_CSS.strip()}\n</style>{theme}</head><body>')
        return (head + CC.STAGING_BAR + nav() + main + foot() + rv_js + cyc_js + dawn_js + orb_js + js
                + "<script>" + SEARCH_JS + "</script>\n</body></html>")
    head = ('<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">'
            f'<meta name="robots" content="noindex,nofollow"><meta name="theme-color" content="#141414"><title>{esc(C["title"])}</title>'
            f'<meta name="description" content="{esc(C["desc"])}"><meta property="og:title" content="{esc(C["og_title"])}">'
            f'<meta property="og:description" content="{esc(C["og_desc"])}">'
            f'<link rel="stylesheet" href="{FONTS}/pretendard-subset.css"><link rel="stylesheet" href="landing.css">{theme}</head><body>')
    return head + nav() + main + foot() + rv_js + cyc_js + dawn_js + orb_js + js + "</body></html>"


def check_imgs():
    """리포트 절 · 업종 절 그림이 다 있고 SHOT 크기와 같은가 — 틀리면 까닭을 돌려준다(없으면 None)."""
    missing = [f"img/{k}-{n}-{t}.webp" for k in SHOT for n in SHOT[k] for t in ("light", "dark")
               if not os.path.exists(os.path.join(OUT, "img", f"{k}-{n}-{t}.webp"))]
    if missing:
        return f"리포트 절 · 업종 절 그림이 없다 — python3 scripts/concepts/landing_art.py 를 먼저 돌린다: {missing}"
    wrong = [f"img/{k}-{n}-{t}.webp {got} ≠ {SHOT[k][n]}" for k in SHOT for n in SHOT[k] for t in ("light", "dark")
             if (got := webp_size(os.path.join(OUT, "img", f"{k}-{n}-{t}.webp"))) != SHOT[k][n]]
    if wrong:   # 다시 찍어 크기가 바뀌었는데 SHOT 을 그대로 두면 자리가 어긋난다(왼쪽 휴대폰 화면은 틀에 꼭 맞아야 한다)
        return f"그림 크기가 SHOT 과 다르다 — SHOT 을 고치거나 landing_art.py 의 자를 범위를 본다: {wrong}"
    # 영어판 — 휴대폰 화면은 틀에 꼭 맞아야 하므로 한국어와 같은 크기, 데스크톱 화면은 같은 폭(업종 화면 높이는 글 길이를 따른다)
    wrong = [f"img/{k}-{n}-{t}-en.webp {got} ≠ {SHOT[k][n]}" for k in SHOT if en_shots(k) for n in SHOT[k] for t in ("light", "dark")
             if (got := webp_size(os.path.join(OUT, "img", f"{k}-{n}-{t}-en.webp"))) != SHOT[k][n] and (n != "desk" or got[0] != SHOT[k][n][0])]
    if wrong:
        return f"영어판 그림 크기가 한국어와 다르다 — landing_art.py 의 자를 범위를 본다: {wrong}"
    return None


def build_staging(out_dir):
    """스테이징 첫 페이지 — out_dir/index.html 과 그림(out_dir/img/ · 시안 그림을 그대로 복사). build_staging.py 가 부른다(--check 는 임시 폴더로)."""
    global MODE, ASSETS, FONTS
    import shutil
    why = check_imgs()
    if why:
        raise RuntimeError(why)
    import comp_common as CC
    if CC.MODE != "staging":
        CC.set_mode("staging")
    MODE, ASSETS, FONTS = "staging", "../assets", "../fonts"
    try:
        html = CC.finish(page(), "index.html")
    finally:
        MODE, ASSETS, FONTS = "preview", "../../../assets", "../../../fonts"
    os.makedirs(os.path.join(out_dir, "img"), exist_ok=True)
    for k in SHOT:
        for n in SHOT[k]:
            for t in ("light", "dark"):
                for sfx in ("", "-en") if en_shots(k) else ("",):   # 영어판 그림도 — 스테이징 랜딩만 쓴다
                    a, b = os.path.join(OUT, "img", f"{k}-{n}-{t}{sfx}.webp"), os.path.join(out_dir, "img", f"{k}-{n}-{t}{sfx}.webp")
                    if not os.path.exists(b) or open(a, "rb").read() != open(b, "rb").read():
                        shutil.copyfile(a, b)
    open(os.path.join(out_dir, "index.html"), "w", encoding="utf-8").write(html)
    return html


def copy_imgs(out_dir):
    """리포트 절 · 업종 절 그림(시안 그림의 사본)을 out_dir/img/ 로 — 바뀐 것만 쓴다."""
    import shutil
    os.makedirs(os.path.join(out_dir, "img"), exist_ok=True)
    for k in SHOT:
        for n in SHOT[k]:
            for t in ("light", "dark"):
                for sfx in ("", "-en") if en_shots(k) else ("",):
                    a, b = os.path.join(OUT, "img", f"{k}-{n}-{t}{sfx}.webp"), os.path.join(out_dir, "img", f"{k}-{n}-{t}{sfx}.webp")
                    if not os.path.exists(b) or open(a, "rb").read() != open(b, "rb").read():
                        shutil.copyfile(a, b)


def build_live(out_dir):
    """실사이트 첫 페이지 — out_dir/index.html 과 그림(out_dir/img/). scripts/build_live.py 가 부른다(--check 는 임시 폴더로).
    멤버십 없음 · 절대 주소 · 검색 노출 머리. 매일 바뀌는 값(data-live="이름")은 stamp_counts.py 가 30분마다 맞춘다."""
    global MODE, ASSETS, FONTS
    why = check_imgs()
    if why:
        raise RuntimeError(why)
    import comp_common as CC
    if CC.MODE != "live":
        CC.set_mode("live")
    MODE, ASSETS, FONTS = "live", "/assets", "/fonts"
    try:
        html = CC.live_stamp(CC.finish(page(), "index.html"))
    finally:
        MODE, ASSETS, FONTS = "preview", "../../../assets", "../../../fonts"
    copy_imgs(out_dir)
    open(os.path.join(out_dir, "index.html"), "w", encoding="utf-8").write(html)
    return html


if __name__ == "__main__":
    why = check_imgs()
    if why:
        sys.exit(why)
    os.makedirs(OUT, exist_ok=True)
    open(os.path.join(OUT, "landing.css"), "w", encoding="utf-8").write(CSS.strip() + "\n")
    html = page()
    open(os.path.join(OUT, "index.html"), "w", encoding="utf-8").write(html)
    print(f"preview/concepts/landing/index.html {len(html):,}자 · landing.css {len(CSS):,}자")
