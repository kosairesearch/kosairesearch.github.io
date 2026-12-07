/* ============================================================
   카카오 · 네이버에서 돌아온 뒤 — 동의 화면 · 취소 · 안내 · 키보드 (2026-10-04)

   왜 있나
     사장 "네이버랑 카카오는 이용약관, 개인정보처리방침, 14세 이상, 마케팅 동의 화면이 안 떠".
     제공자의 동의 화면은 처음 연결할 때만 뜬다. 연결이 남은 채 계정만 없어진 사람이 다시 가입하면 동의
     화면 없이 계정이 만들어졌다. 이제 서버(socialLogin)가 그 사람의 연결을 끊고 reauth 로 알려 주면
     화면이 제공자로 한 번 더 보내 동의 화면을 띄우고, 받지 못하면 needConsent 로 우리 동의 화면에 보낸다.
     functions/tests/social-consent.test.mjs 가 서버를, 이 검사가 화면을 본다.

   보는 것 (실사이트 · 스테이징 — 파이어베이스와 제공자는 가짜로 끼운다)
     ① reauth → 제공자로 한 번 더(새 요청 · reauth 표시), 돌아오면 reauth:true 로 다시 묻고 가입을 마친다
     ② 서버가 reauth 를 또 주면 다시 보내지 않고 안내한다(제공자와 끝없이 오가지 않는다)
     ③ needConsent → 우리 동의 화면(Consent.html?next=…)으로 곧바로
     ③-3 · ⑥-2 가입 기록(sign_up)을 보냈다는 알림(event_callback)을 받은 뒤에 넘어가고, 알림이 오지 않아도 1초 남짓이면
         넘어간다(2026-12-07 — 보내자마자 넘어가면 같은 기록이 같은 분에 두 번 찍혔다)
     ④ 제공자 화면에서 취소(?error=access_denied) → '로그인이 취소되었습니다.' · 남의 요청이면 아무것도 안 함
     ⑤ 휴대폰(390×667)에서 실패 안내가 화면 안에 보인다
     ⑥ 약관 동의 — 체크 칸이 이름 있는 체크박스이고 스페이스 · 엔터로 체크된다(전체 동의 포함)
     ⑦ 메일 인증을 마친 뒤 '로그인하러 가기' 가 로그인 화면으로 간다(전에는 홈)

   실행
     node staging/tests/social-return.test.mjs
     SITE_ROOT=<고치기 전 사본> node staging/tests/social-return.test.mjs   # 고치기 전이면 걸리는지
   ============================================================ */
import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { extname, join, normalize } from "node:path";
import { fileURLToPath } from "node:url";

let chromium;
try { ({ chromium } = await import("playwright-core")); }
catch (e) { console.error("playwright-core 가 없습니다.  npm install --no-save playwright-core  후 다시 실행하세요."); process.exit(2); }

const ROOT = process.env.SITE_ROOT || fileURLToPath(new URL("../../", import.meta.url));
const CHROME = process.env.CHROME || "/opt/pw-browsers/chromium";
const MIME = { ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
  ".json": "application/json", ".svg": "image/svg+xml", ".png": "image/png", ".webp": "image/webp", ".woff2": "font/woff2" };

/* 가짜 파이어베이스. 서버 호출은 sessionStorage 의 __replies 를 차례로 답하고, 부른 내용은 __log 에 남긴다
   (제공자를 다녀오는 동안 페이지가 바뀌어도 같은 탭이면 남는다). 로그인하면 __user 에 남겨 다음 페이지도 로그인 상태다. */
