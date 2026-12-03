/* ============================================================
   KOSAI — 리포트의 회원 전용 구간을 서버에서 받는다(실사이트 종목 페이지)
   ------------------------------------------------------------
   2026-12-03 부터 리포트의 실적 분석 ~ 종합 의견은 로그인한 회원에게만 보인다(리포트 열람 방법 변경).
   그 글은 공개 파일(data/reports_v2/{종목}.json)에 없다 — scripts/report_store.py 가 봉인해 두고, 서버 사본
   (Firestore reports_paid)을 함수 getReport 가 로그인 회원에게만 준다(CLAUDE.md '회원 전용 구간을 공개 파일에서 뺐다').

   전역 API: window.KOSReport.fetch(종목코드, 'ko'|'en') → Promise<{ ticker, paid, hash }>
     실패하면 code 를 가진 Error — unauthenticated / resource-exhausted(자동 수집 제한) / not-found / unavailable / internal
   종목 페이지 스크립트(stock/assets/stock.js)가 부른다. 이 모듈은 본문보다 늦게 뜨므로, 자리를 잡으면 'kos-report-ready'
   를 알린다. 함수 묶음(firebase-functions)은 처음 부를 때 받는다 — 로그인하지 않은 방문자는 받지 않는다.
   ============================================================ */
import { app, auth, isConfigured, SOCIAL } from "./firebase-config.js?v=7b8f27a5";

let fnsP = null;
function fns() {
  if (!fnsP) {
    fnsP = import("https://www.gstatic.com/firebasejs/10.12.2/firebase-functions.js")
      .then((m) => ({ m, f: m.getFunctions(app, SOCIAL.functionsRegion || "asia-northeast3") }))
      .catch((e) => { fnsP = null; throw e; });       // 묶음을 못 받았으면 다음에 다시 받는다
  }
  return fnsP;
}

function fail(code, msg) {
  const e = new Error(msg || code);
  e.code = code;
  return e;
}

async function fetchGated(ticker, lang) {
  if (!isConfigured) throw fail("unavailable", "설정 전");
  try { if (auth.authStateReady) await auth.authStateReady(); } catch (e) { /* 그대로 아래에서 본다 */ }
  if (!auth.currentUser) throw fail("unauthenticated", "로그인이 필요합니다.");
  let res;
  try {
    const { m, f } = await fns();
    res = await m.httpsCallable(f, "getReport", { timeout: 20000 })({ ticker, lang: lang === "en" ? "en" : "ko" });
  } catch (e) {
    // 함수는 'functions/not-found' 꼴로 준다 — 앞머리를 떼고 넘긴다
    throw fail(String((e && e.code) || "internal").replace(/^functions\//, ""), e && e.message);
  }
  return res && res.data;
}

window.KOSReport = { fetch: fetchGated };
document.dispatchEvent(new Event("kos-report-ready"));
