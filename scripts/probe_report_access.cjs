#!/usr/bin/env node
/* ============================================================
   회원 전용 구간 전달 점검 — 실제 함수 getReport 를 비회원 · 회원으로 불러 본다(2026-12-03)
   ------------------------------------------------------------
   실행: Actions → 🔐 회원 전용 구간 전달 점검(report_access_probe.yml · 수동 · 돈 안 듦)

   왜 있는가. 2026-12-03 부터 리포트의 실적 분석 ~ 종합 의견은 공개 파일에 없고, 로그인한 회원의 브라우저가
   함수 getReport 에서 받는다(CLAUDE.md '회원 전용 구간을 공개 파일에서 뺐다'). 저장소의 시험은 함수 묶음 ·
   파이어베이스를 가짜로 끼워 돌므로, 실제 함수 · 서버 사본 · 브라우저 요청(CORS)이 이어지는지는 보지 못한다.
   이 점검은 브라우저가 보내는 것과 같은 요청을 실제 함수에 보낸다.
     ① 로그인하지 않으면 거절(UNAUTHENTICATED)
     ② kosai.kr 의 브라우저 사전 요청(CORS)을 받는다
     ③ 점검용 회원(맞춤 토큰 — 카카오 · 네이버 회원과 같은 꼴)은 잠긴 아홉 칸을 받고, 그 지문이 공개 파일의 지문과 같다
     ④ 없는 종목은 not-found
   점검용 회원(probe-report-access)은 끝나면 지운다 — 파이어스토어 회원 문서는 만들지 않는다.

   실행 기록은 공개다 — 글을 찍지 않는다(칸 이름 · 개수 · 글자 수 · 지문이 같은지만).
   ============================================================ */
"use strict";
const fs = require("fs");
const path = require("path");

const ROOT = path.join(__dirname, "..");
const FN = path.join(ROOT, "functions");
const PROJECT = "kosai-ae167";
const REGION = "asia-northeast3";
const URL = `https://${REGION}-${PROJECT}.cloudfunctions.net/getReport`;
const ORIGIN = "https://kosai.kr";
const UID = "probe-report-access";
// 잠긴 칸 — scripts/report_store.py GATED_KEYS 와 같다(가나다 순으로 견준다)
const GATED = ["bear", "bull", "checkpoints", "earnings", "industry", "outlook", "risks", "valuation_comment", "verdict"];
const TICKERS = String(process.env.TICKERS || "005930,000660,035420")
  .split(",").map((s) => s.trim().toUpperCase()).filter((s) => /^[0-9A-Z]{6}$/.test(s));

let pass = 0;
let fail = 0;
function ok(cond, name, detail) {
  if (cond) pass++; else fail++;
  console.log(`  ${cond ? "✔" : "✘"} ${name}${detail ? " — " + detail : ""}`);
}

function apiKey() {
  const t = fs.readFileSync(path.join(ROOT, "firebase-config.js"), "utf8");
  const m = /apiKey:\s*"([^"]+)"/.exec(t);
  if (!m) throw new Error("firebase-config.js 에서 apiKey 를 찾지 못했다");
  return m[1];
}

async function call(data, token) {
  const headers = { "Content-Type": "application/json", Origin: ORIGIN };
  if (token) headers.Authorization = "Bearer " + token;
  const r = await fetch(URL, { method: "POST", headers, body: JSON.stringify({ data }) });
  let body = null;
  try { body = await r.json(); } catch (e) { /* 몸통이 JSON 이 아니면 null */ }
  return { status: r.status, body };
}

// 글자 수만 센다 — 글은 찍지 않는다
function textLen(v) {
  if (v == null) return 0;
  if (typeof v === "string") return v.length;
  if (Array.isArray(v)) return v.reduce((s, x) => s + textLen(x), 0);
  if (typeof v === "object") return Object.values(v).reduce((s, x) => s + textLen(x), 0);
  return 0;
}

