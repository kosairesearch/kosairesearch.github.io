/* ============================================================
   잠긴 절의 미리보기 — 공개 파일의 teaser 가 화면 스크립트가 만들 것과 글자 하나까지 같은가(2026-12-03)

   왜 있나
     회원 전용 구간(실적 분석 ~ 종합 의견)을 공개 파일에서 뺐다(scripts/report_store.py 봉인). 그러면 화면이 미리보기
     (잠긴 첫 절의 앞 문단 · 절마다 글자 수 → 잠금 카드의 '약 N분 분량')를 스스로 만들 수 없다. 그래서 저장할 때 파이썬
     (report_store.teaser)이 화면의 deriveTeaser · tzLead 를 옮긴 코드로 만들어 공개 파일에 싣는다. 두 벌이 한 글자라도
     어긋나면 미리 그린 페이지와 로그인하지 않은 사람의 화면이 바뀐다. 진짜 화면 스크립트(stock/assets/stock.js)에서
     함수를 떼어 와 봉인을 푼 전체 리포트로 돌리고, 공개 파일의 teaser 와 견준다 — 리포트 전부 · 두 말.

   보는 것
     1. 공개 파일에 잠긴 칸이 없다 · teaser(ko · en) · 지문이 있다
     2. 화면 스크립트의 deriveTeaser() + 첫 산문 절의 tzLead(앞 문단) = 공개 파일의 teaser — 전부 · 두 말
     3. 화면 스크립트가 공개 파일의 teaser 를 쓴다(말마다 · 미리 자른 앞 문단을 다시 자르지 않는다)
     4. 강세 · 약세 요인과 리스크 요인에는 잠금 카드 목록의 머리 글(heads — 요인 제목, 리스크 분류)이 항목마다 있다(2026-12-04 사장 2안)

   실행   node staging/tests/teaser-parity.test.mjs        (열쇠가 없으면 멈춘다 — report_store.py key-open)
   ============================================================ */
import vm from "node:vm";
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { fullOf, GATED_KEYS, reportsKey } from "../../scripts/report_store.mjs";

const ROOT = fileURLToPath(new URL("../../", import.meta.url));
let pass = 0, fail = 0;
const ok = (cond, name, extra = "") => {
  if (cond) { pass++; console.log(`  ✅ ${name}`); } else { fail++; console.log(`  ❌ ${name}${extra ? "  — " + extra : ""}`); }
};

function grab(src, head) {
  const i = src.indexOf(head);
  if (i < 0) return null;
  let j = src.indexOf("{", i), depth = 0;
  for (let k = j; k < src.length; k++) {
    if (src[k] === "{") depth++;
    else if (src[k] === "}" && --depth === 0) return src.slice(i, k + 1);
  }
  return null;
}

const js = readFileSync(join(ROOT, "stock/assets/stock.js"), "utf8");
const parts = ["function splitSentences(", "function chunkPara(", "function pk(", "function tzLens(", "function tzSum(",
  "function tzChars(", "function deriveTeaser(", "function tzLead("].map((h) => [h, grab(js, h)]);
const missing = parts.filter(([, s]) => !s).map(([h]) => h);
ok(!missing.length, "화면 스크립트에서 미리보기 함수를 떼어 왔다", missing.join(" · "));
const para = (js.match(/var PARA_KO=\d+,\s*PARA_EN=\d+;/) || [""])[0], prose = (js.match(/var TZ_PROSE=\[[^\]]*\];/) || [""])[0];
const ctx = vm.createContext({});
vm.runInContext(`var REP=null, LANG='ko'; function EN(){ return LANG==='en'; } ${para} ${prose} ${parts.map(([, s]) => s).join("\n")}
  function expected(){ var tz=deriveTeaser(), by={}; tz.forEach(function(t){ by[t.k]=t; });
    for(var i=0;i<TZ_PROSE.length;i++){ var k=TZ_PROSE[i], ld=tzLead(k,by[k]); if(ld.length){ if(by[k]) by[k].lead=ld; break; } }
    return tz; }`, ctx);

console.log("1 · 2  공개 파일 · 화면 스크립트와 같은 미리보기");
reportsKey();   // 열쇠가 없으면 여기서 멈춘다
const DIR = join(ROOT, "data", "reports_v2");
const files = readdirSync(DIR).filter((f) => /^[0-9A-Z]{6}\.json$/.test(f)).sort();
let n = 0, leaks = [], noTz = [], diffs = [], noHeads = [];
for (const f of files) {
  const tk = f.slice(0, 6), text = readFileSync(join(DIR, f), "utf8"), pub = JSON.parse(text);
  if (GATED_KEYS.some((k) => k in pub)) { leaks.push(tk); continue; }
  if (!pub.gated) continue;
  if (!pub.teaser || !pub.teaser.ko || !pub.teaser.en) { noTz.push(tk); continue; }
  const full = fullOf(ROOT, tk, text);
  n++;
  for (const lang of ["ko", "en"]) {
    ctx.REP = full; ctx.LANG = lang;
    const want = JSON.stringify(vm.runInContext("expected()", ctx)), got = JSON.stringify(pub.teaser[lang]);
    if (want !== got && diffs.length < 5) diffs.push(`${tk} ${lang}: 화면 ${want.slice(0, 120)} · 파일 ${got.slice(0, 120)}`);
    else if (want !== got) diffs.push(tk);
    /* 잠금 카드 목록의 머리 글 — 강세 · 약세 요인과 리스크 요인은 항목마다 하나(2026-12-04 사장 2안) */
    for (const t of pub.teaser[lang]) {
      if (!["bull", "bear", "risks"].includes(t.k)) { if ("heads" in t) noHeads.push(`${tk} ${lang} ${t.k} 에 heads`); continue; }
      if (!Array.isArray(t.heads) || t.heads.length !== (t.items || []).length || !t.heads.every((h) => typeof h === "string" && h.trim()))
        noHeads.push(`${tk} ${lang} ${t.k}`);
    }
  }
}
ok(!leaks.length, `공개 파일 ${files.length}편 — 잠긴 칸 0`, leaks.slice(0, 5).join(","));
ok(!noTz.length, "봉인한 리포트에 말마다의 미리보기(teaser)가 있다", noTz.slice(0, 5).join(","));
ok(n > 0 && !diffs.length, `봉인한 리포트 ${n}편 × 두 말 — 화면 스크립트와 같은 미리보기`, diffs.slice(0, 3).join("\n        "));
ok(n > 0 && !noHeads.length, `잠금 카드 목록 — 강세 · 약세 요인 제목과 리스크 분류가 항목마다 있고, 다른 절에는 없다`, noHeads.slice(0, 5).join(" · "));

console.log("3  화면 스크립트가 공개 파일의 teaser 를 쓴다");
const pane = grab(js, "function teaserPane(") || "";
ok(/tz=tz\[EN\(\)\?'en':'ko'\]/.test(pane), "teaserPane 이 말마다의 teaser 를 고른다");
ok(/if\(t&&Array\.isArray\(t\.lead\)\) return t\.lead\.slice\(\);/.test(grab(js, "function tzLead(") || ""), "tzLead 가 미리 자른 앞 문단을 다시 자르지 않는다");

console.log(`\n통과 ${pass} · 실패 ${fail}`);
process.exit(fail ? 1 : 0);