const FAKE = {
  "firebase-app": `export function initializeApp(c){ return { options: c || {} }; }`,
  "firebase-auth": `
    const ss = sessionStorage;
    const A = { currentUser: JSON.parse(ss.getItem("__user") || "null") };
    export function getAuth(){ return A; }
    export function onAuthStateChanged(a, cb){ setTimeout(() => cb(A.currentUser), 0); return () => {}; }
    export class GoogleAuthProvider { setCustomParameters(){} addScope(){} }
    export async function signInWithCustomToken(a, t){ A.currentUser = { uid: "naver:2", email: "", providerData: [] }; ss.setItem("__user", JSON.stringify(A.currentUser)); return { user: A.currentUser }; }
    const no = async () => ({});
    export const createUserWithEmailAndPassword = no, deleteUser = no, signInWithEmailAndPassword = no, signInWithPopup = no,
      signOut = async () => { A.currentUser = null; ss.removeItem("__user"); }, applyActionCode = no, confirmPasswordReset = no;
    export async function verifyPasswordResetCode(){ return "you@example.com"; }
    export function getAdditionalUserInfo(){ return null; }`,
  "firebase-firestore": `
    export function getFirestore(){ return {}; } export function doc(){ return {}; } export function deleteField(){ return {}; }
    export async function getDoc(){ return { exists: () => false, data: () => null }; }
    export async function setDoc(){} export async function updateDoc(){} export async function deleteDoc(){}
    export function onSnapshot(){ return () => {}; }`,
  "firebase-functions": `
    export function getFunctions(){ return {}; }
    export function httpsCallable(f, name){
      return async (data) => {
        if (data && data.warm) return { data: { warm: true } };
        const ss = sessionStorage;
        ss.setItem("__log", JSON.stringify(JSON.parse(ss.getItem("__log") || "[]").concat([{ name, data }])));
        const replies = JSON.parse(ss.getItem("__replies") || "[]");
        const r = replies.shift(); ss.setItem("__replies", JSON.stringify(replies));
        if (r === undefined || r === "hang") return new Promise(() => {});
        if (r === "fail") { const e = new Error("internal"); e.code = "functions/internal"; throw e; }
        return { data: r };
      };
    }`,
};

let pass = 0, fail = 0;
const t = (ok, msg) => { if (ok) { pass++; console.log("  ✔ " + msg); } else { fail++; console.log("  ✘ " + msg); } };

const server = createServer(async (req, res) => {
  try {
    let rel = normalize(decodeURIComponent(req.url.split("?")[0])).replace(/^(\.\.[/\\])+/, "").replace(/^[/\\]+/, "");
    if (rel === "__blank") { res.writeHead(200, { "content-type": "text/html; charset=utf-8" }); res.end("<!doctype html><title>.</title>"); return; }
    if (rel.endsWith("/") || rel === "") rel += "index.html";
    const data = await readFile(join(ROOT, rel));
    res.writeHead(200, { "content-type": MIME[extname(rel)] || "application/octet-stream" });
    res.end(data);
  } catch (e) { res.writeHead(404, { "content-type": "text/html; charset=utf-8" }); res.end("<!doctype html><title>404</title>"); }
});
await new Promise((r) => server.listen(0, "127.0.0.1", r));
const HOST = `http://127.0.0.1:${server.address().port}/`;
const browser = await chromium.launch({ executablePath: CHROME });

