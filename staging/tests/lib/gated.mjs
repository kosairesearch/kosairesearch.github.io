/* ============================================================
   시험 브라우저에 회원 전용 구간을 내준다 — 진짜 함수 getReport 대신
   ------------------------------------------------------------
   2026-12-03 부터 리포트의 실적 분석 ~ 종합 의견은 공개 파일(data/reports_v2)에 없다 — scripts/report_store.py 가
   봉인하고(data/reports_v2_sealed), 로그인 회원은 함수 getReport 에서 받는다(실사이트 report-access.js · 스테이징 시연
   demo-backend.js). 로그인 회원 화면을 그리는 시험은
     · 파이어베이스 함수 묶음(firebase-functions)을 FUNCTIONS_FAKE 로 바꿔 끼우고
     · routeGated(ctx, ROOT) 로 /__gated/{종목}.json 을 저장소의 봉인을 풀어 답하게 한다(report_store.mjs).
   열쇠(REPORTS_KEY · ~/.kosai/reports-key)가 없으면 시험이 멈춘다 — 공개 칸만으로 통과하지 않게.
   ============================================================ */
import { loadFull, gatedOf, reportsKey } from "../../../scripts/report_store.mjs";

export const FUNCTIONS_FAKE = `export function getFunctions(){ return {}; }
export function httpsCallable(f, name){ return async (data) => {
  if (name !== "getReport") return { data: {} };
  const tk = String((data && data.ticker) || "");
  const r = await fetch("/__gated/" + encodeURIComponent(tk) + ".json", { cache: "no-store" });
  if (!r.ok) { const e = new Error("리포트를 찾을 수 없습니다."); e.code = r.status === 429 ? "functions/resource-exhausted" : "functions/not-found"; throw e; }
  return { data: await r.json() };
}; }`;

/* 받은 종목 — 시험이 '서버에서 받았다'를 셀 때 쓴다 */
export const gatedHits = [];

/* Playwright 문맥에 붙인다. opts.fail(tk) 가 참이면 그 종목은 not-found, opts.busy(tk) 면 자동 수집 제한(429) */
export async function routeGated(ctx, root, opts = {}) {
  reportsKey();   // 열쇠가 없으면 여기서 멈춘다
  await ctx.route(/\/__gated\/[0-9A-Z]{6}\.json/, async (route) => {
    const tk = /\/__gated\/([0-9A-Z]{6})\.json/.exec(route.request().url())[1];
    gatedHits.push(tk);
    if (opts.busy && opts.busy(tk)) return route.fulfill({ status: 429, contentType: "application/json", body: "{}" });
    if (opts.fail && opts.fail(tk)) return route.fulfill({ status: 404, contentType: "application/json", body: "{}" });
    let full;
    try { full = loadFull(root, tk); } catch (e) { return route.fulfill({ status: 404, contentType: "application/json", body: "{}" }); }
    const paid = gatedOf(full);
    if (!Object.keys(paid).length) return route.fulfill({ status: 404, contentType: "application/json", body: "{}" });
    const body = JSON.stringify({ ticker: tk, paid, hash: (full.gated && full.gated.hash) || null });
    if (opts.delay) await new Promise((r) => setTimeout(r, opts.delay));
    return route.fulfill({ status: 200, contentType: "application/json", body });
  });
}

/* 파이어베이스를 통째로 막은 시험(바깥 요청을 모두 끊는 시험) — report-access.js 가 뜨지 못하므로 window.KOSReport 를 미리 세운다 */
export async function installReportFake(ctx) {
  await ctx.addInitScript(() => {
    window.KOSReport = { fetch: async (tk) => {
      const r = await fetch("/__gated/" + encodeURIComponent(tk) + ".json", { cache: "no-store" });
      if (!r.ok) { const e = new Error("리포트를 찾을 수 없습니다."); e.code = r.status === 429 ? "resource-exhausted" : "not-found"; throw e; }
      return r.json();
    } };
  });
}

/* 전체 리포트(시험이 잠긴 절의 글을 견줄 때) */
export { loadFull, gatedOf };
