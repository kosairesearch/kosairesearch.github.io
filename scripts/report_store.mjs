/* 리포트 봉인 풀기 — scripts/report_store.py 의 노드 판(읽기만). 시험이 로그인 회원 화면을 그릴 때 잠긴 칸이 필요하다.
   봉인은 파이썬만 한다(report_store.save). 형식: "KSR1" + nonce(12) + AES-256-GCM(zlib(JSON)) — 열쇠는 REPORTS_KEY(64자리 16진)
   또는 ~/.kosai/reports-key. 합치는 순서도 파이썬 merge 와 같다. */
import { readFileSync, existsSync } from "node:fs";
import { createHmac, createDecipheriv } from "node:crypto";
import { inflateSync } from "node:zlib";
import { join } from "node:path";
import { homedir } from "node:os";

export const GATED_KEYS = ["earnings", "industry", "outlook", "valuation_comment", "bull", "bear", "risks", "checkpoints", "verdict"];
const DERIVED = ["hasPaid", "teaser", "gated"];
const ORDER = ["title", "lead", "keypoints", "business", ...GATED_KEYS, "sources", "v", "model", "ticker", "name", "name_en",
  "sector", "categories", "market", "reportDate", "reportTs", "dataDate", "quant", "textRules", "riskSplit"];

export function reportsKey(required = true) {
  let v = (process.env.REPORTS_KEY || "").trim();
  const f = process.env.REPORTS_KEY_FILE || join(homedir(), ".kosai", "reports-key");
  if (!v && existsSync(f)) v = readFileSync(f, "utf8").trim();
  if (!v) {
    if (required) throw new Error("리포트 열쇠가 없다(REPORTS_KEY · ~/.kosai/reports-key) — report_store.py key-open 으로 받는다");
    return null;
  }
  if (!/^[0-9a-f]{64}$/.test(v)) throw new Error("리포트 열쇠의 꼴이 틀렸다");
  return Buffer.from(v, "hex");
}

export function unseal(tk, buf, key = reportsKey()) {
  if (buf.subarray(0, 4).toString("latin1") !== "KSR1") throw new Error(tk + ": 봉인 파일의 꼴이 아니다");
  const enc = createHmac("sha256", key).update("kosai-reports-enc-v1").digest();
  const nonce = buf.subarray(4, 16), body = buf.subarray(16, buf.length - 16), tag = buf.subarray(buf.length - 16);
  const d = createDecipheriv("aes-256-gcm", enc, nonce);
  d.setAAD(Buffer.from("kosai-reports-v1:" + tk, "ascii"));
  d.setAuthTag(tag);
  const raw = inflateSync(Buffer.concat([d.update(body), d.final()]));
  return JSON.parse(raw.toString("utf8"));
}

export function merge(pub, hid) {
  const out = {};
  for (const k of ORDER) {
    if (k in pub && !DERIVED.includes(k)) out[k] = pub[k];
    else if (k in hid) out[k] = hid[k];
  }
  for (const k of Object.keys(pub)) if (!(k in out) && !DERIVED.includes(k)) out[k] = pub[k];
  for (const k of Object.keys(hid).sort()) if (!(k in out)) out[k] = hid[k];
  return out;
}

export const isSealed = (pub) => !!(pub && typeof pub === "object" && pub.gated && typeof pub.gated === "object");

/* 공개 파일 글 → 전체 리포트(봉인하지 않은 파일이면 그대로). root 는 저장소 맨 위. */
export function fullOf(root, tk, pubText, key) {
  const pub = JSON.parse(pubText);
  if (!isSealed(pub)) return pub;
  const sp = join(root, "data", "reports_v2_sealed", tk + ".bin");
  return merge(pub, unseal(tk, readFileSync(sp), key || reportsKey()));
}

export function loadFull(root, tk, key) {
  return fullOf(root, tk, readFileSync(join(root, "data", "reports_v2", tk + ".json"), "utf8"), key);
}

/* 잠긴 칸만(서버 getReport 가 주는 paid 와 같은 꼴) */
export function gatedOf(full) {
  const o = {};
  for (const k of GATED_KEYS) if (full[k] !== undefined && full[k] !== null) o[k] = full[k];
  return o;
}