/* 제공자 흉내 — 인가 주소로 오면 같은 state 로 우리 페이지에 code 를 붙여 돌려보낸다(동의 화면을 거친 셈) */
async function context(viewport = { width: 390, height: 844 }) {
  const ctx = await browser.newContext({ viewport });
  ctx.authorizeHits = [];
  /* 방문 통계 기록(KOSA.track)을 sessionStorage 의 __ev 에 남긴다 — 페이지가 넘어가도 같은 탭이면 남는다.
     측정 코드(analytics.js)가 KOSA 를 다시 놓아도 받아 둔 뒤 기록하는 쪽을 내준다. */
  await ctx.addInitScript(() => {
    let real = null;
    const rec = (n, p) => { try { const l = JSON.parse(sessionStorage.getItem("__ev") || "[]"); l.push([n, p || {}]); sessionStorage.setItem("__ev", JSON.stringify(l)); } catch (e) {} };
    /* 구글 애널리틱스 흉내 — 기록에 '보냈다는 알림'(event_callback)이 실려 있으면 __cb 밀리초 뒤에 부르고, 부른 기록 이름을
       __sent 에 남긴다. __cb 가 'none' 이면 부르지 않는다(통계가 막혀 알림이 오지 않는 경우). 페이지가 그 전에 넘어가면
       타이머가 사라져 __sent 가 남지 않는다 — 알림을 기다리지 않고 넘어가는 판을 그것으로 가린다(2026-12-07). */
    const answer = (n, p) => { try {
      if (!p || typeof p.event_callback !== "function") return;
      const w = sessionStorage.getItem("__cb") || "0";
      if (w === "none") return;
      setTimeout(() => { try { sessionStorage.setItem("__sent", n); } catch (e) {} p.event_callback(); }, Number(w) || 0);
    } catch (e) {} };
    if (typeof window.gtag !== "function") window.gtag = function () {};
    Object.defineProperty(window, "KOSA", { configurable: true,
      get() { return { on: () => true, track: (n, p) => { rec(n, p); answer(n, p); try { real && real.track(n, p); } catch (e) {} } }; },
      set(v) { real = v; } });
  });
  await ctx.route(/^https?:\/\/(?!127\.0\.0\.1)/, (route) => {
    const url = route.request().url();
    const m = url.match(/gstatic\.com\/firebasejs\/[\d.]+\/(firebase-[a-z-]+)\.js/);
    if (m && FAKE[m[1]]) return route.fulfill({ status: 200, contentType: "text/javascript", body: FAKE[m[1]] });
    if (/kauth\.kakao\.com\/oauth\/authorize|nid\.naver\.com\/oauth2\.0\/authorize/.test(url)) {
      ctx.authorizeHits.push(url);
      const u = new URL(url);
      return route.fulfill({ status: 302, headers: { location: `${u.searchParams.get("redirect_uri")}?code=c2&state=${u.searchParams.get("state")}` } });
    }
    return route.abort();
  });
  return ctx;
}
async function prime(p, base, page, { provider = "naver", next = "Watchlist.html", replies = [], reauth = false } = {}) {
  await p.goto(HOST + "__blank");
  await p.evaluate(([prov, b, pg, nx, rp, ra]) => {
    sessionStorage.setItem("kos_social", JSON.stringify({ provider: prov, next: nx, nonce: "n1", redirectUri: location.origin + "/" + b + pg, reauth: ra }));
    sessionStorage.setItem("__replies", JSON.stringify(rp));
  }, [provider, base, page, next, replies, reauth]);
}
/* 기록은 sessionStorage 에 있다. 관심종목 화면에 닿은 직후 그 화면이 한 번 더 넘어가면 읽는 도중 실행 문맥이 사라진다
   ('Execution context was destroyed'). 그 오류를 빈 기록으로 바꾸면 컴퓨터가 바쁜 날에만 '[]' 로 걸린다(2026-10-29 전체
   검사에서 걸렸고, 처리기에 부하를 걸어 재현했다) — 넘어간 뒤 다시 읽는다. 기록이 정말 비었으면 그대로 [] 를 돌려준다. */
const log = async (p) => {
  for (let i = 0; i < 20; i++) {
    try { return await p.evaluate(() => JSON.parse(sessionStorage.getItem("__log") || "[]")); }
    catch (e) { await p.waitForLoadState("load").catch(() => {}); await p.waitForTimeout(150); }
  }
  return [];
};
const errText = (p) => p.evaluate(() => { const e = document.getElementById("authErr"); return e && e.classList.contains("show") ? e.textContent : ""; });

