/* ============================================================
   회원 전용 구간 전달 — 결제를 켜기 전(지금)의 getReport
   ------------------------------------------------------------
   실행:  node functions/tests/free-report.test.mjs
          FN_INDEX=<고치기 전 functions/index.js> node functions/tests/free-report.test.mjs   # 고치기 전이면 걸리는지

   왜 있는가. 2026-12-03 부터 리포트의 실적 분석 ~ 종합 의견은 로그인한 회원에게 무료로
   보인다(리포트 열람 방법 변경). 그 글을 공개 파일(data/reports_v2)에서 빼고 서버만 주게
   했다(사장 "숨겨야지"). 결제 스위치(KOSAI_PAYMENTS)가 꺼진 동안 getReport 는
     · 로그인한 회원이면 구독 없이 reports_paid/{종목}의 잠긴 칸만 준다
     · 로그인하지 않았거나, 비밀번호 계정이 메일을 인증하지 않았으면 거절한다
     · 열람 기록(report_reads)을 남기지 않는다 — 지금 처리방침에 없는 기록이다
     · 자동 수집 제한(60분 · 새 종목 60개)은 인스턴스의 기억으로만 센다
   결제를 켠 뒤의 동작은 report-reads · refund-rule · period 시험이 본다(그대로다).

   진짜 getReport 를 가짜 파이어스토어로 돌린다(lib/paid-harness.mjs · 결제 꺼짐).
   ============================================================ */
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

process.env.HARNESS_PAYMENTS = "off";
const H = await import("./lib/paid-harness.mjs");
const { clock, call, reset, store, ok, eq, section, done, MIN, HOUR, SRC } = H;

const T0 = Date.parse("2026-12-03T01:00:00Z");
const GATED = ["earnings", "industry", "outlook", "valuation_comment", "bull", "bear", "risks", "checkpoints", "verdict"];
const SOCIAL = { firebase: { sign_in_provider: "custom" } };             // 카카오 · 네이버(맞춤 토큰)
const GOOGLE = { firebase: { sign_in_provider: "google.com" }, email_verified: true };
const PW_OK = { firebase: { sign_in_provider: "password" }, email_verified: true };
const PW_NO = { firebase: { sign_in_provider: "password" }, email_verified: false };

/* 서버 사본 문서 — scripts/report_store.py publish 가 올리는 꼴 그대로: 잠긴 칸을 JSON 한 덩어리(body)로 */
function doc(t) {
  const g = gated(t);
  return { ticker: t, hash: "h" + t, updatedAt: "2026-12-03T00:00:00Z", body: JSON.stringify(g) };
}
function gated(t) {
  return {
    earnings: { ko: "실적 분석 " + t, en: "Earnings " + t },
    industry: { ko: "산업", en: "Industry" }, outlook: { ko: "전망", en: "Outlook" },
    valuation_comment: { ko: "밸류", en: "Valuation" },
    bull: [{ title: { ko: "강세", en: "Bull" }, body: { ko: "본문", en: "Body" } }],
    bear: [{ title: { ko: "약세", en: "Bear" }, body: { ko: "본문", en: "Body" } }],
    risks: [{ cat: { ko: "규제", en: "Rules" }, body: { ko: "본문", en: "Body" } }],
    checkpoints: [{ when: { ko: "2027년 3월", en: "Mar 2027" }, what: { ko: "사업보고서", en: "Annual report" } }],
    verdict: { body: { ko: "종합", en: "Overall" } },
  };
}
const LIST = Array.from({ length: 130 }, (_, i) => String(100000 + i));
function begin() {
  reset();
  clock.add(3 * HOUR);              // 앞 구간의 기억(60분 창)이 남지 않게
  for (const t of LIST) store.set(`reports_paid/${t}`, doc(t));
}
const open = (t, token = SOCIAL, uid = "m1", data = {}) => call("getReport", { ticker: t, ...data }, { uid, token });
const reads = () => [...store.keys()].filter((k) => k.startsWith("report_reads/"));
clock.set(T0);

