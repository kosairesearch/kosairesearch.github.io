/* ============================================================
   KOS ai — 소셜 로그인 백엔드 (카카오 / 네이버 → Firebase 커스텀 토큰)
   ------------------------------------------------------------
   클라이언트(social-login.js)가 보낸 인가코드(code)를 받아
   카카오/네이버에서 액세스 토큰·프로필을 받은 뒤, 그 사용자에 대한
   Firebase 커스텀 토큰을 발급해 돌려줍니다.

   비밀키는 코드에 두지 않고 Secret Manager 로 주입합니다(SETUP.md 참고):
     firebase functions:secrets:set KAKAO_REST_KEY
     firebase functions:secrets:set KAKAO_CLIENT_SECRET   (선택)
     firebase functions:secrets:set NAVER_CLIENT_ID
     firebase functions:secrets:set NAVER_CLIENT_SECRET
   ============================================================ */
const { onCall, HttpsError } = require("firebase-functions/v2/https");
const { defineSecret } = require("firebase-functions/params");
const admin = require("firebase-admin");
const { Resend } = require("resend");

admin.initializeApp();

const REGION = "asia-northeast3"; // 서울

/* 동시 실행 수 상한(2026-11-08 사장 "무한에 가까운 다운로드로 공격이 들어올 확률이 있어?"). 상한을 적지 않으면 호출이 몰릴 때
   서버가 기본 한도까지 늘어나고 요금도 함께 는다 — 로그인 없이 부를 수 있는 함수가 여섯이다. 함수마다 상한을 두어 최악의 하루
   비용을 묶는다. 지금 이용량보다 넉넉한 값이다: 회원 · 방문자가 부르는 함수 20, 관리자 함수 2, 예약 작업 1.
   새 함수도 옵션에 maxInstances 를 적는다 — functions/tests/runtime.test.mjs ④ 가 빠진 함수를 잡는다. */
const CAP_PUBLIC = 20, CAP_ADMIN = 2, CAP_SCHEDULE = 1;

/* 동의서 판 번호. consent.js 의 CONSENT_VERSION 과 같아야 한다.
   한쪽만 올리면 같은 날 가입한 사람이 서로 다른 판으로 기록된다. */
const CONSENT_VERSION = "2026-08-20";

/* 유료 시행안 약관의 판 — 2027년 2월 1일 시행(금융감독원에 낸 유사투자자문업 신고 서류의 이용약관과 같은 판).
   결제 화면에서 받은 동의 기록(confirmBilling)과 약관 개정 개별 통지 메일(runTermsNotice)이 이 판으로 적는다.
   시행일을 미루거나 약관을 다시 고치면 같이 고친다 — 통지 메일의 시행일 글자도 이 값에서 만든다.
   2026-12-24 처음 공지한 2027년 1월 1일에서 연기했다(사장 "유료화 일정은 2월 1일로 미뤄보자"). 앞서 알린 판은 TERMS_NOTICED 에
   남긴다 — 그 판의 개별 통지 기록(termsNotices/{판}_{회원 번호})이 남아 있고, 통지 메일은 '시행일 연기 안내'가 된다. 다시 미루면 지금 판을
   TERMS_NOTICED 끝에 더하고 이 값을 새 시행일로 고친다. TERMS_POSTED 는 처음 공지한 날(scripts/content/notice.src.html 의 공고일)이다.
   staging/tests/same-legal.test.mjs 가 세 값을 공지 원문과 견준다. */
const TERMS_VERSION = "2027-02-01";
const TERMS_NOTICED = Object.freeze(["2027-01-01"]);
const TERMS_POSTED = "2026-11-30";

/* ── 결제 메일 꼬리의 사업자 표시 ─────────────────────────────────
   계약 내용 안내 메일(전자상거래법 제13조제2항)과 약관 개정 통지 메일 꼬리에 싣는다. 전자상거래법 제10조(사업자의
   신원 표시)와 자본시장법 제101조의3(유사투자자문업자의 표시)을 메일에서도 지킨다.

   아직 없는 셋은 빈 글자로 둔다. 값이 생기면 여기만 채우면 된다 — 빈 칸이면 그 줄을 싣지 않는다.
     MAIL_ORDER_NO   통신판매업 신고번호와 신고 기관(약관 제9조 — 유료 서비스를 개시하기 전에 신고를 마친다)
     ADVISORY_NO     유사투자자문업 신고(수리되면 그 신고번호)
     BIZ_PHONE       대표전화
   사업자 정보의 원본은 사이트 꼬리(scripts/patch_biz_footer.py 의 BIZ · SELL)다 — 글자 하나까지 같게 둔다. 한쪽만 고치면
   회원이 받은 계약 내용 안내와 사이트의 사업자 정보가 달라진다(지키는 검사 scripts/tests/biz_sell_test.py). 영어 칸도
   그 파일의 영어 표기와 같다. */
const MAIL_ORDER_NO = "";
const ADVISORY_NO = "";
const BIZ_PHONE = "0505-197-0505";
const BIZ_INFO = {
  name: ["코사이", "KOSAI"],
  ceo: ["임범준", "Beomjun Lim"],
  regNo: "380-25-02019",
  address: ["서울시 양천구 목동동로12길 50, 동성빌딩 4층 459호",
            "#459, 4F Dongseong Bldg., 50 Mokdongdong-ro 12-gil, Yangcheon-gu, Seoul, Republic of Korea"],
  email: "hello@kosai.kr",
};

const KAKAO_REST_KEY = defineSecret("KAKAO_REST_KEY");
const KAKAO_CLIENT_SECRET = defineSecret("KAKAO_CLIENT_SECRET"); // 카카오에서 사용 안 하면 빈 값
const NAVER_CLIENT_ID = defineSecret("NAVER_CLIENT_ID");
const NAVER_CLIENT_SECRET = defineSecret("NAVER_CLIENT_SECRET");
const RESEND_API_KEY = defineSecret("RESEND_API_KEY"); // 이메일 발송(Resend)
/* 탈퇴할 때 카카오 연결을 끊는 데 쓴다(어드민 키). 탈퇴 시점에는 사용자
   토큰이 없어서 이 키가 아니면 끊을 방법이 없다.

   값이 없어도 배포는 되어야 한다. 선언된 시크릿에 값이 없으면 배포가
   통째로 막히기 때문이다(TOSS_SECRET_KEY 로 겪었다). 그래서 배포
   워크플로가 값이 없으면 자리만 채워 두고, 아래 kakaoUnlink 가 그 값을
   '미설정' 으로 알아보고 건너뛴다. */
const KAKAO_ADMIN_KEY = defineSecret("KAKAO_ADMIN_KEY");
/* 모닝 브리핑 워크플로를 깨우는 데 쓴다. 아래 wakeMorningBrief 주석 참고. */
const GH_DISPATCH_TOKEN = defineSecret("GH_DISPATCH_TOKEN");
const SECRET_UNSET = "미설정";
/* ── 결제 스위치 ─────────────────────────────────────────────
   실사이트에는 아직 결제를 올리지 않는다. 배포 목록에서 빼는 것만으로는
   부족했다. 파이어베이스 CLI 는 --only 로 고른 함수만 올리더라도 코드
   전체를 훑어 '누군가 쓰는 시크릿' 을 먼저 확인한다. 그래서 결제 함수가
   TOSS_SECRET_KEY 를 달고 있는 한, 등록된 적 없는 그 키 하나 때문에
   로그인·탈퇴 같은 결제와 무관한 함수까지 전부 배포가 막혔다.

   그래서 스위치가 꺼져 있으면 결제 함수를 아예 만들지 않는다. 시크릿을
   선언하지도 않으니 확인할 것도 없다. renewSubscriptions 가 onSchedule 인
   것도 있다 — 한 번 올라가면 부르는 화면이 없어도 매일 새벽에 혼자 돌면서
   카드에 결제를 건다. 목록에서 빼는 것보다 만들지 않는 쪽이 확실하다.

   켜는 법 (결제를 실제로 시작하는 날):
     1) firebase functions:secrets:set TOSS_SECRET_KEY
     2) 배포 워크플로 env 에 KOSAI_PAYMENTS=on
     3) --only 목록에 결제 함수 추가                                 */
const PAYMENTS_LIVE = process.env.KOSAI_PAYMENTS === "on";
const TOSS_SECRET_KEY = PAYMENTS_LIVE ? defineSecret("TOSS_SECRET_KEY") : null;

/* ── 되돌아올 주소는 서버가 검사한다 ──────────────────────────────
   전에는 클라이언트가 보낸 redirectUri 를 그대로 카카오·네이버 토큰 교환에
   넘겼다. 두 곳 모두 콘솔에 등록된 주소만 받아 주므로 당장 뚫리지는
   않았지만, 서버가 클라이언트 말을 검사 없이 믿는 자리는 남겨 둘 이유가
   없다. 우리 도메인이 아니면 여기서 끊는다. */
const ALLOWED_REDIRECT_HOSTS = [
  "kosai.kr", "www.kosai.kr", "kosairesearch.github.io", "localhost", "127.0.0.1"
];

function checkRedirectUri(uri){
  let u;
  try{ u = new URL(String(uri)); }
  catch(_){ throw new HttpsError("invalid-argument", "redirect_uri_invalid"); }
  const local = u.hostname === "localhost" || u.hostname === "127.0.0.1";
  if(u.protocol !== "https:" && !local)
    throw new HttpsError("invalid-argument", "redirect_uri_not_https");
  if(!ALLOWED_REDIRECT_HOSTS.includes(u.hostname))
    throw new HttpsError("invalid-argument", "redirect_uri_host_not_allowed");
  return u.origin + u.pathname;   // 쿼리·해시는 떼고 쓴다
}

async function asJson(res, label){
  const text = await res.text();
  let json;
  try{ json = JSON.parse(text); }catch(e){ json = { raw: text }; }
  if(!res.ok){ console.error(`[${label}] HTTP ${res.status}:`, text.slice(0, 500)); throw new HttpsError("unauthenticated", `${label}_http_${res.status}: ${text.slice(0, 300)}`); }
  return json;
}

/* 카카오싱크 간편가입에서 받은 약관 동의 내역.

   카카오 동의 화면이 곧 우리 동의 화면이다 — 개발자센터에 등록한 우리
   이용약관·개인정보 수집·이용·만 14세·마케팅 수신을 카카오가 대신 받아
   준다. 그런데 우리는 그 결과를 읽지 않고 age14/terms/privacy 를 true 로,
   marketing 을 false 로 박아 두고 있었다. 그래서 마케팅에 동의한 사람이
   우리 기록에는 전부 미동의로 남았다.

   읽어 온다. 실패해도 로그인을 막지 않는다 — 동의 내역을 못 가져온 것과
   사용자가 동의하지 않은 것은 다른 일이고, 여기서 던지면 멀쩡한 로그인이
   끊긴다. 못 가져오면 null 이고, 부르는 쪽이 기존 기록을 건드리지 않는다. */
async function kakaoServiceTerms(accessToken){
  try{
    const r = await asJson(await fetch("https://kapi.kakao.com/v2/user/service_terms", {
      headers: { Authorization: `Bearer ${accessToken}` }
    }), "kakao_service_terms");
    const list = Array.isArray(r.service_terms) ? r.service_terms : null;
    if(!list) return null;
    /* 어떤 tag 가 오는지 로그에 남긴다. tag 는 개발자센터에서 우리가 정한
       값이라 코드가 미리 알 수 없다 — 아래 매핑이 틀리면 이 줄로 안다. */
    console.log("[kakao] service_terms:",
      list.map(t => `${t.tag}${t.required ? "(필수)" : "(선택)"}=${t.agreed}`).join(", "));
    return list;
  }catch(e){
    console.warn("[kakao] service_terms 조회 실패:", e && e.message);
    return null;
  }
}

/* 카카오가 준 약관 목록을 우리 항목으로 옮긴다.

   tag 는 개발자센터에서 우리가 정한 문자열이라 코드가 미리 알 수 없다.
   그래서 두 겹으로 짚는다.

     ① tag 이름으로 짚는다 (아래 표. 실제 tag 를 알면 여기에 그대로 적으면
        된다 — 로그의 '[kakao] service_terms:' 줄에 찍힌다)
     ② 못 짚으면 required 플래그로 물러선다. 필수 약관은 동의해야 가입이
        진행되므로, 필수가 전부 동의됐으면 필수 세 항목은 true 다

   마케팅은 물러설 곳이 없다. 선택 항목이라 '동의했겠거니' 할 수 없다 —
   짚지 못하면 false 로 두고 경고를 남긴다. 없는 동의를 만들어 내는 것보다
   못 읽었다고 말하는 편이 낫다.

   원본은 그대로 저장한다. 매핑이 틀려도 자료는 남아 나중에 고칠 수 있다. */
const KAKAO_TAG_MATCH = {
  age14:     /(^|[^a-z])age|14|연령|만14/i,
  terms:     /^service$|term|약관|이용/i,
  privacy:   /privacy|개인정보|수집/i,
  marketing: /market|adver|광고|수신|promo|benefit|혜택/i,
};

function mapKakaoTerms(list){
  if(!Array.isArray(list) || !list.length) return null;

  const hit = (key) => list.find(t => KAKAO_TAG_MATCH[key].test(String(t.tag || "")));
  const req = list.filter(t => t.required);
  const allRequiredAgreed = req.length > 0 && req.every(t => t.agreed === true);

  const pick = (key) => {
    const t = hit(key);
    if(t) return t.agreed === true;
    return allRequiredAgreed;          // 못 짚으면 필수 동의 여부로 물러선다
  };

  const mk = hit("marketing");
  if(!mk){
    console.warn("[kakao] 마케팅 약관 tag 를 찾지 못했다. 받은 tag:",
      list.map(t => t.tag).join(", "), "— KAKAO_TAG_MATCH 를 확인할 것.");
  }

  /* 실제 동의 시각. 우리 서버 시각보다 이쪽이 맞다 — 사용자가 누른 시각이다.
     여럿이면 가장 늦은 것을 쓴다(마지막으로 동의를 마친 순간). */
  let agreedAt = null;
  for(const t of list){
    if(t.agreed !== true || !t.agreed_at) continue;
    const ms = Date.parse(t.agreed_at);
    if(ms && (!agreedAt || ms > agreedAt)) agreedAt = ms;
  }

  return {
    age14: pick("age14"),
    terms: pick("terms"),
    privacy: pick("privacy"),
    marketing: mk ? mk.agreed === true : false,
    marketingKnown: !!mk,
    agreedAt: agreedAt ? new Date(agreedAt) : null,
    raw: list.map(t => ({
      tag: String(t.tag || ""),
      required: t.required === true,
      agreed: t.agreed === true,
      agreedAt: t.agreed_at || null,
    })),
  };
}

/* ── 네이버가 받아 준 약관 동의 내역 ────────────────────────────────
   네이버 개발자센터의 '약관 1·2·3' 에 제목·URL·태그·필수/선택을 등록하면
   네이버 로그인 동의창이 그 약관들을 대신 보여 주고 동의를 받는다.
   카카오싱크와 같은 구조다.

   한동안 나는 '네이버는 약관 동의를 안 준다' 고 잘못 알고 있었다. 근거로
   삼은 것은 /v1/nid/me 응답에 약관 칸이 없다는 사실이었는데, 약관은 그
   응답이 아니라 별도 창구로 온다. 프로필 API 만 보고 없다고 단정한 것이
   틀렸다.

     GET https://openapi.naver.com/v1/nid/agreement
     Authorization: Bearer {access_token}

     { "result": "success",
       "agreementInfos": [ { "termCode": "privacy_20220929",
                             "clientId": "...",
                             "agreeDate": "..." }, ... ] }

   termCode 는 개발자센터에 적은 '약관 태그' 에 판 날짜가 붙은 값이다
   (태그 privacy → privacy_20220929). 그래서 아래에서 태그로 앞을 짚는다.

   실패해도 로그인을 막지 않는다 — 못 가져온 것과 동의하지 않은 것은 다른
   일이다. 못 가져오면 null 이고, 부르는 쪽이 지금까지의 방식으로 물러선다. */
async function naverAgreements(accessToken){
  try{
    const r = await asJson(await fetch("https://openapi.naver.com/v1/nid/agreement", {
      headers: { Authorization: `Bearer ${accessToken}` }
    }), "naver_agreement");
    /* 응답 모양을 눈으로 보기 전이라 두 자리를 다 본다. 겉이 바뀌어도
       목록만 찾으면 된다. */
    const list = Array.isArray(r.agreementInfos) ? r.agreementInfos
      : (r.response && Array.isArray(r.response.agreementInfos)) ? r.response.agreementInfos
      : null;
    if(!list){
      console.warn("[naver] agreement 응답에 agreementInfos 가 없다:",
        JSON.stringify(r).slice(0, 500));
      return null;
    }
    console.log("[naver] agreementInfos:",
      list.map(t => `${t.termCode}@${t.agreeDate || "?"}`).join(", ") || "(빈 목록)");
    return list;
  }catch(e){
    console.warn("[naver] agreement 조회 실패:", e && e.message);
    return null;
  }
}

/* 네이버가 준 약관 목록을 우리 항목으로 옮긴다.

   카카오와 다른 점이 하나 있다. 카카오는 항목마다 agreed 를 true/false 로
   주는데, 네이버는 '동의한 약관' 만 목록에 담아 준다. 그래서 목록에 있으면
   동의, 없으면 미동의다. 선택 약관(마케팅)을 체크하지 않으면 그 줄이 아예
   오지 않는다.

   ⚠️ 이 해석이 이 함수의 전부다. 만약 네이버가 미동의 항목까지 담아 보내는
      것으로 밝혀지면(agreed 같은 칸이 같이 온다면) 여기가 틀린다. 그래서
      항목에 그런 칸이 있으면 그 값을 우선하고, 없을 때만 '있으면 동의' 로
      읽는다. 원본은 그대로 저장하므로 나중에 고칠 수 있다. */
const NAVER_TAG_MATCH = {
  age14:     /age|14|연령|만14/i,
  terms:     /term|agree|tos|service|약관|이용/i,
  privacy:   /privacy|개인정보|수집/i,
  marketing: /market|adver|광고|수신|promo|benefit|혜택/i,
};

/* 네이버가 준 동의 시각을 밀리초로. 시간대 표시가 없으면 한국 시각으로 읽는다.

   ⚠️ 이걸 Date.parse 에 그대로 넘겼다가 동의 시각이 미래로 찍혔다. 가입은
      8/28 20:09 인데 동의는 8/29 02:48 로 남았다 — 정확히 9시간이다.

      네이버가 주는 값에는 시간대가 붙어 있지 않다("2026-08-28T17:48:33.062").
      Date.parse 는 시간대 없는 값을 그 기계의 지역 시각으로 읽는데, 우리
      함수는 UTC 로 도니 한국 시각 17:48 을 UTC 17:48(= 한국 02:48) 로
      읽어 버린다. 네이버는 한국 서비스이고 개발자센터도 한국 시각으로
      보여 주므로 KST 로 읽는 것이 맞다.

   Z 나 +09:00 같은 표시가 붙어 오면 그 값을 존중한다 — 네이버가 나중에
   형식을 바꿔도 우리가 9시간을 덧붙이지 않게. */
function parseNaverDate(v){
  const s = String(v || "").trim();
  if(!s) return NaN;
  const hasZone = /(Z|[+-]\d{2}:?\d{2})$/i.test(s);
  if(hasZone) return Date.parse(s);
  /* 'YYYY-MM-DD HH:MM:SS' 처럼 공백으로 갈라져 와도 받는다. */
  return Date.parse(s.replace(" ", "T") + "+09:00");
}

function mapNaverTerms(list){
  if(!Array.isArray(list)) return null;

  const agreedOf = (t) => {
    /* 네이버가 명시적인 동의 여부를 같이 준다면 그 값이 우선이다. */
    for(const k of ["agreed", "agree", "isAgree", "agreeYn"]){
      const v = t[k];
      if(v === true || v === false) return v;
      if(v === "Y" || v === "N") return v === "Y";
    }
    return true;                      // 목록에 있다 = 동의했다
  };

  const hit = (key) => list.find(t =>
    NAVER_TAG_MATCH[key].test(String(t.termCode || "")) && agreedOf(t));

  /* 필수 항목인데 그 태그가 목록에 없을 때 물러설 자리.

     ⚠️ 이게 없어서 로그인할 때마다 우리 동의 화면이 떴다. 개발자센터에
        등록된 약관이 terms·privacy·marketing 셋뿐이라 age14 태그가 오지
        않았고, 그러면 hit("age14") 가 undefined 라 age14:false 로 적혔다.
        consentStage 는 필수 세 항목을 모두 보므로 '동의 없음' 이고,
        guardConsent 가 매번 동의 화면으로 보냈다.

        false 는 '동의하지 않았다' 라는 뜻인데 실제로는 '묻지 않았다' 였다.
        모르는 것을 아니라고 적은 것이 틀렸다.

     물러설 근거는 이렇다. 네이버 동의 화면은 필수 약관에 모두 동의해야
     통과되므로, 목록이 하나라도 돌아왔다는 것은 등록된 필수 약관을 전부
     받았다는 뜻이다.

     age14 는 그중에서도 근거가 더 단단하다. 개발자센터의 '서비스 약관 정보'
     에 '만 14세 이상만 가입 가능' 이라는 설정이 있고, 우리 앱은 그것이 켜져
     있다. 네이버 안내를 그대로 옮기면 이렇다.

       '만 14세 이상만 가입 가능' 으로 체크한 경우 네이버 사용자의 연령
       정보를 체크하여 만 14세 미만 사용자는 서비스에 가입되지 않도록
       처리되며, 연령 정보가 없는 사용자는 동의 과정에서 [만 14세
       이상입니다] 항목을 체크하고 가입할 수 있도록 동의 항목을 노출합니다.

     즉 네이버 로그인을 통과했다는 것 자체가 만 14세 이상이라는 뜻이다.
     약관으로 받는 것이 아니라 네이버가 문에서 거른다.

     ⚠️ 그래서 agreementInfos 에 age14 는 오지 않는 것이 정상이다. 태그를
        age14 로 약관을 하나 더 만들 필요가 없다 — 한동안 그렇게 하시라고
        잘못 안내했다. 대신 개발자센터에서 저 체크를 끄면 이 근거가 무너지니
        건드리지 말 것.

     마케팅은 물러서지 않는다. 선택 항목이라 '통과했으니 동의했겠거니' 가
     성립하지 않는다. 없으면 미동의다. */
  const gotAny = list.some(agreedOf);
  const pick = (key) => {
    if(hit(key)) return true;
    if(gotAny) console.log(`[naver] ${key} 약관이 없어 동의 화면 통과로 물러선다.`);
    return gotAny;
  };

  const mk = hit("marketing");
  if(!list.length){
    console.warn("[naver] agreementInfos 가 비어 있다 — 약관 등록 상태를 확인할 것.");
  }else if(!mk){
    console.log("[naver] 마케팅 약관이 목록에 없다(= 미동의). 받은 termCode:",
      list.map(t => t.termCode).join(", "));
  }

  /* 실제 동의 시각. 여럿이면 가장 늦은 것 — 마지막으로 동의를 마친 순간. */
  let agreedAt = null;
  for(const t of list){
    if(!agreedOf(t) || !t.agreeDate) continue;
    const ms = parseNaverDate(t.agreeDate);
    if(!ms || Number.isNaN(ms)) continue;
    /* 앞선 시각은 버린다. 형식을 잘못 읽으면 미래로 튀는데, 미래에 받은
       동의라는 것은 있을 수 없다. 그런 값을 적느니 없는 편이 낫다 —
       부르는 쪽이 서버 시각으로 물러선다. */
    if(ms > Date.now() + 60000){
      console.warn("[naver] agreeDate 가 미래다. 버린다:", t.termCode, t.agreeDate);
      continue;
    }
    if(!agreedAt || ms > agreedAt) agreedAt = ms;
  }

  /* 마케팅에 동의한 시각. 다른 항목과 따로 들고 나간다 — 재가입 때 '이
     동의가 언제 것인가' 를 마케팅만 따로 따져야 하기 때문이다. */
  const mkMs = mk && mk.agreeDate ? parseNaverDate(mk.agreeDate) : NaN;

  return {
    age14: pick("age14"),
    terms: pick("terms"),
    privacy: pick("privacy"),
    marketing: !!mk,
    marketingAt: (mkMs && !Number.isNaN(mkMs)) ? new Date(mkMs) : null,
    marketingKnown: true,             // 목록을 받았다는 것 자체가 답이다
    agreedAt: agreedAt ? new Date(agreedAt) : null,
    raw: list.map(t => ({
      termCode: String(t.termCode || ""),
      agreeDate: t.agreeDate || null,
    })),
  };
}

/* 제공자가 알려 준 동의 시각이 '이번 동의 화면' 의 것으로 볼 수 있는 한도.

   동의 화면에서 누르는 순간 인가 코드가 나오고, 코드는 10분이면 만료된다(카카오 · 네이버).
   그러니 우리 서버가 동의 내역을 읽는 때는 누른 지 길어야 10분 남짓이다. 시계 차이를 감안해
   15분까지 받는다. 그보다 오래된 동의는 이번 가입에서 받은 것이 아니다 — socialLogin 의
   '새 계정의 동의 근거' 참고. (2026-10-04 전에는 탈퇴 시각과만 견주었다 — isStaleProviderConsent) */
const FRESH_CONSENT_MS = 15 * 60 * 1000;

/* 탈퇴할 때 카카오 앱 연결을 끊는다.

   이걸 하지 않으면 탈퇴해도 카카오 '연결된 서비스' 목록에 KOSAI 가 남는다.
   사용자가 보면 탈퇴가 안 된 것처럼 보이고, 실제로 다시 로그인하면 카카오가
   이미 동의한 앱으로 보고 동의 화면을 건너뛴다 — 그러면 우리는 탈퇴 전에
   받은 옛 동의를 새 계정의 동의로 적게 된다. 카카오 문서도 회원 탈퇴 시
   연결 끊기를 요청하도록 안내한다.

   탈퇴 시점에는 사용자 토큰이 없다(로그인할 때만 받고 버린다). 그래서
   어드민 키로 끊는다.

   실패해도 탈퇴는 계속한다. 카카오 쪽이 안 끊겼다고 우리 쪽 탈퇴를 막으면
   사용자는 계정을 못 지운다 — 그게 더 나쁘다. 대신 실패를 기록에 남기고,
   그 사람이 다시 가입하면 socialLogin 이 그 사람의 토큰으로 연결을 끊고
   카카오 동의 화면으로 다시 보낸다(unlinkByUserToken · 2026-10-04). */
/* ── 네이버 연결 끊기 ────────────────────────────────────────────
   카카오에는 탈퇴할 때 unlink 를 걸어 두고 네이버에는 걸지 않았다. 그
   하나가 오늘 겪은 네이버 문제 대부분의 뿌리다.

   연결이 남아 있으면 네이버는 그 사람의 동의 기록을 계속 들고 있다.
   그래서 다시 가입할 때

     · 동의 화면이 안 뜨거나(그래서 auth_type=reprompt 를 붙였고)
     · agreeDate 가 처음 동의한 날 그대로 오고(그래서 시각 판정이 어긋났고)
     · 마케팅을 껐는데 예전에 켠 기록이 그대로 실려 왔다

   전부 '연결이 안 끊긴다' 는 한 가지에서 나왔다. 증상마다 따로 막다가
   서로 부딪혀 더 큰 문제를 만들었다. 끊는 것이 뿌리를 없애는 길이다.

   카카오와 다른 점은 어드민 키가 없다는 것이다. 네이버는 그 사람의 접근
   토큰이 있어야 끊어 준다.

     POST https://nid.naver.com/oauth2.0/revoke
          client_id=…&client_secret=…&token=…&token_type_hint=access_token

   네이버 개발자 가이드 4.3 '토큰 폐기'(옛 이름 '연동 해제')다. 성공하면 '연결된
   서비스 관리' 에서 KOSAI 가 빠지고, 다시 연결할 때 동의 화면이 새로 뜬다.
   2026-10-04 전에는 옛 창구(token?grant_type=delete)를 썼다 — 새 창구가 실패할
   때만 그쪽으로 한 번 더 시도한다.

   ⚠️ 새 창구는 토큰이 이미 무효여도 200 을 준다(가이드의 '중요' 안내). 그래서
      갱신 토큰을 바로 폐기하지 않고, 먼저 새 접근 토큰으로 바꿔 본다 — 바뀌면
      연결이 살아 있다는 뜻이고, 그 토큰을 폐기해야 '끊었다' 가 참이 된다.

   접근 토큰은 한 시간이면 만료되므로 로그인할 때 갱신 토큰을 받아 두었다가
   탈퇴하는 순간 새 접근 토큰으로 바꿔서 쓴다. 갱신 토큰은 서버만 읽는
   자리(providerTokens)에 둔다 — users 문서는 본인이 읽을 수 있어서 거기에
   두면 브라우저로 새어 나간다.

   실패해도 탈퇴는 계속한다. 네이버 쪽이 안 끊겼다고 우리 쪽 탈퇴를 막으면
   사용자는 계정을 못 지운다 — 그게 더 나쁘다. 대신 결과를 기록에 남기고,
   못 끊은 사람은 아래 마케팅 문턱이 계속 지켜 준다. */
/* 네이버 토큰 폐기(= 연결 끊기). 200 이면 성공이다 — 본문은 없다. */
async function naverRevoke(accessToken){
  try{
    const res = await fetch("https://nid.naver.com/oauth2.0/revoke", {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded;charset=utf-8" },
      body: new URLSearchParams({
        client_id: (NAVER_CLIENT_ID.value() || "").trim(),
        client_secret: (NAVER_CLIENT_SECRET.value() || "").trim(),
        token: accessToken, token_type_hint: "access_token"
      })
    });
    if(res.ok) return true;
    console.warn(`[naver] 토큰 폐기 HTTP ${res.status}:`, (await res.text()).slice(0, 300));
  }catch(e){
    console.warn("[naver] 토큰 폐기 오류:", e && e.message);
  }
  return false;
}

async function naverUnlink(uid){
  const db = admin.firestore();
  const ref = db.doc(`providerTokens/${uid}`);
  let refreshToken = "";
  try{
    refreshToken = ((await ref.get()).data() || {}).refreshToken || "";
  }catch(e){
    console.warn("[naver] 갱신 토큰 조회 실패", uid, e && e.message);
  }
  if(!refreshToken){
    console.warn("[naver] 갱신 토큰이 없어 연결 끊기를 건너뛴다:", uid);
    return false;
  }

  const id = (NAVER_CLIENT_ID.value() || "").trim();
  const secret = (NAVER_CLIENT_SECRET.value() || "").trim();
  let ok = false;
  try{
    /* 접근 토큰을 새로 받는다. 로그인 때 받은 것은 이미 만료됐다. */
    const r = await asJson(await fetch("https://nid.naver.com/oauth2.0/token?" +
      new URLSearchParams({
        grant_type: "refresh_token",
        client_id: id, client_secret: secret, refresh_token: refreshToken
      })), "naver_refresh");
    const at = r.access_token;
    if(!at) throw new Error("no_access_token");

    ok = await naverRevoke(at);
    if(!ok){
      const d = await asJson(await fetch("https://nid.naver.com/oauth2.0/token?" +
        new URLSearchParams({
          grant_type: "delete",
          client_id: id, client_secret: secret,
          access_token: at, service_provider: "NAVER"
        })), "naver_delete");
      ok = d.result === "success";
      console.log("[naver] 연결 끊기(옛 창구)", uid, JSON.stringify(d).slice(0, 200));
    }else{
      console.log("[naver] 연결 끊기(토큰 폐기)", uid);
    }
  }catch(e){
    console.warn("[naver] 연결 끊기 실패", uid, e && e.message);
  }
  /* 성공이든 실패든 토큰은 들고 있지 않는다. 탈퇴한 사람의 자격증명을
     남겨 둘 이유가 없다. */
  try{ await ref.delete(); }catch(e){}
  return ok;
}

async function kakaoUnlink(uid){
  const key = (KAKAO_ADMIN_KEY.value() || "").trim();
  if(!key || key === SECRET_UNSET){
    console.warn("[kakao] 어드민 키가 없어 연결 끊기를 건너뛴다:", uid);
    return false;
  }
  const id = String(uid).split(":")[1] || "";
  if(!id) return false;
  try{
    const res = await fetch("https://kapi.kakao.com/v1/user/unlink", {
      method: "POST",
      headers: {
        Authorization: `KakaoAK ${key}`,
        "Content-Type": "application/x-www-form-urlencoded;charset=utf-8"
      },
      body: new URLSearchParams({ target_id_type: "user_id", target_id: id })
    });
    const text = await res.text();
    if(!res.ok){
      console.error(`[kakao] 연결 끊기 실패 HTTP ${res.status}:`, text.slice(0, 300));
      return false;
    }
    console.log("[kakao] 연결 끊음:", uid);
    return true;
  }catch(e){
    console.error("[kakao] 연결 끊기 오류:", uid, e && e.message);
    return false;
  }
}

/* ── 가입하는 순간에 제공자 연결 끊기 (2026-10-04) ──────────────────
   카카오 · 네이버의 동의 화면(이용약관 · 개인정보 수집 · 이용 · 만 14세 · 마케팅)은
   그 사람과 우리 앱이 '처음 연결될 때만' 뜬다. 연결이 남아 있으면 건너뛴다.

     카카오 — "동의 화면은 사용자와 앱을 처음 연결하는 경우에만 표시" · 다시 띄우려면
              "연결 해제 API 호출 후 다시 인가 코드를 요청"(카카오 로그인 REST API 문서)
     네이버 — "연동 해제 이후 사용자는 다시 연동을 수행할 수 있으며, 연동 과정에서
              새로운 사용자 동의 절차가 진행됩니다"(네이버 로그인 개발 가이드 4.3)

   KOSAI 계정은 없는데 연결만 남은 사람이 있다 — 탈퇴할 때 연결을 못 끊었거나(카카오
   어드민 키 미설정), 계정이 탈퇴 아닌 길(콘솔 삭제 · 미완료 계정 정리)로 지워졌거나,
   예전 가입 시도가 중간에 멈춘 경우다. 이 사람이 다시 가입하면 동의 화면 없이 계정이
   만들어지고, 우리는 예전에 받은 동의를 새 계정에 붙이게 된다.

   그래서 새 계정을 만들기 직전, 이번 가입에서 동의 화면을 거치지 않았으면 방금 받은
   그 사람의 접근 토큰으로 연결을 끊고 제공자로 한 번 더 보낸다(socialLogin 의 reauth).
   어드민 키가 필요 없다. 끊지 못하면 우리 동의 화면(Consent.html)에서 받는다. */
async function unlinkByUserToken(provider, accessToken){
  if(!accessToken) return false;
  if(provider === "naver") return naverRevoke(accessToken);
  if(provider !== "kakao") return false;
  try{
    const res = await fetch("https://kapi.kakao.com/v1/user/unlink", {
      method: "POST",
      headers: {
        Authorization: `Bearer ${accessToken}`,
        "Content-Type": "application/x-www-form-urlencoded;charset=utf-8"
      }
    });
    if(res.ok) return true;
    console.warn(`[kakao] 연결 끊기(사용자 토큰) HTTP ${res.status}:`, (await res.text()).slice(0, 300));
  }catch(e){
    console.warn("[kakao] 연결 끊기(사용자 토큰) 오류:", e && e.message);
  }
  return false;
}

/* 우리가 이 사람의 제공자 연결을 끊은 뒤로 다시 연결된 적이 없는가.

   끊은 기록은 둘이다 — 탈퇴하면서 끊은 것(withdraw · providerUnlinked: true)과 가입하는
   순간에 끊은 것(provider_unlink). 끊은 뒤의 연결은 반드시 동의 화면을 거친다.

   그 뒤에 다른 사건(가입 · 동의 대기 · 약관 맞추기 · 끊지 못한 탈퇴 …)이 있으면 그때
   다시 연결된 것이므로 '끊긴 상태' 가 아니다. 탈퇴할 때 사건 기록을 모두 지우고 탈퇴
   한 줄만 남기므로(deleteAccount) 남은 사건은 마지막 탈퇴 이후의 것뿐이다.

   읽지 못하면 끊지 않은 것으로 본다 — 동의 화면을 한 번 더 거치게 될 뿐이다. */
async function providerCutState(db, uid){
  let cutAt = 0, linkAt = 0;
  try{
    const evs = await db.collection("consentEvents").where("uid", "==", uid).limit(500).get();
    evs.forEach(d => {
      const e = d.data() || {};
      const ms = e.at && e.at.toDate ? e.at.toDate().getTime() : 0;
      if(!ms) return;
      const cut = e.kind === "provider_unlink" || (e.kind === "withdraw" && e.providerUnlinked === true);
      if(cut){ if(ms > cutAt) cutAt = ms; }
      else if(ms > linkAt) linkAt = ms;
    });
  }catch(e){
    console.warn("[social] 연결 기록 조회 실패", uid, e && e.message);
    return { cut: false, cutAt: 0, linkAt: 0 };
  }
  return { cut: cutAt > 0 && cutAt > linkAt, cutAt, linkAt };
}

async function kakaoProfile(code, redirectUri){
  const clientId = (KAKAO_REST_KEY.value() || "").trim();
  const secret = (KAKAO_CLIENT_SECRET.value() || "").trim();
  console.log("[kakao] client_id len:", clientId.length,
    "preview:", clientId.slice(0, 4) + "…" + clientId.slice(-4),
    "| client_secret len:", secret.length,
    "| redirect_uri:", redirectUri);
  const body = new URLSearchParams({
    grant_type: "authorization_code",
    client_id: clientId,
    redirect_uri: redirectUri,
    code
  });
  if(secret) body.set("client_secret", secret);

  const tok = await asJson(await fetch("https://kauth.kakao.com/oauth/token", {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded;charset=utf-8" },
    body
  }), "kakao_token");
  if(!tok.access_token) throw new HttpsError("unauthenticated", "kakao_no_access_token");

  const me = await asJson(await fetch("https://kapi.kakao.com/v2/user/me", {
    headers: { Authorization: `Bearer ${tok.access_token}` }
  }), "kakao_me");

  const acc = me.kakao_account || {};
  const prof = acc.profile || {};
  /* 카카오가 '확인된 주소' 라고 한 것만 이메일로 친다.

     카카오계정은 확인 안 된 주소를 달고 있을 수 있다(is_email_verified=false).
     그 주소를 그대로 심으면 이 계정이 그 주소의 주인 행세를 한다 — 남의
     주소를 적어 둔 카카오 계정으로 먼저 들어오면, 진짜 주인은 나중에 그
     주소로 가입하지 못하고(already-exists) 재설정 메일은 이 계정에 물린다.
     확인 안 된 주소는 없는 것으로 본다. 아래는 이메일이 없어도 다 돈다. */
  const emailOkByKakao = acc.is_email_verified === true;
  if (acc.email && !emailOkByKakao)
    console.warn(`[kakao] 확인 안 된 이메일은 심지 않는다 (id=${me.id})`);
  return {
    id: String(me.id),
    email: emailOkByKakao && acc.email ? acc.email : null,
    name: prof.nickname || (me.properties && me.properties.nickname) || "",
    terms: await kakaoServiceTerms(tok.access_token),
    /* 새 계정인데 동의 화면을 거치지 않았으면 이 토큰으로 연결을 끊는다(unlinkByUserToken).
       어디에도 저장하지 않는다. */
    accessToken: tok.access_token
  };
}

async function naverProfile(code, redirectUri, state){
  const url = "https://nid.naver.com/oauth2.0/token?" + new URLSearchParams({
    grant_type: "authorization_code",
    client_id: NAVER_CLIENT_ID.value(),
    client_secret: NAVER_CLIENT_SECRET.value(),
    code,
    state: state || ""
  });
  const tok = await asJson(await fetch(url), "naver_token");
  if(!tok.access_token) throw new HttpsError("unauthenticated", "naver_no_access_token");

  const me = await asJson(await fetch("https://openapi.naver.com/v1/nid/me", {
    headers: { Authorization: `Bearer ${tok.access_token}` }
  }), "naver_me");

  const r = me.response || {};

  /* 네이버가 약관 동의를 무슨 이름으로 주는지 코드가 미리 알 수 없다.
     카카오는 service_terms 라는 정해진 자리가 있었는데 네이버는 그렇지
     않다 — 개발자센터에 등록한 동의항목이 응답 어디에 어떤 이름으로
     실리는지 실제 응답을 봐야 안다.

     짐작으로 매핑을 짜면 카카오 태그 때처럼 어긋난다. 그래서 받은 것을
     그대로 들고 온다. 다만 프로필 정보는 값까지 나를 이유가 없으므로
     이름만 남긴다 — 우리가 찾는 것은 '약관' 쪽 칸이다. */
  const PROFILE_FIELDS = new Set([
    "id", "email", "name", "nickname", "profile_image", "gender", "age",
    "birthday", "birthyear", "mobile", "mobile_e164",
  ]);
  const raw = {};
  for (const k of Object.keys(r)) {
    raw[k] = PROFILE_FIELDS.has(k) ? "(프로필 값 생략)" : r[k];
  }
  console.log("[naver] /v1/nid/me 응답 칸:", Object.keys(r).join(", "));
  console.log("[naver] 프로필 밖 칸:", JSON.stringify(
    Object.fromEntries(Object.entries(raw).filter(([k]) => !PROFILE_FIELDS.has(k)))).slice(0, 800));

  return {
    id: String(r.id),
    email: r.email || null,
    name: r.name || r.nickname || "",
    raw,
    /* 약관 동의 내역은 프로필과 다른 창구에서 온다. 카카오와 같은 자리에
       담아 아래 처리를 하나로 쓴다. */
    terms: await naverAgreements(tok.access_token),
    /* 탈퇴할 때 연결을 끊는 데 쓴다. 그때는 접근 토큰이 이미 만료돼 있으므로
       갱신 토큰을 들고 있어야 한다. naverUnlink 참고. */
    refreshToken: tok.refresh_token || null,
    /* 새 계정인데 동의 화면을 거치지 않았으면 이 토큰으로 연결을 끊는다(unlinkByUserToken).
       어디에도 저장하지 않는다. */
    accessToken: tok.access_token
  };
}

/* ── 같은 이메일을 이미 쓰는 다른 계정 찾기 ────────────────────────
   왜 필요한가. 카카오·네이버는 커스텀 토큰으로 로그인시키는데, 그때
   Firebase 사용자에는 이메일을 심지 않는다(계정 충돌을 피하려고 그렇게 했다).
   그 대가로 Firebase 의 '이메일당 계정 하나' 보호가 소셜 계정을 아예 보지
   못한다. 그래서 네이버로 가입한 사람이 같은 네이버 주소로 이메일 가입을
   또 할 수 있었다 — 같은 사람에게 계정이 둘 생긴다.

   계정이 둘이면 관심 종목이 갈리고, 같은 주소로 마케팅 메일이 두 번 가고,
   한쪽을 탈퇴해도 다른 쪽이 남는다.

   이메일은 users/{uid}.email 에만 있으므로 여기서 찾는다. 단일 필드 조회라
   색인을 따로 만들 필요가 없다. */
/* 어느 방법으로 가입했는지를 사람 말로. '이메일(으)로 가입된 이메일입니다'
   처럼 말이 겹치지 않도록 '가입'·'로그인' 을 붙여 둔다. 넷 다 받침이 있거나
   'ㄹ' 로 끝나 조사는 '으로' 하나로 통일된다. */
const METHOD_KO = {
  email: "이메일 가입", google: "구글 로그인",
  kakao: "카카오 로그인", naver: "네이버 로그인",
};

async function findOtherAccountByEmail(db, email, selfUid) {
  const mail = String(email || "").trim().toLowerCase();
  if (!mail) return null;
  const q = await db.collection("users").where("email", "==", mail).limit(5).get();
  for (const doc of q.docs) {
    if (doc.id === selfUid) continue;

    /* 문서가 있다고 계정이 있는 것은 아니다. 콘솔에서 Auth 사용자만 지우면
       users 문서는 그대로 남는다. 그 유령 기록을 그대로 믿으면 그 이메일
       주소가 영구히 막힌다 — 실제로 그렇게 걸렸다. 계정이 살아 있는지
       확인하고, 없으면 남은 문서를 치우고 넘어간다. */
    try {
      await admin.auth().getUser(doc.id);
    } catch (e) {
      if (e && e.code === "auth/user-not-found") {
        try { await doc.ref.delete(); } catch (_) {}
        console.log(`[dup] 유령 문서 정리 ${doc.id} (${mail})`);
        continue;
      }
      throw e;                       // 조회 자체가 실패하면 막지도 통과시키지도 않는다
    }

    const m = (doc.data() || {}).signupMethod || "";
    return { uid: doc.id, method: m, label: METHOD_KO[m] || m || "다른 방법" };
  }
  return null;
}


/* 로그인 화면이 "왜 안 되는지" 를 알려 주기 위한 조회.

   비밀번호가 틀린 것과, 애초에 비밀번호로 가입한 적이 없는 것은 다른
   일이다. 네이버로 가입한 사람에게 '이메일 또는 비밀번호가 올바르지
   않습니다' 만 보여 주면 영영 못 들어온다.

   계정 열거를 걱정할 자리이긴 하다. 다만 가입 폼이 이미 같은 사실을
   알려 준다(email-already-in-use). 여기서 새로 새는 것은 '어느 방법으로
   가입했는가' 뿐이고, 그것을 감추는 대가로 사용자를 가두는 편이 더 나쁘다.
   가입한 적이 없는 주소에는 아무것도 알려 주지 않는다. */
exports.signinHint = onCall({ region: REGION, maxInstances: CAP_PUBLIC, cors: true }, async (req) => {
  const email = String(((req.data || {}).email) || "").trim().toLowerCase();
  if (!emailOk(email)) return { method: null };

  /* ① Firebase 사용자에 이메일이 심긴 계정.
        이메일 가입·구글은 항상 여기서 잡힌다. 카카오·네이버도 이제 심으므로
        새로 만들어지는 것은 여기서 잡힌다. */
  try {
    const user = await admin.auth().getUserByEmail(email);
    const uid = String(user.uid || "");
    if (uid.startsWith("kakao:")) return { method: "kakao" };
    if (uid.startsWith("naver:")) return { method: "naver" };
    const ids = (user.providerData || []).map(x => x.providerId);
    if (ids.includes("google.com")) return { method: "google" };
    if (ids.includes("password")) return { method: "email" };
    return { method: null };
  } catch (e) {
    if (!e || e.code !== "auth/user-not-found") return { method: null };
  }

  /* ② 이메일을 심기 전에 만들어진 옛 소셜 계정.
        Auth 에는 이메일이 없고 users/{uid}.email 에만 있다. 여기를 보지
        않으면 그런 계정은 영영 못 찾는다 — 실제로 그래서 안내가 안 나가고
        가입이 그대로 통과했다. findOtherAccountByEmail 이 계정이 살아
        있는지까지 확인하고 유령 문서는 치운다. */
  try {
    const other = await findOtherAccountByEmail(admin.firestore(), email, null);
    return { method: (other && other.method) || null };
  } catch (e) { return { method: null }; }
});

/* 비밀번호가 없는 계정이면 가입 방법(kakao · naver · google), 있으면 null — sendResetEmail 이 쓴다.
   uid 와 제공자 판정은 signinHint ① 과 같다. 소셜로 가입했어도 비밀번호가 있으면(재설정 메일로 비밀번호를
   만든 경우) null 이라 전처럼 재설정 메일을 보낸다 — 그 비밀번호로 로그인하는 사람을 막지 않는다. */
function noPasswordMethod(user) {
  const ids = ((user && user.providerData) || []).map(x => x.providerId);
  if (ids.includes("password")) return null;
  const uid = String((user && user.uid) || "");
  if (uid.startsWith("kakao:")) return "kakao";
  if (uid.startsWith("naver:")) return "naver";
  if (ids.includes("google.com")) return "google";
  return null;
}

exports.socialLogin = onCall(
  {
    region: REGION,
    maxInstances: CAP_PUBLIC,
    cors: true,
    secrets: [KAKAO_REST_KEY, KAKAO_CLIENT_SECRET, NAVER_CLIENT_ID, NAVER_CLIENT_SECRET]
  },
  async (req) => {
    /* 미리 깨우기 — 로그인 · 회원가입 화면이 열릴 때 보내는 빈 요청(2026-10-04). 쉬고 있던 함수를 미리 띄워 두려는 것이라
       아무것도 읽거나 쓰지 않고 바로 돌려준다. 네이버 · 카카오에서 돌아온 뒤의 진짜 요청은 이미 떠 있는 함수가 받는다. */
    if(req.data && req.data.warm === true) return { warm: true };
    const { provider, code, redirectUri, state } = req.data || {};
    if(!provider || !code || !redirectUri){
      throw new HttpsError("invalid-argument", "provider, code, redirectUri 가 필요합니다.");
    }

    const safeRedirect = checkRedirectUri(redirectUri);
    /* 이 인가가 동의 화면을 거쳐 왔는가(네이버). 아래 두 곳에서 쓴다. */
    const reprompted = (req.data || {}).reprompt === true;
    /* 2026-10-04 부터의 클라이언트는 flow: 2 를 보낸다 — reauth · needConsent 대답을 알아듣는다.
       reauth: true 는 '연결을 끊고 제공자로 다시 보낸 길에서 돌아왔다' 는 표시다. 한 번만
       보내기 위한 것일 뿐 동의의 근거로 쓰지 않는다 — 근거는 서버가 남긴 끊은 기록이다. */
    const flow2 = (req.data || {}).flow === 2;
    const reauthTry = (req.data || {}).reauth === true;

    let p;
    if(provider === "kakao") p = await kakaoProfile(code, safeRedirect);
    else if(provider === "naver") p = await naverProfile(code, safeRedirect, state);
    else throw new HttpsError("invalid-argument", "알 수 없는 provider 입니다.");

    if(!p.id) throw new HttpsError("internal", "프로필 ID를 가져오지 못했습니다.");

    const uid = `${provider}:${p.id}`;
    const userProps = {};
    if(p.name) userProps.displayName = p.name;
    /* 프로필 사진은 저장하지 않는다(2026-10-04 · 개인정보 처리방침 2항). 화면 어디에도 쓰지 않는 정보이고,
       네이버 로그인 검수는 쓰지 않는 정보를 요청하면 반려한다. 예전에 저장한 사진 주소는 아래에서 지운다. */

    /* 이메일을 Firebase 사용자에도 심는다.

       전에는 일부러 심지 않았다("계정 충돌이 무섭다"). 그 대가가 컸다 —
       Firebase 의 '이메일당 계정 하나' 보호가 소셜 계정을 아예 보지 못해,
       네이버로 가입한 사람이 같은 주소로 이메일 가입을 또 할 수 있었다.
       우리가 서버에서 뒤늦게 막으려니 동의 화면까지 간 다음에야 걸렸다.

       심어 두면 Firebase 가 가입 폼에서 바로 막아 준다(email-already-in-use).
       충돌이 나는 경우는 실제로 계정이 둘이어야 하는 상황이 아니라 막아야
       하는 상황이므로, 그 오류가 곧 우리가 원하는 동작이다.

       카카오·네이버는 본인확인을 거친 주소라 emailVerified 로 둔다. 이걸
       false 로 두면 로그인할 때마다 인증 메일을 요구하게 된다. */
    if(p.email) {
      userProps.email = String(p.email).trim().toLowerCase();
      userProps.emailVerified = true;
    }

    let exists = true;
    try{
      await admin.auth().getUser(uid);
    }catch(e){
      if(e.code === "auth/user-not-found") exists = false;
      else throw new HttpsError("internal", `user_lookup_failed: ${e.code || e.message}`);
    }

    /* 여기 있던 needsConsent 되돌리기를 없앴다.

       네이버 계정을 만들어야 하는데 동의 화면을 거치지 않았으면 클라이언트를
       한 번 되돌려 보내, auth_type=reprompt 를 붙여 다시 오게 했다. 탈퇴해도
       네이버 연결이 남아 동의 화면이 안 뜨던 시절의 대응이다.

       이제 탈퇴할 때 연결을 끊으므로(naverUnlink) 다음 로그인은 첫 연결이고,
       네이버가 알아서 동의 화면을 띄운다. 그 상태에서 이 되돌리기를 남겨
       두면 동의 화면을 두 번 보게 된다 — 1차에서 이미 동의했는데 '기록이
       없다' 며 2차를 요구하기 때문이다. 실제로 그렇게 됐다.

       뿌리를 고치면 그 위에 얹었던 땜질은 걷어내야 한다. 남겨 두면 그 땜질이
       새 증상이 된다.

       연결이 남은 채 새 계정을 만드는 경우(탈퇴할 때 못 끊었거나 탈퇴 아닌 길로
       계정이 없어진 경우)는 아래 '새 계정의 동의 근거' 가 맡는다(2026-10-04). 그때는
       우리가 끊은 기록으로 판정하므로 끊은 뒤의 첫 연결에서 다시 묻지 않는다. */
    /* 새 소셜 계정을 만들기 전에, 같은 이메일을 쓰는 계정이 이미 있는지 본다.
       있으면 만들지 않는다 — 만들었다 지우는 것보다 애초에 안 만드는 쪽이
       확실하다. 기존 사용자(exists)는 검사하지 않는다. 이미 쓰고 있는
       사람을 뒤늦게 막으면 로그인이 통째로 끊긴다. */
    if(!exists && p.email){
      const other = await findOtherAccountByEmail(admin.firestore(), p.email, uid);
      if(other){
        throw new HttpsError("already-exists",
          `이 주소는 이미 ${other.label}으로 등록되어 있습니다. 그 방법으로 로그인하여 주시기 바랍니다.`, { method: other.method });
      }
    }

    /* ── users/{uid} — 이메일과 동의 기록 ─────────────────────────────
       이메일을 여기 남긴다. 전에는 커스텀 토큰 클레임으로만 넘기고 버렸다.
       "계정 충돌이 무섭다" 는 이유였는데, 충돌은 Firebase 사용자에 이메일을
       심을 때 나는 것이지 우리 문서에 적어 두는 것과는 상관이 없었다.
       그 결과 카카오·네이버로 가입한 사람은 이메일이 어디에도 남지 않아
       마케팅 수신에 동의해도 보낼 주소가 없었다.

       카카오는 지금 닉네임만 준다(개발자센터 동의항목에 이메일이 없다).
       그래서 없으면 null 로 둔다. 나중에 항목을 켜면 그 다음 로그인 때
       채워진다 — 그래서 기존 사용자도 이메일이 오면 갱신한다. 다만 없다고
       해서 이미 있는 값을 지우지는 않는다.

       동의는 카카오·네이버의 동의 화면에서 받는다. 카카오싱크 간편가입은
       개발자센터에 등록한 우리 이용약관·개인정보 수집·이용·만 14세·마케팅
       수신을 그쪽 화면에서 대신 받아 준다. 그러니 우리 화면을 한 번 더
       띄우면 같은 것을 두 번 묻는 셈이다.

       대신 그 결과를 읽어 와야 한다. 여태 안 읽고 age14/terms/privacy 를
       true 로, marketing 을 false 로 박아 두고 있었다 — 마케팅에 동의한
       사람이 우리 기록에는 전부 미동의로 남았다.

       네이버도 같다. 개발자센터 '약관 1·2·3' 에 제목·URL·태그·필수/선택을
       등록해 두면 네이버 로그인 동의창이 그 약관들을 대신 보여 주고, 동의
       내역은 /v1/nid/agreement 로 읽어 온다. 창구 이름과 응답 모양만 다를
       뿐 카카오싱크와 하는 일이 같다. */
    const db = admin.firestore();
    const now = admin.firestore.FieldValue.serverTimestamp();
    /* 제공자가 대신 받아 준 동의 내역. 카카오는 service_terms, 네이버는
       agreement 창구에서 온다. 못 읽었으면 null 이고, 그때는 아래에서 기존
       기록을 건드리지 않는다.

       두 곳의 응답 모양은 다르지만(카카오는 항목마다 agreed, 네이버는 동의한
       것만 목록) map* 함수가 같은 모양으로 맞춰 주므로 여기서부터는 하나로
       다룬다. */
    const kt = provider === "kakao" ? mapKakaoTerms(p.terms)
      : provider === "naver" ? mapNaverTerms(p.terms)
      : null;
    /* 어느 화면에서 받은 동의인지. 기록에 남는 이름이다. */
    const ktMethod = provider === "kakao" ? "kakao-sync" : "naver-consent";

    /* 네이버 동의 내역을 못 읽었을 때의 물러선 자리.

       전에는 이 자리가 유일한 길이었다 — '네이버는 약관을 안 준다' 고 잘못
       알았기 때문이다. 이제는 agreement 창구가 먼저고, 그것이 실패했을 때만
       여기로 온다.

       근거는 '동의 화면을 거친 인가' 다. reprompted 는 옛 클라이언트가 아직
       보내는 값이고(그 왕복은 없앴다), 참이면 방금 그 화면을 보고 눌렀다는
       뜻이라 그대로 인정한다. 새 클라이언트에서는 늘 거짓이므로 이 자리는
       사실상 쓰이지 않는다 — agreement 를 못 읽었을 때는 계정을 동의 없이
       만들고 우리 동의 화면(Consent.html)에서 받는다(needConsent).

       ⚠️ 필수 세 항목을 true 로 적는 것은, 네이버 개발자센터에 우리 이용약관·
          개인정보 수집·이용이 '필수' 동의항목으로 등록돼 있고 '만 14세
          이상만 가입 가능' 이 켜져 있다는 전제 위에 선다. 내리면 거짓이 된다.

       마케팅은 다르다. 선택 항목이라 사람마다 다른데, 목록을 못 읽었으면
       알 길이 없다. 모르는 것을 true 로 적으면 동의하지 않은 사람에게 광고를
       보내게 된다. false 로 두고 설정 화면에서 본인이 켜게 한다. */
    const naverConsent = provider === "naver" && reprompted && !kt;
    /* 기존 회원의 기록. 마케팅을 맞춰 줄지 판단하는 데 쓴다. */
    let snapBefore = null, snapRead = false;
    if(exists){
      try{ snapBefore = (await db.collection("users").doc(uid).get()).data() || null; snapRead = true; }
      catch(e){ console.warn("[social] 기존 기록 조회 실패", uid, e && e.message); }
    }
    let syncedTerms = null;

    /* 제공자가 알려 준 동의 시각이 탈퇴보다 앞서 그대로 적을 수 없을 때 참.
       기록에 '계정 생성일보다 앞선 동의일' 을 남기지 않으려고 본다. */
    let providerAgreedAtStale = false;

    /* 마지막으로 탈퇴한 시각. 제공자가 준 동의가 그보다 앞서면 옛 계약의
       동의라 새 계정에 붙일 수 없다.

       ⚠️ 이 조회를 !exists 안에 두었던 것이 문제였다. 가입할 때는 제대로
          걸러 놓고, 그 뒤 그냥 로그인할 때는 걸러 주지 않아서 아래 '기존
          회원 맞추기' 가 다시 옛 값으로 덮었다. 마케팅을 끄고 가입했는데
          다음 로그인에 저절로 켜지던 것이 이것이다.

          탈퇴 여부는 가입이든 로그인이든 똑같이 물어야 한다. 조회 한 번이
          더 드는 것보다, 동의하지 않은 사람에게 광고가 나가는 쪽이 훨씬
          비싸다. */
    let withdrawnAt = 0;
    /* 그 탈퇴에서 제공자 연결을 실제로 끊었는가. deleteAccount 가
       providerUnlinked 로 남긴다. 끊었다면 다음 로그인은 첫 연결이므로
       제공자가 동의 화면을 다시 띄웠다는 뜻이다. */
    let unlinkedAtWithdraw = false;
    try{
      const w = await db.collection("consentEvents")
        .where("uid", "==", uid).where("kind", "==", "withdraw").limit(10).get();
      w.forEach(d => {
        const data = d.data() || {};
        const t = data.at;
        const ms = t && t.toDate ? t.toDate().getTime() : 0;
        if(ms > withdrawnAt){
          withdrawnAt = ms;
          unlinkedAtWithdraw = data.providerUnlinked === true;
        }
      });
    }catch(e){
      console.warn("[social] 탈퇴 이력 조회 실패", uid, e && e.message);
      withdrawnAt = -1;                         // 모르면 아래에서 안전한 쪽으로
    }

    /* 마케팅은 따로 따진다 — 탈퇴 전에 받은 동의를 새 계정에 붙이면 안 된다.

       네이버는 탈퇴해도 자기 쪽 동의 기록을 지우지 않는다. 그래서
       agreementInfos 에 예전에 켰던 marketing 줄이 그대로 실려 오고, 그것을
       '이번에 동의했다' 로 읽으면 끄고 가입한 사람이 동의자로 기록된다.

       필수 항목은 이렇게 따지지 않는다. 그쪽은 reprompt 로 방금 동의 화면을
       거쳤다는 것이 근거이고, 필수라 통과 자체가 동의를 뜻한다. 마케팅은
       선택이라 그 논리가 서지 않는다 — 화면을 봤다는 사실이 무엇을 눌렀는지는
       알려 주지 않는다.

       그래서 탈퇴 뒤에 찍힌 동의만 인정한다. 시각을 모르면 인정하지 않는다.
       동의하지 않은 사람에게 광고를 보내는 것은 되돌릴 수 없고(정보통신망법
       제50조), 본인은 설정 화면에서 언제든 켤 수 있다.

       가입·로그인 양쪽에서 같이 돈다. 아래 '기존 회원 맞추기' 가 이 값을
       그대로 쓰므로, 여기서 한 번 거르면 두 경로가 같은 답을 본다. */
    /* ⚠️ unlinkedAtWithdraw 를 여기에도 봐야 한다. 바로 아래 재동의 판정에는
          넣고 이 문턱에는 넣지 않아서, 마케팅을 켜고 가입했는데 꺼진 채로
          기록됐다. 같은 근거를 쓰는 자리가 둘인데 한쪽만 고쳤다.

          연결을 실제로 끊었으면 이번 연결은 첫 연결이다. 첫 연결에는 '이전'
          이라는 것이 없으므로, 제공자가 지금 주는 목록이 곧 방금 받은 답이다.
          날짜를 견줄 이유가 없다.

          끊기가 실패했을 때만 날짜를 본다 — 그때는 옛 기록이 그대로 실려
          오므로 지금 답인지 알 수 없고, 모르면 켜지 않는다. */
    if(kt && kt.marketing && withdrawnAt !== 0 && !unlinkedAtWithdraw){
      const mAt = kt.marketingAt ? kt.marketingAt.getTime() : 0;
      if(withdrawnAt < 0 || !mAt || mAt <= withdrawnAt){
        console.log(`[naver] ${uid} — 마케팅 동의가 탈퇴 이전 것이라 쓰지 않는다`,
          `(동의 ${kt.marketingAt ? kt.marketingAt.toISOString() : "시각 모름"},`,
          `탈퇴 ${withdrawnAt})`);
        kt.marketing = false;
        kt.marketingAt = null;
      }
    }
    if(kt){
      console.log(`[naver] ${uid} 마케팅 판정 —`,
        `제공자 ${kt.marketing}`,
        `(시각 ${kt.marketingAt ? kt.marketingAt.toISOString() : "없음"})`,
        `탈퇴 ${withdrawnAt}`, `연결끊김 ${unlinkedAtWithdraw}`);
    }

    /* ── 새 계정의 동의 근거 (2026-10-04) ─────────────────────────────
       새 계정은 '이번 가입에서 받은 동의' 로만 만든다. 카카오 · 네이버의 동의 화면은 처음
       연결할 때만 뜨므로, 연결이 남아 있던 사람은 화면 없이 여기까지 온다. 아래 셋 중
       하나면 이번에 그 화면을 거친 것이다.

         · 우리가 이 사람의 연결을 끊은 뒤 다시 연결된 적이 없다(providerCutState)
           — 끊긴 뒤의 연결은 반드시 동의 화면을 거친다
         · 제공자가 알려 준 동의 시각이 방금이다(FRESH_CONSENT_MS 안)
           — 인가 코드는 10분이면 만료되므로, 그보다 오래된 동의는 이번 화면의 것이 아니다
         · 옛 클라이언트의 reprompt(동의 화면을 거친 인가)

       ⚠️ 네이버는 연결을 끊었다가 다시 동의해도 agreeDate 를 처음 동의한 날로 준다(위
          naverUnlink 주석 · 2026-08 실측). 그래서 네이버의 재가입은 날짜가 아니라 '끊은
          기록' 으로 판정된다 — 끊은 기록을 지우거나 날짜로만 보게 되돌리면 네이버 재가입자가
          동의 화면을 두 번 보거나 우리 동의 화면까지 세 번 묻게 된다.

       전에는 탈퇴 기록과 날짜만 견주었다. 탈퇴 아닌 길로 계정이 없어진 사람(콘솔 삭제 ·
       미완료 계정 정리 · 멈춘 가입)은 '탈퇴한 적 없음' 이라 옛 동의를 그대로 새 계정에
       붙였고, 제공자 약관을 못 읽은 새 계정은 아무 화면도 거치지 않은 채 필수 세 항목을
       true 로 적었다(signup-notice — 그 고지 문구는 2026-08-20 에 화면에서 지웠다). */
    let fresh = true;               // 새 계정에서만 의미가 있다
    let requiredOk = false;         // 제공자가 필수 세 항목을 모두 받아 주었다
    let justAgreed = false;         // 제공자가 알려 준 동의 시각이 방금이다
    if(!exists){
      if(kt && kt.agreedAt && withdrawnAt > 0 && kt.agreedAt.getTime() <= withdrawnAt){
        providerAgreedAtStale = true;
      }
      requiredOk = !!(kt && kt.age14 === true && kt.terms === true && kt.privacy === true);
      const cut = await providerCutState(db, uid);
      const agreedMs = kt && kt.agreedAt ? kt.agreedAt.getTime() : 0;
      justAgreed = agreedMs > 0 && Date.now() - agreedMs <= FRESH_CONSENT_MS;
      fresh = reprompted || cut.cut || justAgreed;
      console.log(`[social] 새 계정 판정 ${uid} —`,
        `제공자동의 ${kt && kt.agreedAt ? kt.agreedAt.toISOString() : "없음"}`,
        `필수 ${requiredOk}`, `끊은 기록 ${cut.cut}(${cut.cutAt}/${cut.linkAt})`,
        `탈퇴 ${withdrawnAt}`, `reprompt ${reprompted}`, `재시도 ${reauthTry}`,
        `→ ${fresh ? "이번 동의" : "옛 동의"}`);

      /* 이번 동의가 아니면 연결을 끊고 제공자 동의 화면으로 한 번 더 보낸다. 계정은 아직
         만들지 않았다 — 돌아오면 처음부터 다시 판정한다.

         한 번만 보낸다. 돌아온 길(reauthTry)에서 또 '옛 동의' 가 나오면 끊은 기록이 남지
         않은 것이니 더 보내지 않고 우리 동의 화면에서 받는다. 끊지 못해도 우리 동의 화면이다.
         옛 클라이언트(flow 없음)는 이 대답을 모르므로 보내지 않는다. */
      if(!fresh && requiredOk && flow2 && !reauthTry && p.accessToken){
        if(await unlinkByUserToken(provider, p.accessToken)){
          try{
            /* 끊은 기록. 동의가 아니라 '끊었다' 는 사실이라 IP · 단말을 남기지 않는다. */
            await db.collection("consentEvents").add({
              uid, kind: "provider_unlink", provider, why: "reauth",
              at: admin.firestore.FieldValue.serverTimestamp(),
            });
          }catch(e){
            console.warn("[social] 끊은 기록 저장 실패", uid, e && e.message);
          }
          console.log(`[social] ${uid} — 연결을 끊었다. 제공자 동의 화면으로 다시 보낸다`);
          return { reauth: true };
        }
        console.warn(`[social] ${uid} — 연결을 끊지 못했다. 우리 동의 화면에서 받는다`);
      }
    }

    /* 기존 회원은 예전에 저장한 프로필 사진 주소를 이번 로그인에서 지운다(updateUser 의 photoURL: null).
       새 계정은 처음부터 넣지 않는다 — createUser 에는 넣을 자리가 없다. */
    if(exists) userProps.photoURL = null;

    try{
      if(exists) await admin.auth().updateUser(uid, userProps);
      else await admin.auth().createUser({ uid, ...userProps });
    }catch(e){
      /* 이메일이 다른 계정에 이미 물려 있는 경우. 새 계정이면 위 검사에서
         이미 걸러졌어야 하지만, 이메일을 심기 시작하기 전에 만들어진 계정을
         갱신할 때 여기서 만날 수 있다. 그때는 이메일 없이 진행한다 —
         로그인을 끊는 것보다 낫고, 중복 자체는 위 검사가 막는다. */
      if(e && e.code === "auth/email-already-exists" && exists){
        console.warn(`[social] 이메일 심기 건너뜀 ${uid}: 다른 계정이 쓰는 중`);
        delete userProps.email; delete userProps.emailVerified;
        try{ await admin.auth().updateUser(uid, userProps); }catch(_){}
      } else {
        throw new HttpsError("internal", `user_upsert_failed: ${e.code || e.message}`);
      }
    }

    const patch = { signupMethod: provider, updatedAt: now };
    if(p.email) patch.email = String(p.email).trim().toLowerCase();
    if(!exists){
      if(!p.email) patch.email = null;
      patch.createdAt = now;
      /* 네이버 프로필 응답에 어떤 칸이 왔는지 남긴다. 값은 빼고 칸 이름만
         남으므로 개인정보가 아니다. 약관은 여기 오지 않는다 — 그건 위의
         agreement 창구에서 따로 받아 consents.kakaoTerms 에 담긴다. */
      if(provider === "naver" && p.raw) patch.providerRaw = p.raw;
      /* 동의는 '이번 가입에서 받은 것' 이 확인될 때만 적는다(위 '새 계정의 동의 근거').
         아니면 consents 를 쓰지 않고 우리 동의 화면(Consent.html)에서 받는다 — 구글과 같은
         길이다. 새 클라이언트는 needConsent 를 보고 곧바로 그리로 가고, 옛 클라이언트는
         auth-state.js 의 guardConsent 가 다음 화면에서 보낸다. 받지 못한 채 하루가 지나면
         purgeUnconsented 가 계정을 지운다. */
      if(fresh && (requiredOk || naverConsent)){
        /* 적을 동의 시각. 사용자가 실제로 누른 시각이 우리 서버 시각보다
           맞다 — 다만 그 값이 탈퇴보다 앞서면 쓸 수 없다. 네이버는 탈퇴해도
           자기 쪽 동의 기록을 지우지 않아서 처음 동의한 날이 그대로 온다.
           그걸 그대로 적으면 계정 생성일보다 앞선 동의일이 남는다.
           방금 받은 시각(justAgreed)이 아니면 서버 시각을 쓴다 — 끊은 기록으로
           '이번 동의' 를 확인한 네이버 재가입은 날짜가 옛것이다. */
        const ktAt = (kt && kt.agreedAt && justAgreed && !providerAgreedAtStale) ? kt.agreedAt : now;
        patch.consents = requiredOk ? {
          version: CONSENT_VERSION,
          method: ktMethod,             // 제공자 동의 화면에서 받은 동의
          age14: kt.age14, terms: kt.terms, privacy: kt.privacy,
          marketing: kt.marketing,
          kakaoTerms: kt.raw,           // 받은 그대로. 매핑이 틀려도 자료는 남는다
          agreedAt: ktAt
        } : {
          version: CONSENT_VERSION,
          method: "naver-consent",      // 네이버 동의 화면에서 받은 동의
          age14: true, terms: true, privacy: true,
          marketing: false,             // 목록을 못 읽었다. 설정에서 켠다
          agreedAt: now
        };
        patch.marketingAt = (requiredOk && kt.marketing) ? ktAt : null;
      }
    } else if(kt){
      /* 이미 있는 회원. 마케팅만 맞춰 준다. 그리고 우리 쪽에서 한 번도
         만진 적이 없을 때만이다.

         켜고 끈 기록(marketingAt·marketingOffAt)이 있으면 그 사람은 우리
         설정 화면에서 자기 뜻을 밝힌 것이다. 제공자 값으로 덮으면 철회를
         무시하는 셈이 된다 — 로그인할 때마다 다시 켜진다.

         반대로 만진 적이 없는 회원은 우리가 marketing:false 를 박아 둔
         탓에 미동의로 남아 있다. 그 사람들이 여기서 제자리를 찾는다. */
      const cur = (snapBefore && snapBefore.consents) || {};
      /* 우리 동의 화면(체크박스)에서 받은 회원은 그 화면에서 마케팅을 직접 골랐다.
         제공자 값(연결이 남아 있던 시절의 옛 동의일 수 있다)으로 덮지 않고, 받은
         방식도 그대로 둔다(2026-10-04). 전에는 마케팅을 고르지 않고 동의한 사람이
         다음 로그인에 제공자의 옛 동의로 '수신 동의' 가 됐다 — 동의하지 않은 사람에게
         광고가 나가는 쪽이다. */
      const viaOurs = cur.method === "checkbox";
      const touched = viaOurs || !!(snapBefore && (snapBefore.marketingAt || snapBefore.marketingOffAt));
      const needsFix = !touched && cur.marketing !== kt.marketing;

      /* 필수 항목이 false 로 굳어 버린 기록을 되살린다.

         ⚠️ 이걸 안 해서, 한 번 잘못 적힌 계정이 로그인할 때마다 동의 화면을
            봤다. age14 태그가 개발자센터에 없던 탓에 age14:false 로 적혔고,
            그 뒤로는 제공자 값이 맞게 와도 여기서 고쳐 주지 않았다.

         올리기만 한다(false → true). 내리지는 않는다 — 태그를 잘못 짚었을 때
         멀쩡한 동의 기록을 false 로 덮는 쪽이 훨씬 나쁘다. */
      const raise = {};
      for(const k of ["age14", "terms", "privacy"]){
        if(kt[k] === true && cur[k] !== true) raise[k] = true;
      }
      const needsRaise = Object.keys(raise).length > 0;
      if(needsRaise){
        console.log(`[social] ${uid} — 필수 항목을 되살린다:`, Object.keys(raise).join(", "));
      }
      /* 고칠 기록이 실제로 있을 때만 손댄다.

         ⚠️ 이 조건이 없어서 무한 루프가 났다. 계정은 있는데 동의 기록이
            없는 상태(위에서 consents 를 안 쓰고 만든 계정)에서
            여기 들어오면 cur 가 {} 인데, 아래 Object.assign 이 그 위에
            kakaoTerms 와 method 만 얹어 반쪽짜리 기록을 만든다.

              consents: { kakaoTerms: [...], method: "naver-consent" }

            age14·terms·privacy·version·agreedAt 이 없다. consentStage 는
            필수 세 항목을 보므로 'none' 이고, guardConsent 가 동의 화면으로
            보낸다. 동의를 눌러 제대로 채워 넣어도 다음 로그인에서 이 줄이
            또 반쪽을 얹는다 — 나가지지 않는다.

         기록이 없는 계정은 여기서 건드릴 것이 없다. recordSignupConsent 가
         동의 화면에서 통째로 쓴다. */
      if(!cur.agreedAt){
        console.log(`[social] ${uid} — 동의 기록이 없어 제공자 약관 맞추기를 건너뛴다`);
      } else if(needsFix || needsRaise || !cur.kakaoTerms){
        /* 받은 방식도 실제에 맞춘다. 여태 'signup-notice' 로 적혀 있었는데
           그 고지 문구는 화면에서 지운 지 오래다 — 이 사람들이 실제로 본
           것은 제공자의 동의 화면이다. 처음 기록은 consentEvents 의
           'signup' 사건에 그대로 남아 있으므로 잃는 것은 없다.

           필수 세 항목은 올리기만 한다(raise). 내리지 않는다 — 태그를 잘못
           짚었을 때 멀쩡한 동의 기록을 false 로 덮는 쪽이 훨씬 나쁘다.
           근거는 아래 원본으로 붙는다.

           kakaoTerms 라는 이름은 카카오만 있던 시절에 지었다. 지금은 네이버
           원본([{termCode, agreeDate}])도 여기 들어간다 — 이름을 바꾸려면
           이미 쌓인 문서를 옮겨야 해서 두었다. 화면에는 '제공자 약관' 으로
           보인다. */
        patch.consents = Object.assign({}, cur, raise, {
          kakaoTerms: kt.raw,
          method: viaOurs ? "checkbox" : ktMethod,
        });
        if(needsFix){
          patch.consents.marketing = kt.marketing;
          patch.marketingAt = kt.marketing ? (kt.agreedAt || now) : null;
        }
        syncedTerms = needsFix ? "marketing" : needsRaise ? "required" : "terms";
      }
    }
    try{
      await db.collection("users").doc(uid).set(patch, { merge: true });
    }catch(e){
      // 새 가입인데 기록을 못 남겼으면 계정도 남기지 않는다. 반쪽짜리 가입을 두지 않는다.
      if(!exists){ try{ await admin.auth().deleteUser(uid); }catch(_){} }
      throw new HttpsError("internal", `user_doc_save_failed: ${e.code || e.message}`);
    }

    /* 갱신 토큰은 따로 둔다 — 탈퇴할 때 네이버 연결을 끊는 데만 쓴다.

       users 문서에 두지 않는 이유는 그 문서를 본인이 읽을 수 있기 때문이다
       (설정 화면이 마케팅 수신 여부를 읽어야 해서 열어 두었다). 자격증명을
       거기 두면 브라우저로 새어 나간다. providerTokens 는 규칙으로 읽기·
       쓰기를 다 막아 두어 서버만 닿는다.

       실패해도 로그인을 막지 않는다. 못 저장하면 탈퇴할 때 연결을 못 끊을
       뿐이고, 그때는 마케팅 문턱이 대신 지켜 준다. */
    if(provider === "naver" && p.refreshToken){
      try{
        await db.doc(`providerTokens/${uid}`).set({
          provider: "naver",
          refreshToken: p.refreshToken,
          updatedAt: now
        }, { merge: true });
      }catch(e){
        console.warn("[naver] 갱신 토큰 저장 실패", uid, e && e.message);
      }
    }

    /* 이력. 가입은 가입대로, 나중에 맞춘 것은 맞춘 대로 남긴다.
       마케팅이 켜지고 꺼진 것은 분쟁에서 답해야 하는 사건이라 users 문서의
       마지막 상태만으로는 부족하다. */
    if(!exists && patch.consents){
      await logConsent(db, uid, "signup", {
        email: patch.email || null, version: CONSENT_VERSION,
        method: patch.consents.method || null, provider,
        marketing: patch.consents.marketing === true,
        kakaoTerms: kt ? kt.raw : null,
      }, req);
    } else if(!exists){
      /* 아직 동의를 받지 않았다. 가입으로 적으면 안 된다 — 동의 화면을
         마쳐야 recordSignupConsent 가 'signup' 을 남긴다. 다만 가입(탈퇴한
         적이 있으면 재가입) 시도가 있었다는 사실은 남겨 둔다. 이 줄은 '이때
         다시 연결됐다' 는 표시로도 쓰인다(providerCutState). */
      await logConsent(db, uid, withdrawnAt !== 0 ? "rejoin_pending" : "signup_pending", { provider }, req);
    } else if(syncedTerms){
      await logConsent(db, uid, "provider_sync", {
        email: (patch.email || (snapBefore && snapBefore.email)) || null,
        version: CONSENT_VERSION, provider, what: syncedTerms,
        marketing: (patch.consents || {}).marketing === true,
        kakaoTerms: kt ? kt.raw : null,
      }, req);
    }

    const token = await admin.auth().createCustomToken(uid, {
      provider,
      email: p.email || ""
    });
    /* 동의 화면으로 곧바로 보낼지. 새 클라이언트는 이 값이 참이면 원래 가려던 화면 대신
       Consent.html 로 간다 — 한 탭에 한 번만 보내는 guardConsent 에 기대지 않는다.
       기존 회원의 기록을 못 읽었으면 보내지 않는다(모르는 것을 '없다' 로 읽지 않는다). */
    const cNow = patch.consents || (exists && snapBefore ? snapBefore.consents : null) || null;
    const needConsent = (!exists || snapRead) && !(cNow &&
      cNow.age14 === true && cNow.terms === true && cNow.privacy === true &&
      cNow.version === CONSENT_VERSION);
    /* 이번 호출로 동의까지 갖춘 새 계정을 만들었는가(2026-11-17). 카카오 · 네이버 가입은 여기서 계정과 동의를 한
       번에 남겨 동의 화면(Consent.html)을 거치지 않는다 — 가입 기록(sign_up)은 그 화면만 보내므로 이 길의 가입이
       방문 통계의 가입 숫자에서 빠졌다. 화면이 이 값을 보고 sign_up 을 보낸다. 동의 없이 만든 계정(needConsent)은
       동의 화면이 마칠 때 보낸다 — 여기서 같이 세면 두 번이다. 이력의 'signup' 과 같은 조건이다. */
    const signedUp = !exists && !!patch.consents;
    return { token, needConsent, signedUp };
  }
);

/* ============================================================
   이메일 인증 / 비밀번호 재설정 — 커스텀 디자인 메일 발송
   ------------------------------------------------------------
   Firebase 기본 메일은 본문을 못 바꾸므로(스팸 방지 잠금),
   Admin SDK 로 액션 링크만 생성하고 Resend 로 우리 HTML 메일을 발송합니다.
     firebase functions:secrets:set RESEND_API_KEY
   발신 도메인(kosai.kr)은 Resend 콘솔에서 인증되어 있어야 합니다.
   ============================================================ */
const SITE_URL = "https://kosai.kr";
const ACTION_PAGE = SITE_URL + "/auth-action.html";  // 우리 디자인의 처리 페이지
const MAIL_FROM = "KOSAI <hello@kosai.kr>";
const FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Apple SD Gothic Neo','Malgun Gothic',sans-serif";
const ACTION_SETTINGS = { url: SITE_URL + "/Login.html", handleCodeInApp: false };

// Firebase 기본 액션 링크(firebaseapp.com/__/auth/action?...)의 쿼리는 유지하고
// 도착지만 우리 페이지로 바꿔, 메일 버튼이 우리 디자인 화면으로 가게 한다.
function customActionLink(rawLink, lang){
  try{
    const u = new URL(rawLink); const t = new URL(ACTION_PAGE); t.search = u.search;
    if(lang) t.searchParams.set("lang", lang);   // 처리 페이지도 같은 언어로
    return t.toString();
  }catch(e){ return rawLink; }
}

function esc(s){ return String(s || "").replace(/[&<>"]/g, c => ({ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;" }[c])); }

/* body · legal 은 결제 · 약관 안내 메일(아래 '결제 · 약관 안내 메일')만 쓴다 — 첫 문단 아래의 표 · 절(HTML)과 꼬리의
   사업자 · 법정 표시(HTML). 단추(btnText · link)와 맺음말(outro)은 비우면 그 줄을 싣지 않는다(회원 탈퇴 환불 메일은
   누를 곳이 없다). 넷 다 주지 않은 메일(인증 · 재설정 · 동의 안내 · 재확인 · 운영 알림)은 전과 글자 하나까지 같다. */
function mailLayout({ lang, heading, intro, body, btnText, link, outro, unsubLink, legal }){
  const en = lang === "en";
  /* 마케팅 수신에 관한 메일에만 붙는 수신거부 줄(처리방침 15항 — '발송되는 모든 메일 하단의 수신거부 링크').
     인증 · 비밀번호 재설정 · 동의 안내처럼 회원이 요청했거나 법에 따라 보내야 하는 안내에는 붙이지 않는다. */
  const unsub = unsubLink
    ? (en
      ? `<br>To stop receiving marketing messages from KOSAI, <a href="${esc(unsubLink)}" style="color:#8a8c97;text-decoration:underline;">unsubscribe here</a>.`
      : `<br>마케팅 정보 수신을 원하지 않으시면 <a href="${esc(unsubLink)}" style="color:#8a8c97;text-decoration:underline;">수신거부</a>를 눌러 주십시오.`)
    : "";
  /* 꼬리 표어는 사이트 제목(KOSAI — 기업 분석 리포트 · 영어 Company research reports)과 같게 둔다. 옛 표어(한국 상장사 AI 리서치)는
     2026-12-01 통지 메일을 보내기 전 점검에서 고쳤다 — 사이트에는 더 쓰이지 않고, AI 를 앞세우지 않는 문구 기준에도 어긋났다. */
  const footBrand = en ? "KOSAI · Company research reports" : "KOSAI · 기업 분석 리포트";
  const footContact = en ? "Contact" : "문의";
  /* '계정 활동에 따라' 라고 적었는데, 동의 안내처럼 회원이 아무것도 하지
     않았는데 나가는 메일도 있다. 세 메일 모두에 맞는 말로 바꾼다. */
  const autoNote = en
    ? "This email was sent in connection with your KOSAI account."
    : "본 메일은 KOSAI 계정에 관한 안내로 발송되었습니다.";
  return `<!doctype html><html lang="${en ? "en" : "ko"}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;padding:0;background:#f2f3fa;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f2f3fa;padding:32px 12px;">
<tr><td align="center">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:480px;background:#ffffff;border-radius:16px;border:1px solid #e7e9f2;">
    <tr><td style="padding:28px 32px 0 34px;">
      <img src="${SITE_URL}/assets/kosai-wordmark-black.png" alt="KOSAI" width="123" height="20" style="display:block;border:0;outline:none;text-decoration:none;height:20px;width:123px;">
    </td></tr>
    <tr><td style="padding:18px 32px 0;">
      <h1 style="margin:0;font:700 20px/1.4 ${FONT};color:#0d0d12;letter-spacing:-.01em;">${esc(heading)}</h1>
      <p style="margin:14px 0 0;font:400 15px/1.65 ${FONT};color:#41434d;">${intro}</p>${body || ""}
    </td></tr>${btnText && link ? `
    <tr><td style="padding:22px 32px 0;">
      <a href="${esc(link)}" style="display:inline-block;background:#0d69d4;color:#ffffff;text-decoration:none;font:600 15px/1 ${FONT};padding:14px 28px;border-radius:10px;">${esc(btnText)}</a>
    </td></tr>` : ""}${outro ? `
    <tr><td style="padding:18px 32px 0;">
      <p style="margin:0;font:400 13px/1.6 ${FONT};color:#8a8c97;">${esc(outro)}</p>
    </td></tr>` : ""}
    <tr><td style="padding:22px 32px 28px;">
      <hr style="border:none;border-top:1px solid #eceef5;margin:0 0 16px;">
      <p style="margin:0;font:400 12px/1.65 ${FONT};color:#a7a9b4;">${footBrand}<br>${footContact} <a href="mailto:hello@kosai.kr" style="color:#8a8c97;text-decoration:none;">hello@kosai.kr</a> · <a href="${SITE_URL}" style="color:#8a8c97;text-decoration:none;">kosai.kr</a>${unsub}</p>${legal || ""}
    </td></tr>
  </table>
  <p style="max-width:480px;margin:14px auto 0;font:400 11px/1.5 ${FONT};color:#b3b5bf;">${autoNote}</p>
</td></tr>
</table></body></html>`;
}

function verifyMail(name, link, lang){
  const en = lang === "en";
  if(en){
    return {
      subject: "Verify your KOSAI email address",
      html: mailLayout({ lang, heading: "Verify your email address",
        intro: name
          ? `Hi ${esc(name)}, welcome to KOSAI. Tap the button below to verify your email and unlock all features.`
          : "Welcome to KOSAI. Tap the button below to verify your email and unlock all features.",
        btnText: "Verify email", link,
        outro: "If you didn't sign up, you can safely ignore this email." })
    };
  }
  const hi = name ? `${esc(name)}님, ` : "";
  return {
    subject: "KOSAI 이메일 주소 인증 안내",
    html: mailLayout({ lang, heading: "이메일 주소 인증",
      intro: `${hi}KOSAI 가입을 환영합니다. 아래 버튼을 눌러 이메일 인증을 완료하면 모든 기능을 이용하실 수 있습니다.`,
      btnText: "이메일 인증하기", link,
      outro: "본인이 가입하지 않았다면 이 메일을 무시하셔도 됩니다." })
  };
}
function resetMail(link, lang){
  const en = lang === "en";
  if(en){
    return {
      subject: "Reset your KOSAI password",
      html: mailLayout({ lang, heading: "Reset your password",
        intro: "We received a request to reset your password. Tap the button below to set a new one.",
        btnText: "Reset password", link,
        outro: "If you didn't request this, you can ignore this email — your password won't change and your account stays safe." })
    };
  }
  return {
    subject: "KOSAI 비밀번호 재설정 안내",
    html: mailLayout({ lang, heading: "비밀번호 재설정",
      intro: "비밀번호 재설정 요청을 받았습니다. 아래 버튼을 눌러 새 비밀번호 설정.",
      btnText: "비밀번호 재설정하기", link,
      outro: "본인이 요청하지 않았다면 이 메일을 무시하셔도 됩니다. 비밀번호는 변경되지 않으며 계정은 안전합니다." })
  };
}

/* 동의 절차가 생기기 전에 가입한 회원에게 보내는 안내.

   광고가 아니다. 정보통신망법 제50조는 영리목적 광고성 정보에만 사전
   수신동의를 요구하므로 마케팅 수신에 동의하지 않은 회원에게도 보낼 수
   있다. 다만 받는 사람은 그 구분을 모르니 본문에 광고가 아니라고 적는다 —
   광고로 읽히면 신고당하고, 그러면 도메인 평판이 상한다.

   겁주지 않는다. 지금 계정을 지울 계획이 없고(처리방침의 보유 기간이
   '회원 탈퇴 시까지' 다), 없는 기한을 만들어 압박하면 그것대로 거짓말이다.
   무엇이 필요하고 어떻게 하면 되는지만 적는다. */
function consentNoticeMail(lang){
  const link = SITE_URL + "/Login.html";
  const en = lang === "en";
  if(en){
    return {
      subject: "[KOSAI] Consent to our Terms of Service and privacy notice",
      html: mailLayout({ lang, heading: "Consent to our Terms of Service and privacy notice",
        intro: "Dear Member,<br><br>" +
               "Thank you for your continued use of our service.<br><br>" +
               "Our records indicate that you registered with us before our consent process was introduced, " +
               "and that we do not hold your agreement to our Terms of Service or to the collection and use " +
               "of your personal data. We are therefore writing to request your consent, in accordance with " +
               "Articles 15 and 22 of the Personal Information Protection Act.<br><br>" +
               "Signing in through the button below will display the consent screen. Once you have accepted " +
               "the required items, you may continue to use the service exactly as before. The process takes " +
               "around ten seconds, and your account, watchlist and settings remain entirely unchanged. " +
               "Marketing messages are optional, and declining them places no restriction whatsoever on your " +
               "use of the service.<br><br>" +
               "We appreciate your kind cooperation.",
        btnText: "Go to the consent screen", link,
        outro: "This message is a service notice concerning your account and is not a commercial advertisement under the Act on Promotion of Information and Communications Network Utilization and Information Protection. For enquiries, please contact hello@kosai.kr." })
    };
  }
  return {
    subject: "[KOSAI] 이용약관 및 개인정보 수집·이용 동의 안내",
    html: mailLayout({ lang, heading: "이용약관 및 개인정보 수집·이용 동의 안내",
      intro: "안녕하십니까. KOSAI입니다.<br><br>" +
             "평소 저희 서비스를 이용해 주시어 깊이 감사드립니다.<br><br>" +
             "확인 결과 회원님께서는 당사가 동의 절차를 도입하기 이전에 가입하신 회원으로, " +
             "이용약관 및 개인정보 수집·이용에 대한 동의 내역이 확인되지 않고 있습니다. " +
             "이에 「개인정보 보호법」 제15조 및 제22조에 근거하여 회원님의 동의를 요청드리고자 안내 말씀드립니다.<br><br>" +
             "아래 버튼을 통해 로그인하시면 동의 화면이 표시되며, 필수 항목에 동의하신 후에는 " +
             "기존과 동일하게 서비스를 이용하실 수 있습니다. 소요 시간은 10초 내외이며, " +
             "회원님의 계정 정보와 워치리스트, 각종 설정은 변경 없이 그대로 유지됩니다. " +
             "마케팅 정보 수신은 선택 사항으로, 동의하지 않으시더라도 서비스 이용에는 어떠한 제한도 없습니다.<br><br>" +
             "번거로우시더라도 협조하여 주시면 감사하겠습니다.",
      btnText: "동의 화면으로 이동", link,
      outro: "본 메일은 「정보통신망 이용촉진 및 정보보호 등에 관한 법률」상 광고성 정보가 아닌, 서비스 이용에 관한 안내입니다. 문의사항은 hello@kosai.kr로 연락 주시기 바랍니다." })
  };
}

/* ── 마케팅 수신 동의 2년 재확인 메일 ────────────────────────────
   개인정보처리방침에 "동의를 받은 날부터 2년마다 수신 동의 여부를 확인
   합니다" 라고 적어 두었다. 적어 놓기만 하고 확인할 수단이 없으면 그건
   지키지 않는 약속이다.

   근거는 정보통신망법 시행령 제62조의3 이고, 알려야 하는 것이 정해져 있다.

     ① 전송자의 명칭
     ② 수신동의 날짜와 그 사실
     ③ 수신동의에 대한 유지 또는 철회 의사표시 방법

   셋을 본문에 그대로 담는다. 특히 ②는 사람마다 다르므로 인자로 받는다 —
   "언제 동의하셨습니다" 를 못 적으면 이 메일은 요건을 못 채운다.

   ⚠️ 답이 없으면 동의가 유지된 것으로 본다(같은 조). 그러니 이 메일은
      다시 받아 내려는 것이 아니라 알리고 철회할 길을 열어 두는 것이다.
      무응답을 미동의로 바꾸면 오히려 법이 정한 것과 달라진다. */
/* 기한보다 며칠 앞서 보낼 것인가.

   조문이 정한 것은 '같은 날 전까지' 이므로 늦으면 안 되고 앞당기는 것은
   막지 않는다. 하루만 두면 그날 함수가 한 번 실패했을 때 곧장 기한을
   넘긴다. 이레를 두면 여섯 번 더 기회가 있다. */
const RECHECK_LEAD_DAYS = 7;

/* 동의일로부터 2년이 되는 날(한국 시각 자정, ms).

   ⚠️ 730일을 더하면 안 된다. 조문이 '매 2년이 되는 해의 수신동의를 받은
      날과 같은 날' 이라고 달력으로 정해 두었는데, 그 사이에 윤년이 끼면
      730일과 하루가 어긋난다.

   2월 29일에 동의한 경우 2년 뒤에는 그 날짜가 없다. 3월 1일로 밀면 기한을
   하루 넘기므로 2월 28일로 당긴다 — 애매하면 앞당기는 쪽이다. */
function recheckDueAt(ms){
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Seoul", year: "numeric", month: "2-digit", day: "2-digit"
  }).formatToParts(new Date(ms));
  const get = (t) => Number(parts.find(p => p.type === t).value);
  const y = get("year") + 2, m = get("month"), d = get("day");
  /* 그 달의 마지막 날을 넘지 않게 자른다(2/29 → 2/28). */
  const last = new Date(Date.UTC(y, m, 0)).getUTCDate();
  const day = Math.min(d, last);
  /* 한국 시각 자정 = UTC 로 전날 15:00. */
  return Date.UTC(y, m - 1, day) - 9 * 3600 * 1000;
}

function marketingRecheckMail(lang, agreedAtText, unsubLink){
  /* 수신거부 링크 없이는 만들지 않는다 — 철회 방법이 법정 기재 사항이고, 처리방침이 링크를 약속한다. */
  if (!unsubLink) throw new Error("marketingRecheckMail: 수신거부 링크가 없다");
  const link = SITE_URL + "/Settings.html";
  const en = lang === "en";
  if(en){
    return {
      subject: "[KOSAI] Biennial confirmation of your marketing consent",
      html: mailLayout({ lang, heading: "Confirming your marketing consent",
        intro: "Hello,<br><br>" +
               "KOSAI is required to reconfirm marketing consent every two years " +
               "under Article 62-3 of the Enforcement Decree of the Network Act. " +
               "We are writing to confirm the following.<br><br>" +
               "&middot; Sender: KOSAI<br>" +
               `&middot; You consented to receive marketing messages on <b>${esc(agreedAtText)}</b>, and that consent remains in effect.<br>` +
               "&middot; To withdraw, use the <b>unsubscribe</b> link at the bottom of this email, or open Settings and switch off <b>Marketing messages</b>. You may also reply to this email.<br><br>" +
               "If you wish to continue receiving them, no action is needed. " +
               "Withdrawing places no restriction on your use of the service.",
        btnText: "Open settings", link,
        outro: "This message is a statutory confirmation notice concerning your consent, not a commercial advertisement. For enquiries, please contact hello@kosai.kr.",
        unsubLink })
    };
  }
  return {
    subject: "[KOSAI] 마케팅 정보 수신 동의 확인 안내",
    html: mailLayout({ lang, heading: "마케팅 정보 수신 동의 확인",
      intro: "안녕하세요, KOSAI입니다.<br><br>" +
             "「정보통신망 이용촉진 및 정보보호 등에 관한 법률 시행령」 제62조의3에 따라 " +
             "수신 동의 여부를 2년마다 확인해 드리고 있습니다. 아래 내용을 안내드립니다.<br><br>" +
             "&middot; 전송자: KOSAI<br>" +
             `&middot; 회원님은 <b>${esc(agreedAtText)}</b>에 마케팅 정보 수신에 동의하셨으며, 현재 동의가 유지되고 있습니다.<br>` +
             "&middot; 철회 방법: 이 메일 아래의 <b>수신거부</b>를 누르시거나, 설정 화면에서 <b>마케팅 정보 수신</b>을 끄시면 즉시 철회됩니다. 본 메일에 회신하셔도 됩니다.<br><br>" +
             "계속 받아 보길 원하시면 따로 하실 일은 없습니다. " +
             "철회하셔도 서비스 이용에는 아무런 제한이 없습니다.",
      btnText: "설정 화면 열기", link,
      outro: "본 메일은 수신 동의 확인을 위한 법정 안내이며 광고성 정보가 아닙니다. 문의사항은 hello@kosai.kr로 연락 주시기 바랍니다.",
      unsubLink })
  };
}

/* ── 결제 · 약관 안내 메일 ──────────────────────────────────────────
   회원에게 가는 결제 메일 여섯 가지(구독 시작 · 정기결제 · 재시도 성공 · 환불 · 승인 실패 · 재시도 끝 종료)와 약관 개정
   개별 통지 메일의 글. 보내는 자리는 결제 함수(아래 sendMail)와 통지 도구(runTermsNotice)다.

   광고가 아니다 — 거래와 계약에 관한 안내라 마케팅 수신 동의와 관계없이 보내고 수신거부 줄을 싣지 않는다(위 mailLayout
   주석). 구독 시작 메일은 전자상거래법 제13조제2항의 계약 내용 안내(서면 교부)라 상품 · 금액 · 결제 일시 · 이용 기간 ·
   다음 결제일 · 결제 수단 · 해지 · 청약철회와 환불 · 약관 · 사업자 표시를 모두 싣는다. 결제 메일 꼬리에는 사업자 표시와
   자본시장법 제101조의3 의 세 사항(금융투자업자가 아님 · 개별 투자상담과 자금운용을 하지 않음 · 원금 손실과 그 귀속)을 단다.

   시각은 한국 시간으로 적는다(영어 메일은 KST 를 붙인다). 금액은 서버 표(PRICE)와 결제 기록의 값이다. */

/* 청약철회와 환불 안내 — staging/payment-config.js 의 REFUND_NOTICE 와 글자 하나까지 같아야 한다(결제 화면 · 자주 묻는
   질문 · 환불 확인 창이 쓰는 글이다). 한쪽만 고치면 functions/tests/billing-mail.test.mjs 가 잡는다. */
const REFUND_NOTICE = /*@json*/{
  "ko": {
    "lead": "환불 금액은 환불 신청일부터 3영업일 이내에 결제하신 수단으로 돌려드립니다.",
    "steps": [
      "결제일(정기결제 갱신 결제일 포함)부터 7일 이내에 신청하시면, 결제금액에서 이용하신 날의 이용료를 뺀 금액을 환불합니다. 결제 후 리포트의 유료 영역을 열람하지 않으셨다면 전액 환불합니다.",
      "결제일부터 7일이 지난 뒤에 신청하시면, 결제금액에서 이용하신 날의 이용료와 결제금액의 10%(위약금)를 뺀 금액을 환불합니다. 계산한 금액이 0원 이하이면 환불 금액은 없으며, 추가로 청구하지 않습니다."
    ],
    "notes": [
      "이용하신 날의 이용료 = 결제금액 ÷ 해당 이용 기간의 일수 × 이용일수(이용 기간 시작일부터 환불 신청일까지). 1원 미만은 회원에게 유리하게 처리합니다.",
      "예) 이용 기간 30일 기준 — 3일째 신청 13,410원 환불 / 10일째 신청 8,444원 환불",
      "의무 사용 기간은 없으며, 설정의 구독 항목에서 언제든지 해지하실 수 있습니다. 해지하시면 다음 결제일부터 이용료가 청구되지 않고, 이미 결제하신 기간이 끝날 때까지 이용하실 수 있습니다."
    ]
  },
  "en": {
    "lead": "Refunds are returned to your original payment method within 3 business days of your refund request.",
    "steps": [
      "If you request a refund within 7 days of the billing date (including renewal billing dates), we refund the amount paid minus the usage charge for the days you have used. If you have not opened the paid sections of any report since payment, we refund the full amount.",
      "If you request a refund more than 7 days after the billing date, we refund the amount paid minus the usage charge for the days you have used and 10% of the amount paid (a cancellation fee). If the result is zero or less, no refund is due and nothing further is charged."
    ],
    "notes": [
      "Usage charge = amount paid ÷ number of days in the billing period × days used (from the start of the billing period to the day of your refund request). Amounts below KRW 1 are rounded in your favor.",
      "Example (30-day billing period): a request on day 3 is refunded KRW 13,410; a request on day 10 is refunded KRW 8,444.",
      "There is no minimum term. You can cancel at any time under Subscription in Settings. Once you cancel, you will not be charged from the next billing date, and you keep access until the end of the period you have already paid for."
    ]
  }
}/*@/json*/;

/* 자본시장법 제101조의3 이 유사투자자문업자에게 표시하게 한 세 사항을 두 문장에 담는다. 약관 제16조와 같은 말이다.
   한국어는 사이트 꼬리(comp_common.LEGAL_NOTE_KO), 영어는 그 문장의 번역(scripts/i18n/legal.json)과 같다 — biz_sell_test 가 견준다. */
const LEGAL_LINES = {
  ko: ["KOSAI는 금융투자업자가 아닌 유사투자자문업자로, 개별적인 투자상담과 자금운용을 하지 않습니다.",
       "투자에는 원금 손실이 발생할 수 있으며, 그 손실은 투자자에게 귀속됩니다."],
  en: ["KOSAI is a quasi-investment advisory business, not a financial investment business entity, and does not provide individual investment consultation or manage funds.",
       "Investments may result in loss of principal, and any such loss is borne by the investor."],
};

/* 카드사 이름. 구독 문서의 card.company 에는 토스가 준 발급사 코드(issuerCode)가 들어 있다(confirmBilling). 아는 코드만
   이름으로 바꾸고, 모르는 코드는 '카드' 로 적는다 — 틀린 카드사 이름을 적는 것보다 낫다. 코드는 토스페이먼츠 개발자 문서의
   카드사 코드 표를 따랐다. 코드가 아닌 글자(카드사 이름)가 들어 있으면 그대로 쓴다. */
const CARD_ISSUER = {
  "11": ["KB국민카드", "KB Kookmin Card"], "21": ["하나카드", "Hana Card"], "31": ["BC카드", "BC Card"],
  "41": ["신한카드", "Shinhan Card"], "51": ["삼성카드", "Samsung Card"], "61": ["현대카드", "Hyundai Card"],
  "71": ["롯데카드", "Lotte Card"], "91": ["NH농협카드", "NH NongHyup Card"], "W1": ["우리카드", "Woori Card"],
  "15": ["카카오뱅크", "KakaoBank"], "24": ["토스뱅크", "Toss Bank"], "3A": ["케이뱅크", "K Bank"],
  "36": ["씨티카드", "Citi Card"], "4V": ["VISA", "VISA"], "4M": ["마스터카드", "Mastercard"],
  "4J": ["JCB", "JCB"], "7A": ["아메리칸 익스프레스", "American Express"], "3C": ["유니온페이", "UnionPay"],
  "6D": ["다이너스 클럽", "Diners Club"], "6I": ["디스커버", "Discover"],
};
function cardLabel(card, lang){
  if (!card) return "";
  const en = lang === "en";
  const code = String(card.company || "").trim();
  const known = CARD_ISSUER[code.toUpperCase()];
  const name = known ? known[en ? 1 : 0]
    : (!code || /^[0-9A-Z]{2}$/i.test(code)) ? (en ? "Card" : "카드") : code;
  const num = String(card.number || "").trim();
  return num ? `${name} ${num}` : name;
}

/* 한국 시간의 날짜 · 시각 글자. 한국은 일광 절약 시간이 없어 9시간을 더하면 된다. */
const MON_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
function kstPieces(ms){
  const d = new Date(ms + 9 * 3600 * 1000);
  const hm = String(d.getUTCHours()).padStart(2, "0") + ":" + String(d.getUTCMinutes()).padStart(2, "0");
  return { y: d.getUTCFullYear(), m: d.getUTCMonth() + 1, d: d.getUTCDate(), hm };
}
function mailDay(ms, lang){
  const p = kstPieces(ms);
  return lang === "en" ? `${MON_EN[p.m - 1]} ${p.d}, ${p.y}` : `${p.y}년 ${p.m}월 ${p.d}일`;
}
function mailTime(ms, lang){
  const p = kstPieces(ms);
  return lang === "en" ? `${MON_EN[p.m - 1]} ${p.d}, ${p.y} ${p.hm} KST` : `${p.y}년 ${p.m}월 ${p.d}일 ${p.hm}`;
}
function mailWon(n, lang){
  const s = Number(n || 0).toLocaleString("en-US");
  return lang === "en" ? `KRW ${s}` : `${s}원`;
}
const COUNT_WORD = { ko: ["", "한", "두", "세", "네", "다섯", "여섯", "일곱"], en: ["", "one", "two", "three", "four", "five", "six", "seven"] };

/* 본문 조각. 글은 모두 esc 를 거친다 — 이름이나 카드 번호에 꺾쇠가 섞여도 메일이 깨지지 않게. */
function mailRows(rows){
  const tr = rows.filter(Boolean).map(([k, v]) =>
    `<tr><td style="padding:10px 14px 10px 0;border-bottom:1px solid #eceef5;color:#8a8c97;font:600 13px/1.5 ${FONT};white-space:nowrap;vertical-align:top;">${esc(k)}</td>` +
    `<td style="padding:10px 0;border-bottom:1px solid #eceef5;color:#1c1e26;font:400 14px/1.55 ${FONT};">${esc(v)}</td></tr>`).join("");
  return `<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="margin:18px 0 0;border-top:1px solid #eceef5;">${tr}</table>`;
}
function mailH2(t){ return `<h2 style="margin:24px 0 0;font:700 15px/1.45 ${FONT};color:#0d0d12;">${esc(t)}</h2>`; }
function mailP(t){ return `<p style="margin:10px 0 0;font:400 14px/1.65 ${FONT};color:#41434d;">${esc(t)}</p>`; }
function mailList(items, ordered){
  const tag = ordered ? "ol" : "ul";
  return `<${tag} style="margin:10px 0 0;padding:0 0 0 20px;font:400 13px/1.6 ${FONT};color:#41434d;">` +
    items.map((x) => `<li style="margin:0 0 6px;">${esc(x)}</li>`).join("") + `</${tag}>`;
}
function mailLinkP(label, url){
  return `<p style="margin:16px 0 0;font:400 13px/1.6 ${FONT};color:#41434d;">${esc(label)}<a href="${esc(url)}" style="color:#0d69d4;">${esc(url)}</a></p>`;
}

/* 꼬리의 사업자 표시. legal 이면 유사투자자문업자의 법정 표시 두 문장을 붙인다(결제 메일). 빈 상수의 줄은 싣지 않는다. */
function bizHtml(lang, legal){
  const en = lang === "en", i = en ? 1 : 0;
  const lines = [en
    ? `Company ${BIZ_INFO.name[i]} · CEO ${BIZ_INFO.ceo[i]} · Business Reg. No. ${BIZ_INFO.regNo} · ${BIZ_INFO.address[i]} · ${BIZ_INFO.email}`
    : `상호 ${BIZ_INFO.name[i]} · 대표 ${BIZ_INFO.ceo[i]} · 사업자등록번호 ${BIZ_INFO.regNo} · ${BIZ_INFO.address[i]} · ${BIZ_INFO.email}`];
  /* 이름표는 사이트 꼬리(scripts/patch_biz_footer.py 의 SELL)와 같은 말이다 */
  if (MAIL_ORDER_NO) lines.push(en ? `Mail-order Sales Registration No. ${MAIL_ORDER_NO}` : `통신판매업 신고 ${MAIL_ORDER_NO}`);
  if (ADVISORY_NO) lines.push(en ? `Quasi-investment Advisory Business Report ${ADVISORY_NO}` : `유사투자자문업 신고 ${ADVISORY_NO}`);
  if (BIZ_PHONE) lines.push(en ? `Phone ${BIZ_PHONE}` : `대표전화 ${BIZ_PHONE}`);
  if (legal) lines.push(...LEGAL_LINES[en ? "en" : "ko"]);
  return `<p style="margin:12px 0 0;font:400 11px/1.65 ${FONT};color:#a7a9b4;">${lines.map(esc).join("<br>")}</p>`;
}

/* 결제 메일 한 통. kind 와 d(밀리초 시각 · 금액):
     new · renew · revive   amount · paidAt · start · end · card      구독 시작 · 정기결제 · 재시도로 되살아남
     refund                 amount · price · fee · penalty · usedDays · totalDays · why · chargedToday ·
                            requestedAt · endsAt · card · withdrawal(회원 탈퇴 환불)
     fail                   amount · failedAt · card                   이번 달 첫 승인 거절
     end                    endedAt                                     재시도를 모두 실패해 종료 */
function billingMail(kind, lang, d){
  const en = lang === "en";
  const L = en ? "en" : "ko";
  const card = cardLabel(d.card, L);
  const manage = SITE_URL + "/Settings.html?tab=subscription";
  const terms = mailLinkP(en ? "Terms of Service: " : "이용약관: ", SITE_URL + "/Terms.html");
  const cancel = mailH2(en ? "Cancellation" : "해지") + mailP(en
    ? "You can cancel at any time under Subscription in Settings. Once you cancel, you will not be charged from the next billing date, and you keep access until the end of the period you have already paid for."
    : "해지는 설정 화면의 구독 항목에서 언제든지 하실 수 있습니다. 해지하시면 다음 결제일부터 이용료가 청구되지 않으며, 이미 결제하신 이용 기간이 끝날 때까지 이용하실 수 있습니다.");
  const vat = (n) => (en ? `${mailWon(n, L)} (VAT included)` : `${mailWon(n, L)}(부가가치세 포함)`);
  const payRows = () => mailRows([
    [en ? "Product" : "상품", en ? "KOSAI Membership (monthly subscription)" : "KOSAI 멤버십 월 구독"],
    [en ? "Amount paid" : "결제 금액", vat(d.amount)],
    [en ? "Paid at" : "결제 일시", mailTime(d.paidAt, L)],
    [en ? "Billing period" : "이용 기간", en ? `${mailTime(d.start, L)} to ${mailTime(d.end, L)}` : `${mailTime(d.start, L)} ~ ${mailTime(d.end, L)}`],
    [en ? "Next billing date" : "다음 결제일", en
      ? `${mailDay(d.end, L)} (charged automatically on the same day each month until you cancel)`
      : `${mailDay(d.end, L)}(해지 전까지 매월 같은 날 자동 결제)`],
    card ? [en ? "Payment method" : "결제 수단", card] : null,
  ]);
  const n = RETRY_DAYS.length;
  const mail = (subject, heading, intro, body, opt = {}) => ({
    subject,
    html: mailLayout({
      lang: L, heading, intro: esc(intro), body,
      btnText: opt.noButton ? "" : (en ? "Manage subscription" : "구독 관리"),
      link: opt.noButton ? "" : manage,
      outro: en
        ? "This email concerns your payment and contract. It is not a marketing message and is sent regardless of your marketing preferences."
        : "이 메일은 결제와 계약에 관한 안내로, 광고성 정보가 아니며 마케팅 정보 수신 동의와 관계없이 발송됩니다.",
      legal: bizHtml(L, true),
    }),
  });

  if (kind === "new") {
    const N = REFUND_NOTICE[L];
    return mail(
      en ? "[KOSAI] Membership payment confirmed: your contract details" : "[KOSAI] 멤버십 결제 완료 및 계약 내용 안내",
      en ? "Membership payment and contract details" : "멤버십 결제 완료 및 계약 내용 안내",
      en ? "Thank you for subscribing to KOSAI Membership. Below are your payment and contract details. This email is a statement of your contract under the Korean Act on the Consumer Protection in Electronic Commerce, so please keep it for your records."
         : "KOSAI 멤버십을 구독해 주셔서 감사합니다. 결제 내용과 계약 내용을 안내드립니다. 이 메일은 「전자상거래 등에서의 소비자보호에 관한 법률」에 따른 계약 내용 안내이므로 보관하여 주시기 바랍니다.",
      payRows() + cancel + mailH2(en ? "Withdrawal and refunds" : "청약철회와 환불") +
        mailP(N.lead) + mailList(N.steps, true) + mailList(N.notes, false) + terms);
  }
  if (kind === "renew" || kind === "revive") {
    return mail(
      en ? "[KOSAI] Membership renewal payment confirmed" : "[KOSAI] 멤버십 정기결제 완료 안내",
      en ? "Membership renewal payment" : "멤버십 정기결제 완료 안내",
      kind === "revive"
        ? (en ? "The membership fee that was previously declined has now been paid, and your access has resumed. Your billing period is recalculated from this payment date."
              : "승인되지 않았던 이용료가 결제되어 이용이 다시 시작되었습니다. 이용 기간은 이번 결제일부터 다시 계산합니다.")
        : (en ? "Your KOSAI Membership fee has been charged as a recurring payment. Here are the payment details."
              : "KOSAI 멤버십 이용료가 정기결제로 결제되었습니다. 결제 내용을 안내드립니다."),
      payRows() + mailP(en
        ? `If you request a refund within ${REFUND_WINDOW_DAYS} days of the billing date, we refund the amount paid minus the usage charge for the days you have used (the full amount if you have not opened the paid sections).`
        : `결제일부터 ${REFUND_WINDOW_DAYS}일 이내에 환불을 신청하시면 이용하신 날의 이용료만 빼고 환불합니다(유료 영역을 열람하지 않으셨다면 전액).`) +
        cancel + terms);
  }
  if (kind === "refund") {
    const ends = d.withdrawal
      ? (en ? "Ended immediately with the closure of your account" : "회원 탈퇴와 함께 즉시 종료되었습니다")
      : !d.chargedToday
        ? (en ? `Ended immediately (${mailTime(d.endsAt, L)})` : `즉시 종료되었습니다(${mailTime(d.endsAt, L)})`)
        /* 오늘 값을 받은 환불은 오늘 자정(다음 날 0시)에 끝난다 — 날짜는 그 앞날로 적는다 */
        : (en ? `You keep access until 24:00 (midnight) KST on ${mailDay(d.endsAt - 1, L)}`
              : `${mailDay(d.endsAt - 1, L)} 24:00(자정)까지 이용하실 수 있습니다`);
    const rows = mailRows([
      [en ? "Refund amount" : "환불 금액", mailWon(d.amount, L)],
      [en ? "Amount paid" : "결제 금액", mailWon(d.price, L)],
      [en ? "Usage charge for days used" : "이용한 날의 이용료", d.why === "withdraw"
        ? (en ? `${mailWon(0, L)} (full refund, as you had not opened the paid sections since payment)`
              : `${mailWon(0, L)}(결제 후 유료 영역을 열람하지 않으셔서 전액 환불)`)
        : (en ? `${mailWon(d.fee, L)} (${d.usedDays} of ${d.totalDays} days used)`
              : `${mailWon(d.fee, L)}(이용일수 ${d.usedDays}일 / 기간 ${d.totalDays}일)`)],
      d.penalty > 0 ? [en ? "Cancellation fee" : "위약금", en
        ? `${mailWon(d.penalty, L)} (${REFUND_PENALTY_PCT}% of the amount paid)`
        : `${mailWon(d.penalty, L)}(결제금액의 ${REFUND_PENALTY_PCT}%)`] : null,
      [en ? "Requested on" : "신청일", mailDay(d.requestedAt, L)],
      [en ? "Refund method" : "환불 수단", en
        ? `We have cancelled the charge to your card${card ? ` (${card})` : ""}. Depending on your card issuer, it may take a few days to appear on your statement.`
        : `결제하신 카드${card ? `(${card})` : ""}의 결제를 취소하였습니다. 카드사에 따라 취소 내역이 반영되기까지 며칠이 걸릴 수 있습니다.`],
      [en ? "Access ends" : "이용 종료", ends],
    ]);
    return mail(
      en ? "[KOSAI] Your refund has been processed" : "[KOSAI] 환불 처리 안내",
      en ? "Refund processed" : "환불 처리 안내",
      d.withdrawal
        ? (en ? "Following your request to close your account, we have refunded your membership fee. Here are the details. Payment and refund records are kept for five years as required by the Korean Act on the Consumer Protection in Electronic Commerce; your other member information is deleted along with your account."
              : "회원 탈퇴 신청에 따라 멤버십 이용료를 환불하였습니다. 환불 내용을 안내드립니다. 결제와 환불 기록은 「전자상거래 등에서의 소비자보호에 관한 법률」에 따라 5년간 보관하며, 그 밖의 회원 정보는 탈퇴와 함께 삭제합니다.")
        : (en ? "We have processed your membership refund. Here are the details." : "요청하신 멤버십 환불을 처리하였습니다. 환불 내용을 안내드립니다."),
      rows + mailP(en ? "Refunds follow Article 11 (Withdrawal and Refunds) of our Terms of Service."
                      : "환불 기준은 이용약관 제11조(청약철회 및 환불)를 따릅니다.") + terms,
      { noButton: !!d.withdrawal });
  }
  if (kind === "fail") {
    const days = RETRY_DAYS.map((k) => mailDay(d.failedAt + k * 86400000, L));
    return mail(
      en ? "[KOSAI] Your membership payment was declined" : "[KOSAI] 정기결제 승인 실패 안내",
      en ? "Membership payment declined" : "정기결제 승인 실패 안내",
      en ? "The membership fee could not be charged to the card on file, so access to the paid sections has been paused."
         : "등록하신 카드로 멤버십 이용료가 승인되지 않아 유료 영역 이용이 일시 중지되었습니다.",
      mailRows([
        [en ? "Amount due" : "청구 금액", vat(d.amount)],
        [en ? "Declined on" : "승인 거절일", mailDay(d.failedAt, L)],
        [en ? "Retry dates" : "다시 시도하는 날", en
          ? `${days.join("; ")} (${RETRY_DAYS.slice(0, -1).join(", ")} and ${RETRY_DAYS[n - 1]} days after the first decline)`
          : `${days.join(", ")}(최초 승인 거절일부터 ${RETRY_DAYS.map((k) => k + "일").join(", ")}이 되는 날 — 이용약관 제9조)`],
        card ? [en ? "Payment method" : "결제 수단", card] : null,
      ]) +
      mailP(en
        ? "To change your payment method, open Manage subscription below and register a new card. The new card is charged right away, your access resumes, and your billing period is recalculated from that payment date."
        : "결제 수단을 바꾸시려면 아래 '구독 관리'에서 카드를 변경하여 주시기 바랍니다. 새로 등록하신 카드로 바로 결제되어 이용이 다시 시작되며, 이용 기간은 그 결제일부터 다시 계산합니다.") +
      mailP(en
        ? `If a retry succeeds, a new billing period starts that day. If all ${COUNT_WORD.en[n]} retries are declined, your subscription ends and nothing further is charged.`
        : `다시 시도하는 날에 결제가 완료되면 그날부터 새 이용 기간이 시작됩니다. ${COUNT_WORD.ko[n]} 번 모두 승인되지 않으면 구독이 종료되며, 별도로 청구되는 금액은 없습니다.`));
  }
  if (kind === "end") {
    return mail(
      en ? "[KOSAI] Your membership has ended" : "[KOSAI] 멤버십 종료 안내",
      en ? "Membership ended" : "멤버십 종료 안내",
      en ? `All ${COUNT_WORD.en[n]} retries were declined, so your subscription has ended. Nothing further will be charged. To use the membership again, please start a new subscription.`
         : `${COUNT_WORD.ko[n]} 번의 재시도가 모두 승인되지 않아 구독이 종료되었습니다. 추가로 청구되는 금액은 없습니다. 다시 이용하시려면 구독을 새로 신청하여 주시기 바랍니다.`,
      mailRows([[en ? "Ended on" : "종료일", mailDay(d.endedAt, L)]]) +
      mailP(en ? "The card details on file (the billing key and card information) have been deleted now that your subscription has ended."
               : "등록하신 결제 수단 정보(빌링키와 카드 정보)는 구독 종료와 함께 삭제하였습니다."));
  }
  throw new Error("billingMail: 모르는 종류 " + kind);
}

/* 약관 개정 개별 통지 메일(약관 제3조제2항 — 불리하거나 중대한 변경은 적용일 30일 전부터 공지하고 전자우편으로 개별 통지).
   글은 2026-11-24 사장에게 보고한 통지문 그대로다(2026-12-01 이메일이 있는 회원 전원에게 보냈다). 시행일 · 이용료 · 7일 · 10% 는 상수에서
   만든다 — 상수와 글이 어긋나지 않게. 광고가 아니므로 수신거부 줄을 싣지 않고, 맺음말에 그 사실을 적는다(동의 안내 메일과 같은 까닭).
   사업자 표시를 꼬리에 달되 법정 표시 두 문장은 본문 ③ 에 이미 있어 꼬리에 되풀이하지 않는다.

   시행일을 연기했으면(TERMS_NOTICED 에 앞서 알린 판이 있으면) '시행일 연기 안내'로 쓴다(2026-12-24 — 2027-01-01 → 2027-02-01). 앞머리 ·
   연기 사유는 연기 공지(scripts/content/notice-delay.src.html)와 같은 말이고, 주요 내용 ①~④ 와 맺음 세 문단을 그대로 다시 싣는다 —
   12월 1일 통지 뒤에 가입한 회원은 개정 안내를 받지 못했으므로, 이 한 통으로 모든 회원이 개정 내용을 개별 통지로 받는다. 단추는 연기
   공지로 간다. */
function termsNoticeMail(lang){
  const en = lang === "en";
  const L = en ? "en" : "ko";
  const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  const fmt = (v) => { const [y, m, dd] = v.split("-").map(Number); return en ? `${MONTHS[m - 1]} ${dd}, ${y}` : `${y}년 ${m}월 ${dd}일`; };
  const day = fmt(TERMS_VERSION);
  const prev = TERMS_NOTICED.length ? fmt(TERMS_NOTICED[TERMS_NOTICED.length - 1]) : null;
  const posted = fmt(TERMS_POSTED);
  const until = fmt(new Date(Date.parse(TERMS_VERSION + "T00:00:00Z") - 86400000).toISOString().slice(0, 10));
  const price = mailWon(PRICE[PLAN_ID], L);
  const items = en ? [
    `① The earnings analysis, industry analysis, outlook, valuation commentary, bull and bear factors, risk factors, next checkpoints and overall view in our reports will be provided to Membership subscribers (${price} a month, VAT included). The report overview, business structure, earnings trend and sources, as well as our industry analysis and Morning Brief, remain free.`,
    `② Membership is a monthly recurring payment by credit or debit card or bank account auto-debit and can be cancelled at any time. Within ${REFUND_WINDOW_DAYS} days of the billing date, we refund the amount paid minus the usage charge for the days used (the full amount if you have not opened the paid sections); after ${REFUND_WINDOW_DAYS} days, we refund the amount paid minus the usage charge for the days used and ${REFUND_PENALTY_PCT}% of the amount paid.`,
    "③ The paid service will start after our report as a quasi-investment advisory business is accepted. Article 16 of the revised Terms "
      + "states that KOSAI is a quasi-investment advisory business, not a financial investment business entity, and does not provide individual "
      + "investment consultation or manage funds, and that investments may result in loss of principal, which is borne by the investor.",
    "④ Our Privacy Policy adds the processing of the payment information needed for subscription payments and refunds and of records of viewing the paid sections, and the outsourcing of payment processing to an electronic payment service provider.",
  ] : [
    `① 리포트의 실적 분석, 산업 분석, 전망, 밸류에이션 해설, 강세·약세 요인, 리스크 요인, 다음 체크포인트, 종합 의견은 멤버십(월 ${price}, 부가가치세 포함) 회원에게 제공합니다. 리포트의 개요, 사업 구조, 실적 추이, 참고 출처와 업종 분석, 모닝브리핑은 계속 무료로 제공합니다.`,
    `② 멤버십은 신용·체크카드 또는 계좌 자동이체 월 정기결제이며 언제든지 해지할 수 있습니다. 결제일부터 ${REFUND_WINDOW_DAYS}일 이내에는 이용한 날의 이용료만 빼고 환불하며(유료 영역을 열람하지 않으셨다면 전액), ${REFUND_WINDOW_DAYS}일이 지난 뒤에는 이용한 날의 이용료와 결제금액의 ${REFUND_PENALTY_PCT}%를 빼고 환불합니다.`,
    /* 통지는 신고 수리 전에 나간다 — 지금 유사투자자문업자인 것처럼 쓰지 않고, 개정 약관 제16조에 둘 고지로 쓴다(2026-11-25). */
    "③ 유료 서비스는 유사투자자문업 신고가 수리된 뒤에 시작합니다. 개정 약관 제16조에는 KOSAI가 금융투자업자가 아닌 유사투자자문업자로서 "
      + "개별적인 투자상담과 자금운용을 하지 않는다는 사항과, 투자에는 원금 손실이 발생할 수 있으며 그 손실은 투자자에게 귀속된다는 사항을 둡니다.",
    "④ 개인정보 처리방침에 구독 결제와 환불에 필요한 결제 정보, 유료 영역 열람 기록의 처리와 결제대행업체에 대한 결제 처리 위탁을 추가합니다.",
  ];
  const tail = en ? [
    "No existing member will be charged automatically on the effective date. Membership fees are charged only if you subscribe yourself.",
    "If you do not agree to the revised Terms, you may close your account in Settings before the effective date. If you do not express an objection by the effective date, you will be deemed to have agreed to the revised Terms (Article 3 of the current Terms of Service).",
    prev ? "If the effective date is postponed again for reasons such as the timing of the acceptance of our quasi-investment advisory business report, we will notify you again."
         : "If the effective date is postponed for reasons such as the timing of the acceptance of our quasi-investment advisory business report, we will notify you again.",
  ] : [
    "기존 회원께서 시행일에 자동으로 결제되는 금액은 없습니다. 멤버십은 직접 구독을 신청하시는 경우에만 이용료가 청구됩니다.",
    "개정 약관에 동의하지 않으시면 시행일 전까지 설정 화면에서 회원 탈퇴를 하실 수 있습니다. 시행일까지 거부 의사를 표시하지 않으시면 개정 약관에 동의하신 것으로 봅니다(현행 이용약관 제3조).",
    prev ? "유사투자자문업 신고 수리 등 준비 사정으로 시행일을 다시 연기하는 경우에는 다시 안내드립니다."
         : "유사투자자문업 신고 수리 등 준비 사정으로 시행일이 늦어지는 경우 다시 안내드립니다.",
  ];
  const legal = bizHtml(L, false);
  if (prev) {
    return {
      subject: en ? `[KOSAI] Changes to our Terms of Service and Privacy Policy postponed to ${day}`
                  : `[KOSAI] 이용약관 및 개인정보 처리방침 개정 시행일 연기 안내(${day} 시행)`,
      html: mailLayout({
        lang: L,
        heading: en ? "Postponement of the effective date of changes to our Terms of Service and Privacy Policy"
                    : "이용약관 및 개인정보 처리방침 개정 시행일 연기 안내",
        intro: esc(en
          ? `Thank you for using KOSAI. We are writing to let you know that the effective date of the changes to our Terms of Service and Privacy Policy announced on ${posted} has been postponed from ${prev} to ${day}.`
          : `KOSAI를 이용해 주셔서 감사합니다. ${posted}에 공지한 이용약관 및 개인정보 처리방침 개정의 시행일을 ${prev}에서 ${day}로 연기하여 안내드립니다.`),
        body: mailRows(en ? [["Previous effective date", prev], ["New effective date", day]] : [["변경 전 시행일", prev], ["변경 후 시행일", day]]) +
          mailH2(en ? "Reason for the postponement" : "연기 사유") +
          mailP(en ? "The paid service (Membership) will start after our report as a quasi-investment advisory business is accepted. As the acceptance of the report and the preparation of the payment service have not yet been completed, we are postponing the effective date."
                   : "유료 서비스(멤버십)는 유사투자자문업 신고가 수리된 뒤에 시작합니다. 신고 수리와 결제 서비스 준비가 아직 완료되지 않아 시행일을 연기합니다.") +
          mailP(en ? `Until ${until}, the current Terms of Service and Privacy Policy apply, and the Service remains free of charge as it is now.`
                   : `${until}까지는 현행 이용약관과 개인정보 처리방침이 적용되며, 서비스는 지금과 같이 무료로 제공합니다.`) +
          mailH2(en ? "Key changes" : "개정 주요 내용") +
          mailP(en ? `The changes are the same as those announced on ${posted}; only the effective date has changed.`
                   : `개정 내용은 ${posted}에 공지한 내용과 같으며, 시행일만 바뀝니다.`) +
          items.map(mailP).join("") + tail.map(mailP).join(""),
        btnText: en ? "Read the full notice" : "연기 안내 자세히 보기",
        link: SITE_URL + "/Notice-delay.html",
        outro: en
          ? "This is an individual notice of the postponement of changes to our Terms under Article 3 of the Terms of Service, not a commercial advertisement. Contact: hello@kosai.kr"
          : "본 메일은 이용약관 제3조에 따라 회원님께 개별 통지하는 약관 개정 시행일 연기 안내이며, 광고성 정보가 아닙니다. 문의: hello@kosai.kr",
        legal,
      }),
    };
  }
  return {
    subject: en ? `[KOSAI] Changes to our Terms of Service and Privacy Policy (effective ${day})`
                : `[KOSAI] 이용약관 및 개인정보 처리방침 개정 안내(${day} 시행)`,
    html: mailLayout({
      lang: L,
      heading: en ? "Changes to our Terms of Service and Privacy Policy" : "이용약관 및 개인정보 처리방침 개정 안내",
      intro: esc(en
        ? `Thank you for using KOSAI. As we introduce a paid service (Membership) from ${day}, we have revised our Terms of Service and Privacy Policy and are writing to let you know.`
        : `KOSAI를 이용해 주셔서 감사합니다. ${day}부터 유료 서비스(멤버십)를 도입함에 따라 이용약관과 개인정보 처리방침을 개정하여 안내드립니다.`),
      body: mailRows([[en ? "Effective date" : "시행일", day]]) + mailH2(en ? "Key changes" : "주요 내용") +
        items.map(mailP).join("") + tail.map(mailP).join(""),
      btnText: en ? "Read the full changes" : "개정 내용 자세히 보기",
      link: SITE_URL + "/Notice.html",
      outro: en
        ? "This is an individual notice of changes to our Terms under Article 3 of the Terms of Service, not a commercial advertisement. Contact: hello@kosai.kr"
        : "본 메일은 이용약관 제3조에 따라 회원님께 개별 통지하는 약관 개정 안내이며, 광고성 정보가 아닙니다. 문의: hello@kosai.kr",
      legal,
    }),
  };
}

/* ── 수신거부 링크 ───────────────────────────────────────────────
   처리방침 15항은 '설정 페이지에서 언제든 해제할 수 있으며, 발송되는 모든 메일 하단의 수신거부 링크로도 즉시 해제할
   수 있다'고 약속한다. 2026-10-29 점검 때 링크도, 링크를 받아 처리할 곳도 없었다 — 마케팅 수신에 관한 메일은 2년
   재확인 하나이고(첫 발송 2028년), 그 메일의 철회 방법은 로그인해야 열리는 설정 화면과 회신뿐이었다.

   회원마다 무작위 표(unsubToken · 24바이트 · 32자)를 처음 쓸 때 한 번 만들어 users 문서에 둔다. 링크는 계정 인증
   화면(auth-action.html?mode=unsubscribe&u=…&t=…)으로 가고, 그 화면에서 단추를 눌러야 철회된다 — 메일 보안 검사기가
   링크를 미리 열어 보는 것만으로 철회되지 않게. 로그인은 묻지 않는다(수신거부는 쉬워야 한다). 표는 철회밖에 하지
   못하고, 탈퇴하면 문서와 함께 지워진다. */
const UNSUB_RE = /^[A-Za-z0-9_-]{32}$/;
function newUnsubToken(){ return crypto.randomBytes(24).toString("base64url"); }

async function unsubTokenFor(ref, data){
  const have = data && data.unsubToken;
  if (typeof have === "string" && UNSUB_RE.test(have)) return have;
  const t = newUnsubToken();
  await ref.set({ unsubToken: t }, { merge: true });
  return t;
}

function unsubLinkFor(uid, token, lang){
  const u = new URL(ACTION_PAGE);
  u.searchParams.set("mode", "unsubscribe");
  u.searchParams.set("u", uid);
  u.searchParams.set("t", token);
  if (lang === "en") u.searchParams.set("lang", "en");
  return u.toString();
}

function emailOk(e){ return typeof e === "string" && /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(e); }

/* ── 메일 발송 횟수 제한 ─────────────────────────────────────

   sendVerifyEmail 과 sendResetEmail 은 로그인 없이 부를 수 있고 주소를
   본문에 실어 보낸다. 그래야 하는 이유가 있다 — 비밀번호를 잊은 사람은
   로그인할 수 없고, 인증을 못 끝낸 사람은 로그아웃된 상태다.

   그런데 횟수를 안 세고 있었다. 남의 주소를 넣어 되풀이 부르면 그 사람
   메일함으로 계속 나가고, 발송 요금도 우리가 문다.

   ■ 창을 둘로 나눈 이유

     1시간에 5통    몰아치기를 막는다
     하루에 20통    총량을 막는다

   하나로는 둘 다 못 막는다. '하루 20통' 만 두면 5분 만에 20통이 몰아칠
   수 있고, '1시간 5통' 만 두면 하루 120통이 된다.

   ■ 갇히지 않게 만든 것

   이 기능에서 제일 나쁜 결과는 비밀번호를 잊은 사람이 메일을 못 받는
   것이다. 계정을 되찾을 길이 그것뿐이기 때문이다. 그래서 셋을 뒀다.

     · 넉넉하게 잡았다. 안 와서 다시 눌러 보는 것은 보통 두세 번이다.
     · 걸리면 언제 다시 되는지 알려 준다. 막연히 '나중에' 라고 하면
       사람은 계속 누른다.
     · 셈에 실패하면(파이어스토어 장애 등) 막지 않고 보낸다. 통신이
       잠깐 끊겼다고 계정 복구를 막는 것보다, 그 사이 몇 통 더 나가는
       편이 낫다. 이 사이트가 애매할 때 기우는 방향이다.

   ■ 세는 자리를 나눈 이유

   kind 를 열쇠말에 넣어 인증 메일과 재설정 메일을 따로 센다. 가입하다
   인증 메일을 몇 번 받은 사람이 나중에 비밀번호를 잊었을 때 그것 때문에
   막히면 안 된다.

   주소는 그대로 두지 않고 해시로 바꿔 문서 이름에 쓴다. 문서 이름은
   내용보다 새기 쉬운 자리라(색인·로그) 회원 주소를 늘어놓지 않는다. */
const crypto = require("crypto");
const MAIL_LIMITS = [
  { key: "h", ms: 60 * 60 * 1000, max: 5 },        // 1시간에 5통
  { key: "d", ms: 24 * 60 * 60 * 1000, max: 20 },  // 하루에 20통
];
/* 문의·피드백 폼 전체 합계 한도.

   submitForm 은 로그인 없이 부를 수 있고, 부를 때마다 메일이 한 통 나간다.
   한도가 없으면 스크립트 하나로 수천 통을 보낼 수 있다. 받는 사람은
   우리지만, 발송 계정이 인증·재설정 메일과 같아서 그 한도까지 태우면
   회원이 비밀번호를 못 되찾는다 — 그게 진짜 피해다.

   한 IP 는 MAIL_LIMITS(1시간 5·하루 20)로 세고, 그 위에 전체 합계를 따로
   센다. IP 는 헤더로 흉내 낼 수 있어도 합계는 못 넘는다. 사람이 보내는
   문의는 하루 몇 통이라 이 값에 닿을 일이 없다. */
const FORM_LIMITS = [
  { key: "h", ms: 60 * 60 * 1000, max: 30 },        // 전체 1시간에 30통
  { key: "d", ms: 24 * 60 * 60 * 1000, max: 150 },  // 전체 하루에 150통
];

async function mailQuotaTake(db, kind, email) {
  const id = kind + "_" +
    crypto.createHash("sha256").update(String(email)).digest("hex").slice(0, 40);
  const ref = db.collection("mailQuota").doc(id);
  try {
    return await db.runTransaction(async (tx) => {
      const cur = (await tx.get(ref)).data() || {};
      const now = Date.now();
      const next = {};
      let waitMs = 0;
      // 폼 전체 합계(form_all)만 다른 창을 쓴다. 나머지는 주소·IP 하나의 한도다.
      const limits = kind === "form_all" ? FORM_LIMITS : MAIL_LIMITS;
      for (const L of limits) {
        const w = cur[L.key] || {};
        const at = typeof w.at === "number" ? w.at : 0;
        const n = typeof w.n === "number" ? w.n : 0;
        if (now - at >= L.ms) {           // 창이 지났다 — 처음부터 다시 센다
          next[L.key] = { n: 1, at: now };
          continue;
        }
        if (n >= L.max) waitMs = Math.max(waitMs, at + L.ms - now);
        next[L.key] = { n: n + 1, at };
      }
      if (waitMs > 0) return { ok: false, waitMs };
      tx.set(ref, next, { merge: true });
      return { ok: true };
    });
  } catch (e) {
    // 셈을 못 한 것이 계정 복구를 막을 이유는 아니다.
    console.error("[mailQuota] 셈에 실패 — 막지 않고 보낸다:", e && e.message);
    return { ok: true };
  }
}

/* 걸렸을 때 사람에게 하는 말. 언제 다시 되는지 알려 준다.

   막연히 '나중에' 라고 하면 사람은 계속 누른다. 그러면 갇힌 느낌만 주고
   횟수는 어차피 안 늘어난다.

   두 함수가 이미 lang 을 받고 있으므로 여기서 언어를 갈라 만든다. 서버
   문장을 화면이 그대로 보여 주는데, 한국어만 돌려주면 영어 화면에 한국어가
   뜬다 — 이 사이트에서 여러 번 겪은 자리다. */
function mailQuotaMessage(waitMs, lang) {
  const min = Math.max(1, Math.ceil(waitMs / 60000));
  const hr = Math.ceil(min / 60);
  if (lang === "en") {
    const when = min >= 60 ? `about ${hr} hour${hr > 1 ? "s" : ""}` : `about ${min} minute${min > 1 ? "s" : ""}`;
    return `Too many email requests. Please try again in ${when}.`;
  }
  const when = min >= 60 ? `약 ${hr}시간` : `약 ${min}분`;
  return `메일을 너무 자주 요청하셨습니다. ${when} 뒤에 다시 시도하여 주시기 바랍니다.`;
}

// 이메일 인증 메일 — 가입 직후/재발송. 이메일 열거·스팸 방지를 위해
// 사용자가 없거나 이미 인증된 경우엔 조용히 성공 처리(메일 미발송).
exports.sendVerifyEmail = onCall(
  { region: REGION, maxInstances: CAP_PUBLIC, cors: true, secrets: [RESEND_API_KEY] },
  async (req) => {
    const email = ((req.data && req.data.email) || (req.auth && req.auth.token && req.auth.token.email) || "").trim().toLowerCase();
    const lang = (req.data && req.data.lang) === "en" ? "en" : "ko";
    if(!emailOk(email)) throw new HttpsError("invalid-argument", "유효한 이메일이 필요합니다.");
    let user;
    try{ user = await admin.auth().getUserByEmail(email); }
    catch(e){ return { ok: true }; }            // 없는 사용자 → 열거 방지
    if(user.emailVerified) return { ok: true };  // 이미 인증됨 → 미발송
    /* 횟수는 실제로 보낼 사람에게만 센다.
       없는 주소·이미 인증된 주소는 위에서 이미 돌아갔으므로 여기까지 오지
       않는다 — 아무 주소나 넣어 세는 문서를 만들어 두는 일이 없다. */
    const q = await mailQuotaTake(admin.firestore(), "verify", email);
    if(!q.ok) throw new HttpsError("resource-exhausted", mailQuotaMessage(q.waitMs, lang), { waitMs: q.waitMs });
    const link = customActionLink(await admin.auth().generateEmailVerificationLink(email, ACTION_SETTINGS), lang);
    const mail = verifyMail(user.displayName, link, lang);
    const resend = new Resend(RESEND_API_KEY.value());
    const { error } = await resend.emails.send({ from: MAIL_FROM, to: email, subject: mail.subject, html: mail.html });
    if(error){ console.error("[sendVerifyEmail] resend:", error); throw new HttpsError("internal", "메일 발송에 실패했습니다."); }
    return { ok: true };
  }
);

/* 비밀번호 재설정 메일 — 비로그인 상태에서 호출(로그인 화면의 '비밀번호를 잊으셨나요?').

   가입 여부를 먼저 본다(2026-10-04). 가입되지 않은 이메일로 누르면 '처리 중 오류가 발생했습니다.
   (functions/internal)' 가 떴다(사장 실사이트). 이 프로젝트는 파이어베이스의 '이메일 열거 방지'가
   켜져 있어, 없는 주소로 링크를 만들면 email-not-found 가 아니라 링크 없는 성공이 돌아오고 관리자
   SDK 가 그것을 internal-error('Unable to create the email action link')로 던진다. 형식이 틀린 주소
   ('a@!b.com')는 invalid-email 이다. 둘 다 아래 'internal' 로 떨어졌다 — 없는 주소는 조용히
   돌려보낸다던 원래 뜻과 달리 늘 오류였다.

   돌려주는 것 — 화면이 이것으로 문구를 고른다(옛 화면은 값을 보지 않고 '보냈다'고 안내한다).
     { sent: true }                                    보냈다
     { sent: false, reason: "unregistered" }           가입되지 않은 이메일
     { sent: false, reason: "no-password", method }    비밀번호 없이 카카오 · 네이버 · 구글로 가입한 계정 — 재설정할
                                                       비밀번호가 없어 메일 대신 가입 방법을 알린다(로그인 화면의
                                                       '네이버 계정으로 가입된 이메일입니다' 와 같은 판정 · 같은 문구)
     invalid-argument                                  형식이 틀린 주소
   가입 여부와 가입 방법을 알려 주는 것은 signinHint 가 이미 하는 일이라 여기서 새로 새는 것은 없다. */
exports.sendResetEmail = onCall(
  { region: REGION, maxInstances: CAP_PUBLIC, cors: true, secrets: [RESEND_API_KEY] },
  async (req) => {
    const email = ((req.data && req.data.email) || "").trim().toLowerCase();
    const lang = (req.data && req.data.lang) === "en" ? "en" : "ko";
    if(!emailOk(email)) throw new HttpsError("invalid-argument", "유효한 이메일이 필요합니다.");
    let user;
    try{ user = await admin.auth().getUserByEmail(email); }
    catch(e){
      if(e && e.code === "auth/invalid-email") throw new HttpsError("invalid-argument", "유효한 이메일이 필요합니다.");
      if(!e || e.code !== "auth/user-not-found"){
        console.error("[sendResetEmail] lookup:", e);
        throw new HttpsError("internal", "요청 처리에 실패했습니다.");
      }
      /* 이메일을 심기 전에 만들어진 옛 카카오 · 네이버 계정은 Auth 에 주소가 없고 users/{uid}.email 에만 있다
         (signinHint ②). 그 사람에게 '가입되지 않은 이메일'이라고 하면 틀린 말이다. 조회가 실패하면 모르는
         것이므로 미가입이라고 하지 않는다. */
      let other;
      try{ other = await findOtherAccountByEmail(admin.firestore(), email, null); }
      catch(e2){
        console.error("[sendResetEmail] users:", e2);
        throw new HttpsError("internal", "요청 처리에 실패했습니다.");
      }
      const m = other && other.method;
      if(m === "kakao" || m === "naver" || m === "google") return { ok: true, sent: false, reason: "no-password", method: m };
      return { ok: true, sent: false, reason: "unregistered" };
    }
    const method = noPasswordMethod(user);
    if(method) return { ok: true, sent: false, reason: "no-password", method };
    let link;
    /* 링크를 먼저 만든다. 이것만으로는 메일이 나가지 않으므로, 실제로 보낼 사람만 센다. */
    try{ link = customActionLink(await admin.auth().generatePasswordResetLink(email, ACTION_SETTINGS), lang); }
    catch(e){
      if(e.code === "auth/user-not-found" || e.code === "auth/email-not-found") return { ok: true, sent: false, reason: "unregistered" };
      console.error("[sendResetEmail] link:", e);
      throw new HttpsError("internal", "요청 처리에 실패했습니다.");
    }
    const q = await mailQuotaTake(admin.firestore(), "reset", email);
    if(!q.ok) throw new HttpsError("resource-exhausted", mailQuotaMessage(q.waitMs, lang), { waitMs: q.waitMs });
    const mail = resetMail(link, lang);
    const resend = new Resend(RESEND_API_KEY.value());
    const { error } = await resend.emails.send({ from: MAIL_FROM, to: email, subject: mail.subject, html: mail.html });
    if(error){ console.error("[sendResetEmail] resend:", error); throw new HttpsError("internal", "메일 발송에 실패했습니다."); }
    return { ok: true, sent: true };
  }
);

/* ============================================================
   문의·피드백 폼 → hello@kosai.kr 로 이메일 전송
   ------------------------------------------------------------
   공개(비로그인) 호출. 봇 방지: 허니팟(hp) + 길이 제한.
   답장하면 보낸 사람에게 회신되도록 replyTo 설정.
   ============================================================ */
const FORM_TO = "hello@kosai.kr";

exports.submitForm = onCall(
  { region: REGION, maxInstances: CAP_PUBLIC, cors: true, secrets: [RESEND_API_KEY] },
  async (req) => {
    const d = req.data || {};
    if (d.hp) return { ok: true };                       // 허니팟에 값 → 봇, 조용히 성공
    const kind = d.kind === "feedback" ? "feedback" : "contact";
    const message = String(d.message || "").trim().slice(0, 5000);
    if (message.length < 2) throw new HttpsError("invalid-argument", "내용을 입력하여 주시기 바랍니다.");
    const name = String(d.name || "").trim().slice(0, 80);
    const email = String(d.email || "").trim().slice(0, 120);
    const category = String(d.category || "").trim().slice(0, 40);
    const rating = String(d.rating || "").trim().slice(0, 24);
    const page = String(d.page || "").trim().slice(0, 200);

    const isFb = kind === "feedback";
    const label = isFb ? "피드백" : "문의";
    const who = name || (emailOk(email) ? email : "익명");
    const subject = `[${label}]${category ? " " + category : ""}${isFb && rating ? " · " + rating : ""} — ${who}`;

    const rows = [];
    if (!isFb && name) rows.push(["이름", name]);
    if (email) rows.push(["이메일", email]);
    if (category) rows.push([isFb ? "유형" : "문의 유형", category]);
    if (isFb && rating) rows.push(["만족도", rating]);
    if (page) rows.push(["페이지", page]);
    const rowsHtml = rows.map(([k, v]) =>
      `<tr><td style="padding:5px 14px 5px 0;color:#8a8c97;font:600 13px ${FONT};white-space:nowrap;vertical-align:top">${esc(k)}</td><td style="padding:5px 0;color:#1c1e26;font:400 14px ${FONT}">${esc(v)}</td></tr>`
    ).join("");

    const html = `<!doctype html><html lang="ko"><body style="margin:0;background:#f2f3fa;padding:28px 12px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr><td align="center">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;background:#fff;border-radius:14px;border:1px solid #e7e9f2">
    <tr><td style="padding:24px 28px 0"><div style="font:700 12px ${FONT};letter-spacing:.08em;color:#0d69d4">KOSAI · 새 ${esc(label)}</div></td></tr>
    <tr><td style="padding:14px 28px 0"><table role="presentation" cellpadding="0" cellspacing="0">${rowsHtml}</table></td></tr>
    <tr><td style="padding:16px 28px 0"><div style="border-top:1px solid #eceef5;padding-top:14px;color:#1c1e26;font:400 15px/1.65 ${FONT};white-space:pre-wrap">${esc(message)}</div></td></tr>
    <tr><td style="padding:18px 28px 24px"><div style="color:#a7a9b4;font:400 12px ${FONT}">${emailOk(email) ? "이 메일에 그대로 답장하면 보낸 사람에게 회신됩니다." : "보낸 사람이 이메일을 남기지 않았습니다."}</div></td></tr>
  </table>
</td></tr></table></body></html>`;

    /* 남용 한도 — 허니팟에 안 걸린 요청만 여기까지 온다.
       IP 는 logConsent 와 같은 자리에서 읽는다(x-forwarded-for 첫 값). 그
       값은 부르는 쪽이 꾸밀 수 있으므로 전체 합계(form_all)를 같이 센다.
       셈에 실패하면 mailQuotaTake 가 막지 않고 통과시킨다 — 폼이 안 되는
       것보다 몇 통 더 나가는 편이 낫다. */
    const rq = req.rawRequest || {};
    const ip = String(((rq.headers || {})["x-forwarded-for"]) || rq.ip || "")
      .split(",")[0].trim().slice(0, 45);
    const qdb = admin.firestore();
    const q1 = ip ? await mailQuotaTake(qdb, "form", ip) : { ok: true };
    const q2 = q1.ok ? await mailQuotaTake(qdb, "form_all", "all") : q1;
    if (!q1.ok || !q2.ok) {
      const waitMs = Math.max(q1.waitMs || 0, q2.waitMs || 0);
      console.warn(`[submitForm] 한도 초과 ip=${ip || "?"} wait=${waitMs}`);
      throw new HttpsError("resource-exhausted", mailQuotaMessage(waitMs, d.lang), { waitMs });
    }

    const resend = new Resend(RESEND_API_KEY.value());
    const opts = { from: MAIL_FROM, to: FORM_TO, subject, html };
    if (emailOk(email)) opts.replyTo = email;
    const { error } = await resend.emails.send(opts);
    if (error) { console.error("[submitForm] resend:", error); throw new HttpsError("internal", "전송에 실패했습니다."); }
    return { ok: true };
  }
);

/* ============================================================
   유료 리포트 전달 — getReport
   ------------------------------------------------------------
   무료 구간은 정적 파일(data/reports_v2/{ticker}.json)로 공개되고,
   유료 구간은 Firestore(reports_paid/{ticker})에만 두어 이 함수를 통해서만
   나간다. 구독이 확인된 사용자에게만 응답한다. 결제를 켜기 전(KOSAI_PAYMENTS 꺼짐 —
   지금)에는 로그인한 회원에게 무료로 준다(2026-12-03 리포트 열람 방법 변경 · 아래 !PAYMENTS_LIVE).
   공개 파일(data/reports_v2)에는 그 구간이 없다 — 봉인본(data/reports_v2_sealed)에서
   scripts/report_store.py publish 가 이 문서들을 올린다.

   전제(파이프라인이 만들어 줌):
     reports_paid/{ticker}   — 유료 섹션(earnings·bull·bear·verdict 등)
     subscriptions/{uid}     — { status, plan, currentPeriodEnd }
                               status: active | canceled | expired
                               plan  : member (요금제는 하나다 — 옛 basic · pro 도 member 로 읽는다)

   열람 종목 수에는 한도가 없다(2026-11-24 사장 "요금제는 1개 14900원. 열람은 무제한").
   하루 열람 한도(BASIC 5종목 · PRO 15종목)를 없앴다.

   대신 약관 제9조③의 단서 — '짧은 시간에 비정상적으로 많은 열람이 발생한 계정의
   열람을 일시적으로 제한할 수 있다' — 를 자동 수집 제한으로 건다. 사람이 읽는
   속도로는 닿지 않는 선이다.
     · 최근 60분 안에 새로 연 서로 다른 종목이 60개에 이르면 61번째 새 종목부터 거절한다.
     · 오늘 이미 연 종목을 다시 여는 것은 언제나 허용한다(새로고침 · 다른 기기 · 뒤로 가기).
     · 60분이 지나 창에서 빠지면 다시 열 수 있다.
     · 창은 하루 문서 안에서 센다. 한국 시간 자정에 새 문서가 시작되면 창도 비어서
       시작한다. 자정 앞뒤의 두 문서를 엮지 않는 것은 시연(staging/demo-backend.js)과
       같은 식을 쓰려는 것이다 — 화면의 안내와 실제 제한이 달라지면 안 된다.
   두 값(BURST_WINDOW_MIN · BURST_MAX)은 시연과 같아야 한다.
   ============================================================ */
const BURST_WINDOW_MIN = 60;   // 분 — 이 시간 안에 새로 연 종목을 센다
const BURST_MAX = 60;          // 그 창 안에서 새로 열 수 있는 서로 다른 종목 수

/* 환불이 끝난 구독인가.

   이용일수를 뺀 환불은 오늘 값을 받으므로 그 구독이 자정까지 subActive 다.
   그 사이에 해지·환불을 또 누를 수 있는데, 두 번째 환불은 이미 취소한 결제
   건을 다시 취소하려 든다. 끝난 구독에는 아무것도 하지 않는다. */
function refundedAlready(sub) { return !!(sub && sub.refundedAt); }

function subActive(sub) {
  if (!sub || sub.status !== "active") return false;
  const end = sub.currentPeriodEnd;
  if (!end) return false;
  const ms = typeof end.toMillis === "function" ? end.toMillis()
           : typeof end === "number" ? end : Date.parse(end);
  return Number.isFinite(ms) && ms > Date.now();
}

// 한국 시간 기준 날짜. UTC로 끊으면 하루 문서가 오전 9시(장 시작)에 바뀐다.
function kstDay(ms = Date.now()) {
  return new Date(ms + 9 * 3600 * 1000).toISOString().slice(0, 10);
}

/* 열람 한 건을 남기고, 자동 수집 제한에 걸리는지 본다. 열 수 있으면 ok: true.

   기록은 하루에 한 문서다(report_reads/{uid}_{날짜}). 한도가 없어진 뒤에도
   남긴다 — 환불의 '이번 이용 기간에 열었는가'(viewedSince)와 회원 탈퇴 정리가
   이 기록을 본다.
     tickers   오늘 연 종목(처음 연 순서). 같은 종목을 다시 열면 늘지 않는다.
     openedAt  그 종목들을 처음 연 시각. 자동 수집 제한은 최근 60분 안의 것만 센다.
     lastAt    마지막으로 연 시각(다시 연 것도 넣는다). 결제한 날의 문서는 이 시각이
               결제 시각 뒤인지로 '이번 기간에 열었는가'를 가른다. 다시 연 것을
               안 남기면, 환불하고 같은 날 다시 결제한 사람이 아침에 본 종목을 다시
               열어도 '이번 기간에는 안 열었다'가 되어 전액 환불이 열린다.

   같은 종목을 다시 여는 것은 제한에 세지 않는다. 새로고침·뒤로 가기·다른 기기에서
   다시 보기까지 한 건씩 세면, 사람이 읽는 속도로도 제한에 닿는다. 그래서 횟수가
   아니라 '새로 연 종목'을 센다.

   한 트랜잭션 안에서 읽고 쓴다. 두 창에서 동시에 열어도 창 안의 개수가 어긋나지
   않는다. */
async function recordRead(db, uid, ticker) {
  const now = Date.now();
  const day = kstDay(now);
  const ref = db.doc(`report_reads/${uid}_${day}`);
  return db.runTransaction(async (tx) => {
    const snap = await tx.get(ref);
    const d = (snap.exists && snap.data()) || {};
    const seen = Array.isArray(d.tickers) ? d.tickers : [];
    const opened = Array.isArray(d.openedAt) ? d.openedAt : [];
    const stamp = { lastAt: now, updatedAt: admin.firestore.FieldValue.serverTimestamp() };
    if (seen.includes(ticker)) {
      tx.set(ref, stamp, { merge: true });   // 오늘 이미 연 종목 — 연 시각만 남긴다
      return { ok: true, used: seen.length };
    }
    const win = BURST_WINDOW_MIN * 60 * 1000;
    const recent = opened.filter((t) => typeof t === "number" && t > now - win).sort((a, b) => a - b);
    if (recent.length >= BURST_MAX) {
      /* 창에서 하나가 빠지면 다시 열린다. 그때까지 남은 시간을 함께 준다 —
         화면이 '언제 다시' 를 말하고 싶을 때 쓴다. */
      const waitMs = recent[recent.length - BURST_MAX] + win - now;
      return { ok: false, used: seen.length, waitMs: Math.max(0, waitMs) };
    }
    tx.set(ref, {
      uid, day,
      tickers: [...seen, ticker],
      openedAt: [...opened, now],
      count: seen.length + 1,
      ...stamp,
    }, { merge: true });
    return { ok: true, used: seen.length + 1 };
  });
}

/* 잠긴 구간의 칸 — scripts/report_store.py 의 GATED_KEYS 와 같아야 한다(functions/tests/free-report.test ⑥ 이 견준다).
   reports_paid/{종목} 문서에는 이 칸들과 hash(봉인한 글의 지문) · 올린 시각이 있다. 화면에는 이 칸들만 내준다. */
const GATED_KEYS = ["earnings", "industry", "outlook", "valuation_comment",
                    "bull", "bear", "risks", "checkpoints", "verdict"];

/* 서버 사본 문서 → 화면에 줄 잠긴 칸. scripts/report_store.py publish 는 잠긴 칸을 JSON 한 덩어리(body)로 올린다 — 칸마다 나눠
   올리면 파이어스토어가 글마다 색인을 만들고, 배열 안의 배열 같은 꼴을 받지 못한다. 칸을 바로 둔 옛 꼴(시험 · 손으로 넣은 문서)도 읽는다.
   잠긴 칸 밖의 것(종목 · 지문 · 올린 시각)은 주지 않는다. */
function paidOf(d) {
  let src = d || {};
  if (typeof src.body === "string") {
    try { src = JSON.parse(src.body) || {}; } catch (e) { src = {}; }
  }
  const paid = {};
  for (const k of GATED_KEYS) if (src[k] !== undefined && src[k] !== null) paid[k] = src[k];
  return paid;
}

/* 결제 전 무료 회원의 자동 수집 제한 — 열람 기록을 남기지 않으므로(지금 처리방침에 없는 기록이다) 함수 인스턴스의
   기억으로만 센다. 같은 회원이 최근 60분 안에 새로 연 서로 다른 종목이 60개에 이르면 61번째 새 종목부터 거절하고, 창 안에서
   이미 연 종목은 다시 열린다(유료의 recordRead 와 같은 선 — 사람이 읽는 속도로는 닿지 않는다). 인스턴스가 여럿이면 따로
   세고(최대 CAP_PUBLIC) 새로 뜨면 비어서 시작한다 — 막는 것이 아니라 늦추는 장치다. */
const FREE_OPENS = new Map();   // 회원 번호 → [[종목, 처음 연 시각], …] (최근 60분)
const FREE_OPENS_MAX = 5000;    // 기억하는 회원 수 — 넘으면 오래 안 온 회원부터 비운다
function freeBurstOk(uid, ticker, now = Date.now()) {
  const win = BURST_WINDOW_MIN * 60 * 1000;
  const list = (FREE_OPENS.get(uid) || []).filter((x) => x[1] > now - win);
  FREE_OPENS.delete(uid);       // 다시 넣어 맨 뒤(최근)로 — Map 은 넣은 순서를 지킨다
  let ok = true;
  if (!list.some((x) => x[0] === ticker)) {
    if (list.length >= BURST_MAX) ok = false;
    else list.push([ticker, now]);
  }
  if (list.length) FREE_OPENS.set(uid, list);
  while (FREE_OPENS.size > FREE_OPENS_MAX) FREE_OPENS.delete(FREE_OPENS.keys().next().value);
  return ok;
}

/* 자동 수집 제한 안내. 화면이 언어를 보내면(lang) 그 말로 준다 — 메일 횟수 제한
   (mailQuotaMessage)과 같은 방식이다. */
function burstMessage(lang) {
  return lang === "en"
    ? "You opened too many reports in a short time, so viewing is paused for a while. Please try again shortly."
    : "짧은 시간에 리포트를 너무 많이 열어 열람이 잠시 제한되었습니다. 잠시 후 다시 이용하여 주시기 바랍니다.";
}

/* 오늘 연 종목 수. report_reads 는 클라이언트가 읽지 못하게 막아 뒀으므로
   (firestore.rules) 서버가 준다.

   그냥 오늘 본 종목 수다. 구독별로 따로 세지 않는다 — 구독 기간이 겹치지
   않게(confirmBilling 이 이전 구독이 끝나는 시점부터 시작한다) 만들어 두었기
   때문에, 어느 하루의 열람은 언제나 한 구독에만 속한다. */
async function usageOf(db, uid) {
  const snap = await db.doc(`report_reads/${uid}_${kstDay()}`).get();
  return ((snap.exists && snap.data().tickers) || []).length;
}

exports.getReport = onCall(
  { region: REGION, maxInstances: CAP_PUBLIC, cors: true },
  async (req) => {
    const ticker = String((req.data && req.data.ticker) || "").trim().toUpperCase();
    if (!/^[0-9A-Z]{6}$/.test(ticker)) {
      throw new HttpsError("invalid-argument", "종목코드가 올바르지 않습니다.");
    }
    const uid = req.auth && req.auth.uid;
    if (!uid) throw new HttpsError("unauthenticated", "로그인이 필요합니다.");
    const lang = (req.data && req.data.lang) === "en" ? "en" : "ko";

    const db = admin.firestore();

    /* 결제를 켜기 전(지금) — 리포트 열람 방법 변경(2026-12-03 시행): 실적 분석 ~ 종합 의견은 로그인한 회원에게
       무료로 준다(CLAUDE.md '리포트 열람 방법 변경' · '회원 전용 구간을 공개 파일에서 뺐다'). 글은 공개 파일에 없고
       여기서만 나간다. 화면(실사이트 종목 페이지)이 로그인 회원으로 보는 것과 같은 기준이다 — 비밀번호 계정은 메일을
       인증해야 로그인이 끝나므로(auth_staging · auth-guard verified) 인증 전 토큰은 받지 않는다.
       열람 기록(report_reads)은 남기지 않는다 — 지금 처리방침에 없는 기록이다(유료판 처리방침에서 처음 적는다).
       자동 수집 제한은 이 인스턴스의 기억으로만 센다(freeBurstOk). */
    if (!PAYMENTS_LIVE) {
      const tok = req.auth.token || {};
      const prov = tok.firebase && tok.firebase.sign_in_provider;
      if (prov === "password" && tok.email_verified !== true) {
        throw new HttpsError("unauthenticated", "이메일 인증 후 이용하실 수 있습니다.");
      }
      // 리포트가 없으면 세지 않는다 — 없는 종목을 눌러 제한의 한 칸을 쓰면 안 된다(유료와 같다).
      const fsnap = await db.doc(`reports_paid/${ticker}`).get();
      if (!fsnap.exists) throw new HttpsError("not-found", "리포트를 찾을 수 없습니다.");
      if (!freeBurstOk(uid, ticker)) {
        console.warn(`[getReport] 자동 수집 제한(무료 회원 · ${BURST_WINDOW_MIN}분 ${BURST_MAX}종목)`);
        throw new HttpsError("resource-exhausted", burstMessage(lang));
      }
      const d = fsnap.data() || {};
      return { ticker, paid: paidOf(d), hash: typeof d.hash === "string" ? d.hash : null };
    }

    const subSnap = await db.doc(`subscriptions/${uid}`).get();
    const sub = subSnap.exists ? subSnap.data() : null;
    if (!subActive(sub)) {
      // 결제/체험이 없거나 만료 — 프런트는 이 코드를 받아 잠금 UI를 띄운다.
      throw new HttpsError("permission-denied", "멤버십이 필요합니다.");
    }

    /* 요금제는 하나라 이용 중인 구독이면 모두 같은 권리다. 옛 요금제 값(basic · pro)이
       남은 구독도 막지 않는다 — 전에는 한도를 요금제 값으로 찾았기 때문에, 모르는
       값이면 돈을 낸 사람을 '요금제를 확인할 수 없다' 로 막았다. */
    const plan = planOf(sub.plan) || PLAN_ID;

    // 리포트가 없으면 기록하지 않는다 — 없는 종목을 눌러 제한의 한 칸을 쓰면 안 된다.
    const snap = await db.doc(`reports_paid/${ticker}`).get();
    if (!snap.exists) throw new HttpsError("not-found", "리포트를 찾을 수 없습니다.");

    const use = await recordRead(db, uid, ticker);
    if (!use.ok) {
      console.warn(`[getReport] 자동 수집 제한(${BURST_WINDOW_MIN}분 ${BURST_MAX}종목) uid=${uid}`);
      throw new HttpsError("resource-exhausted", burstMessage(lang), { waitMs: use.waitMs });
    }

    return { ticker, paid: paidOf(snap.data() || {}), plan, used: use.used };
  }
);

/* ── 회원 탈퇴 ────────────────────────────────────────────────
   ⚠️ 이 함수 없이 클라이언트에서 deleteUser() 만 부르면, 계정은 사라지는데
      subscriptions/{uid} 는 status:active·billingKey 그대로 남는다. 매일 도는
      renewSubscriptions 가 그 문서를 집어 다음 달에도, 그 다음 달에도 카드를
      긁는다. 당사자는 로그인할 수도, 해지할 수도 없다. 돈만 빠져나간다.
      그래서 탈퇴는 반드시 서버가 처리한다 — 구독을 먼저 닫고 계정을 지운다.

   탈퇴 시 환불도 여기서 처리한다. 자세한 건 아래 주석 참고.

   남기는 것과 지우는 것
     · payments/{uid}/items  남긴다. 전자상거래법상 대금결제 기록은 5년 보존
       의무가 있다(개인정보 파기 원칙의 법정 예외).
     · subscriptions/{uid}   문서는 남기되 결제에 쓰이는 값(billingKey·
       customerKey·카드)을 지우고 status 를 'deleted' 로 바꾼다. 다시 긁힐
       여지를 없애는 게 목적이다.
     · watchlists/{uid}, report_reads  지운다. 보관할 이유가 없다.
     · billingMails(결제 메일 발송 기록)  남긴다. 계약 내용을 안내했다는 기록이라
       결제 기록과 같이 둔다(회원 번호 · 종류 · 시각만 있고 주소는 없다).
     · termsNotices(약관 개정 통지 발송 기록)  지운다.
   ─────────────────────────────────────────────────────────── */
/* ── 가입 동의 기록 ──────────────────────────────────────────────
   동의는 나중에 "언제 무엇에 동의했는가" 를 답해야 하는 기록이다. 그런데
   지금까지는 클라이언트가 users/{uid} 에 직접 썼다. 브라우저 콘솔을 열 수
   있는 사람은 누구나 age14 나 agreedAt 을 고칠 수 있었다는 뜻이다. 본인이
   고칠 수 있는 기록은 증거가 아니다.

   그래서 값을 서버가 정한다. 클라이언트가 보내는 것은 선택 항목인 마케팅
   수신 여부 하나뿐이고, 판 번호·필수 항목·시각은 여기서 박는다. 필수
   항목은 거부하면 가입 자체가 성립하지 않으므로 언제나 true 다.

   이미 동의 기록이 있으면 건드리지 않는다. 로그인할 때마다 덮어쓰면 처음
   동의한 시각이 사라진다 — 그 시각이 이 기록의 핵심이다. */
const SIGNUP_METHODS = ["email", "google", "kakao", "naver"];



/* ── 동의 이력 (consentEvents) ────────────────────────────────────
   users/{uid}.consents 는 '지금 상태' 다. 그것만으로는 답하지 못하는
   질문이 있다 — "언제 동의했고 언제 철회했는가".

   실제로 setMarketingConsent 가 marketingAt / marketingOffAt 을 덮어쓰고
   있었다. 켰다 껐다를 반복하면 마지막 한 번만 남는다. 분쟁이 나면 우리가
   입증해야 하는 자료인데 스스로 지우고 있던 셈이다.

   그래서 추가만 되는 이력을 따로 둔다. 고치지 않고 지우지 않는다.

   남기는 것
     uid·email   누구인지
     at          언제
     kind        무슨 일 (signup · marketing_on · marketing_off · withdraw)
     version     그때의 동의서 판 번호
     method      어떻게 받았나 (checkbox · signup-notice)
     provider    어느 경로로 가입했나
     ip·ua       증빙력을 위해. 분쟁에서 '그 시각 그 단말에서' 를 답한다.

   쓰기는 서버만 한다(firestore.rules 에서 클라이언트를 막는다). 본인이
   고칠 수 있는 기록은 아무것도 증명하지 못한다 — users 문서를 닫은 것과
   같은 이유다.

   실패해도 던지지 않는다. 이력을 못 남겼다고 가입이나 설정 변경을 막으면
   사용자만 손해다. 대신 로그에 남겨 사람이 알아챌 수 있게 한다. */
async function logConsent(db, uid, kind, extra, req) {
  try {
    const r = (req && req.rawRequest) || {};
    const h = r.headers || {};
    const ip = String(h["x-forwarded-for"] || r.ip || "").split(",")[0].trim().slice(0, 45);
    const ua = String(h["user-agent"] || "").slice(0, 300);
    await db.collection("consentEvents").add(Object.assign({
      uid, kind,
      at: admin.firestore.FieldValue.serverTimestamp(),
      ip: ip || null, ua: ua || null,
    }, extra || {}));
  } catch (e) {
    console.error(`[consentLog] 실패 uid=${uid} kind=${kind}: ${e && e.message}`);
  }
}

exports.recordSignupConsent = onCall({ region: REGION, maxInstances: CAP_PUBLIC, cors: true }, async (req) => {
  const uid = req.auth && req.auth.uid;
  if (!uid) throw new HttpsError("unauthenticated", "로그인이 필요합니다.");
  const d = req.data || {};
  const method = d.method === "checkbox" ? "checkbox" : "signup-notice";
  const marketing = d.marketing === true;
  const provider = SIGNUP_METHODS.includes(d.provider) ? d.provider : "unknown";
  const email = typeof d.email === "string" ? d.email.trim().toLowerCase().slice(0, 320) : "";

  const db = admin.firestore();
  const ref = db.collection("users").doc(uid);
  const now = admin.firestore.FieldValue.serverTimestamp();
  const snap = await ref.get();

  /* 세 가지 경우를 갈라야 한다. 전에는 '동의한 적 있나' 하나로만 보고
     있어서, 약관을 개정하고 판 번호를 올리면 재동의가 저장되지 않았다.
     저장이 안 되니 판 번호가 그대로고, 그러면 동의 화면이 다시 뜬다 —
     전 회원이 동의 화면에 갇힌다. 아무도 아직 판을 올리지 않아 터지지
     않았을 뿐이다.

       처음      동의 기록이 없다            → 다 쓴다
       재동의    있는데 판이 다르다          → 필수 항목만 새로 쓴다
       최신      있고 판도 같다              → 건드리지 않는다 */
  const prev = (snap.exists && snap.data().consents) || null;
  const hadConsent = !!(prev && prev.agreedAt);
  if (hadConsent && prev.version === CONSENT_VERSION) {
    return { ok: true, first: false, reconsent: false };
  }

  /* 아직 동의를 남기지 않은 계정만 본다. 이미 쓰는 회원을 나중에 막아
     내쫓으면 안 된다 — 여기서 걸러야 할 것은 '지금 막 만들어진 두 번째
     계정' 이다. 부르는 쪽이 이 계정을 지우고 원래 방법으로 안내한다. */
  if (!hadConsent && email) {
    const other = await findOtherAccountByEmail(db, email, uid);
    if (other) {
      throw new HttpsError("already-exists",
        `이 주소는 이미 ${other.label}으로 등록되어 있습니다. 그 방법으로 로그인하여 주시기 바랍니다.`, { method: other.method });
    }
  }

  const patch = { updatedAt: now };
  if (email) patch.email = email;

  const c = {
    version: CONSENT_VERSION,
    method,
    age14: true, terms: true, privacy: true,
    agreedAt: now
  };

  if (hadConsent) {
    /* 재동의. 마케팅 수신은 건드리지 않는다 — 선택 항목이고 설정 화면이
       관리한다. 여기서 폼 값으로 덮으면 켜 둔 사람이 약관 개정 한 번에
       조용히 꺼진다. 재동의 화면도 그래서 마케팅 칸을 보여 주지 않는다.

       가입 시각(createdAt)과 가입 방법(signupMethod)도 그대로 둔다.
       개정 때문에 다시 받은 것이지 다시 가입한 것이 아니다. */
    c.marketing = !!prev.marketing;
  } else {
    c.marketing = marketing;
    patch.marketingAt = marketing ? now : null;
    patch.signupMethod = provider;
    patch.createdAt = now;
  }
  patch.consents = c;
  await ref.set(patch, { merge: true });

  /* 처음 동의한 시각은 consents.agreedAt 에서 밀려나지만 이력에는 남는다 —
     'signup' 사건이 그 시각을 들고 있다. 그래서 덮어써도 잃는 것이 없다. */
  await logConsent(db, uid, hadConsent ? "reconsent" : "signup", Object.assign({
    email: email || null, version: CONSENT_VERSION, method, provider,
    marketing: c.marketing
  }, hadConsent ? { prevVersion: prev.version || null } : {}), req);

  return { ok: true, first: !hadConsent, reconsent: hadConsent };
});

/* 마케팅 수신 동의 켜고 끄기 — 설정 페이지가 부른다.
   동의 기록과 같은 문서에 들어가므로 여기도 서버가 쓴다. 켠 시각과 끈
   시각을 따로 남긴다. 한 칸을 켰다 껐다 하면 "언제 동의했고 언제
   철회했나" 를 답할 수 없다. */
exports.setMarketingConsent = onCall({ region: REGION, maxInstances: CAP_PUBLIC, cors: true }, async (req) => {
  const uid = req.auth && req.auth.uid;
  if (!uid) throw new HttpsError("unauthenticated", "로그인이 필요합니다.");
  const on = (req.data || {}).on === true;
  const db = admin.firestore();
  const now = admin.firestore.FieldValue.serverTimestamp();
  await db.collection("users").doc(uid).set({
    consents: { marketing: on },
    marketingAt: on ? now : null,
    marketingOffAt: on ? null : now,
    updatedAt: now
  }, { merge: true });
  /* 위 문서는 마지막 상태만 들고 있다. 켰다 껐다 한 이력은 여기 남는다. */
  const mine = (await db.collection("users").doc(uid).get()).data() || {};
  await logConsent(db, uid, on ? "marketing_on" : "marketing_off",
    { email: mine.email || null, version: CONSENT_VERSION }, req);
  return { ok: true, marketing: on };
});

/* 메일의 수신거부 링크 — 로그인 없이 마케팅 수신 동의를 철회한다(위 '수신거부 링크' 주석).

   표(t)가 그 회원 문서의 unsubToken 과 같을 때만 철회한다. 틀리면 무엇이 틀렸는지 말하지 않는다 — 없는 회원인지
   표만 틀렸는지를 알려 주면 회원 번호를 떠보는 데 쓰인다. 이미 철회한 사람은 그대로 성공(already)으로 돌려준다.
   철회는 설정 화면(setMarketingConsent)과 같은 칸을 같은 값으로 바꾸고, 이력에 같은 이름(marketing_off)으로
   남기되 경로(via: email_link)를 붙인다. */
exports.unsubscribeMarketing = onCall({ region: REGION, maxInstances: CAP_PUBLIC, cors: true }, async (req) => {
  const d = req.data || {};
  const uid = typeof d.u === "string" ? d.u.trim() : "";
  const token = typeof d.t === "string" ? d.t.trim() : "";
  if (!uid || uid.length > 128 || uid.includes("/") || !UNSUB_RE.test(token)) {
    throw new HttpsError("invalid-argument", "링크가 올바르지 않습니다.");
  }
  const db = admin.firestore();
  const ref = db.collection("users").doc(uid);
  const snap = await ref.get();
  const u = snap.exists ? (snap.data() || {}) : {};
  const have = typeof u.unsubToken === "string" ? u.unsubToken : "";
  const same = have.length === token.length &&
    crypto.timingSafeEqual(Buffer.from(have), Buffer.from(token));
  if (!same) throw new HttpsError("permission-denied", "링크가 올바르지 않습니다.");
  if (!(u.consents && u.consents.marketing === true)) return { ok: true, already: true };
  const now = admin.firestore.FieldValue.serverTimestamp();
  await ref.set({
    consents: { marketing: false },
    marketingAt: null,
    marketingOffAt: now,
    updatedAt: now
  }, { merge: true });
  await logConsent(db, uid, "marketing_off",
    { email: u.email || null, version: CONSENT_VERSION, via: "email_link" }, req);
  return { ok: true, already: false };
});

exports.deleteAccount = onCall(
  /* 네이버 연결을 끊으려면 앱 키가 있어야 한다 — 카카오는 어드민 키 하나로
     되지만 네이버는 client_id·client_secret 으로 토큰을 갱신해야 한다.

     토스 비밀키는 결제를 켰을 때만 붙인다. 이 함수는 유료 구독이 있으면 환불을
     먼저 하므로 그때는 반드시 있어야 하는데, 결제가 꺼져 있을 때 선언해 두면
     값이 없어 배포 자체가 막힌다("no value for the secret"). 그 하나 때문에
     탈퇴·로그인처럼 결제와 무관한 함수까지 전부 못 올라간 적이 있다.

     TOSS_SECRET_KEY 는 결제가 꺼져 있으면 null 이다(파일 위쪽). 그래서 스위치
     하나로 두 경우가 다 맞는다 — 결제를 켜는 날 여기를 손대야 하는 일이 없다.
     사람이 기억해야 하는 단계로 두면 언젠가 잊고, 그러면 유료 회원이 탈퇴를
     못 하게 된다. 메일 키도 같이 붙인다 — 탈퇴하며 환불하면 환불 안내를 보낸다(sendMail). */
  { region: REGION, maxInstances: CAP_PUBLIC, cors: true,
    secrets: [KAKAO_ADMIN_KEY, NAVER_CLIENT_ID, NAVER_CLIENT_SECRET,
              ...(TOSS_SECRET_KEY ? [TOSS_SECRET_KEY, RESEND_API_KEY] : [])] },
  async (req) => {
  const uid = req.auth && req.auth.uid;
  if (!uid) throw new HttpsError("unauthenticated", "로그인이 필요합니다.");
  const db = admin.firestore();
  const subRef = db.doc(`subscriptions/${uid}`);

  /* 탈퇴한다고 환불받을 권리가 사라지지는 않는다. 결제 후 7일 이내에 리포트를
     한 번도 열지 않았다면 전액 환불은 전자상거래법 제17조가 준 권리이고,
     결제 화면에도 그렇게 적어 뒀다. 7일이 지났어도 이용일수와 위약금을 빼고
     남는 돈이 있으면 돌려주기로 고지했다. '환불 신청' 버튼을 먼저 누르지 않았다는
     이유로 돈을 가질 수는 없다. 그래서 환불 신청과 같은 계산(refundQuote)으로
     먼저 돌려준다. 돌려줄 금액이 0원이면 돌려주지 않고 탈퇴만 한다.

     환불이 실패하면 탈퇴를 진행하지 않는다. 계정을 지운 뒤에 실패하면 당사자는
     로그인도 못 하는데 돈은 우리가 들고 있는 상태가 된다 — 되돌릴 방법이 없다.

     돈을 만지는 다른 함수들과 같은 자물쇠를 잡는다. 안 잡으면 이런 일이 난다 —
     갱신 배치가 카드를 긁는 그 순간에 탈퇴를 누르면, 환불은 긁기 전의 문서를
     보고 계산해 "돌려줄 것이 없다" 로 끝나고, 그 뒤에 배치가 한 달치를 청구한
     다음 여기서 billingKey 를 지운다. 결과는 한 달치를 받아 놓고 계정을 지운
     것이 된다 — 당사자는 로그인도 못 하니 항의할 창구조차 없다.

     문서가 없는 무료 회원에게는 자물쇠를 걸지 않는다. withLock 은 자물쇠를
     잡으면서 문서를 먼저 만들기 때문에, 구독한 적 없는 사람 앞으로 빈 구독
     문서가 하나 생겨 남는다. */
  let refunded = 0, refundQ = null;
  const first = await subRef.get();
  let sub = first.exists ? first.data() : null;

  if (sub) {
    await withLock(db, subRef, "delete", async () => {
      // 자물쇠를 잡는 사이에 갱신·재시도가 끝났을 수 있다. 그 결과를 보고 센다.
      sub = (await subRef.get()).data() || null;
      if (subActive(sub) && sub.lastPaymentKey) {
        const q = await refundQuote(db, uid, sub);
        if (q.amount > 0) {
          try {
            await doRefund(db, uid, subRef, sub, q);
            refunded = q.amount;
            refundQ = q;
          } catch (e) {
            console.error(`[delete] 환불 실패 uid=${uid}`, e && e.message);
            throw new HttpsError("failed-precondition",
              "환불 처리에 실패해 탈퇴를 진행하지 않았습니다. 구독 관리에서 환불을 먼저 신청해 주시기 바랍니다.");
          }
        }
      }
      await subRef.set({
        status: "deleted",
        cancelAtPeriodEnd: true,
        // 요금제 변경 예약(옛 기능)이 남은 문서면 함께 지운다.
        pendingPlan: admin.firestore.FieldValue.delete(),
        billingKey: admin.firestore.FieldValue.delete(),
        customerKey: admin.firestore.FieldValue.delete(),
        card: admin.firestore.FieldValue.delete(),
        deletedAt: admin.firestore.FieldValue.serverTimestamp(),
        updatedAt: admin.firestore.FieldValue.serverTimestamp(),
      }, { merge: true });
      /* 환불했으면 환불 안내를 보낸다. 받는 주소(계정 · 회원 문서)를 지우기 전이어야 한다 — 그래서 여기서, 계정과 회원 문서를
         지우기 전에 보낸다. 못 보내도 탈퇴는 이어 간다(sendMail 은 던지지 않는다). */
      if (refunded > 0) {
        await sendMail(db, uid, "refund", reqLangOf(req) || sub.mailLang,
          refundMailData(refundQ, refundEndsAt(refundQ).getTime(), sub.card, true));
      }
    });
  }

  try { await db.doc(`watchlists/${uid}`).delete(); } catch (e) { console.warn("[delete] watchlist", e && e.message); }
  /* 동의 기록. 동의 화면에서 "보유 기간: 회원 탈퇴 시까지"라고 알리고 받았으니
     탈퇴하면 지워야 한다. 클라이언트도 지우지만 창을 닫아 버리면 남는다. */
  try { await db.doc(`users/${uid}`).delete(); } catch (e) { console.warn("[delete] user doc", e && e.message); }
  /* 열람 기록. 하루 한도를 없앤 뒤에도 리포트를 연 날마다 한 문서씩 쌓인다(환불의
     '열람 여부'가 본다). 오래 쓴 회원은 200일을 넘기므로 200개씩 빌 때까지 지운다 —
     한 번만 지우면 나머지가 탈퇴 뒤에 남는다. 50번(1만 개)에서 멈추는 것은 고리가
     끝나지 않는 일을 막으려는 것이다. */
  try {
    for (let round = 0; round < 50; round++) {
      const reads = await db.collection("report_reads").where("uid", "==", uid).limit(200).get();
      if (reads.empty) break;
      await Promise.all(reads.docs.map((d) => d.ref.delete()));
      if (reads.size < 200) break;
    }
  } catch (e) { console.warn("[delete] reads", e && e.message); }

  /* 동의 이력. "보유 기간: 회원 탈퇴 시까지" 라고 알리고 받았으므로 이력에
     담긴 개인정보(이메일·IP·단말)도 같이 지운다. 다만 '이 계정이 있었고
     언제 지웠는가' 한 줄은 남긴다 — 지웠다는 사실 자체가 증빙이고, uid 와
     시각만으로는 누구인지 알 수 없어 개인정보가 아니다. */
  try {
    const evs = await db.collection("consentEvents").where("uid", "==", uid).limit(500).get();
    await Promise.all(evs.docs.map((d) => d.ref.delete()));
  } catch (e) { console.warn("[delete] consentEvents", e && e.message); }
  /* 약관 개정 통지의 발송 기록(termsNotices · runTermsNotice). 같은 회원 번호로 다시 가입한 카카오 · 네이버 회원이
     '이미 보냄'으로 걸러지지 않게 지운다. 보냈다는 증빙(consentEvents 의 terms_notice)은 위에서 함께 지웠다. */
  /* 판마다 따로 남는다 — 앞서 알린 판(TERMS_NOTICED · 2026-12-01 개정 안내)과 지금 판(시행일 연기 안내)을 모두 지운다. */
  for (const v of [...TERMS_NOTICED, TERMS_VERSION]) {
    try { await db.doc(`termsNotices/${v}_${uid}`).delete(); } catch (e) { console.warn("[delete] termsNotice", e && e.message); }
  }
  /* 카카오 연결을 먼저 끊는다. 우리 계정을 지우고 나서 하면, 중간에
     실패했을 때 어느 쪽이 남았는지 알기 어려워진다.

     결과를 탈퇴 기록에 남긴다. 끊지 못한 사람이 다시 가입하면 카카오가
     동의를 다시 묻지 않으므로, 나중에 '왜 이 사람만 우리 동의 화면을
     봤나' 를 이 한 칸으로 답할 수 있다. */
  let unlinked = null;
  if (String(uid).startsWith("kakao:")) {
    unlinked = await kakaoUnlink(uid);
  } else if (String(uid).startsWith("naver:")) {
    unlinked = await naverUnlink(uid);
  }
  await logConsent(db, uid, "withdraw",
    unlinked === null ? {} : { providerUnlinked: unlinked }, req);

  await admin.auth().deleteUser(uid);
  return { ok: true, hadSubscription: !!(sub && sub.plan), refunded };
});

/* ── 관리자 조회 ──────────────────────────────────────────────────
   동의를 받아 두기만 하고 볼 방법이 없으면 받지 않은 것과 크게 다르지 않다.
   문의가 들어오거나 분쟁이 생겼을 때 "이 사람이 언제 무엇에 동의했는가" 를
   그 자리에서 답할 수 있어야 한다.

   누가 관리자인가. 이메일로 정한다. 아래 목록은 공개 저장소에 들어가므로
   이미 사이트 푸터에 적혀 있는 업무용 주소만 쓴다 — 개인 주소를 넣으면
   저장소를 통해 새어 나간다. 늘리려면 여기에 더한다.

   인증된 메일만 인정한다. 인증 안 된 주소는 그 사람 것이라는 근거가 없다. */
const ADMIN_EMAILS = ["hello@kosai.kr"];

function assertAdmin(req) {
  const t = (req.auth && req.auth.token) || {};
  const email = String(t.email || "").trim().toLowerCase();
  if (!email || !t.email_verified || !ADMIN_EMAILS.includes(email)) {
    throw new HttpsError("permission-denied", "관리자만 볼 수 있습니다.");
  }
  return email;
}

/* ── 접속기록 ────────────────────────────────────────────────────────
   개인정보처리방침 8번에 "개인정보처리시스템에 대한 접속기록을 1년 이상
   보관하고 월 1회 이상 점검한다" 고 적었다. 적어 놓고 안 하면 그게 더 큰
   문제이므로 여기서 실제로 남긴다.

   근거는 「개인정보의 안전성 확보조치 기준」 제8조다. 기록할 항목이 정해져
   있다 — 계정 · 접속일시 · 접속지 정보 · 처리한 정보주체 정보 · 수행업무.
   아래 필드가 그 다섯이다.

   무엇을 남기고 무엇을 안 남기나. 고시가 말하는 것은 '개인정보처리시스템에
   접속하는 자(정보주체 제외)' 다. 회원이 자기 워치리스트를 보는 것은 대상이
   아니다. 관리자가 남의 개인정보를 들여다보는 것이 대상이다. 그래서 admin*
   함수에만 붙인다.

   실패해도 던지지 않는다 — 기록을 못 남겼다고 조회를 막으면 사장님이 일을
   못 한다. 대신 콘솔 로그에 남기고, 월간 점검 메일이 그 실패까지 함께 본다.

   보관은 366일. 월간 점검(reviewAdminAccessLogs)이 지난 것을 지운다.
   파이어스토어 TTL 정책을 콘솔에서 따로 켜지 않아도 되게 스스로 지운다. */
const ADMIN_LOG_DAYS = 366;

async function logAdminAccess(db, account, req, work, subjects) {
  try {
    const r = (req && req.rawRequest) || {};
    const h = r.headers || {};
    const ip = String(h["x-forwarded-for"] || r.ip || "").split(",")[0].trim().slice(0, 45);
    const ua = String(h["user-agent"] || "").slice(0, 300);
    await db.collection("adminAccessLogs").add({
      account,                                              // 계정
      at: admin.firestore.FieldValue.serverTimestamp(),     // 접속일시
      ip: ip || null,                                       // 접속지 정보
      subjects: String(subjects || "").slice(0, 200),       // 처리한 정보주체 정보
      work: String(work || "").slice(0, 100),               // 수행업무
      ua: ua || null,
      expireAt: admin.firestore.Timestamp.fromMillis(
        Date.now() + ADMIN_LOG_DAYS * 24 * 60 * 60 * 1000),
    });
  } catch (e) {
    console.error(`[adminAccessLog] 실패 account=${account} work=${work}: ${e && e.message}`);
  }
}

function tsIso(v) {
  try { return v && v.toDate ? v.toDate().toISOString() : null; } catch (e) { return null; }
}

/* 가입 방법 표기를 하나로 맞춘다.

   8월 20일 전에는 파이어베이스가 주는 값을 그대로 적었다 — 이메일 가입이
   'password', 구글이 'google.com' 이다. 서버로 옮기면서 'email' · 'google'
   로 바뀌었고, 그래서 같은 이메일 가입이 목록에 두 가지 말로 나온다.
   읽을 때 맞춘다. 문서를 고치지는 않는다 — 받은 그대로 두는 편이 낫고,
   고치다 잘못 건드리면 되돌릴 수 없다.

   모르는 값은 null 이다. 'email' 로 뭉뚱그리면 없는 사실을 지어내는 셈이다. */
const PROVIDER_ALIAS = {
  password: "email", email: "email",
  "google.com": "google", google: "google",
  kakao: "kakao", naver: "naver",
};
const PROVIDER_LABEL = { email: "이메일", google: "구글", kakao: "카카오", naver: "네이버" };

function normProvider(v) {
  return PROVIDER_ALIAS[String(v || "").trim().toLowerCase()] || null;
}
function providerLabel(v) {
  const p = normProvider(v);
  return p ? PROVIDER_LABEL[p] : null;
}

/* 요약 — 화면 맨 위에 걸어 두는 숫자들.
   재확인 대상은 정보통신망법 시행령 제62조의3 이 근거다. 광고성 정보
   수신동의를 받은 날부터 2년마다 수신동의 여부를 확인해야 한다. 안내할 때
   전송자 명칭·수신동의 날짜·유지 또는 철회 방법을 함께 알려야 한다. */
exports.adminConsentStats = onCall({ region: REGION, maxInstances: CAP_ADMIN, cors: true }, async (req) => {
  const who = assertAdmin(req);
  const db = admin.firestore();
  await logAdminAccess(db, who, req, "동의 현황 통계 조회", "전체 회원(집계)");
  const users = await db.collection("users").limit(5000).get();
  const now = Date.now();

  let total = 0, consented = 0, marketing = 0, dueRecheck = 0, stale = 0;
  const byProvider = {};
  const byVersion = {};
  users.forEach((d) => {
    const u = d.data() || {};
    const c = u.consents || {};
    total++;
    if (c.agreedAt) consented++;
    /* 어느 판에 동의했는지 세어 둔다. 약관을 개정하면 여기서 재동의
       진행률이 보인다 — 안 보이면 다 받았는지 알 길이 없다. */
    if (c.agreedAt) {
      const v = c.version || "(판 없음)";
      byVersion[v] = (byVersion[v] || 0) + 1;
      if (c.version !== CONSENT_VERSION) stale++;
    }
    const p = normProvider(u.signupMethod) || "unknown";
    byProvider[p] = (byProvider[p] || 0) + 1;
    if (c.marketing) {
      marketing++;
      /* 시계는 '마지막으로 확인한 때' 부터 잰다.

         ⚠️ 처음에는 marketingAt(최초 동의일) 만 봤다. 그러면 재확인 메일을
            보내도 그 사람은 영원히 대상으로 남는다 — 숫자가 줄지 않으니
            보냈는지 안 보냈는지 화면으로는 알 수가 없다.

         marketingRecheck 가 보낸 뒤 marketingRecheckedAt 을 찍는다. 여기서
         같은 기준으로 세야 두 곳이 어긋나지 않는다. */
      const ms = (t) => (t && t.toDate ? t.toDate().getTime() : 0);
      const base = Math.max(ms(u.marketingAt), ms(u.marketingRecheckedAt), ms(c.agreedAt));
      /* 기한과 앞당김 폭을 발송 쪽과 똑같이 쓴다. 여기서 730일 같은 다른
         잣대를 쓰면 화면 숫자와 실제로 나가는 메일이 어긋난다. */
      if (base && now >= recheckDueAt(base) - RECHECK_LEAD_DAYS * 86400000) dueRecheck++;
    }
  });
  /* 동의 없는 계정 — 이 화면이 여태 못 보던 것.

     여기까지의 숫자는 전부 users 문서를 센 것이다. 그런데 Auth 에는
     계정이 있는데 users 문서가 없거나 그 안에 consents 가 없는 계정이
     생길 수 있다. 가입하다 동의 화면에서 나가 버린 경우다. 그런 계정은
     users 를 아무리 세어도 안 나온다 — 없는 것처럼 보인다.

     purgeUnconsented 가 24시간 뒤 지우지만, 그 사이의 계정과 상한(50)에
     걸려 남은 계정은 여기 잡힌다. 세어서 보여 준다. */
  let noConsent = 0, authTotal = 0;
  const noConsentRows = [];
  try {
    const have = new Set();
    users.forEach((d) => { if ((d.data() || {}).consents) have.add(d.id); });
    let pageToken;
    do {
      const page = await admin.auth().listUsers(1000, pageToken);
      pageToken = page.pageToken;
      for (const au of page.users) {
        authTotal++;
        if (have.has(au.uid)) continue;
        noConsent++;
        if (noConsentRows.length < 200) {
          noConsentRows.push({
            uid: au.uid,
            email: au.email ? au.email.toLowerCase() : null,
            createdAt: au.metadata && au.metadata.creationTime
              ? new Date(au.metadata.creationTime).toISOString() : null,
          });
        }
      }
    } while (pageToken);
    noConsentRows.sort((a, b) => String(b.createdAt || "").localeCompare(String(a.createdAt || "")));
  } catch (e) {
    /* 실패하면 세지 못했다는 사실을 그대로 알린다. 0 으로 내보내면
       '없다' 로 읽혀서, 못 본 것과 없는 것이 뒤섞인다. */
    console.warn("[adminConsentStats] Auth 훑기 실패:", e && e.message);
    return { total, consented, marketing, dueRecheck, stale, byProvider, byVersion,
             version: CONSENT_VERSION, noConsent: null, authTotal: null, noConsentRows: [] };
  }

  return { total, consented, marketing, dueRecheck, stale, byProvider, byVersion,
           version: CONSENT_VERSION, noConsent, authTotal, noConsentRows };
});

/* 한 사람의 현재 동의 상태와 이력. 이메일 또는 uid 로 찾는다. */
exports.adminConsentLookup = onCall({ region: REGION, maxInstances: CAP_ADMIN, cors: true }, async (req) => {
  const who = assertAdmin(req);
  const db = admin.firestore();
  const q = String(((req.data || {}).q) || "").trim().toLowerCase();
  if (!q) throw new HttpsError("invalid-argument", "이메일 또는 uid 가 필요합니다.");
  // 무엇을 찾았는지까지 남긴다 — '처리한 정보주체 정보' 가 고시의 필수 항목이다.
  await logAdminAccess(db, who, req, "회원 동의 이력 조회", q);

  /* 이메일로 찾을 때 users 문서만 보면 안 된다.

     목록(adminUserList)은 users 문서에 이메일이 없으면 Auth 에서 가져와
     보여 준다. 그래서 화면에는 주소가 멀쩡히 떠 있는데 여기서는 '찾지
     못했습니다' 가 나왔다 — 8월 20일 전에 만들어진 계정은 users 문서에
     email 칸이 없다(그때는 Auth 에만 있었다).

     두 곳을 다 본다. 목록이 보여 주는 것과 조회가 찾는 것이 어긋나면
     그 화면은 못 믿는 화면이 된다. */
  let uid = q;
  if (q.includes("@")) {
    const found = await db.collection("users").where("email", "==", q).limit(1).get();
    if (!found.empty) {
      uid = found.docs[0].id;
    } else {
      try {
        uid = (await admin.auth().getUserByEmail(q)).uid;
      } catch (e) {
        return { found: false };
      }
    }
  }
  /* Auth 기록도 같이 본다. 둘 중 하나만 있는 경우가 실제로 생긴다
     (콘솔에서 한쪽만 지웠거나, 옛 계정이라 아직 안 맞춰졌거나).
     하나라도 있으면 있는 대로 보여 준다 — '찾지 못했습니다' 는 정말로
     아무 데도 없을 때만 할 말이다. */
  let au = null;
  try { au = await admin.auth().getUser(uid); } catch (e) { /* 없으면 없는 대로 */ }

  const snap = await db.collection("users").doc(uid).get();
  if (!snap.exists && !au) return { found: false };
  const u = (snap.exists && snap.data()) || {};
  const c = u.consents || {};

  const evs = await db.collection("consentEvents").where("uid", "==", uid).limit(200).get();
  const events = evs.docs.map((d) => {
    const e = d.data() || {};
    return { kind: e.kind, at: tsIso(e.at), version: e.version || null,
             method: e.method || null, provider: e.provider || null,
             marketing: typeof e.marketing === "boolean" ? e.marketing : null,
             ip: e.ip || null };
  }).sort((a, b) => String(b.at || "").localeCompare(String(a.at || "")));

  return {
    found: true, uid,
    email: u.email || (au && au.email ? au.email.toLowerCase() : null),
    signupMethod: normProvider(u.signupMethod),
    signupLabel: providerLabel(u.signupMethod),
    createdAt: tsIso(u.createdAt),
    hasDoc: snap.exists,
    live: !!au,
    emailVerified: au ? !!au.emailVerified : null,
    consents: {
      version: c.version || null, method: c.method || null,
      age14: !!c.age14, terms: !!c.terms, privacy: !!c.privacy,
      marketing: !!c.marketing, agreedAt: tsIso(c.agreedAt),
      /* 카카오가 보낸 원본. 매핑이 맞는지는 이걸 봐야 안다. */
      kakaoTerms: Array.isArray(c.kakaoTerms) ? c.kakaoTerms : null,
    },
    /* 네이버가 보낸 원본. 아직 매핑 전이라 눈으로 보려고 싣는다. */
    providerRaw: u.providerRaw || null,
    marketingAt: tsIso(u.marketingAt),
    marketingOffAt: tsIso(u.marketingOffAt),
    events,
  };
});

/* 마케팅 수신 동의자 목록 — 발송 전에 뽑는다. 내보내기(CSV)에도 쓴다. */
exports.adminMarketingList = onCall({ region: REGION, maxInstances: CAP_ADMIN, cors: true }, async (req) => {
  const who = assertAdmin(req);
  const db = admin.firestore();
  // 개인정보를 파일로 내보내는 자리다. 조회보다 더 확실히 남겨야 한다.
  await logAdminAccess(db, who, req, "마케팅 수신 동의자 목록 내려받기(CSV)", "수신 동의 회원 전체");
  const snap = await db.collection("users")
    .where("consents.marketing", "==", true).limit(5000).get();
  const rows = snap.docs.map((d) => {
    const u = d.data() || {};
    return { uid: d.id, email: u.email || null,
             provider: normProvider(u.signupMethod),
             providerLabel: providerLabel(u.signupMethod),
             agreedAt: tsIso((u.consents || {}).agreedAt),
             marketingAt: tsIso(u.marketingAt) };
  });
  return { count: rows.length, rows };
});

/* 전체 회원 목록.

   마케팅 동의자만 뽑을 수 있으면 "그 사람 가입은 했나" 를 답할 수 없다.
   조회는 이메일이나 uid 를 이미 알고 있어야 쓸 수 있고, 모르는 것을
   물어볼 수는 없다. 목록이 있어야 한다.

   정렬은 메모리에서 한다. orderBy("createdAt") 을 쓰면 그 칸이 없는 옛
   문서가 결과에서 통째로 빠진다 — 파이어스토어는 정렬 기준이 없는 문서를
   건너뛴다. 없는 사람을 빼놓는 목록은 목록이 아니다.

   상한은 2000 이다. 회원이 그보다 많아지면 잘린 사실을 화면에 알리고,
   그때 가서 페이지를 나눈다. 조용히 일부만 보여 주는 것이 제일 나쁘다. */
/* 동의 안내 메일 보내기.

   되돌릴 수 없는 일이다. 한 번 나간 메일은 회수할 수 없고, 같은 사람에게
   두 번 가면 그것대로 신뢰를 깎는다. 그래서 세 겹으로 조인다.

   ① 대상을 좁게 잡는다
      동의 제도 시행일 이전에 만들어진 계정만. 그 뒤에 만들어진 동의 없는
      계정은 '가입하다 나간 것' 이라 안내할 일이 아니다 — purgeUnconsented
      가 치운다. 그런 사람에게 메일을 보내면 그건 스팸이다.

   ② 이미 보낸 사람은 건너뛴다
      consentEvents 에 notice_sent 로 남기고, 보내기 전에 확인한다.
      버튼을 두 번 눌러도 두 번 가지 않는다.

   ③ 미리 보기를 먼저 준다
      dryRun 이면 누구에게 갈지만 돌려주고 아무것도 보내지 않는다.
      화면이 먼저 이걸 부르고, 사람이 확인한 다음에 실제로 보낸다. */
exports.adminNotifyUnconsented = onCall(
  { region: REGION, maxInstances: CAP_ADMIN, cors: true, secrets: [RESEND_API_KEY] },
  async (req) => {
    const who = assertAdmin(req);
    const db = admin.firestore();
    const dryRun = (req.data || {}).dryRun !== false;   // 기본은 미리 보기
    await logAdminAccess(db, who, req,
      dryRun ? "미동의 회원 안내 메일 대상 확인" : "미동의 회원 안내 메일 발송", "미동의 회원");
    const CONSENT_EPOCH = Date.parse("2026-08-20T00:00:00Z");
    const MAX_SEND = 200;

    /* 동의 기록이 있는 uid 를 모은다. 이 집합에 없는 Auth 계정이 대상이다. */
    const have = new Set();
    const users = await db.collection("users").limit(5000).get();
    users.forEach((d) => { if ((d.data() || {}).consents) have.add(d.id); });

    const targets = [];
    const skipped = { recent: 0, noEmail: 0, alreadySent: 0 };
    let pageToken;
    do {
      const page = await admin.auth().listUsers(1000, pageToken);
      pageToken = page.pageToken;
      for (const au of page.users) {
        if (have.has(au.uid)) continue;
        const created = Date.parse((au.metadata && au.metadata.creationTime) || "");
        if (!created || created >= CONSENT_EPOCH) { skipped.recent++; continue; }
        if (!emailOk(au.email)) { skipped.noEmail++; continue; }
        targets.push({ uid: au.uid, email: au.email.toLowerCase(),
                       createdAt: new Date(created).toISOString() });
      }
    } while (pageToken);

    /* 이미 안내한 사람 거르기. 사건 기록을 그대로 근거로 쓴다 — 따로
       표시를 만들면 두 곳이 어긋난다. */
    const fresh = [];
    for (const t of targets) {
      let sentBefore = false;
      try {
        const q = await db.collection("consentEvents")
          .where("uid", "==", t.uid).where("kind", "==", "notice_sent").limit(1).get();
        sentBefore = !q.empty;
      } catch (e) {
        /* 확인하지 못했으면 보내지 않는다. 두 번 보내는 것보다 안 보내는
           쪽이 낫다 — 다음에 다시 누르면 된다. */
        console.warn("[notify] 이력 확인 실패, 건너뜀", t.uid, e && e.message);
        skipped.alreadySent++;
        continue;
      }
      if (sentBefore) { skipped.alreadySent++; continue; }
      fresh.push(t);
    }
    fresh.sort((a, b) => String(a.createdAt).localeCompare(String(b.createdAt)));

    if (dryRun) {
      return { dryRun: true, count: fresh.length, rows: fresh.slice(0, 200), skipped };
    }

    const mail = consentNoticeMail("ko");
    const resend = new Resend(RESEND_API_KEY.value());
    let sent = 0;
    const failed = [];
    for (const t of fresh.slice(0, MAX_SEND)) {
      try {
        const { error } = await resend.emails.send({
          from: MAIL_FROM, to: t.email, subject: mail.subject, html: mail.html
        });
        if (error) throw new Error(error.message || "send_failed");
        sent++;
        /* 보낸 뒤에 남긴다. 먼저 남기고 발송에 실패하면 그 사람은 영영
           안내를 못 받는다 — 기록만 있고 메일은 안 간 상태가 된다. */
        await logConsent(db, t.uid, "notice_sent", { email: t.email }, req);
      } catch (e) {
        failed.push({ email: t.email, reason: (e && e.message) || "unknown" });
        console.error("[notify] 발송 실패", t.email, e && e.message);
      }
    }
    return { dryRun: false, sent, failed, remaining: Math.max(0, fresh.length - MAX_SEND) };
  }
);

/* 유령 문서 정리 — 손으로 누르는 자리.

   Firebase 콘솔에서 Auth 사용자를 지우면 users 문서는 그대로 남는다.
   콘솔은 우리 함수를 거치지 않으니 어쩔 수 없다. purgeUnconsented 가
   매일 12:30 에 치우지만, 개발 중에는 그때까지 기다릴 이유가 없다.

   Auth 에 없는 문서만 지운다. 조회가 실패하면 아무것도 지우지 않는다 —
   '못 읽었다' 를 '없다' 로 읽으면 멀쩡한 회원 문서를 지우게 된다. */
exports.adminPurgeOrphans = onCall({ region: REGION, maxInstances: CAP_ADMIN, cors: true }, async (req) => {
  const who = assertAdmin(req);
  const db = admin.firestore();
  await logAdminAccess(db, who, req, "유령 회원 문서 정리", "전체 회원(대조·삭제)");
  const MAX = 200;
  const docs = (await db.collection("users").limit(2000).get()).docs;
  const removed = [];
  for (let i = 0; i < docs.length && removed.length < MAX; i += 100) {
    const part = docs.slice(i, i + 100);
    const res = await admin.auth().getUsers(part.map((d) => ({ uid: d.id })));
    const live = new Set((res.users || []).map((u) => u.uid));
    for (const d of part) {
      if (live.has(d.id) || removed.length >= MAX) continue;
      const email = (d.data() || {}).email || null;
      await d.ref.delete();
      removed.push({ uid: d.id, email });
      console.log(`[orphan] 삭제 ${d.id}`);
    }
  }
  return { count: removed.length, rows: removed };
});

exports.adminUserList = onCall({ region: REGION, maxInstances: CAP_ADMIN, cors: true }, async (req) => {
  const who = assertAdmin(req);
  const db = admin.firestore();
  await logAdminAccess(db, who, req, "회원 목록 조회", "전체 회원");
  const CAP = 2000;
  const snap = await db.collection("users").limit(CAP + 1).get();
  const truncated = snap.size > CAP;
  const rows = snap.docs.slice(0, CAP).map((d) => {
    const u = d.data() || {};
    const c = u.consents || {};
    return {
      uid: d.id,
      email: u.email || null,
      provider: normProvider(u.signupMethod),
      providerLabel: providerLabel(u.signupMethod),
      createdAt: tsIso(u.createdAt),
      agreedAt: tsIso(c.agreedAt),
      /* 항목별로 내보낸다. 요약 한 칸만 있으면 분쟁이 생겼을 때 "이 사람이
         개인정보 수집·이용에 동의했다" 를 그 파일만으로는 못 보여 준다.
         내보낸 파일이 곧 제출할 자료다. */
      version: c.version || null,
      method: c.method || null,
      age14: !!c.age14,
      terms: !!c.terms,
      privacy: !!c.privacy,
      marketing: !!c.marketing,
      marketingAt: tsIso(u.marketingAt),
      live: null,          // Auth 에 계정이 실제로 있는가
      authEmail: null,     // Auth 쪽에 이메일이 심겨 있는가
      emailVerified: null,
    };
  });

  /* 계정이 살아 있는지 같이 본다. 콘솔에서 Auth 사용자만 지우면 users
     문서가 남는데, 그 유령 문서는 목록에서 멀쩡한 회원처럼 보이고 실제로
     멀쩡한 가입까지 막은 적이 있다. 보이면 사람이 치울 수 있다.
     실패해도 목록은 그대로 내보낸다 — 부가 정보 때문에 목록을 잃을 이유가
     없다. 그때는 두 칸이 빈 채로 나간다. */
  try {
    for (let i = 0; i < rows.length; i += 100) {
      const part = rows.slice(i, i + 100);
      const res = await admin.auth().getUsers(part.map((r) => ({ uid: r.uid })));
      const byUid = new Map((res.users || []).map((u) => [u.uid, u]));
      part.forEach((r) => {
        const au = byUid.get(r.uid);
        r.live = !!au;
        if (au) {
          /* 이메일 칸은 users 문서에서 가져오는데 인증 여부는 Auth 에서
             온다. 8월 27일 전에 만들어진 카카오·네이버 계정은 Auth 에
             이메일이 아예 없어서(그때는 일부러 안 심었다) 표에는 주소가
             보이는데 인증은 false 로 나온다 — 없는 문제를 있는 것처럼
             보이게 한다. 두 가지를 구분해서 내보낸다. */
          r.authEmail = au.email ? au.email.toLowerCase() : null;
          r.emailVerified = !!au.emailVerified;
          if (!r.email && au.email) r.email = au.email.toLowerCase();
        }
      });
    }
  } catch (e) {
    console.warn("[adminUserList] Auth 조회 실패:", e && e.message);
  }

  /* 최근 가입이 위로. 가입 시각이 없는 옛 문서는 맨 아래로 내린다. */
  rows.sort((a, b) => String(b.createdAt || "").localeCompare(String(a.createdAt || "")));
  return { count: rows.length, truncated, rows };
});

/* 오늘 연 리포트 수. 하루 열람 한도를 없앤 뒤(2026-11-24)로는 '남은 개수'가 없다 —
   구독 관리 화면이 오늘 연 종목 수를 보여 줄 때 쓴다. 배포 목록에 있는 함수라
   지우지 않고 모양만 바꿨다(한도 칸 limit 을 뺐다 · {active, plan, used}). */
exports.getUsage = onCall({ region: REGION, maxInstances: CAP_PUBLIC, cors: true }, async (req) => {
  const uid = req.auth && req.auth.uid;
  if (!uid) throw new HttpsError("unauthenticated", "로그인이 필요합니다.");
  const db = admin.firestore();
  const sub = (await db.doc(`subscriptions/${uid}`).get()).data() || null;
  if (!subActive(sub)) return { active: false, plan: null, used: 0 };
  return { active: true, plan: planOf(sub.plan) || PLAN_ID, used: await usageOf(db, uid) };
});

/* ============================================================
   구독 결제 — 토스페이먼츠 정기결제(빌링)
   ------------------------------------------------------------
   비밀키는 Secret Manager 로만 넣는다:
     firebase functions:secrets:set TOSS_SECRET_KEY

   Firestore
     subscriptions/{uid}      { status, plan, currentPeriodStart, currentPeriodEnd,
                                cancelAtPeriodEnd, billingKey, customerKey,
                                card:{company,number}, startedAt, updatedAt,
                                lastPaymentKey, periodPayments, refundDone, refundedAt }
     payments/{uid}/items/{id}{ amount, description, kind, why, status, paymentKey,
                                orderId, plan, paidAt, createdAt }

   ⚠️ 금액은 서버 표(PRICE)에서만 읽는다. 클라이언트가 보낸 금액은 쓰지 않는다.
   ⚠️ 구독 문서는 서버만 쓴다(firestore.rules 에서 클라이언트 쓰기 금지).
   ============================================================ */
const { onSchedule } = require("firebase-functions/v2/scheduler");

/* 요금제는 하나다(2026-11-24 사장 "요금제는 1개 14900원"). 월 14,900원(부가가치세 포함) ·
   1개월 단위 정기결제(결제일부터 한 달 — addMonth). BASIC(9,900원 · 하루 5종목) ·
   PRO(14,900원 · 하루 15종목)와 요금제 변경(업그레이드 차액 결제 · 다운그레이드 예약
   pendingPlan · changePlan)을 없앴다. 금액은 결제 화면(staging/payment-config.js)·약관 ·
   금융감독원에 낸 신고 서류와 같아야 한다.
   PRICE 는 한 줄로 둔다 — 스테이징 검사가 이 줄을 읽어 화면의 요금과 견준다. */
const PRICE = { member: 14900 };
const PLAN_ID = "member";
const PLAN_NAME = { member: "멤버십" };
/* 요금제를 하나로 합치기 전의 id. 구독 문서나 옛 결제 화면이 이 값을 보내도 member 로
   받는다 — PRICE["basic"] 처럼 없는 칸을 읽으면 금액이 undefined 가 되어, 청구는
   카드사 앞에서 멈추고(charge) 환불은 받은 돈을 0원으로 센다. */
const LEGACY_PLAN = { basic: "member", pro: "member" };

/* 요금제 id 를 읽는다. 아는 값이면 그 id, 옛 id 면 member, 그 밖에는 null.
   null 을 받은 자리는 요금제를 모르는 것으로 다룬다 — 청구하는 자리에서는 금액이
   비어 charge 가 카드사를 부르기 전에 멈추고, 열람 · 화면 표시는 member 로 읽는다
   (이용 중인 구독이면 요금제와 관계없이 같은 권리다). 구독 문서는 서버만 쓰므로
   모르는 값이 생길 일은 없지만, 생기면 돈은 움직이지 않고 기록이 남는 쪽을 고른다. */
function planOf(p) {
  const id = String(p == null ? "" : p).trim().toLowerCase();
  return PRICE[id] ? id : (LEGACY_PLAN[id] || null);
}

/* 위약금 = 결제금액의 10%(7일이 지난 뒤의 환불 · 약관과 결제 화면에 고지). 정수 백분율로
   둔다 — 0.10 을 곱하면 금액에 따라 소수점 아래가 모자라 1원이 깎일 수 있다. */
const REFUND_PENALTY_PCT = 10;
/* 결제일부터 이 날 수까지는 '7일 이내'(결제한 날은 세지 않는다 — 회원에게 유리한 쪽).
   이 안에서 유료 영역을 열지 않았으면 전액, 열었으면 이용일수만 빼고 돌려준다. */
const REFUND_WINDOW_DAYS = 7;
/* 카드로 이 금액 미만은 결제할 수 없다(토스 제한). 청구 금액의 마지막 관문으로 둔다
   (charge 설명 참고). */
const MIN_CHARGE = 100;

/* 카드가 거절된 뒤 며칠째에 다시 시도하는가(첫 실패로부터).

   일시적인 한도 초과나 통신 오류로 구독이 끊기는 것을 막는다 — 업계에서
   dunning 이라 부르는 것이고, 간격도 관행을 따랐다. 매일 긁으면 카드사에
   불필요한 거절 기록만 쌓이고, 너무 띄우면 그 사이 사용자는 못 본다.

   네 번 다 실패하면 이용을 종료한다. 무한정 붙잡고 있으면 카드가 이미 해지된
   사람의 결제를 몇 달씩 시도하게 된다. */
const RETRY_DAYS = [1, 3, 5, 7];

const tossAuth = () =>
  "Basic " + Buffer.from(((TOSS_SECRET_KEY && TOSS_SECRET_KEY.value()) || "") + ":").toString("base64");

/* 같은 요청이 두 번 가도 돈은 한 번만 나가게 한다.

   idem 을 주면 토스가 그 이름으로 결과를 기억한다. 같은 이름이 다시 오면
   새로 긁지 않고 처음 결과를 그대로 돌려준다. 우리 쪽 자물쇠(withLock)가
   먼저 막지만 자물쇠는 함수가 중간에 죽으면 풀린다 — 그때 사용자가 다시
   누르면 돈이 두 번 나갈 수 있다. 이건 그 마지막 방어선이다.

   이름은 '무엇을 하려던 요청인가' 로 짓는다. 시각을 넣으면 두 번째 요청이
   다른 이름이 되어 아무것도 막지 못한다. */
async function toss(path, body, idem = null) {
  /* 스위치가 꺼져 있으면 비밀키가 없다. 빈 키로 토스를 부르면 401 을 받고
     엉뚱한 카드사 오류 메시지가 나간다 — 여기서 먼저 막는다. */
  if (!PAYMENTS_LIVE) throw new HttpsError("failed-precondition", "결제 기능이 아직 준비되지 않았습니다.");
  const headers = { Authorization: tossAuth(), "Content-Type": "application/json" };
  if (idem) headers["Idempotency-Key"] = String(idem).slice(0, 300);
  const res = await fetch("https://api.tosspayments.com/v1" + path, {
    method: "POST",
    headers,
    body: JSON.stringify(body || {}),
  });
  const text = await res.text();
  let json; try { json = JSON.parse(text); } catch (e) { json = { raw: text }; }
  if (!res.ok) {
    console.error(`[toss] ${path} HTTP ${res.status}:`, text.slice(0, 500));
    // 카드사 거절 메시지는 사용자에게 그대로 보여주는 편이 낫다(한도 초과·정지 등).
    throw new HttpsError("failed-precondition", json.message || "결제에 실패했습니다.");
  }
  return json;
}

/* ── 돈 나가는 문의 자물쇠 ───────────────────────────────────
   여태 "이미 환불했나?" 를 확인하고 → 환불했다. 그 사이에 두 번째 요청이
   들어오면 둘 다 확인을 통과한다. 사용자가 느린 화면에서 두 번 누르면 실제로
   일어나고, 그때 나가는 건 돈이다.

   확인과 자물쇠 잠그기가 한 동작이어야 한다. 트랜잭션 안에서 '비어 있으면
   내가 잡는다' 를 한 번에 한다 — 둘이 동시에 와도 하나만 잡는다.

   자물쇠를 오래 두지는 않는다. 함수가 중간에 죽으면 풀어 줄 사람이 없어서,
   그대로 두면 그 사람은 영영 결제도 환불도 못 한다. BUSY_TTL 이 지난
   자물쇠는 없는 것으로 본다.
   ─────────────────────────────────────────────────────────── */
const BUSY_TTL = 2 * 60 * 1000;          // 2분

async function withLock(db, ref, op, fn) {
  await db.runTransaction(async (tx) => {
    const snap = await tx.get(ref);
    const busy = snap.exists && snap.data().busy;
    const at = busy && busy.at && typeof busy.at.toMillis === "function" ? busy.at.toMillis() : 0;
    if (busy && Date.now() - at < BUSY_TTL) {
      /* '자물쇠가 잡혀 있다' 를 부르는 쪽이 구별할 수 있어야 한다. 갱신 배치는
         이걸 실패로 적으면 안 되고 건너뛰어야 한다.

         HttpsError 의 code 로 구별하지 않는다 — 그 속성 이름은 라이브러리 사정이고,
         바뀌면 조용히 '결제 실패' 로 적히기 시작한다. 우리가 붙인 표시를 본다. */
      const e = new HttpsError("aborted",
        "앞서 요청하신 건을 처리하는 중입니다. 잠시 후 다시 시도하여 주시기 바랍니다.");
      e.kosLocked = true;
      throw e;
    }
    tx.set(ref, { busy: { op, at: admin.firestore.Timestamp.now() } }, { merge: true });
  });
  try {
    return await fn();
  } finally {
    /* 자물쇠는 반드시 푼다. 푸는 데 실패해도 본 작업 결과를 덮지 않도록 조용히
       넘긴다 — TTL 이 지나면 어차피 풀린다. */
    try {
      await ref.set({ busy: admin.firestore.FieldValue.delete() }, { merge: true });
    } catch (e) {
      console.error("[lock] 자물쇠 해제 실패", ref.path, e && e.message);
    }
  }
}

/* 이용 기간이 끝나는 시각 — 결제일 오전 9시(한국 시간). 2026-11-25 고침(약관 제9조② '해지 전까지 매월 같은 날 자동으로 결제').
   전에는 결제한 시각 그대로 한 달 뒤에 끝났고, 갱신 배치(하루 한 번 11시)는 이미 끝난 기간만 결제했다. 그래서 오후에 결제한 회원은 한 달
   뒤 결제일 오후에 기간이 끝난 뒤 다음 날 11시까지 유료 영역이 잠겼고 결제일이 하루 밀렸다. 배치가 몇 초 일찍 돌아도 같은 일이 되풀이됐다.
   이제 기간은 결제일 9시에 끝나고, 갱신 배치(renewSubscriptions)가 결제일 8시 30분에 그날 끝나는 기간을 결제한다. 약관 제2조제6호의 이용
   기간(결제일부터 다음 결제일 전날까지)은 날로 세므로 시각을 맞춰도 날 수는 같다(환불의 이용일수 · 기간 일수도 날로 센다 — refundQuote). */
const PERIOD_END_HOUR = 9;

/** 한 달 뒤의 결제일 오전 9시(한국 시간). day 를 주면 그 날(그 달에 없으면 마지막 날), 주지 않으면 from 의 한국 날짜.
    서버 시계는 세계 표준시라 한국 날짜로 센다 — getDate 로 세면 한국 시간 0~9시에 시작한 기간이 월말에 하루 밀린다
    (3월 31일 8시 → 5월 1일). 31일에 시작한 구독은 짧은 달에는 마지막 날, 그다음 달에는 다시 31일이다(구독 문서 billingDay). */
function addMonth(from, day = 0) {
  const k = new Date(new Date(from).getTime() + KST_OFFSET);          // 한국 시간의 벽시계를 UTC 칸에 담아 센다
  const y = k.getUTCFullYear(), m = k.getUTCMonth() + 1;              // 다음 달(12월의 다음은 Date.UTC 가 이듬해 1월로 넘긴다)
  const last = new Date(Date.UTC(y, m + 1, 0)).getUTCDate();          // 다음 달의 마지막 날
  return new Date(Date.UTC(y, m, Math.min(day || k.getUTCDate(), last), PERIOD_END_HOUR) - KST_OFFSET);
}
/** 한국 날짜의 '일'(1~31) — 구독 문서의 결제일(billingDay)로 적는다. */
const kstDom = (ms) => new Date(new Date(ms).getTime() + KST_OFFSET).getUTCDate();
/* 결제 화면이 보낸 요금제. 고를 것이 하나뿐이라 비어 있으면 member 다. 옛 결제 화면이
   basic · pro 를 보내도 member(월 14,900원)로 받는다 — 금액은 언제나 서버 표(PRICE)에서
   읽는다. 그 밖의 값은 거절한다. */
function planOrThrow(p) {
  if (p == null || p === "") return PLAN_ID;
  const id = planOf(p);
  if (!id) throw new HttpsError("invalid-argument", "요금제를 확인할 수 없습니다.");
  return id;
}
function uidOrThrow(req) {
  const uid = req.auth && req.auth.uid;
  if (!uid) throw new HttpsError("unauthenticated", "로그인이 필요합니다.");
  return uid;
}
const orderId = (uid, tag) =>
  `kosai_${tag}_${uid.slice(0, 12)}_${Date.now().toString(36)}`;

async function writePayment(db, uid, data) {
  return db.collection(`payments/${uid}/items`).add({
    ...data,
    createdAt: admin.firestore.FieldValue.serverTimestamp(),
  });
}

/* ── 결제 메일 보내기 ─────────────────────────────────────────
   글은 위 billingMail 이 만든다. 여기는 받는 사람을 찾고, 보내고, 보낸 사실을 남기는 자리다.

   메일이 실패해도 결제 · 환불은 실패시키지 않는다. 카드는 이미 긁혔거나 취소됐다 — 메일 때문에 그 결과를 오류로 돌려주면
   회원은 결제가 안 된 줄 알고 다시 누른다. 그래서 던지지 않고, 기다리는 시간에도 상한을 둔다(MAIL_TIMEOUT_MS — 메일 서비스가
   멈춰도 결제 응답이 함수 시간 한도에 걸리지 않게).

   보냈는지는 billingMails 에 한 줄씩 남긴다(회원 번호 · 종류 · 성공 여부 · 오류 이름 · 시각 — 주소는 적지 않는다). 함수 기록
   (로그)에는 회원 번호 · 주소 · 카드번호를 찍지 않으므로, 못 보낸 계약 내용 안내를 찾아 다시 보낼 자리가 이 컬렉션이다.
   읽기 · 쓰기는 서버만 한다(firestore.rules 에 규칙이 없는 컬렉션은 막힌다). 결제 기록과 같이 회원 탈퇴 뒤에도 남긴다 —
   계약 내용을 안내했다는 기록이다.

   받는 주소는 계정(Auth)의 주소, 없으면 회원 문서(users/{uid}.email — 이메일을 심기 전에 만들어진 옛 카카오 · 네이버 계정).
   말은 부른 쪽이 정한다(reqLangOf → 구독 문서의 mailLang → 한국어). */
const MAIL_TIMEOUT_MS = Number(process.env.KOSAI_MAIL_TIMEOUT_MS) || 8000;

function withTimeout(p, ms) {
  let t;
  const late = new Promise((_, reject) => {
    t = setTimeout(() => reject(Object.assign(new Error("메일 서비스가 제때 답하지 않았다"), { name: "timeout" })), ms);
  });
  return Promise.race([p, late]).finally(() => clearTimeout(t));
}

async function memberEmail(db, uid) {
  try {
    const u = await admin.auth().getUser(uid);
    if (u && emailOk(u.email)) return String(u.email).trim().toLowerCase();
  } catch (e) { /* 계정을 못 읽으면 회원 문서를 본다 */ }
  try {
    const s = await db.doc(`users/${uid}`).get();
    const e = s.exists && (s.data() || {}).email;
    if (emailOk(e)) return String(e).trim().toLowerCase();
  } catch (e) { /* 둘 다 못 읽으면 보낼 곳이 없다 */ }
  return null;
}

/* 부른 화면이 보낸 말(confirmBilling 은 결제 화면이 보낸다). 없으면 null — 구독 문서의 mailLang 으로 넘어간다. */
function reqLangOf(req) {
  const l = req && req.data && req.data.lang;
  return l === "en" || l === "ko" ? l : null;
}

async function sendMail(db, uid, kind, lang, data) {
  const L = lang === "en" ? "en" : "ko";
  let ok = false, error = null;
  try {
    const to = await memberEmail(db, uid);
    if (!to) {
      error = "no-email";
    } else {
      const mail = billingMail(kind, L, data || {});
      const resend = new Resend(RESEND_API_KEY.value());
      const r = await withTimeout(resend.emails.send({ from: MAIL_FROM, to, subject: mail.subject, html: mail.html }), MAIL_TIMEOUT_MS);
      if (r && r.error) error = String(r.error.name || "send_failed");
      else ok = true;
    }
  } catch (e) {
    error = String((e && e.name) || "send_failed");
  }
  if (!ok) console.error(`[billing-mail] ${kind} 안내 메일을 보내지 못했다: ${error}`);
  try {
    await db.collection("billingMails").add({
      uid, kind, lang: L, ok, error, at: admin.firestore.FieldValue.serverTimestamp(),
    });
  } catch (e) {
    console.error(`[billing-mail] ${kind} 발송 기록을 남기지 못했다: ${(e && e.name) || "error"}`);
  }
  return ok;
}

/* 구독이 끝나면 결제 수단 정보를 지운다 — 개인정보 처리방침(유료판) '결제 수단 식별값(빌링키) · 카드 정보는 구독이 끝나거나
   회원이 탈퇴하면 지체 없이 파기'. 끝나는 길은 넷이다 — 해지 예약 · 이용일수를 뺀 환불이 기간 끝에 닫힐 때(갱신 배치),
   재시도를 모두 실패해 종료될 때(재시도 배치), 결제가 밀린 구독을 해지할 때(cancelSubscription), 청약철회(전액 환불)로 그
   자리에서 끝날 때(requestRefund). 탈퇴는 deleteAccount 가 따로 지운다.
   되살릴 수 있는 상태는 지우지 않는다 — 결제가 밀린 구독(past_due · 카드를 바꾸거나 재시도로 되살아난다)과 해지 예약 중
   기간 안(해지 취소로 이어 간다). 지운 시각을 billingErasedAt 에 남긴다(파기 기록). 새 구독이 시작되면 confirmBilling 이 지운다. */
function eraseBilling() {
  return {
    billingKey: admin.firestore.FieldValue.delete(),
    customerKey: admin.firestore.FieldValue.delete(),
    card: admin.firestore.FieldValue.delete(),
    billingErasedAt: admin.firestore.FieldValue.serverTimestamp(),
  };
}

/* 결제 화면에서 확인받은 사항(staging/checkout.js 의 네 줄 — 개인정보 처리방침 유료판 '결제 화면에서 확인한 사항과 그 일시').
     terms      이용약관 동의          privacy    개인정보 처리방침 확인(동의가 아니라 알린 것을 확인 — 첫 줄에 약관과 함께 있다)
     recurring  정기결제 · 재시도 동의   refund     환불 기준 확인 · 동의        age        만 19세 이상 또는 법정대리인 동의
   결제 화면은 네 줄을 모두 체크해야 결제창을 열고, 그 사실을 같은 탭에 남겨 돌아온 뒤 서버에 항목과 연령 확인을 보낸다.
   서버는 아는 항목만 받고 판(TERMS_VERSION)과 시각은 직접 박는다. 화면이 항목을 보내지 않았으면(옛 결제 화면 · 브라우저가
   탭 저장소를 막은 경우) 빈 목록으로 적는다 — 받지 않은 동의를 받은 것으로 적지 않는다. 연령 확인은 본인 신고다(검증하려면
   본인인증이 필요하다). 첫 결제 때 구독 문서와 첫 결제 기록(5년 보관)에 함께 남긴다. 카드만 바꾸는 길(updateMethod)은 적지 않는다. */
const CHECKOUT_CONSENT_ITEMS = ["terms", "privacy", "recurring", "refund", "age"];
function checkoutConsent(d) {
  const sent = Array.isArray(d && d.agreed) ? d.agreed.map(String) : [];
  return {
    version: TERMS_VERSION,
    items: CHECKOUT_CONSENT_ITEMS.filter((k) => sent.includes(k)),
    adultConfirmed: !!(d && d.adultConfirmed === true),
    at: admin.firestore.FieldValue.serverTimestamp(),
  };
}

/* 결제 메일에 싣는 이번 결제의 값. pay 는 토스 응답(approvedAt), sub 는 카드 정보를 든 구독 값. */
function paidMailData(amount, pay, startMs, endMs, sub) {
  const at = Date.parse((pay && pay.approvedAt) || "");
  return { amount, paidAt: Number.isFinite(at) ? at : startMs, start: startMs, end: endMs, card: (sub && sub.card) || null };
}

/* 환불 메일에 싣는 값 — 환불 견적(refundQuote)과 이용이 끝나는 시각(refundEndsAt) 그대로. card 는 환불 전 구독의 카드다
   (청약철회는 같은 자리에서 카드 정보를 지운다). withdrawal 은 회원 탈퇴에 따른 환불. */
function refundMailData(q, endsAtMs, card, withdrawal) {
  return {
    amount: q.amount, price: q.price, fee: q.fee, penalty: q.penalty, usedDays: q.usedDays, totalDays: q.totalDays,
    why: q.why, chargedToday: !!q.chargedToday, requestedAt: Date.now(), endsAt: endsAtMs,
    card: card || null, withdrawal: !!withdrawal,
  };
}

/* 화면에 보여 줄 결제 내역 줄 수. 월 구독이라 24줄이면 2년이다.
   전부 내려보내면 오래 쓴 사람일수록 창을 열 때마다 느려지는데, 그 아래는
   아무도 안 내려 본다. */
const PAYMENT_PAGE = 24;

/* Firestore 시각을 화면이 읽을 수 있는 글자로 바꾼다.
   함수 응답에 Timestamp 를 그대로 실으면 브라우저에는 {_seconds:…} 라는
   객체로 도착해서 날짜로 못 읽는다 — 내역 표의 '일자' 칸이 비어 버린다. */
const isoOf = (v) =>
  v == null ? null
  : typeof v.toDate === "function" ? v.toDate().toISOString()
  : typeof v === "number" ? new Date(v).toISOString()
  : String(v);

/* 결제 내역 — 본인 것만.

   payments/{uid}/items 는 규칙으로 아무에게도 열지 않았다(서버만 쓴다).
   그래서 본인이 자기 결제 내역을 보는 길이 여기 하나뿐이다.

   토스 식별자(paymentKey·orderId)는 내려보내지 않는다. 화면이 쓸 일이
   없고, 결제 건을 취소할 수 있는 열쇠라 브라우저에 둘 이유가 없다. */
if (PAYMENTS_LIVE) exports.listPayments = onCall(
  { region: REGION, maxInstances: CAP_PUBLIC, cors: true },
  async (req) => {
    const uid = uidOrThrow(req);
    const snap = await admin.firestore()
      .collection(`payments/${uid}/items`)
      .orderBy("createdAt", "desc")
      .limit(PAYMENT_PAGE)
      .get();
    return {
      items: snap.docs.map((d) => {
        const p = d.data();
        return {
          amount: p.amount || 0,
          /* kind 로 화면이 문구를 만든다. description 은 한국어로 굳어 있어
             영어 화면에서 번역할 수가 없다 — 관리자·로그용으로만 둔다. */
          kind: p.kind || null,
          why: p.why || null,
          status: p.status || "paid",
          plan: p.plan || null,
          paidAt: isoOf(p.paidAt),
          createdAt: isoOf(p.createdAt),
        };
      }),
    };
  }
);

/** 빌링키로 즉시 결제. 성공하면 결제 내역을 남기고 payment 객체를 돌려준다. */
/* 결제 한 건을 기록할 때는 '무엇에 대한 결제인가'를 종류(kind)로 남긴다.
   ⚠️ 설명 문장을 한국어로 굳혀 저장하면 영어 화면에서 번역할 방법이 없다.
      화면이 언어에 맞춰 문구를 만들 수 있도록 kind 를 준다. description 은
      관리자 화면·로그에서 사람이 읽기 위한 값으로만 남겨 둔다. */
/* 이번 이용 기간에 실제로 받은 돈. 환불은 이 합계를 기준으로 계산하고(환불 계산의 P),
   이 건들을 취소해 돌려준다 — 요금제의 정가가 아니다.

   요금제가 하나라 보통은 월 구독 한 건(14,900원)이다. 그래도 정가를 다시 쓰지 않는다.
   정가를 바꾸는 날 옛 가격으로 결제한 기간이 남고, 그 기간에 정가를 기준으로 삼으면
   받지도 않은 돈을 기준으로 환불액을 낸다. 요금제를 하나로 합치기 전에 업그레이드
   차액을 낸 기간은 결제가 두 건이다(월 구독 + 차액) — 둘 다 받은 돈이다. */
const paidThisPeriod = (sub) =>
  ((sub && sub.periodPayments) || []).reduce((a, e) => a + (e.amount || 0), 0);

/* 환불에 쓸 결제 건들. 최근 것부터 — 마지막에 받은 돈을 먼저 되돌린다. */
function refundSources(sub) {
  const list = ((sub && sub.periodPayments) || [])
    .filter((e) => e && e.key && e.amount > 0);
  if (list.length) return list.slice().reverse();
  /* periodPayments 가 붙기 전에 만들어진 구독. 월 구독 한 건이 기간 전체를 산 것으로
     본다 — 환불 계산의 P 도 이때는 정가(14,900원)다. 구독 문서의 옛 요금제 값으로
     정가를 찾으면(PRICE["basic"]) 0원이 되어 취소할 몫이 없다. */
  return sub && sub.lastPaymentKey
    ? [{ key: sub.lastPaymentKey, amount: PRICE[PLAN_ID] }] : [];
}

/* extra 는 결제 기록에 함께 남길 칸이다(첫 결제의 동의 기록 consent — checkoutConsent). */
async function charge(db, uid, sub, amount, description, tag, kind, idem, extra = null) {
  /* 숫자가 아니면 부르지 않는다.

     'amount < MIN_CHARGE' 만으로는 못 막는다 — undefined 와 NaN 은 어떤 수와
     비교해도 false 라 그 관문을 그냥 지나가고, 그대로 카드사로 나간다.
     PRICE[plan] 이 undefined 가 되는 경우(구독 문서의 plan 이 우리가 아는 값이
     아닐 때 — planOf 가 null)가 그렇게 새는 길이다. 조용히 넘기지 않고 소리 내어
     멈춘다. */
  if (!Number.isFinite(amount)) {
    console.error("[charge] 금액이 숫자가 아니다", uid, tag, amount);
    throw new HttpsError("internal", "결제 금액을 계산하지 못했습니다.");
  }
  /* 최소 결제 금액보다 작으면 청구하지 않고 멈춘다.

     요금제 변경을 없앤 뒤로 청구는 언제나 요금제 정가다. 전에는 업그레이드 차액이
     기간 마지막 날 몇십 원이 되는 경우를 위해 '청구를 건너뛰고 넘어가기'(null)를
     두었는데, 이제 이 관문에 닿는 금액은 계산이 틀린 것뿐이다. 건너뛰고 넘어가면
     결제 없이 한 달이 열린다. */
  if (amount < MIN_CHARGE) {
    console.error("[charge] 최소 결제 금액보다 작다", uid, tag, amount);
    throw new HttpsError("internal", "결제 금액을 계산하지 못했습니다.");
  }
  /* orderId 에는 시각이 들어가 매번 달라진다. 두 번째 요청을 막는 이름은
     따로 받는다 — idem 이 없으면 토스는 재시도도 새 결제로 받는다. */
  const pay = await toss(`/billing/${sub.billingKey}`, {
    customerKey: sub.customerKey,
    amount,
    orderId: orderId(uid, tag),
    orderName: description,
  }, idem);
  await writePayment(db, uid, {
    amount, description, kind: kind || "subscription",
    status: "paid", plan: sub.plan,
    paymentKey: pay.paymentKey, orderId: pay.orderId,
    paidAt: pay.approvedAt || new Date().toISOString(),
    ...(extra || {}),
  });
  return pay;
}

/* ── 1) 카드 등록 + 첫 결제 ───────────────────────────────── */
/* 결제가 끝나면 회원에게 계약 내용 안내(구독 시작) · 재시도 성공(카드를 바꿔 되살림) 메일을 보낸다(sendMail). 메일의 말은
   결제 화면이 보낸 lang 이고, 구독 문서에 mailLang 으로 적어 둔다 — 갱신 배치 · 환불처럼 화면이 말을 보내지 않는 자리가 그 값을 쓴다. */
if (PAYMENTS_LIVE) exports.confirmBilling = onCall(
  { region: REGION, maxInstances: CAP_PUBLIC, cors: true, secrets: [TOSS_SECRET_KEY, RESEND_API_KEY] },
  async (req) => {
    const uid = uidOrThrow(req);
    const plan = planOrThrow(req.data && req.data.plan);
    const authKey = String((req.data && req.data.authKey) || "").trim();
    const customerKey = String((req.data && req.data.customerKey) || "").trim();
    if (!authKey || customerKey !== uid) {
      // customerKey 는 uid 여야 한다 — 남의 카드로 내 구독을 만들 수 없게.
      throw new HttpsError("invalid-argument", "결제 정보가 올바르지 않습니다.");
    }

    const db = admin.firestore();
    const ref = db.doc(`subscriptions/${uid}`);

    return withLock(db, ref, "billing", async () => {
      const cur = (await ref.get()).data() || null;

      /* 카드만 바꾸는 경우. 이용 중인 사람도 여기로 온다 — 아래 '이미 구독 중'에서
         막아 버리면 카드가 만료됐을 때 바꿀 길이 없어진다. 결제는 하지 않는다.
         여기서 또 받으면 이중 청구다. */
      if (req.data && req.data.updateMethod) {
        /* 카드를 바꿀 수 있는 상태는 둘뿐이다 — 이용 중이거나, 결제가 밀려
           멈춰 있거나. 그 밖에는 바꿔 봐야 아무 일도 일어나지 않는다.

           '문서가 있는가'로 물으면 안 된다. 위 withLock 이 자물쇠를 걸면서
           문서를 먼저 만들기 때문에, 구독이 없는 사람도 {busy} 하나만 든
           문서를 갖게 되어 그 검사를 통과한다. 그러면 plan 도 status 도 없는
           채로 카드만 등록되고, 반쪽짜리 구독 문서가 남는다.

           이미 끝난 구독(expired)도 막는다. 갱신 배치는 status 가 active 인
           것만 집으므로 카드를 새로 걸어도 다시 결제되지 않는다 — 되는 것처럼
           보여 주고 아무 일도 안 하는 쪽이 더 나쁘다. 다시 시작하려면 결제
           화면으로 가야 한다. */
        if (!subActive(cur) && !(cur && cur.status === "past_due")) {
          throw new HttpsError("failed-precondition", "이용 중인 구독이 없습니다.");
        }
        /* 환불이 끝난 구독에는 카드도 새로 걸지 않는다. 오늘 값을 받은 환불은
           자정까지 살아 있어서 그 사이에 여기까지 올 수 있는데, 곧 끝날 구독에
           카드를 등록시키면 다음 달에 긁힐 것처럼 읽힌다. 미리보기는 이미 막고
           있었다 — 서버만 뚫려 있었다. */
        if (refundedAlready(cur)) throw new HttpsError("failed-precondition", "환불이 완료된 구독입니다.");
        const re = await toss("/billing/authorizations/issue", { authKey, customerKey });
        const card = { company: (re.card && re.card.issuerCode) || "", number: (re.card && re.card.number) || "" };
        const patch = { billingKey: re.billingKey, customerKey, card,
                        updatedAt: admin.firestore.FieldValue.serverTimestamp() };
        if (reqLangOf(req)) patch.mailLang = reqLangOf(req);
        let revived = null;                 // 되살린 결제(토스 응답) — 아래에서 재시도 성공 안내를 보낸다
        // 갱신 결제가 실패해 멈춰 있던 구독이라면, 새 카드로 바로 받아 되살린다.
        // 카드만 갈아 끼우고 끝내면 다음 배치가 돌 때까지 하루를 잠긴 채로 둔다.
        if (cur.status === "past_due") {
          const at = new Date();
          /* 요금제는 하나다. 구독 문서에 옛 요금제 값(basic · pro)이 남아 있어도
             member 정가(14,900원)로 받는다 — 갱신 배치 · 재시도 배치와 같은 기준이다.
             예전에는 여기서 예약해 둔 다운그레이드(pendingPlan)를 적용했다. 요금제
             변경을 없애면서 그 칸은 읽지 않고 아래에서 지운다. 모르는 값이면 금액이
             비어 charge 가 카드사를 부르기 전에 멈춘다(planOf 설명). */
          const nextPlan = planOf(cur.plan);
          /* 멱등 이름에 카드(빌링키)를 섞는다.

             날짜만으로 지으면 같은 날 카드 A 로 실패한 뒤 카드 B 로 다시 걸 때
             이름이 똑같아진다. 카드사가 실패한 응답도 그 이름으로 기억한다면
             두 번째 카드는 긁어 보지도 못하고 첫 실패를 돌려받는다 — 카드를
             바꿔도 안 되는, 사용자가 손쓸 수 없는 상태가 된다.

             카드사가 실패 응답을 어떻게 다루는지는 여기서 확인할 수 없다.
             확인할 수 없으면 안전한 쪽으로 짓는다. 빌링키는 카드를 등록할 때마다
             새로 나오므로, 같은 카드로 두 번 누르는 것은 여전히 한 번만 나간다. */
          const pay = await charge(db, uid, { ...cur, ...patch, plan: nextPlan },
            PRICE[nextPlan], `${PLAN_NAME[nextPlan]} 월 구독`, "retry", null,
            `retry_${uid}_${kstDay()}_${String(re.billingKey).slice(-12)}`);
          revived = pay;
          patch.status = "active";
          patch.plan = nextPlan;
          patch.pendingPlan = admin.firestore.FieldValue.delete();
          patch.currentPeriodStart = admin.firestore.Timestamp.fromDate(at);
          patch.currentPeriodEnd = admin.firestore.Timestamp.fromDate(addMonth(at));
          patch.billingDay = kstDom(at);   // 약관 제9조④ — 결제가 완료되면 그날부터 새 이용 기간(결제일도 그날로)
          patch.lastPaymentKey = pay ? pay.paymentKey : null;
          /* 새 주기다 — 지난 주기의 결제 건은 여기서 끊는다. 안 끊으면 환불이
             이미 다 쓴 지난달 결제까지 기준에 넣고, 그 건을 취소하려 든다. */
          patch.periodPayments = pay
            ? [{ key: pay.paymentKey, amount: PRICE[nextPlan], from: at.getTime() }] : [];
          patch.refundDone = admin.firestore.FieldValue.delete();
          /* 밀렸던 흔적도 같이 지운다. 남겨 두면 다음 달에 카드가 거절될 때
             재시도 횟수가 지난달 것에서 이어져, 네 번 줘야 할 기회를 한두 번만
             주고 구독을 끊어 버린다. failedAt 도 마찬가지로 지난 실패 날짜를
             가리키고 있어, 재시도 일정이 엉뚱한 날로 잡힌다. */
          patch.failedAt = admin.firestore.FieldValue.delete();
          patch.retryCount = admin.firestore.FieldValue.delete();
        }
        await ref.set(patch, { merge: true });
        /* 되살렸으면 재시도 성공 안내를 보낸다(재시도 배치가 되살린 것과 같은 메일). 카드만 바꾼 것은 결제가 없어 보내지 않는다. */
        if (revived) {
          await sendMail(db, uid, "revive", patch.mailLang || cur.mailLang,
            paidMailData(PRICE[patch.plan], revived, patch.currentPeriodStart.toMillis(), patch.currentPeriodEnd.toMillis(), patch));
        }
        // 되살렸으면 그때 적은 요금제(member)를 돌려준다 — 옛 값이 여기서 member 로 바뀐다.
        return { ok: true, plan: patch.plan || planOf(cur.plan) || PLAN_ID, updated: true };
      }

      /* 이용 중인 구독 위에 또 결제하지 않는다. 돈을 두 번 받는 자리다.

         예외는 '환불이 끝난 구독' 하나뿐이다. 오늘 값을 받은 환불은 그 구독을
         자정까지 살려 두므로 subActive 가 여전히 참인데, 돈은 이미 돌려줬으니
         다시 시작하려면 새로 결제하는 수밖에 없다. 겹치는 하루는 아래에서
         기간 끝에 붙여 돌려준다.

         해지 예약(cancelAtPeriodEnd)은 예외가 아니다. 한때 열어 뒀는데,
         그러면 이런 일이 난다 —

           1일  결제(1일~31일)
           5일  해지 예약. 31일까지는 그대로 이용한다.
           7일  결제 화면으로 들어와 다시 결제

         새 기간은 '지금부터 addMonth(이전 기간 끝)' 이라 7일~61일, 54일이
         된다. 돈은 두 달치를 받았으니 날 수는 맞지만, periodPayments 가 방금
         받은 한 건으로 갈아엎어져 첫 달 결제는 환불 대상에서 사라진다. 그날
         환불하면 54일 기간에 한 달치만 얹힌 셈으로 계산돼, 사용자는 남은
         첫 달 값을 영영 돌려받지 못한다.

         해지 예약을 되돌리는 길은 이미 있다 — 구독 관리의 '해지 취소'
         (resumeSubscription)다. 공짜이고 즉시 반영된다. 결제가 필요한 길은
         하나도 없으므로, 여기서는 막고 그쪽으로 안내한다. */
      if (subActive(cur) && !cur.refundedAt) {
        throw new HttpsError("already-exists", cur.cancelAtPeriodEnd
          ? "해지가 예약된 구독이 있습니다. 구독 관리에서 해지를 취소해 주시기 바랍니다."
          : "이미 이용 중인 구독이 있습니다.");
      }

      const issued = await toss("/billing/authorizations/issue", { authKey, customerKey });
      const now = new Date();

      /* 이용은 지금부터. 이전 구독과 겹치는 시간은 기간 끝에 붙여 돌려준다.

         환불한 날 다시 시작하는 사람이 여기로 온다. 이용일수를 뺀 환불(7일 이내
         열람 · 7일 경과)은 오늘을 이용일로 넣어 오늘 값을 받았고, 그 구독은 오늘
         자정까지 살아 있다. 거기에 새 구독까지 오늘부터 시작하니 같은 하루를 두 번
         내는 셈이다.

         그 시간을 앞에서 빼지 않고 뒤에 붙인다.

           start  지금
           end    addMonth(이전 구독이 끝나는 시점)   ← 겹친 만큼 뒤로 밀린다

           9월 1일 14시 이용일수를 뺀 환불 → 같은 날 15시 다시 결제
             오늘    바로 열린다(새 구독도 지금부터다).
             기간    9월 2일 0시를 기준으로 한 달 — 10월 2일 0시까지.
                     오늘 남은 시간만큼 뒤에서 더 받는다.

         앞에서 빼는 방식(새 구독을 내일 0시부터 시작)도 날 수는 맞지만, 결제한
         사람이 아직 시작하지 않은 기간을 들고 있게 된다. 환불의 '결제일부터 7일'과
         '이번 기간에 열었는가'가 결제 시각이 아니라 다음 날 0시부터 세어진다.
         뒤에 붙이면 기간은 언제나 결제 시각에서 시작한다.

         이전 구독이 이미 끝났으면(청약철회로 전액을 돌려주며 그 자리에서 닫힌
         경우, 또는 처음 가입) 겹치는 시간이 없으므로 그냥 한 달이다 — max 가
         그 두 갈래를 한 줄로 처리한다. */
      const prevEnd = cur && cur.currentPeriodEnd ? cur.currentPeriodEnd.toMillis() : 0;
      const start = now;
      const end = addMonth(new Date(Math.max(now.getTime(), prevEnd)));
      const billingDay = kstDom(Math.max(now.getTime(), prevEnd));   // 매월 같은 날(약관 제9조②) — 31일이면 짧은 달 뒤에 다시 31일
      const sub = {
        billingKey: issued.billingKey, customerKey, plan,
        card: { company: (issued.card && issued.card.issuerCode) || "", number: (issued.card && issued.card.number) || "" },
      };
      /* 결제 화면에서 확인받은 사항 — 첫 결제 기록과 구독 문서에 함께 남긴다(checkoutConsent 설명). */
      const consent = checkoutConsent(req.data);
      const mailLang = reqLangOf(req) || (cur && cur.mailLang) || "ko";
      const pay = await charge(db, uid, sub, PRICE[plan], `${PLAN_NAME[plan]} 월 구독`, "new", null,
        `new_${uid}_${plan}_${kstDay()}`, { consent });

      await ref.set({
        ...sub,
        status: "active",
        currentPeriodStart: admin.firestore.Timestamp.fromDate(start),
        currentPeriodEnd: admin.firestore.Timestamp.fromDate(end),
        billingDay,
        cancelAtPeriodEnd: false,
        /* 환불하고 다시 시작한 경우엔 시작일도 새로 본다. 지난 구독은 돈까지
           돌려주고 끝냈는데 '구독 시작일' 만 그때로 남으면 이어진 것처럼 읽힌다. */
        startedAt: (cur && !cur.refundedAt && cur.startedAt) || admin.firestore.Timestamp.fromDate(start),
        lastPaymentKey: pay ? pay.paymentKey : null,
        /* 이번 주기에 받은 돈. 환불이 이 목록을 보고 계산하고 취소한다.
           from 은 그 돈이 사는 기간의 시작이다 — 월 구독은 주기 전체를 산다. */
        periodPayments: pay
          ? [{ key: pay.paymentKey, amount: PRICE[plan], from: start.getTime() }] : [],
        /* 지난 구독이 남긴 표시를 전부 지운다. merge 로 쓰기 때문에 안 지우면
           그대로 붙어 있는다 — 특히 refundedAt 이 남으면 방금 결제한 구독이
           '환불 완료' 로 보이고, 해지·환불이 전부 막힌다.
           환불한 날 다시 시작하는 사람이 바로 여기로 온다. */
        refundedAt: admin.firestore.FieldValue.delete(),
        canceledAt: admin.firestore.FieldValue.delete(),
        failedAt: admin.firestore.FieldValue.delete(),
        /* 결제가 밀려 멈춰 있던 사람이 카드를 바꾸는 대신 결제 화면에서 새로
           결제하면 여기로 온다. 재시도 횟수를 안 지우면 다음 달 거절 때
           남은 기회가 그만큼 줄어든 채로 시작한다. */
        retryCount: admin.firestore.FieldValue.delete(),
        /* 지난 환불에서 '어디까지 취소했는지' 적어 둔 기록. 새 구독에 그대로
           남으면 다음 환불이 이미 취소한 것으로 알고 건너뛴다 — 돈을 안 돌려주고
           끝난다. 주기가 새로 시작하는 자리마다 반드시 지운다. */
        refundDone: admin.firestore.FieldValue.delete(),
        pendingPlan: admin.firestore.FieldValue.delete(),   // 옛 요금제 변경 예약
        /* 지난 구독이 끝날 때 결제 수단을 지운 기록(eraseBilling) — 새 카드가 들어왔으니 지운다. */
        billingErasedAt: admin.firestore.FieldValue.delete(),
        consent, mailLang,
        updatedAt: admin.firestore.FieldValue.serverTimestamp(),
      }, { merge: true });

      /* 계약 내용 안내(전자상거래법 제13조제2항). 못 보내도 결제는 끝난 것이다 — sendMail 은 던지지 않는다. */
      await sendMail(db, uid, "new", mailLang, paidMailData(PRICE[plan], pay, start.getTime(), end.getTime(), sub));

      return { ok: true, plan };
    });
  }
);

/* ── 2) 요금제 변경 — 없앴다(2026-11-24) ────────────────────────
   요금제가 하나라 바꿀 것이 없다. 업그레이드(남은 기간의 차액을 바로 결제) ·
   다운그레이드(다음 결제일부터 바꾸는 예약 pendingPlan)와 그 함수(changePlan)를
   지웠다. 옛 구독 문서에 pendingPlan 이 남아 있어도 아무 데서도 읽지 않고, 구독을
   다시 쓰는 자리(결제 · 갱신 · 재시도 · 해지 · 환불 · 탈퇴)에서 지운다.
   ─────────────────────────────────────────────────────────── */

/* ── 3) 해지 / 해지 취소 ─────────────────────────────────────
   해지는 '지금 끊기'가 아니라 '갱신 안 함'이다. 이미 결제한 기간은 그대로 쓴다.
   ─────────────────────────────────────────────────────────── */
/* 돈이 나가지는 않지만 자물쇠를 잡는다.

   결제와 겹친다. 새 구독을 만드는 사이에 해지가 들어오면 방금 결제한 구독이
   해지 예약된 채로 시작한다. 환불 · 갱신과도 겹친다 — 환불이 구독을 닫는
   사이에 해지 예약이 끼어들면 두 쓰기가 서로의 값을 덮는다. */
if (PAYMENTS_LIVE) exports.cancelSubscription = onCall({ region: REGION, maxInstances: CAP_PUBLIC, cors: true }, async (req) => {
  const uid = uidOrThrow(req);
  const db = admin.firestore();
  const ref = db.doc(`subscriptions/${uid}`);
  return withLock(db, ref, "cancel", async () => {
    const sub = (await ref.get()).data();
    /* 결제가 밀려 멈춘 구독도 여기서 끊는다.

       재시도를 넣기 전에는 past_due 가 그냥 방치되다 기간이 지나 닫혔으므로
       해지할 것도 없었다. 지금은 다르다 — 1·3·5·7일째에 카드를 다시 긁는다.
       그만두겠다는 사람에게 멈출 방법을 주지 않으면, 원치 않는 달의 요금이
       일주일 안에 청구될 수 있다. 약관에 적어 둔 '언제든지 해지' 와도 어긋난다.

       이 경우는 예약이 아니라 즉시 종료다. 이미 낸 달은 다 썼고 다음 달 값은
       받지 못했으므로, 남겨서 지킬 이용 기간이 없다. */
    if (sub && sub.status === "past_due") {
      await ref.set({
        status: "expired", cancelAtPeriodEnd: true,
        pendingPlan: admin.firestore.FieldValue.delete(),   // 옛 요금제 변경 예약
        canceledAt: admin.firestore.FieldValue.serverTimestamp(),
        // 재시도 일정을 지운다. 남으면 배치가 이 문서를 다시 집을 근거가 된다.
        failedAt: admin.firestore.FieldValue.delete(),
        retryCount: admin.firestore.FieldValue.delete(),
        ...eraseBilling(),          // 구독이 끝났다 — 결제 수단 정보를 지운다
        updatedAt: admin.firestore.FieldValue.serverTimestamp(),
      }, { merge: true });
      return { ok: true, stopped: true };
    }
    if (!subActive(sub)) throw new HttpsError("failed-precondition", "이용 중인 구독이 없습니다.");
    if (refundedAlready(sub)) throw new HttpsError("failed-precondition", "환불이 완료된 구독입니다.");
    /* 응답에 droppedPlan('취소된 변경 예약')을 더는 싣지 않는다 — 요금제 변경이
       없어져 취소될 예약이 없다. 옛 문서에 남은 예약 칸은 여기서 지운다. */
    await ref.set({
      cancelAtPeriodEnd: true, canceledAt: admin.firestore.FieldValue.serverTimestamp(),
      pendingPlan: admin.firestore.FieldValue.delete(),
      updatedAt: admin.firestore.FieldValue.serverTimestamp(),
    }, { merge: true });
    return { ok: true };
  });
});

// 해지 취소도 같은 자물쇠를 잡는다 — 위 cancelSubscription 설명 참고.
if (PAYMENTS_LIVE) exports.resumeSubscription = onCall({ region: REGION, maxInstances: CAP_PUBLIC, cors: true }, async (req) => {
  const uid = uidOrThrow(req);
  const db = admin.firestore();
  const ref = db.doc(`subscriptions/${uid}`);
  return withLock(db, ref, "resume", async () => {
    const sub = (await ref.get()).data();
    if (!subActive(sub)) throw new HttpsError("failed-precondition", "이용 중인 구독이 없습니다.");
    if (refundedAlready(sub)) throw new HttpsError("failed-precondition", "환불이 완료된 구독입니다.");
    await ref.set({
      cancelAtPeriodEnd: false, canceledAt: null,
      updatedAt: admin.firestore.FieldValue.serverTimestamp(),
    }, { merge: true });
    return { ok: true };
  });
});

/* ── 4) 환불 ─────────────────────────────────────────────────
   약관 · 결제 화면 · 자주 묻는 질문에 고지한 기준 그대로 계산한다(2026-11-24 사장
   "7일 이내 환불할 때는 이용일수만 차감하고 환불. 7일 이후 환불은 이용일수 차감하고
   결제가격의 10%만큼 떼고 환불"). 문구와 계산이 어긋나면 그건 그냥 거짓말이 된다.
   시연(staging/demo-backend.js)도 같은 식을 쓴다.

     P         이번 이용 기간에 실제로 받은 금액(paidThisPeriod · 없으면 정가 14,900원)
     total     그 이용 기간의 일수 = 끝나는 날 − 시작한 날(한국 시간 날짜 · 28~31일)
     elapsed   오늘 − 시작한 날
     usedDays  시작한 날부터 환불을 신청한 날까지(둘 다 넣는다) = min(total, elapsed + 1)
     fee       이용한 날의 이용료 = floor(P × usedDays ÷ total)
               — 빼는 돈이라 1원 미만은 버린다(회원에게 유리한 쪽)
     penalty   위약금 = floor(P × 10%) — 14,900원이면 1,490원

     결제일부터 7일 이내(elapsed ≤ 7 — 결제한 날은 세지 않는다)
       · 유료 영역을 열지 않았다   P(전액)                    why withdraw  이용은 지금 끝난다
       · 열었다                    P − fee                    why early     이용은 오늘 자정까지
     7일이 지났다                  max(0, P − fee − penalty)  why late      이용은 오늘 자정까지

     예(30일 기간 · 14,900원)  3일째 · 열람 있음 13,410원 / 10일째 8,444원 /
                               27일째 0원(환불 없음) / 2일째 · 열람 없음 14,900원

   오늘을 이용일로 넣었으면(early · late) 오늘은 끝까지 쓰게 둔다. 돈과 이용 기간이
   같은 하루를 가리켜야 한다 — 오늘 값을 받아 놓고 이용을 끊으면 대가는 받고 물건은
   회수하는 셈이다. 전액을 돌려주는 청약철회는 지금 끝낸다.

   계산한 금액이 0원이면 돌려줄 것이 없다. 환불 신청은 실행하지 않고(requestRefund 가
   거절한다) 회원에게 더 청구하지도 않는다. 해지하면 다음 결제일부터 이용료가
   청구되지 않는다 — 화면이 미리 보기(refundPreview)에서 그렇게 안내한다.

   전에는 하루 열람 한도에 맞춰 '오늘 리포트를 열었는가' 로 오늘을 셀지 정했고, 7일이
   지나면 남은 기간분에서 수수료 10%를 뗐다(9,900원 · 30일 · 10일째 → 5,940원). 요금제를
   하나로 합치며 위 기준으로 바꿨다. 옛 결제 내역의 환불 사유(why: used · left)는 화면이
   이름표로 읽는다.
   ─────────────────────────────────────────────────────────── */
const KST_OFFSET = 9 * 3600 * 1000;
/* 한국 시간 기준으로 며칠째인가(1970-01-01 = 0). 날짜끼리 빼면 날 수가 된다. */
const kstDayNo = (ms) => Math.floor((ms + KST_OFFSET) / 86400000);
/* 날짜 번호 → '2026-11-24'. 열람 기록 문서 이름에 쓰는 날짜(kstDay)와 같은 글자다. */
const kstDayName = (n) => new Date(n * 86400000).toISOString().slice(0, 10);
/* 오늘이 끝나는 순간 = 내일 0시(KST). 오늘 값을 받았을 때 여기까지 열어 준다. */
const kstEndOfToday = (ms = Date.now()) =>
  new Date((kstDayNo(ms) + 1) * 86400000 - KST_OFFSET);

/* 구독 문서의 시각(Timestamp · 밀리초 · 글자)을 밀리초로. 읽을 수 없으면 NaN. */
const msOf = (v) =>
  v == null ? NaN
  : typeof v.toMillis === "function" ? v.toMillis()
  : typeof v === "number" ? v : Date.parse(v);

/* 이번 이용 기간(startMs 이후)에 리포트의 유료 영역을 한 번이라도 열었는가.

   열람 기록은 하루에 한 문서다(report_reads/{uid}_{날짜} · recordRead). 기간의 날짜마다
   문서를 이름으로 읽는다 — 이용 기간이 한 달이라 많아야 32개다.

   전에는 uid 와 updatedAt 을 함께 거는 질의(같다 + 이후)를 썼다. 그런 질의는
   파이어스토어에 복합 색인이 있어야 도는데 저장소에 색인 설정이 없다. 결제를 켜는 날
   환불 견적 · 환불 · 회원 탈퇴가 '색인이 필요하다' 는 오류로 멈출 자리였다 — 탈퇴는
   환불 계산이 먼저라 유료 회원이 탈퇴를 못 하게 된다. 이름으로 읽으면 색인이 필요 없다.

   시작한 날의 문서에는 결제하기 전의 열람(같은 날 앞선 구독)이 섞일 수 있다. 그날은
   마지막으로 연 시각(lastAt — 다시 연 것 포함)이 시작 시각 뒤일 때만 센다. lastAt 이
   없는 옛 문서는 updatedAt 을 본다. 그 뒤의 날은 기간 안이라 열람이 있으면 센다. */
async function viewedSince(db, uid, startMs) {
  const first = kstDayNo(startMs);
  const last = Math.min(kstDayNo(Date.now()), first + 40);
  if (last < first) return false;
  const refs = [];
  for (let n = first; n <= last; n++) refs.push(db.doc(`report_reads/${uid}_${kstDayName(n)}`));
  const snaps = await db.getAll(...refs);
  return snaps.some((s, i) => {
    const d = (s && s.exists && s.data()) || null;
    if (!d || !Array.isArray(d.tickers) || !d.tickers.length) return false;
    if (i > 0) return true;
    const lastAt = typeof d.lastAt === "number" ? d.lastAt : msOf(d.updatedAt);
    return lastAt >= startMs;
  });
}

/* 환불 금액 계산 — 위 표 그대로.
   환불 신청 · 환불 견적 · 회원 탈퇴가 같은 계산을 써야 한다. 여러 곳에 따로 적으면
   언젠가 한쪽만 고치고 지나가고, 그러면 고지한 기준과 실제가 어긋난다.

   돌려주는 값 — amount(환불 금액) · why · reason · chargedToday(오늘을 이용일로
   넣었는가 = why 가 withdraw 가 아니다) · price(P) · usedDays · totalDays · fee ·
   penalty(청약철회면 fee · penalty 는 0). 화면이 계산을 그대로 보여 줄 수 있게 준다. */
async function refundQuote(db, uid, sub) {
  if (!sub || !sub.lastPaymentKey) {
    return { amount: 0, why: null, reason: "", chargedToday: false,
             price: 0, usedDays: 0, totalDays: 0, fee: 0, penalty: 0 };
  }
  const startMs = msOf(sub.currentPeriodStart);
  const endMs = msOf(sub.currentPeriodEnd);
  if (!Number.isFinite(startMs) || !Number.isFinite(endMs)) {
    /* 기간을 모르면 이용일수를 셀 수 없다. 어림으로 계산해 돈을 움직이지 않는다 —
       탈퇴도 이 자리에서 멈추고 문의로 안내한다(deleteAccount). */
    console.error(`[refund] 이용 기간을 읽을 수 없다 uid=${uid}`);
    throw new HttpsError("failed-precondition",
      "이용 기간을 확인할 수 없습니다. hello@kosai.kr로 문의해 주시기 바랍니다.");
  }
  /* 기준은 요금제의 정가가 아니라 이번 기간에 실제로 받은 돈이다(paidThisPeriod 설명).
     결제 건 기록이 없는 옛 구독만 정가로 센다. */
  const price = paidThisPeriod(sub) || PRICE[PLAN_ID];
  const total = Math.max(1, kstDayNo(endMs) - kstDayNo(startMs));
  const elapsed = Math.max(0, kstDayNo(Date.now()) - kstDayNo(startMs));
  const usedDays = Math.min(total, elapsed + 1);
  const within = elapsed <= REFUND_WINDOW_DAYS;
  const base = { price, usedDays, totalDays: total };

  if (within && !(await viewedSince(db, uid, startMs))) {
    return { ...base, amount: price, fee: 0, penalty: 0, why: "withdraw",
             reason: "청약철회(7일 이내·미열람)", chargedToday: false };
  }
  const fee = Math.floor(price * usedDays / total);
  if (within) {
    return { ...base, amount: Math.max(0, price - fee), fee, penalty: 0, why: "early",
             reason: "7일 이내 환불(이용일수 차감)", chargedToday: true };
  }
  const penalty = Math.floor(price * REFUND_PENALTY_PCT / 100);
  return { ...base, amount: Math.max(0, price - fee - penalty), fee, penalty, why: "late",
           reason: "7일 경과 환불(이용일수·위약금 차감)", chargedToday: true };
}

/* 이용이 끝나는 시각. 환불 견적과 환불 실행이 같은 값을 써야 한다 — 확인 창에 적은
   '언제까지 이용' 과 실제가 달라지면 안 된다. 오늘을 이용일로 넣었으면 오늘 자정까지,
   아니면(청약철회) 지금. */
const refundEndsAt = (q) => (q.chargedToday ? kstEndOfToday() : new Date());

/* 한 기간에 결제가 여러 건일 수 있다(요금제를 하나로 합치기 전의 월 구독 +
   업그레이드 차액). 카드사는 결제 건 하나를 그 건의 금액 안에서만 취소해 준다.
   그래서 최근 건부터 차례로, 각 건의 금액만큼만 취소해 합계를 맞춘다. 요금제가
   하나인 지금은 보통 한 건이지만 이 구조는 그대로 둔다.

   건마다 내역을 따로 남긴다. 취소가 둘로 나가면 카드 명세서에도 둘로 찍히므로,
   한 줄로 뭉뚱그리면 명세서와 우리 내역이 안 맞는다.

   중간에 실패하면 거기서 멈추고 던진다. 이미 나간 취소는 내역에 남아 있으므로
   얼마가 돌아갔는지는 확인할 수 있다 — 실패했다고 기록을 지우면 돈은 나갔는데
   흔적이 없어진다. */
async function doRefund(db, uid, ref, sub, q) {
  /* 취소가 여러 건으로 나가는데 중간에 실패할 수 있다. 첫 건은 이미 카드사에서
     취소됐는데 둘째에서 끊기면, 다시 눌렀을 때 첫 건을 또 취소하려 든다.

     그래서 나간 취소를 그때그때 구독 문서에 적는다(refundDone). 다시 오면 적힌
     만큼 건너뛰고 남은 것만 낸다. 토스에도 같은 이름으로 보내므로, 우리 기록이
     날아간 최악의 경우에도 카드사가 두 번 취소하지는 않는다. */
  const done = ((sub && sub.refundDone) || []).slice();
  const takenOf = (key) => done.reduce((a, d) => a + (d.key === key ? d.amount : 0), 0);
  let rest = q.amount - done.reduce((a, d) => a + d.amount, 0);

  for (const src of refundSources(sub)) {
    if (rest <= 0) break;
    const room = src.amount - takenOf(src.key);     // 이 건에서 아직 취소 안 한 몫
    const take = Math.min(rest, room);
    if (take <= 0) continue;
    await toss(`/payments/${src.key}/cancel`, {
      cancelReason: q.reason, cancelAmount: take,
    }, `refund_${uid}_${src.key}_${take}`);
    /* 나가자마자 적는다. 이 줄과 취소 사이에서 죽으면 기록에는 안 남지만,
       토스가 같은 이름을 기억하고 있어 다시 취소되지는 않는다. */
    done.push({ key: src.key, amount: take });
    await ref.set({ refundDone: done }, { merge: true });
    await writePayment(db, uid, {
      amount: -take, description: `환불 · ${q.reason}`,
      kind: "refund", why: q.why || null, status: "refunded",
      plan: sub.plan, paymentKey: src.key, paidAt: new Date().toISOString(),
    });
    rest -= take;
  }
  if (rest > 0) {
    // 여기 오면 계산이 받은 돈보다 큰 금액을 냈다는 뜻이다. 조용히 넘기면
    // 사용자는 덜 받은 줄 모른다.
    console.error("[refund] 취소하지 못한 잔액", uid, "계산", q.amount, "남음", rest);
    throw new HttpsError("internal", "환불을 끝까지 처리하지 못했습니다. hello@kosai.kr로 문의해 주시기 바랍니다.");
  }
}

if (PAYMENTS_LIVE) exports.requestRefund = onCall(
  { region: REGION, maxInstances: CAP_PUBLIC, cors: true, secrets: [TOSS_SECRET_KEY, RESEND_API_KEY] },
  async (req) => {
    const uid = uidOrThrow(req);
    const db = admin.firestore();
    const ref = db.doc(`subscriptions/${uid}`);
    /* 사용자가 확인 창에서 본 금액. 화면이 미리 물어본 값을 그대로 되돌려준다.
       없으면(옛 화면) 그냥 진행하고, 있는데 다르면 실행하지 않는다. */
    const expect = Number((req.data && req.data.expectAmount) ?? NaN);

    return withLock(db, ref, "refund", async () => {
      const sub = (await ref.get()).data();
      if (!subActive(sub)) throw new HttpsError("failed-precondition", "이용 중인 구독이 없습니다.");
      if (!sub.lastPaymentKey) throw new HttpsError("failed-precondition", "환불할 결제 건이 없습니다.");
      if (refundedAlready(sub)) throw new HttpsError("failed-precondition", "이미 환불이 완료되었습니다.");

      const q = await refundQuote(db, uid, sub);
      const amount = q.amount;
      if (amount <= 0) throw new HttpsError("failed-precondition", "환불 가능한 금액이 없습니다.");

      /* 보여준 금액으로만 실행한다. 확인 창을 띄운 뒤에도 금액이 바뀔 수 있다 —
         7일 이내에 열람 없이 전액이 나오던 사람이 그 사이 리포트를 한 건 열면
         이용일수를 빼는 환불이 되고, 확인 창을 연 채 자정을 넘기면 이용일이
         하루 늘거나 7일 경계를 넘는다. 그대로 진행하면 사용자는 본 적 없는
         금액을 받는다 — 새 금액을 알려 주고 다시 묻게 한다. */
      if (Number.isFinite(expect) && expect !== amount) {
        throw new HttpsError("failed-precondition",
          `환불 금액이 ${amount.toLocaleString("ko-KR")}원으로 변경되었습니다. 다시 확인해 주시기 바랍니다.`,
          { amount });
      }
      await doRefund(db, uid, ref, sub, q);

      /* 오늘 값을 받았으면(이용일수를 뺀 환불) 오늘은 끝까지 쓰게 둔다. 안
         받았으면(청약철회 · 전액) 지금 끝낸다. 돈과 이용 기간이 같은 하루를
         가리켜야 한다 — 오늘 값을 받아 놓고 이용을 끊으면 대가는 받고 물건은
         회수하는 셈이고, 전액을 돌려주고 열어 두면 남은 날을 공짜로 주는 셈이다.

         q 를 다시 계산하지 않고 그대로 쓴다. 위에서 이미 그 값으로 돈을
         계산했으므로, 여기서 다시 세면 돈과 이용 기간이 다른 판정을 따른다. */
      const endAt = refundEndsAt(q);

      /* status 는 "refunded" 가 아니라 "active" 로 둔다.

         subActive 가 status === "active" 를 요구하므로, 여기서 "refunded" 로
         적으면 currentPeriodEnd 를 자정으로 미뤄 놔도 이용은 그 자리에서
         끊긴다 — 오늘 값을 받아 놓고 못 쓰게 하는 셈이다.

         대신 cancelAtPeriodEnd 를 세워 둔다. 다음 날 갱신 배치가 기간이 지난
         이 문서를 집어 cancelAtPeriodEnd 를 보고 카드를 긁지 않고 "expired"
         로 닫는다(해지 예약과 같은 길이다).

         '환불이 끝났다' 는 refundedAt 이 말한다. 그 값이 있으면 해지 ·
         재환불이 전부 막힌다(refundedAlready).
         청약철회는 endAt 이 지금이라 곧바로 닫힌다. */
      await ref.set({
        status: "active", cancelAtPeriodEnd: true,
        pendingPlan: admin.firestore.FieldValue.delete(),   // 옛 요금제 변경 예약
        currentPeriodEnd: admin.firestore.Timestamp.fromDate(endAt),
        refundedAt: admin.firestore.FieldValue.serverTimestamp(),
        /* 청약철회(전액)는 그 자리에서 구독이 끝난다 — 결제 수단 정보를 지운다(eraseBilling). 오늘 자정까지 쓰는 환불은
           다음 날 갱신 배치가 구독을 닫을 때 지운다. */
        ...(q.chargedToday ? {} : eraseBilling()),
        updatedAt: admin.firestore.FieldValue.serverTimestamp(),
      }, { merge: true });

      /* 환불 안내 — 환불 금액 · 계산 내역 · 환불 수단 · 이용 종료 시점. 못 보내도 환불은 끝난 것이다(sendMail 은 던지지 않는다). */
      await sendMail(db, uid, "refund", reqLangOf(req) || sub.mailLang,
        refundMailData(q, endAt.getTime(), sub.card, false));

      return { ok: true, amount, why: q.why, endsAt: endAt.toISOString() };
    });
  }
);

/* ── 4-1) 환불 견적 ──────────────────────────────────────────
   확인 창에 금액을 적어 주려고 있다. 돈을 건드리지 않고 계산만 한다.

   여태 확인 창에는 "이용하신 일수를 차감해 산정됩니다" 만 있고 금액이 없었다.
   누른 다음에야 얼마인지 알았고, 그 사이 리포트를 한 건 열면 확인할 때와 다른
   금액이 나갔다. 여기서 받은 값을 requestRefund 에 그대로 되돌려주면, 달라진
   경우 실행하지 않고 다시 묻는다.

   금액과 함께 계산에 쓴 값(price · usedDays · totalDays · fee · penalty)을 준다 —
   화면이 '결제금액 − 이용하신 날의 이용료 − 위약금' 을 그대로 보여 줄 수 있게.
   0원이면 오류로 막지 않고 0원을 준다. 화면은 그 자리에서 '환불 가능한 금액이
   없습니다' 와 해지를 안내한다(실행은 requestRefund 가 거절한다).
   ─────────────────────────────────────────────────────────── */
if (PAYMENTS_LIVE) exports.refundPreview = onCall({ region: REGION, maxInstances: CAP_PUBLIC, cors: true }, async (req) => {
  const uid = uidOrThrow(req);
  const db = admin.firestore();
  const sub = (await db.doc(`subscriptions/${uid}`).get()).data();
  if (!subActive(sub)) throw new HttpsError("failed-precondition", "이용 중인 구독이 없습니다.");
  if (refundedAlready(sub)) throw new HttpsError("failed-precondition", "이미 환불이 완료되었습니다.");
  const q = await refundQuote(db, uid, sub);
  const endAt = refundEndsAt(q);
  return {
    amount: q.amount, why: q.why || null, reason: q.reason || "",
    chargedToday: !!q.chargedToday, endsAt: endAt.toISOString(),
    price: q.price, usedDays: q.usedDays, totalDays: q.totalDays,
    fee: q.fee, penalty: q.penalty,
  };
});

/* ── 5) 정기결제 갱신 ────────────────────────────────────────
   매일 한국 시간 8시 30분에 돌며 오늘(한국 날짜) 끝나는 기간을 결제한다 — 기간은 결제일 9시에 끝나므로(addMonth) 끝나기 전에
   결제되고, 결제일이 밀리지 않는다(약관 제9조② '매월 같은 날'). 2026-11-25 전에는 11시에 돌며 이미 끝난 기간만 결제해, 오후에
   결제한 회원은 결제일 오후부터 다음 날 11시까지 잠기고 결제일이 하루 밀렸다. 해지 예약 · 이용일수 환불의 종료는 기간이 실제로
   끝난 뒤에만 닫는다(오늘 오후에 끝나는 것은 내일 배치가 닫는다 — 이용 권한은 currentPeriodEnd 에서 저절로 닫힌다).
   ─────────────────────────────────────────────────────────── */
if (PAYMENTS_LIVE) exports.renewSubscriptions = onSchedule(
  // 카드를 긁으려면 토스 키, 실패를 알리려면 메일 키가 필요하다. 부르는 함수가
  // 쓰는 열쇠를 여기서 선언하지 않으면 그 자리에서 터진다.
  /* timeoutSeconds — 한 회원마다 카드사 호출과 안내 메일을 기다린다. 기본 한도(60초)로는 하루 대상이 수십 명만 되어도 중간에
     끊겨, 끊긴 뒤의 회원은 다음 날로 밀린다. 9분(540초)을 준다. */
  { region: REGION, maxInstances: CAP_SCHEDULE, schedule: "30 8 * * *", timeZone: "Asia/Seoul", timeoutSeconds: 540,
    secrets: [TOSS_SECRET_KEY, RESEND_API_KEY] },
  async () => {
    const db = admin.firestore();
    const now = new Date();
    /* 오늘(한국 날짜) 안에 끝나는 기간 — 이미 끝난 것과 오늘 9시에 끝날 것. 내일 0시 앞까지. */
    const todayEnd = kstEndOfToday(now.getTime());
    const due = await db.collection("subscriptions")
      .where("status", "==", "active")
      .where("currentPeriodEnd", "<", admin.firestore.Timestamp.fromDate(todayEnd))
      .limit(400).get();
    console.log(`[renew] 대상 ${due.size}건`);

    const failed = [];                       // 이번에 처음 거절된 사람들
    const revived = [];                      // 재시도로 되살아난 사람들
    const gaveUp = [];                       // 끝까지 안 돼 종료한 사람들

    if (due.size >= 400) {
      // 한 번에 400건까지만 본다. 꽉 찼다는 건 못 본 사람이 남았다는 뜻이고,
      // 그 사람들은 하루 늦게 갱신된다. 조용히 밀리면 안 되니 알린다.
      console.error("[renew] 대상이 상한(400)까지 찼다 — 남은 건은 내일로 밀린다");
    }

    for (const d of due.docs) {
      const uid = d.id;
      let sub = d.data();
      /* 실패 기록에 쓸 요금제. try 안에서 정하면 catch 가 못 본다.
         요금제는 하나다 — 옛 값(basic · pro)도 member 정가로 받는다. 예전에는 예약해
         둔 다운그레이드(pendingPlan)를 여기서 적용했는데, 요금제 변경을 없애면서 그
         칸은 읽지 않는다. 모르는 값이면 planOf 가 null 을 내고 금액이 비어, charge 가
         카드사를 부르기 전에 멈춘다 — 그 구독은 '결제 실패' 로 남고 운영 알림에 뜬다. */
      let plan = planOf(sub.plan);
      try {
        // 탈퇴로 계정이 사라진 문서가 남아 있으면 긁지 않는다. deleteAccount 가
        // status 를 바꿔 두므로 여기까지 오지 않지만, 한 번 더 확인한다 —
        // 없는 사람 카드를 긁는 사고는 되돌릴 수가 없다.
        try {
          await admin.auth().getUser(uid);
        } catch (e) {
          if (e && e.code === "auth/user-not-found") {
            console.warn(`[renew] 계정 없음 — 건너뜀 uid=${uid}`);
            await d.ref.set({
              status: "deleted", ...eraseBilling(),
              updatedAt: admin.firestore.FieldValue.serverTimestamp(),
            }, { merge: true });
            continue;
          }
          throw e;
        }
        /* 사용자가 만지는 함수들과 같은 자물쇠를 잡는다.

           안 잡으면 이런 일이 난다. 갱신 대상은 '기간이 이미 끝난' 문서라
           subActive 가 false 다. 그래서 해지·환불은 저절로 막히지만,
           '새 결제' 만은 막히지 않는다("이미 이용 중" 검사를 안 타므로). 배치가
           카드를 긁는 사이에 그 사람이 결제 화면에서 결제하면 같은 사람에게 두
           번 청구되고, periodPayments 는 나중에 쓴 쪽만 남아 다른 한 건은 환불도
           되지 않는다.

           자물쇠를 못 잡으면 건너뛴다. 실패로 적으면 방금 정상적으로 결제한
           사람에게 '결제 실패' 가 뜬다. */
        await withLock(db, d.ref, "renew", async () => {
          /* 자물쇠를 잡는 사이에 상태가 바뀌었을 수 있다. 목록을 만든 시점의
             값을 그대로 믿으면 이미 갱신된 구독을 또 긁는다. */
          const fresh = (await d.ref.get()).data();
          if (!fresh || fresh.status !== "active") return;
          const endMs = fresh.currentPeriodEnd && fresh.currentPeriodEnd.toMillis
            ? fresh.currentPeriodEnd.toMillis() : 0;
          if (endMs >= todayEnd.getTime()) return;      // 그 사이 새 기간이 시작됐다(끝나는 날이 오늘 뒤)
          sub = fresh;
          plan = planOf(sub.plan);

          /* 해지 예약 · 이용일수를 뺀 환불은 기간이 실제로 끝난 뒤에 닫는다 — 오늘 오후 · 자정에 끝나는 것을 아침에 닫으면 남은 시간을
             빼앗는다. 내일 배치가 닫는다(그때까지 이용 권한은 currentPeriodEnd 에서 저절로 닫힌다). */
          if (sub.cancelAtPeriodEnd && endMs > now.getTime()) return;
          if (sub.cancelAtPeriodEnd) {
            /* 해지 예약 · 이용일수를 뺀 환불이 기간 끝에 닫힌다 — 구독이 끝났으니 결제 수단 정보를 지운다(eraseBilling). */
            await d.ref.set({ status: "expired", ...eraseBilling(),
              updatedAt: admin.firestore.FieldValue.serverTimestamp() }, { merge: true });
            return;
          }
          const pay = await charge(db, uid, { ...sub, plan }, PRICE[plan],
            `${PLAN_NAME[plan]} 월 구독`, "renew", null,
            `renew_${uid}_${kstDayNo(endMs)}`);
          /* 다음 결제일 — 구독 문서의 결제일(billingDay)로 센다. 31일 결제는 2월 28일 다음에 3월 31일이다. 칸이 없는 옛 문서는
             끝나는 날의 '일'. 배치가 멈춰 결제일을 넘겨 결제하게 되면(우리 쪽 사정으로 늦은 결제) 그날부터 한 달을 준다 — 결제일에
             맞추면 늦은 만큼 짧은 기간에 한 달 값을 받게 된다. */
          const late = kstDayNo(now.getTime()) > kstDayNo(endMs);
          const day = late ? kstDom(now.getTime()) : (sub.billingDay || kstDom(endMs));
          const nextEnd = addMonth(now, day);
          await d.ref.set({
            plan, status: "active",
            pendingPlan: admin.firestore.FieldValue.delete(),   // 옛 요금제 변경 예약
            currentPeriodStart: admin.firestore.Timestamp.fromDate(now),
            currentPeriodEnd: admin.firestore.Timestamp.fromDate(nextEnd),
            billingDay: day,
            lastPaymentKey: pay ? pay.paymentKey : sub.lastPaymentKey,
            // 새 주기다 — 지난 주기의 결제 건은 여기서 끊는다. 이어 붙이면
            // 환불이 이미 지나간 달의 돈까지 기준에 넣는다.
            periodPayments: pay
              ? [{ key: pay.paymentKey, amount: PRICE[plan], from: now.getTime() }] : [],
            refundDone: admin.firestore.FieldValue.delete(),
            failedAt: admin.firestore.FieldValue.delete(),
            retryCount: admin.firestore.FieldValue.delete(),
            updatedAt: admin.firestore.FieldValue.serverTimestamp(),
          }, { merge: true });
          /* 정기결제 완료 안내 — 못 보내도 결제는 끝난 것이다(sendMail 은 던지지 않는다). */
          await sendMail(db, uid, "renew", sub.mailLang,
            paidMailData(PRICE[plan], pay, now.getTime(), nextEnd.getTime(), sub));
        });
      } catch (e) {
        /* 자물쇠를 못 잡은 것은 실패가 아니다. 그 사람이 지금 결제·환불을 하는
           중이라는 뜻이므로 건드리지 않고 넘어간다 — 다음 날 배치가 다시 본다. */
        if (e && e.kosLocked) {
          console.warn(`[renew] 사용자가 처리 중 — 건너뜀 uid=${uid}`);
          continue;
        }
        // 한도 초과·정지 카드 등. 바로 끊지 않고 상태만 남긴다 — 사용자가 카드를
        // 바꿀 시간을 줘야 한다. 이용 권한은 currentPeriodEnd 가 지나 자연히 닫힌다.
        console.error(`[renew] 실패 uid=${uid}`, e && e.message);
        failed.push(`${uid} · ${plan} · ${(e && e.message) || e}`);
        /* 이번 달 첫 거절이다. 재시도 횟수를 0 으로 다시 놓는다 — 지난달에
           재시도로 되살아난 사람은 그때 쓴 횟수가 남아 있을 수 있고, 그대로
           두면 이번 달에 받을 기회가 그만큼 줄어든다. failedAt 도 오늘로
           새로 적어 재시도 일정을 여기서부터 센다. */
        await d.ref.set({
          status: "past_due", retryCount: 0,
          failedAt: admin.firestore.FieldValue.serverTimestamp(),
          updatedAt: admin.firestore.FieldValue.serverTimestamp(),
        }, { merge: true });
        /* 청구하려던 요금제와 금액으로 적는다. 모르는 요금제 값이라 청구하지
           못했으면 금액은 0원으로 남는다 — 내역에 실제와 다른 금액을 적지 않는다. */
        await writePayment(db, uid, {
          amount: PRICE[plan] || 0, description: "정기결제 실패",
          kind: "failed", status: "failed", plan, paidAt: null,
        });
        /* 회원에게 승인 실패 안내 — 이번 달 첫 거절 때 한 번이다(재시도가 실패할 때는 보내지 않는다). 카드사가 승인하지 않은
           경우(토스의 거절 — failed-precondition)만 보낸다. 금액을 계산하지 못했거나(모르는 요금제 값) 계정 조회 · 통신이 끊긴
           경우는 카드가 거절된 것이 아니라 그렇게 적으면 틀린 안내가 된다 — 운영 알림(아래)이 잡는다. */
        if (e && e.code === "failed-precondition") {
          await sendMail(db, uid, "fail", sub.mailLang, { amount: PRICE[plan], failedAt: now.getTime(), card: sub.card });
        }
      }
    }

    /* ── 거절된 카드를 정해진 날에 다시 시도한다 ─────────────
       한 번 거절됐다고 바로 끊지 않는다. 한도 초과·통신 오류처럼 하루 지나면
       되는 경우가 많고, 그걸로 구독이 끊기면 양쪽 다 손해다.

       성공하면 그 순간부터 새 한 달이 시작된다. 실패한 기간은 이미 지나갔고
       그동안 이용도 못 했으므로, 못 쓴 날을 시작점으로 삼을 이유가 없다.

       재시도 중에는 리포트를 볼 수 없다(status 가 active 가 아니다). 이미 낸
       한 달은 다 썼고 다음 달 값은 아직 안 받았기 때문이다. */
    const stuck = await db.collection("subscriptions")
      .where("status", "==", "past_due")
      .limit(400).get();
    if (stuck.size >= 400) {
      console.error("[renew] 재시도 대상이 상한(400)까지 찼다 — 남은 건은 내일로 밀린다");
    }
    console.log(`[renew] 재시도 대상 ${stuck.size}건`);

    for (const d of stuck.docs) {
      const uid = d.id;
      const sub = d.data();
      // 실패 기록에 쓸 요금제. 자물쇠를 잡은 뒤 다시 읽은 값으로 덮어쓴다(위 갱신 고리와 같다).
      let plan = planOf(sub.plan);
      try {
        /* 위 갱신 고리와 같은 이유로 계정부터 확인한다. 여기도 카드를 긁는
           자리다 — 탈퇴한 사람의 카드를 긁는 사고는 되돌릴 수가 없다.
           탈퇴하면 status 가 "deleted" 로 바뀌어 이 목록에 들어오지 않지만,
           그 쓰기가 실패했거나 콘솔에서 계정만 지운 경우가 남는다. */
        try {
          await admin.auth().getUser(uid);
        } catch (e) {
          if (e && e.code === "auth/user-not-found") {
            console.warn(`[renew] 재시도 — 계정 없음, 건너뜀 uid=${uid}`);
            await d.ref.set({
              status: "deleted", ...eraseBilling(),
              updatedAt: admin.firestore.FieldValue.serverTimestamp(),
            }, { merge: true });
            continue;
          }
          throw e;
        }

        const failedMs = sub.failedAt && sub.failedAt.toMillis ? sub.failedAt.toMillis() : 0;
        if (!failedMs) {
          /* 언제 실패했는지 모르면 재시도 날짜를 셀 수가 없다. 그냥 넘기면 이
             문서는 영영 past_due 에 머물러 결제도 종료도 되지 않는다 — 조용히
             묶여 있는 것이 가장 나쁘다. 소리를 내고 오늘을 기준일로 잡는다. */
          console.error(`[renew] 재시도 — failedAt 이 없다, 오늘을 기준으로 잡는다 uid=${uid}`);
          await d.ref.set({
            failedAt: admin.firestore.FieldValue.serverTimestamp(),
            retryCount: 0,
            updatedAt: admin.firestore.FieldValue.serverTimestamp(),
          }, { merge: true });
          continue;
        }
        const dayN = kstDayNo(now.getTime()) - kstDayNo(failedMs);
        const tried = sub.retryCount || 0;
        if (tried >= RETRY_DAYS.length) {
          /* 마지막 시도까지 실패하면 그 자리에서 expired 로 닫는다. 여기까지
             왔다는 건 그 쓰기가 실패했다는 뜻이므로 지금 마무리한다. 안 그러면
             매일 이 목록에 올라오면서 아무 일도 일어나지 않는다. */
          console.warn(`[renew] 재시도를 모두 마친 문서를 닫는다 uid=${uid}`);
          await d.ref.set({
            status: "expired", ...eraseBilling(), updatedAt: admin.firestore.FieldValue.serverTimestamp(),
          }, { merge: true });
          continue;
        }
        if (dayN < RETRY_DAYS[tried]) continue;        // 아직 그날이 아니다

        await withLock(db, d.ref, "dunning", async () => {
          const fresh = (await d.ref.get()).data();
          // 자물쇠를 잡는 사이에 카드를 바꿔 되살아났을 수 있다
          if (!fresh || fresh.status !== "past_due") return;
          if ((fresh.retryCount || 0) !== tried) return;
          // 목록을 만든 시점의 값을 그대로 믿지 않는다(갱신 고리와 같다).
          plan = planOf(fresh.plan);

          try {
            const pay = await charge(db, uid, { ...fresh, plan }, PRICE[plan],
              `${PLAN_NAME[plan]} 월 구독`, "retry", null,
              `dun_${uid}_${kstDay()}`);
            /* 성공 — 그 순간부터 새 한 달이다. */
            await d.ref.set({
              plan, status: "active",
              pendingPlan: admin.firestore.FieldValue.delete(),   // 옛 요금제 변경 예약
              currentPeriodStart: admin.firestore.Timestamp.fromDate(now),
              currentPeriodEnd: admin.firestore.Timestamp.fromDate(addMonth(now)),
              billingDay: kstDom(now.getTime()),   // 약관 제9조④ — 결제가 완료된 날이 새 결제일
              lastPaymentKey: pay ? pay.paymentKey : fresh.lastPaymentKey,
              periodPayments: pay
                ? [{ key: pay.paymentKey, amount: PRICE[plan], from: now.getTime() }] : [],
              refundDone: admin.firestore.FieldValue.delete(),
              failedAt: admin.firestore.FieldValue.delete(),
              retryCount: admin.firestore.FieldValue.delete(),
              updatedAt: admin.firestore.FieldValue.serverTimestamp(),
            }, { merge: true });
            revived.push(`${uid} · ${plan} · ${tried + 1}번째 시도에서 성공`);
            /* 재시도 성공 안내 — 이용이 다시 시작됐고 이용 기간은 이번 결제일부터 다시 센다. */
            await sendMail(db, uid, "revive", fresh.mailLang,
              paidMailData(PRICE[plan], pay, now.getTime(), addMonth(now).getTime(), fresh));
          } catch (e) {
            const next = tried + 1;
            const done = next >= RETRY_DAYS.length;
            await d.ref.set({
              retryCount: next,
              // 마지막까지 안 되면 종료한다. 무한정 붙잡고 있을 수는 없다. 끝났으니 결제 수단 정보도 지운다(eraseBilling).
              ...(done ? { status: "expired", ...eraseBilling() } : {}),
              updatedAt: admin.firestore.FieldValue.serverTimestamp(),
            }, { merge: true });
            await writePayment(db, uid, {
              amount: PRICE[plan] || 0,
              description: done ? "정기결제 실패(최종)" : `정기결제 재시도 실패(${next}회)`,
              kind: "failed", status: "failed", plan, paidAt: null,
            });
            if (done) gaveUp.push(`${uid} · ${plan} · ${(e && e.message) || e}`);
            console.warn(`[renew] 재시도 ${next}회 실패 uid=${uid}`, e && e.message);
            /* 네 번을 다 실패해 끝났으면 종료 안내를 보낸다. 중간 재시도의 실패는 보내지 않는다(첫 거절 때 일정을 알렸다). */
            if (done) await sendMail(db, uid, "end", fresh.mailLang, { endedAt: now.getTime() });
          }
        });
      } catch (e) {
        if (e && e.kosLocked) { console.warn(`[renew] 재시도 건너뜀(처리 중) uid=${uid}`); continue; }
        console.error(`[renew] 재시도 처리 오류 uid=${uid}`, e && e.message);
      }
    }

    /* 카드가 거절된 사람이 있으면 운영자에게 알린다.

       여태 아무 데도 안 알렸다. 사용자는 설정 창을 직접 열기 전에는 자기 카드가
       막힌 줄 모르고, 우리는 몇 명이 그렇게 멈춰 있는지 알 방법이 없었다.
       카드사 쪽 문제로 여러 건이 한꺼번에 막히는 날도 이 메일이 없으면 조용히
       지나간다.

       없는 날은 알리지 않는다 — 매일 '0건' 이 오면 그 알림은 아무도 안 읽는다. */
    if (failed.length || gaveUp.length || revived.length) {
      const sum = [
        failed.length ? `새로 거절 ${failed.length}건` : "",
        revived.length ? `재시도 성공 ${revived.length}건` : "",
        gaveUp.length ? `최종 실패 ${gaveUp.length}건` : "",
      ].filter(Boolean).join(" · ");
      const lines = [];
      if (failed.length) {
        lines.push(`[새로 거절 ${failed.length}건] ${RETRY_DAYS.join("·")}일 뒤에 다시 시도합니다.`,
                   ...failed.slice(0, 20), "");
      }
      if (revived.length) {
        lines.push(`[재시도 성공 ${revived.length}건] 성공한 시점부터 새 이용 기간이 시작됩니다.`,
                   ...revived.slice(0, 20), "");
      }
      if (gaveUp.length) {
        lines.push(`[최종 실패 ${gaveUp.length}건] ${RETRY_DAYS.length}회를 모두 시도했고 이용을 종료했습니다.`,
                   ...gaveUp.slice(0, 20), "");
      }
      await alertOps(`정기결제 — ${sum}`, lines.filter(Boolean));
    }
  }
);

/* ── 6) 동의를 마치지 못한 계정 정리 ──────────────────────────────
   구글 가입은 팝업이 닫히는 순간 파이어베이스가 계정을 먼저 만든다. 동의는
   그 뒤 Consent.html 에서 받는다. 그 사이에 창을 닫으면 동의 기록 없는
   계정이 남는다.

   화면 쪽은 auth-state.js 의 guardConsent 가 막고 있다 — 어느 페이지로
   들어와도 동의 페이지로 되돌린다. 그래서 서비스를 쓰지는 못한다.

   그런데 '못 쓰게 막는 것' 과 '가지고 있지 않는 것' 은 다르다. 그 계정에는
   이메일과 이름이 들어 있고, 우리는 그걸 보관할 근거(동의)를 받지 못했다.
   동의 없이 받은 개인정보를 무기한 들고 있을 수는 없다.

   그래서 매일 한 번 훑어 지운다. 지우는 조건이 좁아야 한다 — 잘못 지우면
   멀쩡한 회원 계정이 사라지는, 되돌릴 수 없는 자리다.

     · 만든 지 24시간이 안 됐으면 건드리지 않는다. 가입하다 잠깐 자리를
       비운 사람을 지우면 안 된다.
     · users/{uid} 에 consents 가 있으면 건드리지 않는다.
     · 문서를 읽지 못하면(권한·통신) 건드리지 않는다. '없다' 와 '못 읽었다'
       를 구분하지 않으면 장애가 곧 계정 삭제가 된다.

   이메일·카카오·네이버 가입은 계정이 만들어지는 그 자리에서 동의가 기록되므로
   여기 걸리지 않는다. 실제 대상은 중간에 그만둔 구글 가입뿐이다.
   ─────────────────────────────────────────────────────────── */
/* ============================================================
   모닝 브리핑을 제시각에 깨운다
   ------------------------------------------------------------
   왜 여기에 있나. 브리핑은 GitHub Actions 가 만드는데, GitHub 의 schedule
   은 "이 시각쯤" 이지 "이 시각" 이 아니다. 밀리는 폭이 예측되지 않는다.

     2026-08-27  06:00 슬롯이 09:23 에 발화 (+3시간 23분)
     2026-08-28  슬롯 여섯 개가 전부 건너뛰거나 밀려, 11:24 에 한 번만 깨어남

   그래서 슬롯을 여섯 개로 늘리고 릴레이 워크플로까지 두었는데, 8월 28일에
   둘 다 못 막았다. 당연하다 — 릴레이도 schedule 로 깨어난다. 같은 줄에
   매달린 두 겹은 두 겹이 아니다. 릴레이는 13:30Z 에 깨어났어야 하는데
   23:01Z 에 깨어났고(+9시간 31분), 그때는 이미 손쓸 시각이 지나 있었다.

   Cloud Scheduler 는 다르다. 이미 이 파일의 purgeUnconsented 가 매일
   12:30 에 정확히 돌고 있다. 그래서 '언제 깨울지' 를 GitHub 밖으로 뺀다.
   workflow_dispatch 는 큐를 거치지 않아 몇 초 안에 뜬다.

   두 번 깨운다. 06:40 은 만들고 기다렸다 07:28 에 올리기 위한 것이고,
   07:15 는 그 사이에 죽었을 때를 위한 예비다. 생성은 그날 브리핑이 이미
   있으면 건너뛰므로(멱등) 두 번 깨워도 과금은 하루 한 번이다.

   토큰이 없으면 아무것도 하지 않는다. 그래도 배포는 되어야 하므로 배포
   워크플로가 자리를 '미설정' 으로 채워 둔다.

   ⚠️ GH_DISPATCH_TOKEN 은 이 저장소의 Actions 에만 쓰기 권한이 있는
      fine-grained 토큰이어야 한다. 넓은 권한을 주면 안 된다.
   ============================================================ */
async function dispatchBrief(reason){
  const token = (GH_DISPATCH_TOKEN.value() || "").trim();
  if(!token || token === SECRET_UNSET){
    console.warn(`[brief] 토큰이 없어 깨우지 못했다 (${reason})`);
    return false;
  }
  try{
    const res = await fetch(
      "https://api.github.com/repos/kosairesearch/kosairesearch.github.io" +
      "/actions/workflows/morning_brief.yml/dispatches", {
        method: "POST",
        headers: {
          Authorization: `Bearer ${token}`,
          Accept: "application/vnd.github+json",
          "X-GitHub-Api-Version": "2022-11-28",
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ ref: "main" }),
      });
    if(res.status !== 204){
      const t = await res.text();
      console.error(`[brief] 깨우기 실패 HTTP ${res.status} (${reason}):`, t.slice(0, 300));
      return false;
    }
    console.log(`[brief] 깨웠다 (${reason})`);
    return true;
  }catch(e){
    console.error(`[brief] 깨우기 오류 (${reason}):`, e && e.message);
    return false;
  }
}

/* 실패를 소리나게 만든다.

   여태 브리핑이 안 나가도 아무 데도 알리지 않았다. 8월 28일에도 사람이
   오후에야 알아챘다. 조용히 실패하는 장치는 없는 장치와 같다 — 예비를
   몇 겹으로 쌓아도 그것들이 다 죽은 것을 모르면 소용이 없다.

   메일이 안 가도 던지지 않는다. 알림이 실패했다고 브리핑까지 막을 이유가
   없다. */
async function alertOps(subject, lines){
  const key = (RESEND_API_KEY.value() || "").trim();
  if(!key) { console.warn("[alert] RESEND 키 없음:", subject); return; }
  try{
    const html = mailLayout({
      lang: "ko", heading: subject,
      intro: lines.map(esc).join("<br>"),
      btnText: "실행 기록 보기",
      link: "https://github.com/kosairesearch/kosairesearch.github.io/actions/workflows/morning_brief.yml",
      outro: "이 메일은 KOSAI 운영 알림입니다.",
    });
    const resend = new Resend(key);
    await resend.emails.send({
      from: MAIL_FROM, to: "hello@kosai.kr", subject: `[KOSAI] ${subject}`, html });
  }catch(e){
    console.error("[alert] 발송 실패:", e && e.message);
  }
}

/* ── 접속기록 월간 점검 ──────────────────────────────────────────────
   「개인정보의 안전성 확보조치 기준」 제8조는 보관만이 아니라 '월 1회 이상
   점검' 을 함께 요구한다. 사람이 달력을 보고 챙기는 일은 반드시 빠진다 —
   빠졌다는 사실조차 남지 않는다. 그래서 기계가 하게 한다.

   이 함수가 보내는 메일 자체가 점검을 했다는 증적이다. 그리고 메일은 지워질
   수 있으므로 adminAccessReviews 에도 남긴다 — 감사 때 "언제 점검했는가" 에
   답해야 하는 것은 메일함이 아니라 기록이다.

   지난달치를 본다. 매월 1일에 돌므로 그 시점에 지난달은 이미 닫혀 있다.

   보관 기간이 지난 기록은 같은 자리에서 지운다. 파이어스토어 TTL 정책을
   콘솔에서 따로 켜야 하는 방식은 켰는지 확인할 방법이 코드에 없어서,
   지우는 일까지 여기서 한다. */
exports.reviewAdminAccessLogs = onSchedule(
  { region: REGION, maxInstances: CAP_SCHEDULE, schedule: "0 9 1 * *", timeZone: "Asia/Seoul",
    secrets: [RESEND_API_KEY] },
  async () => {
    const db = admin.firestore();
    const now = new Date();
    // 한국 시간 기준으로 지난달의 시작과 끝을 잡는다(UTC+9).
    const kst = new Date(now.getTime() + 9 * 3600 * 1000);
    const from = new Date(Date.UTC(kst.getUTCFullYear(), kst.getUTCMonth() - 1, 1) - 9 * 3600 * 1000);
    const to = new Date(Date.UTC(kst.getUTCFullYear(), kst.getUTCMonth(), 1) - 9 * 3600 * 1000);
    const label = `${from.getUTCFullYear()}년 ${new Date(from.getTime() + 9 * 3600 * 1000).getUTCMonth() + 1}월`;

    let rows = [];
    try {
      const snap = await db.collection("adminAccessLogs")
        .where("at", ">=", admin.firestore.Timestamp.fromDate(from))
        .where("at", "<", admin.firestore.Timestamp.fromDate(to))
        .orderBy("at").limit(5000).get();
      rows = snap.docs.map((d) => d.data());
    } catch (e) {
      console.error("[접속기록 점검] 조회 실패:", e && e.message);
      await alertOps("접속기록 점검을 하지 못했습니다", [
        `${label} 접속기록을 읽지 못했습니다: ${(e && e.message) || "알 수 없음"}`,
        "법정 점검 의무가 걸린 자리이므로 직접 확인하여 주시기 바랍니다.",
      ]);
      return;
    }

    // 계정별·업무별로 센다. 이상한 것이 있으면 사람 눈에 띄어야 한다.
    const byAccount = {}, byWork = {}, ips = new Set();
    for (const r of rows) {
      byAccount[r.account || "(없음)"] = (byAccount[r.account || "(없음)"] || 0) + 1;
      byWork[r.work || "(없음)"] = (byWork[r.work || "(없음)"] || 0) + 1;
      if (r.ip) ips.add(r.ip);
    }
    const line = (o) => Object.entries(o).sort((a, b) => b[1] - a[1])
      .map(([k, v]) => `${k} ${v}건`).join(" · ") || "없음";

    // 보관 기간이 지난 기록을 지운다(366일).
    let purged = 0;
    try {
      const old = await db.collection("adminAccessLogs")
        .where("expireAt", "<", admin.firestore.Timestamp.fromDate(now)).limit(500).get();
      for (let i = 0; i < old.docs.length; i += 400) {
        const batch = db.batch();
        old.docs.slice(i, i + 400).forEach((d) => batch.delete(d.ref));
        await batch.commit();
      }
      purged = old.docs.length;
    } catch (e) {
      console.error("[접속기록 점검] 파기 실패:", e && e.message);
    }

    // 점검했다는 사실을 남긴다. 메일은 지워질 수 있고, 이 기록은 남는다.
    try {
      await db.collection("adminAccessReviews").add({
        period: label,
        from: admin.firestore.Timestamp.fromDate(from),
        to: admin.firestore.Timestamp.fromDate(to),
        total: rows.length,
        byAccount, byWork,
        ipCount: ips.size,
        purged,
        reviewedAt: admin.firestore.FieldValue.serverTimestamp(),
      });
    } catch (e) {
      console.error("[접속기록 점검] 기록 실패:", e && e.message);
    }

    await alertOps(`${label} 개인정보처리시스템 접속기록 점검`, [
      "「개인정보의 안전성 확보조치 기준」 제8조에 따른 월간 점검 결과입니다.",
      "",
      `점검 대상 기간: ${label}`,
      `접속 건수: ${rows.length}건`,
      `계정별: ${line(byAccount)}`,
      `수행업무별: ${line(byWork)}`,
      `접속지(IP) 종류: ${ips.size}곳`,
      `보관 기간(366일)이 지나 파기한 기록: ${purged}건`,
      "",
      rows.length === 0
        ? "이 기간에 관리자가 회원 개인정보에 접근한 기록이 없습니다."
        : "모르는 계정이나 낯선 접속지가 있으면 즉시 확인하여 주시기 바랍니다.",
    ]);
  }
);

/* 만들고 기다렸다 07:28 에 올린다. 워크플로가 그 대기를 스스로 한다. */
exports.wakeMorningBrief = onSchedule(
  { region: REGION, maxInstances: CAP_SCHEDULE, schedule: "40 6 * * 1-5", timeZone: "Asia/Seoul",
    secrets: [GH_DISPATCH_TOKEN, RESEND_API_KEY] },
  async () => {
    if(!(await dispatchBrief("06:40 본 발화"))){
      await alertOps("모닝 브리핑을 깨우지 못했습니다", [
        "06:40 발화가 GitHub 워크플로를 깨우지 못했습니다.",
        "토큰이 만료됐거나 권한이 부족할 수 있습니다.",
        "07:15 예비가 한 번 더 시도합니다.",
      ]);
    }
  }
);

/* 예비. 앞엣것이 죽었으면 여기서 다시 깨운다. 이미 올라갔으면 워크플로가
   스스로 건너뛴다. */
exports.wakeMorningBriefBackup = onSchedule(
  { region: REGION, maxInstances: CAP_SCHEDULE, schedule: "15 7 * * 1-5", timeZone: "Asia/Seoul",
    secrets: [GH_DISPATCH_TOKEN, RESEND_API_KEY] },
  async () => { await dispatchBrief("07:15 예비"); }
);

/* 파수꾼. 08:00 에 오늘 브리핑 워크플로가 돌았는지 확인한다.

   '깨우기가 실패했나' 만 보면 부족하다. 깨우는 데 성공하고 그 뒤에
   죽는 경우가 실제로 더 많았다(생성 실패·정지 조건). 결과를 본다.

   휴장일에는 워크플로가 스스로 아무것도 하지 않고 성공으로 끝난다.
   그래서 '실행이 있었고 실패하지 않았다' 를 기준으로 삼는다 — 한국
   공휴일 목록을 여기서 다시 관리하지 않아도 된다. */
exports.watchMorningBrief = onSchedule(
  { region: REGION, maxInstances: CAP_SCHEDULE, schedule: "0 8 * * 1-5", timeZone: "Asia/Seoul",
    secrets: [GH_DISPATCH_TOKEN, RESEND_API_KEY] },
  async () => {
    const token = (GH_DISPATCH_TOKEN.value() || "").trim();
    if(!token || token === SECRET_UNSET) return;

    /* 오늘(KST) 0시 이후에 만들어진 실행만 본다. */
    const kst = new Date(Date.now() + 9 * 3600 * 1000);
    const today = kst.toISOString().slice(0, 10);
    const since = new Date(Date.parse(today + "T00:00:00+09:00")).toISOString();

    let runs = null;
    try{
      const res = await fetch(
        "https://api.github.com/repos/kosairesearch/kosairesearch.github.io" +
        `/actions/workflows/morning_brief.yml/runs?per_page=20&created=%3E${since}`, {
          headers: {
            Authorization: `Bearer ${token}`,
            Accept: "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
          }});
      if(res.ok) runs = (await res.json()).workflow_runs || [];
    }catch(e){
      console.error("[watch] 실행 조회 실패:", e && e.message);
    }

    if(runs === null){
      await alertOps("브리핑 상태를 확인하지 못했습니다", [
        "08:00 점검이 GitHub 실행 기록을 읽지 못했습니다.",
        "브리핑이 나갔는지는 직접 확인하여 주시기 바랍니다.",
      ]);
      return;
    }
    if(runs.length === 0){
      await alertOps("모닝 브리핑이 오늘 한 번도 돌지 않았습니다", [
        `${today} 08:00 기준으로 브리핑 워크플로 실행이 하나도 없습니다.`,
        "깨우는 장치가 전부 실패했다는 뜻입니다.",
      ]);
      return;
    }
    const good = runs.some(r => r.conclusion === "success" || r.status !== "completed");
    if(!good){
      await alertOps("모닝 브리핑이 실패했습니다", [
        `${today} 실행 ${runs.length}건이 모두 실패했습니다.`,
        "생성이나 발행 단계에서 멈춘 것입니다. 실행 기록을 확인하여 주시기 바랍니다.",
      ]);
    }
  }
);

/* 시험용. 월요일 아침까지 기다렸다가 안 나가는 것을 확인하는 것은 너무 늦다.

   관리자 화면의 버튼이 이걸 부른다. 토큰이 제대로 등록됐는지, dispatch 가
   실제로 워크플로를 깨우는지를 오늘 확인할 수 있다.

   장중에 부르면 워크플로는 정지 조건(stale_data)에 걸려 멈춘다. 그건
   정상이고, 우리가 보려는 것은 '실행이 만들어지는가' 까지다. 그 지점은
   생성 API 를 부르기 전이라 과금도 없다. */
exports.adminWakeBrief = onCall(
  { region: REGION, maxInstances: CAP_ADMIN, cors: true, secrets: [GH_DISPATCH_TOKEN] },
  async (req) => {
    assertAdmin(req);
    const ok = await dispatchBrief("관리자 수동 시험");
    return { ok };
  }
);

/* ── 마케팅 수신 동의 2년 재확인 ─────────────────────────────────
   개인정보처리방침에 "동의를 받은 날부터 2년마다 수신 동의 여부를 확인
   합니다" 라고 적어 두었다(정보통신망법 시행령 제62조의3). 그런데 여태
   관리자 화면에 '2년 재확인 대상' 숫자를 세는 것까지만 해 두었다. 세기만
   하고 보내지 않으면 지키지 않는 약속이다.

   시계를 어디서 재는가. marketingAt(최초 동의일) 하나만 보면, 한 번 대상이
   된 사람은 재확인 메일을 보내도 영원히 대상으로 남는다 — 시계가 돌지
   않는다. 그래서 marketingRecheckedAt 을 따로 두고 둘 중 나중 것을 기준
   으로 삼는다. 최초 동의일은 증거라 절대 덮지 않는다.

   무응답은 동의 유지로 본다(같은 조). 그러니 이 함수는 동의를 다시 받아
   내는 것이 아니라, 알리고 철회할 길을 열어 두고 그 사실을 남기는 것이다.

   한 번에 보내는 상한을 둔다. 이 함수는 사람 확인 없이 매달 돌면서 실제
   메일을 내보낸다 — 조건을 잘못 쓰면 전 회원에게 한꺼번에 나간다. 상한에
   걸리면 남은 사람은 다음 달에 처리되고 로그에 그 사실이 남는다.

   dryRun 으로 부르면 대상만 세고 아무것도 보내지 않는다. 첫 대상이 나오는
   것은 2028년이라, 그때까지 한 번도 못 돌려 보고 두면 그날 처음 터진다.
   관리자 화면 버튼이 이 길로 들어온다. */
async function runMarketingRecheck({ dryRun = true, limit = 100 } = {}){
  const db = admin.firestore();
  const now = Date.now();
  const ms = (t) => (t && t.toDate ? t.toDate().getTime() : 0);

  const out = { dryRun, due: 0, sent: 0, failed: 0, noEmail: 0, capped: false, targets: [] };

  let snap;
  try{
    snap = await db.collection("users").limit(5000).get();
  }catch(e){
    console.error("[recheck] 회원 조회 실패:", e && e.message);
    return Object.assign(out, { error: "user_query_failed" });
  }

  for(const d of snap.docs){
    const u = d.data() || {};
    const c = u.consents || {};
    if(c.marketing !== true) continue;

    /* 최초 동의일과 마지막 재확인일 중 나중 것. 둘 다 없으면 판단할 수
       없으므로 건드리지 않는다 — 모르는 것을 '2년 지났다' 로 볼 수 없다. */
    const base = Math.max(ms(u.marketingAt), ms(u.marketingRecheckedAt), ms(c.agreedAt));
    if(!base) continue;
    if(now < recheckDueAt(base) - RECHECK_LEAD_DAYS * 86400000) continue;
    out.due++;

    const email = String(u.email || "").trim().toLowerCase();
    if(!emailOk(email)){ out.noEmail++; continue; }   // 카카오처럼 주소가 없는 계정
    if(out.sent >= limit){ out.capped = true; continue; }

    const agreedAtText = new Intl.DateTimeFormat("sv-SE",
      { timeZone: "Asia/Seoul", year: "numeric", month: "2-digit", day: "2-digit" })
      .format(new Date(ms(u.marketingAt) || base));

    if(dryRun){
      out.targets.push({ uid: d.id, email, agreedAt: agreedAtText });
      out.sent++;                                     // 미리 보기에서는 '보낼 수' 다
      continue;
    }

    let unsubLink;
    try{
      unsubLink = unsubLinkFor(d.id, await unsubTokenFor(d.ref, u), "ko");
    }catch(e){
      /* 수신거부 링크 없이는 보내지 않는다. 시계도 돌리지 않는다 — 다음 날 다시 대상이 된다. */
      console.error("[recheck] 수신거부 표 만들기 실패", d.id, e && e.message);
      out.failed++;
      continue;
    }
    const mail = marketingRecheckMail("ko", agreedAtText, unsubLink);
    try{
      const resend = new Resend(RESEND_API_KEY.value());
      /* 메일 프로그램의 '수신 거부' 단추(List-Unsubscribe)도 같은 화면으로 간다. 한 번에 철회하는
         List-Unsubscribe-Post 는 싣지 않는다 — 우리 링크는 화면에서 단추를 눌러야 철회되기 때문이다. */
      const { error } = await resend.emails.send({
        from: MAIL_FROM, to: email, subject: mail.subject, html: mail.html,
        headers: { "List-Unsubscribe": `<${unsubLink}>` } });
      if(error) throw new Error(error.message || "resend_failed");
    }catch(e){
      /* 한 사람 실패가 나머지를 막지 않는다. 시계도 돌리지 않는다 —
         못 보냈으면 다음 달에 다시 대상이 되어야 한다. */
      console.error("[recheck] 발송 실패", d.id, e && e.message);
      out.failed++;
      continue;
    }

    /* 보낸 뒤에만 시계를 돌린다. 순서를 뒤집으면 발송이 실패했는데 2년을
       더 기다리게 된다. */
    try{
      await d.ref.set({
        marketingRecheckedAt: admin.firestore.FieldValue.serverTimestamp(),
        updatedAt: admin.firestore.FieldValue.serverTimestamp()
      }, { merge: true });
    }catch(e){
      console.error("[recheck] 시각 기록 실패", d.id, e && e.message);
    }
    await logConsent(db, d.id, "marketing_recheck",
      { email, agreedAt: agreedAtText }, null);
    out.sent++;
  }

  console.log(`[recheck] ${dryRun ? "미리 보기" : "발송"} — 대상 ${out.due}`,
    `보냄 ${out.sent} 실패 ${out.failed} 주소없음 ${out.noEmail}`,
    out.capped ? "(상한에 걸림)" : "");
  return out;
}

/* 시험 발송 — 2년 재확인 메일을 관리자 본인에게 한 통 보낸다(2026-10-29 사장 "수신거부링크 누르면 되나 안되나 보게").
   실제 발송과 같은 메일(marketingRecheckMail)에 제목 앞 '[시험] ' 만 붙인다. 수신거부 링크는 그 관리자 계정의 실제 표로
   만든다 — 누르면 그 계정의 마케팅 수신 동의가 실제로 철회된다(이미 꺼져 있으면 '이미 수신 거부된 상태'). 재확인 시계
   (marketingRecheckedAt)와 동의 이력(marketing_recheck)은 건드리지 않는다 — 시험이 법정 확인을 한 것으로 남지 않게.
   계정 문서가 없으면 보내지 않는다(표만 든 빈 문서를 만들지 않게). 마케팅 동의가 꺼져 있으면 동의일 자리에 '시험 발송'. */
async function sendRecheckSample(uid, email){
  const ref = admin.firestore().collection("users").doc(uid);
  const snap = await ref.get();
  if(!snap.exists) return { sent: false, reason: "no-user-doc" };
  const u = snap.data() || {};
  const c = u.consents || {};
  const ms = (t) => (t && t.toDate ? t.toDate().getTime() : 0);
  const at = c.marketing === true ? (ms(u.marketingAt) || ms(u.marketingRecheckedAt) || ms(c.agreedAt)) : 0;
  const agreedAtText = at
    ? new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Seoul", year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date(at))
    : "시험 발송";
  const unsubLink = unsubLinkFor(uid, await unsubTokenFor(ref, u), "ko");
  const mail = marketingRecheckMail("ko", agreedAtText, unsubLink);
  const resend = new Resend(RESEND_API_KEY.value());
  const { error } = await resend.emails.send({
    from: MAIL_FROM, to: email, subject: "[시험] " + mail.subject, html: mail.html,
    headers: { "List-Unsubscribe": `<${unsubLink}>` } });
  if(error){
    console.error("[recheck-sample] 발송 실패", error.message || error.name || "");
    throw new HttpsError("internal", "시험 메일을 보내지 못했습니다.");
  }
  return { sent: true, marketing: c.marketing === true };
}

/* 매일 12:40 KST.

   ⚠️ 처음에는 매달 1일로 두었다. 틀렸다. 조문이 기한을 이렇게 정한다.

       수신동의를 받은 날부터 2년마다(매 2년이 되는 해의 수신동의를 받은
       날과 같은 날 전까지를 말한다) … 확인하여야 한다

   기한이 계정마다 다르고, '그 날 전까지' 다. 달마다 돌면 15일에 기한이
   오는 사람은 다음 달 1일에야 확인하게 되어 보름 늦는다. 늦으면 그 사이에
   나간 광고는 확인하지 않은 동의로 보낸 것이 된다.

   그래서 매일 돌고, 기한보다 앞서 보낸다(RECHECK_LEAD_DAYS). 앞당겨 보내는
   것은 조문이 막지 않는다 — 막는 것은 늦는 것이다. */
exports.marketingRecheck = onSchedule(
  { region: REGION, maxInstances: CAP_SCHEDULE, schedule: "40 3 * * *", timeZone: "Etc/UTC", secrets: [RESEND_API_KEY] },
  async () => {
    const r = await runMarketingRecheck({ dryRun: false, limit: 100 });
    /* 나간 날에만 알린다.

       사람 확인 없이 회원에게 실제 메일을 내보내는 함수다. 그런데 아무
       말도 없이 나가면 운영자는 무엇이 언제 나갔는지 알 길이 없고,
       잘못 나가도 알아챌 자리가 없다. 자동으로 하는 것과 조용히 하는 것은
       다르다.

       대상이 없는 날은 알리지 않는다 — 2년 가까이 매일 '0건' 메일이
       오면 그 알림은 아무도 안 읽게 된다. */
    if(r && (r.sent || r.failed)){
      await alertOps("마케팅 수신 동의 2년 재확인 발송", [
        `보냄 ${r.sent}건 · 실패 ${r.failed}건 · 주소 없음 ${r.noEmail}건`,
        `대상 ${r.due}건${r.capped ? " (상한에 걸려 나머지는 내일 이어서 보냅니다)" : ""}`,
        "정보통신망법 시행령 제62조의3에 따른 법정 확인 안내입니다.",
      ]);
    }
  }
);

/* 관리자 화면에서 지금 돌려 보는 길. 기본은 미리 보기다 — 실제 발송은
   dryRun:false 를 명시해야 한다. 동의 안내 메일과 같은 방식이다. */
exports.adminMarketingRecheck = onCall(
  { region: REGION, maxInstances: CAP_ADMIN, cors: true, secrets: [RESEND_API_KEY] },
  async (req) => {
    const who = assertAdmin(req);
    /* 시험 발송(sample) — 관리자 본인 주소로만 한 통(sendRecheckSample). 다른 주소는 받지 않는다. */
    if((req.data || {}).sample === true){
      await logAdminAccess(admin.firestore(), who, req, "마케팅 2년 재확인 메일 시험 발송", "관리자 본인");
      return await sendRecheckSample(req.auth.uid, who);
    }
    const dryRun = (req.data || {}).dryRun !== false;
    await logAdminAccess(admin.firestore(), who, req,
      dryRun ? "마케팅 2년 재확인 대상 확인" : "마케팅 2년 재확인 메일 발송", "재확인 대상 회원");
    return await runMarketingRecheck({ dryRun, limit: 100 });
  }
);

/* ── 유료 영역 열람 기록 1년 파기 ─────────────────────────────────
   개인정보 처리방침(유료판) '유료 영역 열람 기록: 열람한 날부터 1년간 보관한 후 파기(회원 탈퇴 시에는 지체 없이 파기)'.
   report_reads/{uid}_{날짜} 는 리포트를 연 날마다 한 문서씩 쌓인다(recordRead). 탈퇴하면 deleteAccount 가 지우지만, 탈퇴하지
   않은 회원의 기록은 그대로 쌓인다. 그래서 매일 도는 아래 purgeUnconsented 가 이 단계를 함께 돈다 — 새 예약 작업을 만들지
   않는다(예약 작업 수가 곧 비용이다 · CLAUDE.md '파이어베이스 비용' 절). 결제 스위치와 관계없이 돈다 — 기록은 결제를 끈
   뒤에도 남는다.

   문서의 day(한국 시간 'YYYY-MM-DD')로 찾는다 — 한 칸의 범위 질의라 복합 색인이 필요 없다. 오늘(한국 시간)의 1년 전 같은
   날보다 앞선 날을 지운다(2027년 11월 25일에는 2026년 11월 24일까지 지우고 11월 25일은 남긴다). 2월 29일은 2월 28일로 당긴다.
   환불 계산(viewedSince)은 이번 이용 기간(길어야 40일)만 보므로 1년 지난 기록을 지워도 계산이 바뀌지 않는다.

   한 번에 지우는 양에 상한을 둔다(READS_PURGE_MAX) — 되돌릴 수 없는 삭제를 사람 확인 없이 매일 하므로, 조건이 틀려도 한 번에
   다 지우지 않게. 상한에 걸리면 남은 것은 다음 날 이어서 지우고 기록에 남긴다. 실패해도 던지지 않는다 — 이 작업의 본래 일
   (동의를 마치지 못한 계정 정리)을 막지 않는다. 기록에는 건수와 기준일만 찍는다(회원 번호를 찍지 않는다). */
const READS_PURGE_MAX = 2000;
const READS_PURGE_BATCH = 400;

function readsCutoffDay(nowMs){
  const k = new Date(nowMs + 9 * 3600 * 1000);
  const y = k.getUTCFullYear() - 1, m = k.getUTCMonth(), d = k.getUTCDate();
  const last = new Date(Date.UTC(y, m + 1, 0)).getUTCDate();
  return new Date(Date.UTC(y, m, Math.min(d, last))).toISOString().slice(0, 10);
}

async function purgeOldReads(db, nowMs = Date.now()){
  const cutoff = readsCutoffDay(nowMs);
  let deleted = 0;
  try {
    while (deleted < READS_PURGE_MAX) {
      const lim = Math.min(READS_PURGE_BATCH, READS_PURGE_MAX - deleted);
      const snap = await db.collection("report_reads").where("day", "<", cutoff).limit(lim).get();
      if (snap.empty) break;
      const batch = db.batch();
      snap.docs.forEach((d) => batch.delete(d.ref));
      await batch.commit();
      deleted += snap.size;
      if (snap.size < lim) break;
    }
  } catch (e) {
    console.error("[purge] 열람 기록 파기 실패:", e && e.message);
  }
  const capped = deleted >= READS_PURGE_MAX;
  if (deleted) {
    console.log(`[purge] 열람 기록 ${deleted}건 파기(열람일 ${cutoff} 앞)` +
                (capped ? ` — 상한(${READS_PURGE_MAX})에 걸려 남은 것은 다음 날 이어서 지운다` : ""));
  }
  return { deleted, capped, cutoff };
}

exports.purgeUnconsented = onSchedule(
  { region: REGION, maxInstances: CAP_SCHEDULE, schedule: "30 3 * * *", timeZone: "Etc/UTC" },   // 12:30 KST
  async () => {
    const db = admin.firestore();

    /* 유료 영역 열람 기록 1년 파기(위 purgeOldReads) — 아래 계정 정리보다 먼저, 따로 돈다. 던지지 않는다. */
    await purgeOldReads(db);
    const GRACE_MS = 24 * 60 * 60 * 1000;
    const cutoff = Date.now() - GRACE_MS;

    /* 한 번에 지울 수 있는 상한. 이 함수는 되돌릴 수 없는 일을 사람 확인 없이
       매일 한다 — 조건을 잘못 쓰면 전 회원이 하루아침에 사라진다. 상한에
       걸리면 남은 것은 다음 날 처리되고, 로그에 그 사실이 남아 사람이
       알아챌 수 있다. 정상 상황에서 하루 대상은 많아야 몇 건이다. */
    const MAX_DELETE = 50;

    /* 동의 제도가 생기기 전에 가입한 계정은 지우지 않는다.

       이 함수가 잡아야 하는 것은 '가입하다 동의 화면에서 나가 버린 계정'
       이다. 그런데 조건이 '24시간 지났고 동의 기록이 없다' 뿐이라, 6월에
       가입해 그동안 안 들어온 멀쩡한 회원도 똑같이 걸린다. 그 사람은
       동의를 거부한 것이 아니라 물어본 적이 없는 것이다. 물어보지도 않고
       지우는 것은 안 된다.

       그런 계정은 다음에 들어올 때 auth-state.js 의 guardConsent 가 동의
       화면으로 보낸다. 그때 받으면 된다. */
    const CONSENT_EPOCH = Date.parse("2026-08-20T00:00:00Z");

    let scanned = 0, deleted = 0, kept = 0, skipped = 0, capped = false, oldAccount = 0;

    let pageToken;
    do {
      const page = await admin.auth().listUsers(1000, pageToken);
      pageToken = page.pageToken;

      for (const u of page.users) {
        scanned++;
        const created = Date.parse(u.metadata.creationTime || "");
        if (!created || created > cutoff) { kept++; continue; }   // 유예 기간 안
        if (created < CONSENT_EPOCH) { oldAccount++; kept++; continue; }

        let snap;
        try {
          snap = await db.collection("users").doc(u.uid).get();
        } catch (e) {
          // 못 읽었으면 아무것도 하지 않는다. 다음 실행에서 다시 본다.
          skipped++;
          continue;
        }
        /* consents 가 있기만 하면 남긴다. 처음에는 agreedAt 까지 있어야
           남기게 썼는데, 그러면 기록이 반만 저장된 계정이 삭제 대상이 된다.
           애매할 때는 지우지 않는 쪽으로 기운다 — 잘못 남긴 계정은 나중에
           고칠 수 있지만 잘못 지운 계정은 못 돌린다. */
        const c = snap.exists ? (snap.data() || {}).consents : null;
        if (c) { kept++; continue; }

        if (deleted >= MAX_DELETE) { capped = true; skipped++; continue; }
        try {
          await admin.auth().deleteUser(u.uid);
          if (snap.exists) await snap.ref.delete();
          deleted++;
          console.log(`[purge] 삭제 ${u.uid} (생성 ${u.metadata.creationTime})`);
        } catch (e) {
          skipped++;
          console.warn(`[purge] 삭제 실패 ${u.uid}: ${e.code || e.message}`);
        }
      }
    } while (pageToken);

    console.log(`[purge] 훑음 ${scanned} · 삭제 ${deleted} · 유지 ${kept} ` +
                `(그중 제도 시행 전 계정 ${oldAccount}) · 건너뜀 ${skipped}`);

    /* 유령 문서 — Auth 에는 없는데 users 문서만 남은 것.

       위 훑기는 Auth 목록을 돌기 때문에 이런 문서를 아예 보지 못한다.
       그래서 영영 남는다. 관리자 화면에는 '계정 없음' 인 회원으로 보이고,
       중복 검사가 그 이메일을 살아 있는 계정으로 믿어 멀쩡한 가입을 막은
       적도 있다.

       실제로 어떻게 생기나. 동의 화면의 취소가 브라우저에서 Auth 사용자만
       지우고 있었다 — 규칙으로 users 쓰기를 닫아 두었으니 문서는 지울
       수가 없었다. 그쪽은 이제 서버 deleteAccount 를 거치게 고쳤고, 여기는
       그렇게 이미 생긴 것들과 앞으로 다른 경로로 생길 것을 치운다.

       조회가 실패하면 아무것도 지우지 않는다. '못 읽었다' 를 '없다' 로
       읽으면 멀쩡한 회원 문서를 지우게 된다. */
    let orphan = 0;
    try {
      const docs = (await db.collection("users").limit(2000).get()).docs;
      for (let i = 0; i < docs.length && orphan < MAX_DELETE; i += 100) {
        const part = docs.slice(i, i + 100);
        const res = await admin.auth().getUsers(part.map((d) => ({ uid: d.id })));
        const live = new Set((res.users || []).map((u) => u.uid));
        for (const d of part) {
          if (live.has(d.id)) continue;
          if (orphan >= MAX_DELETE) break;
          try {
            await d.ref.delete();
            orphan++;
            console.log(`[purge] 유령 문서 삭제 ${d.id}`);
          } catch (e) {
            console.warn(`[purge] 유령 문서 삭제 실패 ${d.id}: ${e.code || e.message}`);
          }
        }
      }
    } catch (e) {
      console.warn("[purge] 유령 문서 훑기 실패(아무것도 지우지 않음):", e && e.message);
    }
    if (orphan) console.log(`[purge] 유령 문서 ${orphan}건 정리`);

    if (capped) {
      console.warn(`[purge] ⚠️ 한 번 상한(${MAX_DELETE})에 걸렸다. 하루 대상이 이렇게 많은 것은 ` +
                   `정상이 아니다 — 조건이 틀렸는지 사람이 확인할 것.`);
    }
  }
);

/* ── 약관 개정 개별 통지(이용약관 제3조제2항) ─────────────────────────
   불리하거나 중대한 변경은 적용일 30일 전부터 공지하고 전자우편으로 개별 통지한다(현행 약관 제3조). 유료 시행안은 그
   변경이라, 처음 정한 시행일(2027년 1월 1일)의 30일 전인 2026년 12월 1일에 회원 전원에게 보냈다. 2026-12-24 시행일을 2027년 2월 1일로
   미뤄, 연기 안내(주요 내용을 다시 싣는다)를 새 판(TERMS_VERSION)으로 다시 회원 전원에게 보낸다 — 발송 기록이 판마다 따로라
   12월 1일에 받은 회원도 받는다. 새 시행일의 30일 전(2027년 1월 2일)까지 보낸다. 글은 위 termsNoticeMail.

   손으로 돌리는 작업(.github/workflows/terms_notice_mail.yml · scripts/send_terms_notice.cjs)이 이 함수를 부른다. 배포하는
   함수가 아니고(아래 kosTools — 내보내기 목록에 보이지 않게 붙인다) 예약도 없다. 사장 승인 뒤 사람이 돌린다.

     count   보낼 대상 수만 센다. 아무것도 쓰지 않는다.
     sample  관리자 주소(hello@kosai.kr)로 한 통 — 제목 앞 [시험]. 발송 기록을 남기지 않는다.
     send    대상 전원. 한 번에 limit 통까지(나머지는 다음 실행).

   대상 — 이메일이 있는 모든 회원. 비활성(disabled) 계정은 뺀다. 주소는 계정(Auth)의 주소, 없으면 회원 문서의 주소(이메일을
   심기 전에 만들어진 옛 카카오 · 네이버 계정). 같은 주소를 쓰는 계정이 둘 이상이면 한 통만 보내고 그 계정 모두에 보냈다고
   적는다. 영어로 받는 회원은 결제 화면을 영어로 쓴 회원이다(구독 문서의 mailLang) — 화면 언어는 브라우저에만 저장돼 서버가
   알 수 없어, 나머지는 한국어로 받는다.

   같은 회원에게 두 번 보내지 않는다.
     · 보내기 전에 트랜잭션으로 그 주소의 첫 계정 줄(termsNotices/{판}_{회원 번호})을 '보내는 중'으로 잡는다. 이미 '보냄'이면
       건너뛰고, 다른 실행이 15분 안에 잡은 줄도 건너뛴다(작업 파일도 같은 묶음 concurrency 로 겹쳐 돌지 않는다).
     · 메일 서비스에 요청 이름(Idempotency-Key — 판 · 주소의 지문 · 확정 실패 횟수)을 붙인다. 보낸 뒤 기록을 남기기 전에
       실행이 죽거나 답을 못 받았어도(시간 초과 · 통신 오류 — 이때는 실패 횟수를 올리지 않는다), 24시간 안에 다시 돌리면
       메일 서비스가 같은 메일을 다시 보내지 않는다.
     · 메일 서비스가 거절하면 '실패'로 적고 실패 횟수를 올린다 — 다음 실행이 새 요청 이름으로 다시 보낸다.
   속도 — 한 통마다 gapMs(600ms) 쉰다(메일 서비스의 초당 2건 아래). 초당 한도에 걸리면 2초 쉬고 한 번 더 보낸다. 한 번에
   보내는 수에 상한(limit)을 둔다 — 메일 서비스 요금제의 하루 한도 안에서 나눠 보내고, 인증 · 비밀번호 재설정 메일이 쓸 몫을
   남긴다. 하루 · 월 한도에 걸리면(quota) 그 자리에서 멈춘다. 열쇠 · 보내는 주소가 틀렸으면(auth) 바로 멈추고, 잇달아 다섯 번
   실패하면 멈춘다 — 헛되이 '실패'로 적지 않게.
   보낸 사실은 consentEvents 에 terms_notice(주소 · 판 · 말)로 남긴다 — 관리자 동의 조회가 보여 주고, 탈퇴하면 함께 지워진다.
   이 함수는 아무것도 찍지 않는다. 돌려주는 값에는 숫자만 있고(주소 · 회원 번호 없음), 그 숫자도 회원 수라 작업 파일이 잠가서만
   찍는다(CLAUDE.md '마케팅 숫자 — 공개 실행 기록에 찍지 않는다'). */
const NOTICE_SAMPLE_TO = "hello@kosai.kr";
const NOTICE_GAP_MS = 600;
const NOTICE_LIMIT = 100;
const NOTICE_CLAIM_TTL = 15 * 60 * 1000;
const NOTICE_FAIL_STREAK = 5;
const noticeRef = (db, uid) => db.doc(`termsNotices/${TERMS_VERSION}_${uid}`);
const noticeAddr = (e) => String(e).trim().toLowerCase();
/* 시행일 30일 전 — 이날까지 통지를 시작해야 한다(약관 제3조의 '30일 전부터'). */
const noticeDeadline = () =>
  new Date(Date.parse(TERMS_VERSION + "T00:00:00Z") - 30 * 86400000).toISOString().slice(0, 10);

/* 보낼 곳 — 주소마다 한 줄 { email, uids, verified, lang }. 계정 순서(회원 번호 순)로 늘 같은 차례다. */
async function termsNoticeTargets(db){
  const accounts = [];
  let disabled = 0, pageToken;
  do {
    const page = await admin.auth().listUsers(1000, pageToken);
    for (const u of page.users || []) {
      if (u.disabled) { disabled++; continue; }
      accounts.push({ uid: u.uid, email: emailOk(u.email) ? noticeAddr(u.email) : "", verified: !!u.emailVerified });
    }
    pageToken = page.pageToken;
  } while (pageToken);
  const bare = accounts.filter((a) => !a.email);
  for (let i = 0; i < bare.length; i += 100) {
    const part = bare.slice(i, i + 100);
    const snaps = await db.getAll(...part.map((a) => db.doc(`users/${a.uid}`)));
    snaps.forEach((s, j) => {
      const e = s && s.exists && (s.data() || {}).email;
      if (emailOk(e)) part[j].email = noticeAddr(e);
    });
  }
  const en = new Set();
  (await db.collection("subscriptions").where("mailLang", "==", "en").get()).forEach((d) => en.add(d.id));
  const withMail = accounts.filter((a) => a.email).sort((a, b) => (a.uid < b.uid ? -1 : a.uid > b.uid ? 1 : 0));
  const byAddr = new Map();
  for (const a of withMail) {
    const g = byAddr.get(a.email) || { email: a.email, uids: [], verified: false, lang: "ko" };
    g.uids.push(a.uid);
    if (a.verified) g.verified = true;
    if (en.has(a.uid)) g.lang = "en";
    byAddr.set(a.email, g);
  }
  return { targets: [...byAddr.values()], members: withMail.length, disabled, noEmail: accounts.length - withMail.length };
}

/* 한 통 보내기. 답 { ok, name, quota, fatal, unsure }.
     quota   하루 · 월 한도(초당 한도는 2초 쉬고 한 번 더 보낸 뒤에도 걸릴 때)
     fatal   열쇠 · 보내는 주소가 틀림 — 누구에게 보내도 같다
     unsure  답을 받지 못함(시간 초과 · 통신 오류 · 메일 서비스 내부 오류) — 보내졌을 수도 있다 */
async function noticeSendOnce(client, to, mail, idem, sleep){
  for (let attempt = 0; ; attempt++) {
    let name, thrown = false;
    try {
      const r = await withTimeout(client.emails.send({ from: MAIL_FROM, to, subject: mail.subject, html: mail.html },
        idem ? { idempotencyKey: idem } : undefined), MAIL_TIMEOUT_MS);
      if (!(r && r.error)) return { ok: true, name: null, quota: false, fatal: false, unsure: false };
      name = String(r.error.name || "send_failed");
    } catch (e) {
      thrown = true;
      name = String((e && e.name) || "send_failed");
    }
    if (name === "rate_limit_exceeded" && attempt === 0) { await sleep(2000); continue; }
    return { ok: false, name, quota: /quota/i.test(name) || name === "rate_limit_exceeded",
             fatal: /api_key|from_address|invalid_access|security_error/i.test(name),
             unsure: thrown || name === "application_error" || name === "internal_server_error" };
  }
}

async function noticeMarkSent(db, uid, g, extra){
  const at = admin.firestore.FieldValue.serverTimestamp();
  await noticeRef(db, uid).set({ uid, version: TERMS_VERSION, status: "sent", lang: g.lang, sentAt: at, ...extra },
    { merge: true });
  try {
    await db.collection("consentEvents").add({ uid, kind: "terms_notice", at, ip: null, ua: null,
      email: g.email, version: TERMS_VERSION, lang: g.lang, ...(extra.sharedAddress ? { sharedAddress: true } : {}) });
    return true;
  } catch (e) {
    return false;   // 보낸 사실은 termsNotices 에 남았다. 기록 줄은 숫자로만 센다(회원 번호를 찍지 않는다).
  }
}

async function runTermsNotice({ mode = "count", limit = NOTICE_LIMIT, gapMs = NOTICE_GAP_MS, lang = "ko",
                                sleep = (ms) => new Promise((r) => setTimeout(r, ms)) } = {}){
  const db = admin.firestore();
  if (mode === "sample") {
    const L = lang === "en" ? "en" : "ko";
    const mail = termsNoticeMail(L);
    const r = await noticeSendOnce(new Resend(RESEND_API_KEY.value()), NOTICE_SAMPLE_TO,
      { subject: "[시험] " + mail.subject, html: mail.html }, null, sleep);
    return { mode, version: TERMS_VERSION, lang: L, sent: r.ok ? 1 : 0, error: r.ok ? null : r.name };
  }
  if (mode !== "count" && mode !== "send") throw new Error("runTermsNotice: 모르는 방식 " + mode);
  const cap = Number.isInteger(limit) && limit > 0 ? limit : NOTICE_LIMIT;

  const { targets, members, disabled, noEmail } = await termsNoticeTargets(db);
  const sentUids = new Set();
  const allUids = targets.flatMap((g) => g.uids);
  for (let i = 0; i < allUids.length; i += 100) {
    const part = allUids.slice(i, i + 100);
    const snaps = await db.getAll(...part.map((u) => noticeRef(db, u)));
    snaps.forEach((s, j) => { if (s && s.exists && (s.data() || {}).status === "sent") sentUids.add(part[j]); });
  }
  const isDone = (g) => g.uids.every((u) => sentUids.has(u));
  const anySent = (g) => g.uids.some((u) => sentUids.has(u));
  const out = {
    mode, version: TERMS_VERSION, deadline: noticeDeadline(),
    addresses: targets.length, members,
    verified: targets.filter((g) => g.verified).length,
    unverified: targets.filter((g) => !g.verified).length,
    en: targets.filter((g) => g.lang === "en").length,
    ko: targets.filter((g) => g.lang !== "en").length,
    alreadySent: targets.filter(anySent).length,
    remaining: targets.filter((g) => !anySent(g)).length,
    disabled, noEmail,
  };
  if (mode === "count") return out;

  const client = new Resend(RESEND_API_KEY.value());
  const mails = { ko: termsNoticeMail("ko"), en: termsNoticeMail("en") };
  let sent = 0, failed = 0, unsure = 0, raced = 0, busy = 0, shared = 0, logMiss = 0;
  let tries = 0, streak = 0, stoppedBy = null;
  for (const g of targets) {
    if (isDone(g)) continue;
    if (anySent(g)) {
      /* 같은 주소로 이미 보냈다(그 뒤에 같은 주소의 계정이 생김) — 다시 보내지 않고 기록만 남긴다 */
      for (const u of g.uids) {
        if (sentUids.has(u)) continue;
        if (!(await noticeMarkSent(db, u, g, { sharedAddress: true }))) logMiss++;
      }
      shared++;
      continue;
    }
    if (tries >= cap) { stoppedBy = "limit"; break; }
    const lead = g.uids[0];
    const ref = noticeRef(db, lead);
    const claim = await db.runTransaction(async (tx) => {
      const snap = await tx.get(ref);
      const d = (snap.exists && snap.data()) || {};
      if (d.status === "sent") return { state: "sent" };
      const at = msOf(d.claimedAt);
      if (d.status === "sending" && Number.isFinite(at) && Date.now() - at < NOTICE_CLAIM_TTL) return { state: "busy" };
      tx.set(ref, { uid: lead, version: TERMS_VERSION, status: "sending",
                    claimedAt: admin.firestore.FieldValue.serverTimestamp() }, { merge: true });
      return { state: "go", failures: Number(d.failures) || 0 };
    });
    if (claim.state === "sent") { raced++; continue; }
    if (claim.state === "busy") { busy++; continue; }
    if (tries > 0 && gapMs > 0) await sleep(gapMs);
    tries++;
    const idem = `terms-notice/${TERMS_VERSION}/` +
      `${crypto.createHash("sha256").update(g.email).digest("hex").slice(0, 32)}/${claim.failures}`;
    const r = await noticeSendOnce(client, g.email, mails[g.lang], idem, sleep);
    /* 같은 요청 이름을 메일 서비스가 이미 받았다는 답(같은 이름 · 다른 글 / 같은 이름이 처리 중)은 앞선 실행이 보냈다는 뜻이다 */
    const dedup = !r.ok && /idempotent/.test(r.name || "");
    if (r.ok || dedup) {
      for (const u of g.uids) {
        const extra = u === lead ? (dedup ? { dedup: r.name } : {}) : { sharedAddress: true };
        if (!(await noticeMarkSent(db, u, g, extra))) logMiss++;
      }
      sent++; streak = 0;
      continue;
    }
    /* 답을 못 받았으면 실패 횟수를 올리지 않는다 — 다음 실행이 같은 요청 이름으로 보내, 이미 나갔으면 메일 서비스가 막는다 */
    await ref.set({ status: "failed", error: r.name, failedAt: admin.firestore.FieldValue.serverTimestamp(),
                    ...(r.unsure ? { unsure: true } : { failures: claim.failures + 1, unsure: false }) }, { merge: true });
    failed++; streak++;
    if (r.unsure) unsure++;
    if (r.fatal) { stoppedBy = "auth"; break; }
    if (r.quota) { stoppedBy = "quota"; break; }
    if (streak >= NOTICE_FAIL_STREAK) { stoppedBy = "errors"; break; }
  }
  const left = targets.filter((g) => !g.uids.some((u) => sentUids.has(u))).length - sent - raced;
  Object.assign(out, { limit: cap, sent, failed, unsure, raced, busy, shared, logMiss, stoppedBy, remaining: left });
  return out;
}

/* 도구 · 시험이 쓰는 것 — 배포하는 함수가 아니다. 파이어베이스 배포 도구는 내보내기 목록을 Object.entries 로 훑어 함수를
   찾으므로(firebase-functions 의 loader extractStack) 열거되지 않는 칸(enumerable: false)은 보지 않는다. 배포 목록 검사
   (functions/tests/runtime.test.mjs ③)도 이 칸을 함수로 세지 않는다. 배포할 함수를 여기에 붙이지 말 것 — 배포되는 함수는
   위처럼 이름으로 내보낸다. */
Object.defineProperty(module.exports, "kosTools", {
  enumerable: false,
  value: Object.freeze({
    termsNotice: Object.freeze({ run: runTermsNotice, mail: termsNoticeMail, targets: termsNoticeTargets,
                                 deadline: noticeDeadline, limit: NOTICE_LIMIT }),
    billingMail, refundNotice: REFUND_NOTICE, termsVersion: TERMS_VERSION, termsNoticed: TERMS_NOTICED,
    readsCutoffDay, purgeOldReads,
  }),
});