for (const [site, base] of [["실사이트", ""], ["스테이징", "staging/"]]) {
  for (const page of ["Login.html", "Signup.html"]) {
    console.log(`\n${site} ${page}`);
    /* ① reauth → 제공자 한 번 더 → 가입 */
    {
      const ctx = await context(); const p = await ctx.newPage();
      await prime(p, base, page, { replies: [{ reauth: true }, { token: "tok", needConsent: false }] });
      await p.goto(`${HOST}${base}${page}?code=c1&state=n1`);
      const done = await p.waitForURL(/Watchlist\.html$/, { timeout: 15000 }).then(() => true).catch(() => false);
      const L = await log(p);
      const hit = ctx.authorizeHits[0] ? new URL(ctx.authorizeHits[0]) : null;
      t(ctx.authorizeHits.length === 1 && hit && hit.searchParams.get("state") !== "n1" && hit.searchParams.get("redirect_uri") === `${HOST}${base}${page}`,
        `① 제공자로 한 번 더 보낸다(새 요청) — ${ctx.authorizeHits.length}번 · state ${hit && hit.searchParams.get("state")}`);
      t(L.length === 2 && L[0].data.flow === 2 && !L[0].data.reauth && L[1].data.reauth === true && L[1].data.code === "c2",
        `① 처음엔 flow 2, 돌아온 길엔 reauth 표시 — ${JSON.stringify(L.map((x) => ({ code: x.data.code, flow: x.data.flow, reauth: x.data.reauth })))}`);
      t(done, `① 돌아와 가입을 마치고 원래 가려던 곳으로 — ${p.url().replace(HOST, "/")}`);
      await ctx.close();
    }
    if (page !== "Login.html") continue;   // 나머지는 같은 모듈 — 로그인 화면에서만 본다
    /* ② 서버가 reauth 를 또 줌 → 멈추고 안내 */
    {
      const ctx = await context(); const p = await ctx.newPage();
      await prime(p, base, page, { replies: [{ reauth: true }, { reauth: true }] });
      await p.goto(`${HOST}${base}${page}?code=c1&state=n1`);
      await p.waitForSelector("#authErr.show", { timeout: 15000 }).catch(() => {});
      const e = await errText(p);
      t(ctx.authorizeHits.length === 1 && /동의 절차를 마치지 못했습니다/.test(e) && /Login\.html$/.test(p.url()),
        `② 두 번째 reauth 에서 멈춤 — 제공자 ${ctx.authorizeHits.length}번 · ${e}`);
      await ctx.close();
    }
    /* ③ needConsent → 우리 동의 화면 */
    {
      const ctx = await context(); const p = await ctx.newPage();
      await prime(p, base, page, { replies: [{ token: "tok", needConsent: true }] });
      await p.goto(`${HOST}${base}${page}?code=c1&state=n1`);
      const ok = await p.waitForURL(/Consent\.html\?next=Watchlist\.html$/, { timeout: 15000 }).then(() => true).catch(() => false);
      t(ok, `③ needConsent → 동의 화면으로 — ${p.url().replace(HOST, "/")}`);
      const ev = await p.evaluate(() => JSON.parse(sessionStorage.getItem("__ev") || "[]")).catch(() => []);
      t(!ev.some((e) => e[0] === "sign_up"), `③ 동의 화면으로 가는 계정은 여기서 가입 기록을 남기지 않는다(그 화면이 남긴다) — ${JSON.stringify(ev)}`);
      await ctx.close();
    }
    /* ③-2 서버가 동의까지 갖춘 새 계정을 만듦(signedUp) → 가입 기록(sign_up) 한 번 · 그냥 로그인은 남기지 않음(2026-11-17) */
    for (const [label, reply, want] of [["새 계정", { token: "tok", needConsent: false, signedUp: true }, 1],
                                         ["기존 회원 로그인", { token: "tok", needConsent: false, signedUp: false }, 0],
                                         ["옛 서버(signedUp 없음)", { token: "tok", needConsent: false }, 0]]) {
      const ctx = await context(); const p = await ctx.newPage();
      await prime(p, base, page, { replies: [reply] });
      await p.goto(`${HOST}${base}${page}?code=c1&state=n1`);
      const done = await p.waitForURL(/Watchlist\.html$/, { timeout: 15000 }).then(() => true).catch(() => false);
      let ev = [];
      for (let i = 0; i < 20; i++) {
        try { ev = await p.evaluate(() => JSON.parse(sessionStorage.getItem("__ev") || "[]")); break; }
        catch (e) { await p.waitForLoadState("load").catch(() => {}); await p.waitForTimeout(150); }
      }
      const su = ev.filter((e) => e[0] === "sign_up");
      t(done && su.length === want && (!want || su[0][1].method === "naver"),
        `③-2 ${label} — 가입 기록 ${su.length}건(기대 ${want}) ${JSON.stringify(su)} · ${p.url().replace(HOST, "/")}`);
      await ctx.close();
    }
    /* ③-3 가입 기록을 보낸 뒤에 넘어간다(2026-12-07) — 보내자마자 넘어가면 같은 기록이 같은 분에 두 번 찍혔다.
       알림이 0.4초 뒤에 와도 그 뒤에 넘어가고(__sent 가 남는다), 알림이 오지 않아도 1초 남짓이면 넘어간다. */
    for (const [label, cb] of [["알림 0.4초 뒤", "400"], ["알림이 오지 않음", "none"]]) {
      const ctx = await context(); const p = await ctx.newPage();
      await prime(p, base, page, { replies: [{ token: "tok", needConsent: false, signedUp: true }] });
      await p.evaluate((c) => sessionStorage.setItem("__cb", c), cb);
      const t0 = Date.now();
      await p.goto(`${HOST}${base}${page}?code=c1&state=n1`);
      const done = await p.waitForURL(/Watchlist\.html$/, { timeout: 15000 }).then(() => true).catch(() => false);
      const ms = Date.now() - t0;
      let sent = null;
      for (let i = 0; i < 20; i++) {
        try { sent = await p.evaluate(() => sessionStorage.getItem("__sent")); break; }
        catch (e) { await p.waitForLoadState("load").catch(() => {}); await p.waitForTimeout(150); }
      }
      const ok = cb === "none" ? done && sent === null && ms < 6000 : done && sent === "sign_up";
      t(ok, `③-3 ${label} — 넘어감 ${done} · 보냈다는 알림 ${sent || "없음"} · ${ms}ms`);
      await ctx.close();
    }
    /* ④ 제공자 화면에서 취소 */
    {
      const ctx = await context(); const p = await ctx.newPage();
      await prime(p, base, page, {});
      await p.goto(`${HOST}${base}${page}?error=access_denied&error_description=Canceled+By+User&state=n1`);
      await p.waitForSelector("#authErr.show", { timeout: 15000 }).catch(() => {});
      const e = await errText(p);
      const ss = await p.evaluate(() => sessionStorage.getItem("kos_social"));
      t(e === "로그인이 취소되었습니다." && !ss && !/[?]/.test(p.url()), `④ 취소 안내 · 요청 정리 · 주소 정리 — ${e} · ${p.url().replace(HOST, "/")}`);
      await ctx.close();
    }
    {
      const ctx = await context(); const p = await ctx.newPage();
      await prime(p, base, page, {});
      await p.goto(`${HOST}${base}${page}?error=access_denied&state=someone-else`);
      await p.waitForLoadState("networkidle").catch(() => {});
      await p.waitForTimeout(300);
      t(!(await errText(p)), `④ 남의 요청(state 다름)이면 아무 말도 하지 않음`);
      await ctx.close();
    }
    /* ⑤ 휴대폰에서 실패 안내가 보이는 자리에 */
    {
      const ctx = await context({ width: 390, height: 667 }); const p = await ctx.newPage();
      await prime(p, base, page, { replies: ["fail"] });
      await p.goto(`${HOST}${base}${page}?code=c1&state=n1`);
      await p.waitForSelector("#authErr.show", { timeout: 15000 }).catch(() => {});
      await p.waitForTimeout(400);
      const r = await p.evaluate(() => { const b = document.getElementById("authErr").getBoundingClientRect(); return { top: Math.round(b.top), bottom: Math.round(b.bottom), h: innerHeight }; });
      t(r.top >= 0 && r.bottom <= r.h, `⑤ 실패 안내가 화면 안에 — ${JSON.stringify(r)}`);
      await ctx.close();
    }
  }

  /* ⑥ 약관 동의 — 키보드 · 화면 낭독기 */
  console.log(`\n${site} Consent.html`);
  {
    const ctx = await context({ width: 1280, height: 900 }); const p = await ctx.newPage();
    await p.goto(HOST + "__blank");
    await p.evaluate(() => sessionStorage.setItem("__user", JSON.stringify({ uid: "naver:2", email: "", providerData: [] })));
    await p.goto(`${HOST}${base}Consent.html?next=Watchlist.html`);
    await p.waitForLoadState("networkidle").catch(() => {});   // 동의 화면 스크립트가 손잡이를 단 뒤에 누른다
    await p.waitForTimeout(300);
    const names = ["전체 동의", "[필수] 만 14세 이상입니다", "[필수] 이용약관 동의", "[필수] 개인정보 수집·이용 동의", "[선택] 마케팅 정보 수신 동의"];
    const found = [];
    for (const n of names) found.push(await p.getByRole("checkbox", { name: n, exact: true }).count());
    t(found.every((c) => c === 1), `⑥ 이름 있는 체크박스 다섯 — ${JSON.stringify(found)}`);
    const aria = (k) => p.evaluate((k) => { const r = document.querySelector(`#consentMount .check[data-k="${k}"]`); return [r.classList.contains("on"), r.querySelector(".box").getAttribute("aria-checked")]; }, k);
    await p.getByRole("checkbox", { name: "[필수] 만 14세 이상입니다", exact: true }).focus({ timeout: 3000 }).catch(() => {});
    await p.keyboard.press("Space");
    const a1 = await aria("age14");
    await p.keyboard.press("Tab");        // 다음 칸(이용약관)으로
    const focused = await p.evaluate(() => { const b = document.activeElement; return b && b.closest(".check") ? b.closest(".check").dataset.k : (b && b.tagName); });
    await p.keyboard.press("Enter");
    const a2 = await aria("terms");
    t(JSON.stringify(a1) === '[true,"true"]' && focused === "terms" && JSON.stringify(a2) === '[true,"true"]',
      `⑥ 스페이스 · 탭 · 엔터로 체크 — 만14세 ${JSON.stringify(a1)} · 다음 칸 ${focused} · 이용약관 ${JSON.stringify(a2)}`);
    await p.getByRole("checkbox", { name: "전체 동의", exact: true }).focus({ timeout: 3000 }).catch(() => {});
    await p.keyboard.press("Space");
    const all = await p.evaluate(() => [...document.querySelectorAll("#consentMount .check .box")].map((b) => b.getAttribute("aria-checked")));
    t(all.every((v) => v === "true"), `⑥ 전체 동의를 키보드로 — ${JSON.stringify(all)}`);
    await ctx.close();
  }
  /* ⑥-2 구글 가입의 마지막 단계 — 가입 기록을 보낸 뒤에 넘어간다(2026-12-07). 보내자마자 넘어가면 같은 기록이
     같은 분에 두 번 찍히는 일이 있었다. 알림이 오지 않아도 넘어간다. */
  for (const [label, cb] of [["알림 0.4초 뒤", "400"], ["알림이 오지 않음", "none"]]) {
    const ctx = await context({ width: 1280, height: 900 }); const p = await ctx.newPage();
    await p.goto(HOST + "__blank");
    await p.evaluate((c) => {
      sessionStorage.setItem("__user", JSON.stringify({ uid: "g1", email: "you@example.com", emailVerified: true, providerData: [{ providerId: "google.com" }] }));
      sessionStorage.setItem("__replies", JSON.stringify([{ first: true, reconsent: false }]));
      sessionStorage.setItem("__cb", c);
    }, cb);
    await p.goto(`${HOST}${base}Consent.html?next=Watchlist.html`);
    await p.waitForLoadState("networkidle").catch(() => {});
    await p.waitForTimeout(300);
    await p.getByRole("checkbox", { name: "전체 동의", exact: true }).click({ timeout: 5000 }).catch(() => {});
    const t0 = Date.now();
    await p.click("#agreeBtn", { timeout: 5000 }).catch(() => {});
    /* 앞의 '/' 를 빼면 동의 화면 주소(Consent.html?next=Watchlist.html)에도 맞아 곧바로 끝난다 */
    const done = await p.waitForURL(/\/Watchlist\.html$/, { timeout: 15000 }).then(() => true).catch(() => false);
    const ms = Date.now() - t0;
    let ev = [], sent = null;
    for (let i = 0; i < 20; i++) {
      try { [ev, sent] = await p.evaluate(() => [JSON.parse(sessionStorage.getItem("__ev") || "[]"), sessionStorage.getItem("__sent")]); break; }
      catch (e) { await p.waitForLoadState("load").catch(() => {}); await p.waitForTimeout(150); }
    }
    const su = ev.filter((e) => e[0] === "sign_up");
    const ok = done && su.length === 1 && su[0][1].method === "google" &&
      (cb === "none" ? sent === null && ms < 6000 : sent === "sign_up");
    t(ok, `⑥-2 ${label} — 넘어감 ${done} · 가입 기록 ${su.length}건 · 보냈다는 알림 ${sent || "없음"} · ${ms}ms`);
    await ctx.close();
  }

  /* ⑦ 메일 인증 뒤 '로그인하러 가기' */
  console.log(`\n${site} auth-action.html`);
  {
    const ctx = await context(); const p = await ctx.newPage();
    await p.goto(`${HOST}${base}auth-action.html?mode=verifyEmail&oobCode=x&continueUrl=${encodeURIComponent("https://kosai.kr/Login.html")}&lang=ko`);
    await p.waitForSelector("a:has-text('로그인하러 가기')", { timeout: 15000 }).catch(() => {});
    const href = await p.evaluate(() => { const a = [...document.querySelectorAll("a")].find((x) => /로그인하러 가기/.test(x.textContent)); return a ? a.href : ""; });
    t(href === `${HOST}${base}Login.html`, `⑦ 인증 완료 → 로그인 화면 — ${href.replace(HOST, "/")}`);
    await ctx.close();
  }
}

await browser.close();
server.close();
console.log(`\n통과 ${pass} · 실패 ${fail}`);
process.exit(fail ? 1 : 0);