/* ── ① 로그인 회원이면 구독 없이 받는다 ── */
section("① 결제를 켜기 전 — 로그인 회원은 구독 없이 잠긴 칸을 받는다");
{
  begin();
  const r = await open(LIST[0]);
  ok("카카오 · 네이버 회원(맞춤 토큰)이 받는다", !!r.data, JSON.stringify(r.error));
  eq("  받는 칸은 잠긴 아홉 칸뿐이다", r.data && Object.keys(r.data.paid).sort(), [...GATED].sort());
  eq("  글이 문서 그대로다", r.data && r.data.paid.earnings, { ko: "실적 분석 " + LIST[0], en: "Earnings " + LIST[0] });
  eq("  지문(hash)을 함께 준다", r.data && r.data.hash, "h" + LIST[0]);
  ok("  문서의 다른 칸(ticker · hash · updatedAt)은 paid 에 섞이지 않는다",
     !!r.data && !("hash" in r.data.paid) && !("updatedAt" in r.data.paid) && !("ticker" in r.data.paid));
  ok("구글 회원이 받는다", !!(await open(LIST[1], GOOGLE)).data);
  ok("메일을 인증한 비밀번호 회원이 받는다", !!(await open(LIST[2], PW_OK)).data);
  ok("구독 문서가 없어도 받는다", ![...store.keys()].some((k) => k.startsWith("subscriptions/")));
}

/* ── ② 거절 ── */
section("② 로그인하지 않았거나 메일 인증 전이면 거절한다");
{
  begin();
  eq("로그인하지 않으면 unauthenticated", ((await call("getReport", { ticker: LIST[0] }, { uid: null })).error || {}).code, "unauthenticated");
  eq("메일을 인증하지 않은 비밀번호 계정은 unauthenticated", ((await open(LIST[0], PW_NO)).error || {}).code, "unauthenticated");
  eq("없는 종목은 not-found", ((await open("999999")).error || {}).code, "not-found");
  eq("종목코드 꼴이 틀리면 invalid-argument", ((await open("12345")).error || {}).code, "invalid-argument");
}