(async () => {
  console.log(`## 회원 전용 구간 전달 점검 — ${URL.replace(/^https:\/\//, "")} · 종목 ${TICKERS.join(", ")}`);

  console.log("① 로그인하지 않은 요청");
  const anon = await call({ ticker: TICKERS[0] || "005930" });
  const anonStatus = anon.body && anon.body.error && anon.body.error.status;
  ok(anonStatus === "UNAUTHENTICATED", "거절한다(UNAUTHENTICATED)", `HTTP ${anon.status} · ${anonStatus || "오류 없음"}`);
  ok(!(anon.body && anon.body.result), "잠긴 칸을 주지 않는다");

  console.log("② 브라우저 사전 요청(CORS) — kosai.kr");
  const pre = await fetch(URL, {
    method: "OPTIONS",
    headers: { Origin: ORIGIN, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "authorization,content-type" },
  });
  const acao = pre.headers.get("access-control-allow-origin");
  const acah = String(pre.headers.get("access-control-allow-headers") || "").toLowerCase();
  ok(pre.status < 300 && (acao === ORIGIN || acao === "*") && acah.includes("authorization"),
     "kosai.kr 에서 보낸 요청을 받는다", `HTTP ${pre.status} · 허용 출처 ${acao || "없음"}`);

  const admin = require(require.resolve("firebase-admin", { paths: [FN] }));
  admin.initializeApp({ projectId: PROJECT });
  try {
    console.log("③ 점검용 회원(맞춤 토큰 — 카카오 · 네이버 회원과 같은 꼴)");
    const ct = await admin.auth().createCustomToken(UID, { probe: true });
    const r = await fetch(`https://identitytoolkit.googleapis.com/v1/accounts:signInWithCustomToken?key=${apiKey()}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Referer: ORIGIN + "/" },
      body: JSON.stringify({ token: ct, returnSecureToken: true }),
    });
    const j = await r.json().catch(() => ({}));
    const idToken = j && j.idToken;
    ok(!!idToken, "점검용 회원으로 로그인", idToken ? "" : `HTTP ${r.status} · ${(j && j.error && j.error.message) || "토큰 없음"}`);
    if (idToken) {
      for (const tk of TICKERS) {
        let pub = {};
        try { pub = JSON.parse(fs.readFileSync(path.join(ROOT, "data", "reports_v2", tk + ".json"), "utf8")); } catch (e) { /* 없으면 아래에서 걸린다 */ }
        const res = await call({ ticker: tk, lang: "ko" }, idToken);
        const result = res.body && res.body.result;
        const paid = result && result.paid;
        const keys = paid ? Object.keys(paid).sort() : [];
        const want = pub.gated && pub.gated.hash;
        ok(JSON.stringify(keys) === JSON.stringify(GATED) && !!want && result.hash === want,
           `${tk} — 잠긴 아홉 칸을 받고 지문이 공개 파일과 같다`,
           paid ? `칸 ${keys.length}개 · 글 ${keys.reduce((s, k) => s + textLen(paid[k]), 0).toLocaleString("ko-KR")}자 · 지문 ${result.hash === want ? "같음" : "다름"}`
                : `HTTP ${res.status} · ${(res.body && res.body.error && res.body.error.status) || "결과 없음"}`);
        ok(!paid || keys.every((k) => textLen(paid[k]) > 0), `${tk} — 빈 칸이 없다`);
      }
      console.log("④ 없는 종목");
      const nf = await call({ ticker: "999999", lang: "ko" }, idToken);
      const nfStatus = nf.body && nf.body.error && nf.body.error.status;
      ok(nfStatus === "NOT_FOUND", "not-found 로 답한다", `HTTP ${nf.status} · ${nfStatus || "오류 없음"}`);
    }
  } finally {
    try {
      await admin.auth().deleteUser(UID);
      console.log("· 점검용 회원을 지웠다");
    } catch (e) {
      console.log(`· 점검용 회원 지우기 — ${e.code || e.message}`);
    }
  }
  console.log(`\n통과 ${pass} · 실패 ${fail}`);
  process.exit(fail ? 1 : 0);
})().catch((e) => {
  console.log(`✘ 점검이 멈췄다 — ${e.code || ""} ${String(e.message || e).slice(0, 200)}`);
  process.exit(1);
});