/* ── ③ 기록하지 않는다 ── */
section("③ 열람 기록을 남기지 않는다(지금 처리방침에 없는 기록)");
{
  begin();
  for (const t of LIST.slice(0, 5)) await open(t);
  eq("report_reads 문서가 하나도 없다", reads(), []);
  ok("구독 · 결제 문서도 만들지 않는다", ![...store.keys()].some((k) => /^(subscriptions|payments)\//.test(k)));
}

/* ── ④ 자동 수집 제한 ── */
section("④ 자동 수집 제한 — 최근 60분 안에 새 종목 60개까지");
{
  begin();
  const bad = [];
  for (let i = 0; i < 60; i++) { const r = await open(LIST[i]); if (!r.data) bad.push([i, r.error && r.error.code]); clock.add(10 * 1000); }
  ok("새 종목 60개를 10초 간격으로 연다", bad.length === 0, JSON.stringify(bad.slice(0, 3)));
  const r61 = await open(LIST[60]);
  eq("61번째 새 종목은 resource-exhausted", (r61.error || {}).code, "resource-exhausted");
  eq("  안내 문구(한국어)", (r61.error || {}).message, "짧은 시간에 리포트를 너무 많이 열어 열람이 잠시 제한되었습니다. 잠시 후 다시 이용하여 주시기 바랍니다.");
  eq("  영어 화면이면 영어", ((await open(LIST[60], SOCIAL, "m1", { lang: "en" })).error || {}).message,
     "You opened too many reports in a short time, so viewing is paused for a while. Please try again shortly.");
  ok("  창 안에서 이미 연 종목은 다시 열린다", !!(await open(LIST[5])).data);
  ok("  없는 종목을 눌러도 칸을 쓰지 않는다(not-found 가 먼저)", ((await open("999998")).error || {}).code === "not-found");
  ok("  다른 회원은 따로 센다", !!(await open(LIST[60], SOCIAL, "m2")).data);
  clock.add(60 * MIN);
  ok("60분이 지나 창에서 빠지면 다시 연다", !!(await open(LIST[61])).data);
  eq("  그래도 열람 기록은 없다", reads(), []);
}

/* ── ⑤ 결제를 켜면 지금까지의 길 ── */
section("⑤ 결제를 켠 뒤의 길은 그대로다");
{
  const at = SRC.indexOf("exports.getReport");
  const body = SRC.slice(at, SRC.indexOf("/* ── 회원 탈퇴", at));
  ok("무료 길은 결제 스위치가 꺼졌을 때만 탄다(if (!PAYMENTS_LIVE))", /if \(!PAYMENTS_LIVE\) \{/.test(body));
  ok("구독 확인(subActive)과 열람 기록(recordRead)이 그 뒤에 남아 있다",
     body.indexOf("if (!PAYMENTS_LIVE)") < body.indexOf("subActive(sub)") && body.indexOf("subActive(sub)") < body.indexOf("recordRead(db, uid, ticker)"));
}

/* ── ⑥ 칸 목록이 봉인 도구와 같다 ── */
section("⑥ 잠긴 칸 목록 = scripts/report_store.py GATED_KEYS = 화면의 TZ_KEYS");
{
  const HERE = dirname(fileURLToPath(import.meta.url));
  const ROOT = join(HERE, "..", "..");
  const fnKeys = JSON.parse((/const GATED_KEYS = (\[[^\]]*\]);/.exec(SRC.replace(/\s+/g, " ")) || [, "[]"])[1].replace(/'/g, '"'));
  eq("functions GATED_KEYS", fnKeys, GATED);
  let py = [];
  try {
    const t = readFileSync(join(ROOT, "scripts", "report_store.py"), "utf8");
    py = JSON.parse("[" + ((/GATED_KEYS = \(([^)]*)\)/.exec(t) || [, ""])[1].replace(/#[^\n]*/g, "").replace(/'/g, '"').trim().replace(/,\s*$/, "")) + "]");
  } catch (e) { py = ["(읽지 못함) " + e.message]; }
  eq("report_store.py GATED_KEYS", py, GATED);
  const js = readFileSync(join(ROOT, "scripts", "build_stock_staging.py"), "utf8");
  const tz = JSON.parse(((/var TZ_KEYS=(\[[^\]]*\]);/.exec(js)) || [, "[]"])[1].replace(/'/g, '"'));
  eq("종목 화면 TZ_KEYS", tz, GATED);
}

/* ── ⑦ 서버 사본 문서의 꼴 ── */
section("⑦ 서버 사본 문서 — publish 가 올리는 꼴(body · JSON 한 덩어리)을 풀어 준다");
{
  begin();
  const r = await open(LIST[0]);
  eq("body 를 풀어 잠긴 칸을 준다", r.data && r.data.paid.checkpoints, gated(LIST[0]).checkpoints);
  ok("body · 지문 · 올린 시각은 paid 에 섞이지 않는다", !!r.data && !("body" in r.data.paid) && !("hash" in r.data.paid));
  store.set(`reports_paid/${LIST[1]}`, Object.assign({ ticker: LIST[1], hash: "old" }, gated(LIST[1])));
  eq("칸을 바로 둔 옛 꼴도 읽는다", (await open(LIST[1])).data.paid.verdict, gated(LIST[1]).verdict);
  store.set(`reports_paid/${LIST[2]}`, { ticker: LIST[2], hash: "x", body: "{깨진" });
  eq("body 가 깨졌으면 빈 칸(화면은 '불러오지 못했습니다')", (await open(LIST[2])).data.paid, {});
  const HERE = dirname(fileURLToPath(import.meta.url));
  const py = readFileSync(join(HERE, "..", "..", "scripts", "report_store.py"), "utf8");
  ok("publish 가 이 꼴로 올린다(report_store.py — ticker · hash · body · updatedAt)", /\{"ticker": tk, "hash": want\[tk\], "body": text,/.test(py));
}

done();
