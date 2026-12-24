/* ============================================================
   약관·개인정보처리방침이 정해진 원문 그대로인가 — 실사이트 · 스테이징

   왜 있는가. 6월에 갈라졌다. 스테이징에 유료화 조항을 미리 써 넣었고,
   그 뒤 9월에 실사이트만 개정했다. 스테이징은 6월 판 그대로 남았다.
   그래서 스테이징에는 이런 것들이 통째로 빠져 있었다.

     고의·중대한 과실 단서(책임 제한) · 유사투자자문업 신고 의무
     데이터 출처별 지식재산권 · 청약철회 제한 요건 · 가분적 콘텐츠 환불
     부칙(시행일·경과조치·개정 이력)

   석 달 동안 아무도 몰랐다 — 법률 문서라서 아무도 안 열어 봤기 때문이다.

   2026-11-25 사장이 유료화 날짜를 2027년 1월 1일로 정하고 스테이징 약관을
   유료판으로 바꾸라고 했다(2026-12-24 시행일을 2027년 2월 1일로 연기 — 처음
   공지는 그대로 두고 연기 공지를 더했다). 그래서 약관 · 방침은 이제 두 판이다.

     현행판  scripts/content/terms.src.html · privacy.src.html
             실사이트 Terms.html · Privacy.html (시행일 전까지)
     유료판  scripts/content/terms.paid.src.html · privacy.paid.src.html
             스테이징 Terms.html · Privacy.html (늘)
             실사이트 Terms-2027.html · Privacy-2027.html (공지 기간 — comp_common.NOTICE_LIVE)
             실사이트 Terms.html · Privacy.html (시행일부터 — comp_common.PAID_LIVE)

   6월의 일이 다시 나지 않게 여기서 막는다.

   ① 화면에 걸린 글 = 정해진 원문. 페이지마다 어느 원문을 써야 하는지 위
      표대로 정해 두고, 본문이 그 원문과 글자 하나까지 같은지 본다.
   ② 유료판은 현행판의 어느 판을 바탕으로 했는지 적어 둔다(머리 주석의
      'sha256 앞 16자리'). 현행판을 고치면 그 값이 어긋나 여기서 걸린다 —
      유료판에도 같은 개정을 넣었는지 보고, 넣었으면 그 값을 새로 적어라.
      그래야 시행일에 유료판으로 바꿀 때 그 사이의 개정이 조용히 지워지지 않는다.

   실행
     node staging/tests/same-legal.test.mjs
   ============================================================ */
import { readFileSync, existsSync } from "node:fs";
import { createHash } from "node:crypto";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import { JSDOM } from "jsdom";

const HERE = dirname(fileURLToPath(import.meta.url));
const STAGING = join(HERE, "..");
const ROOT = join(STAGING, "..");
const CONTENT = join(ROOT, "scripts/content");

let pass = 0, fail = 0;
const ok = (cond, name, extra) => {
  if (cond) { pass++; return true; }
  fail++; console.error(`  FAIL ${name}${extra ? "\n        " + extra : ""}`);
  return false;
};

/* 스위치 — comp_common.py 의 NOTICE_LIVE · PAID_LIVE 를 그대로 읽는다. */
const CC = readFileSync(join(ROOT, "scripts/comp_common.py"), "utf8");
const flag = (n) => new RegExp(`^${n} = True`, "m").test(CC);
const NOTICE_LIVE = flag("NOTICE_LIVE"), PAID_LIVE = flag("PAID_LIVE");

const norm = (t) => t.replace(/\s+/g, " ").trim();

/* 원문의 본문 글 — .legal 상자(공고일 줄 · 머리말 · 조문) 그대로. 생성기(build_legal_comp.py)가 이 글을
   제목 아래 .meta(공고일) · .intro(머리말) · section.sec(조문)으로 펼친다. */
function srcBody(file) {
  const doc = new JSDOM(readFileSync(file, "utf8").replace(/<br\s*\/?>/gi, " ")).window.document;
  const legal = doc.querySelector(".legal");
  return legal ? norm(legal.textContent) : null;
}

/* 만들어진 페이지의 본문 글. 껍데기(띠 · 메뉴 · 목차 · 개정 안내 상자)는 보지 않는다. */
function pageBody(file) {
  const doc = new JSDOM(readFileSync(file, "utf8").replace(/<br\s*\/?>/gi, " ")).window.document;
  const legal = doc.querySelector(".legal");
  if (legal) return norm(legal.textContent);
  const parts = [doc.querySelector(".page-hero .meta"), doc.querySelector(".page-hero .intro"),
                 ...[...doc.querySelectorAll("section.sec")].flatMap((s) => [s.querySelector("h2"), s.querySelector(".prose")])];
  if (parts.some((x) => !x) || parts.length < 4) return null;
  return norm(parts.map((x) => x.textContent).join(" "));
}

/* 어디서부터 달라지는지 한 줄로 짚어 준다. 5천 자를 통째로 찍으면
   무엇이 다른지 사람이 못 찾는다. */
function firstDiff(want, got) {
  let i = 0;
  while (i < want.length && i < got.length && want[i] === got[i]) i++;
  const at = Math.max(0, i - 40);
  return `${i}번째 글자부터 다르다\n        원문   …${want.slice(at, i + 60)}\n        화면   …${got.slice(at, i + 60)}`;
}
const when = (t) => (t.match(/(공고일|시행일)[^·]*(·[^·]*시행일[^·]*)?/) || [""])[0].trim();

const DOCS = [
  { name: "이용약관", page: "Terms.html", next: "Terms-2027.html", cur: "terms.src.html", paid: "terms.paid.src.html" },
  { name: "개인정보 처리방침", page: "Privacy.html", next: "Privacy-2027.html", cur: "privacy.src.html", paid: "privacy.paid.src.html" },
];

for (const d of DOCS) {
  const cur = srcBody(join(CONTENT, d.cur));
  const paid = srcBody(join(CONTENT, d.paid));
  if (!ok(cur && paid, `${d.name} 원문 두 판(${d.cur} · ${d.paid})에 본문(.legal)이 있다`)) continue;

  /* ① 화면 = 정해진 원문 */
  const want = [
    [join(ROOT, d.page), PAID_LIVE ? paid : cur, `실사이트 ${d.page}`, PAID_LIVE ? d.paid : d.cur],
    [join(STAGING, d.page), paid, `스테이징 ${d.page}`, d.paid],
  ];
  if (NOTICE_LIVE && !PAID_LIVE) want.push([join(ROOT, d.next), paid, `실사이트 ${d.next}(개정 전문)`, d.paid]);
  for (const [file, src, label, srcName] of want) {
    if (!ok(existsSync(file), `${label} 이 있다`)) continue;
    const got = pageBody(file);
    if (!ok(got, `${label} 에 법률 본문(.meta · .intro · section.sec)이 있다`)) continue;
    ok(got === src, `${label} 본문이 원문(${srcName})과 같다`, got === src ? "" : firstDiff(src, got));
    /* 시행일 줄은 따로 한 번 더 — 어긋나면 '언제부터 효력이 있는 약관인가' 가 갈리므로 이름을 붙여 따로 실패시킨다. */
    ok(when(got) === when(src), `${label} 공고일 · 시행일 줄이 원문과 같다`, `원문 "${when(src)}" · 화면 "${when(got)}"`);
  }
  if (!NOTICE_LIVE) ok(!existsSync(join(ROOT, d.next)), `공지 전에는 실사이트에 ${d.next} 가 없다`,
                       "comp_common.NOTICE_LIVE 가 꺼져 있다 — 사장 승인 전에 개정 전문을 싣지 않는다");

  /* ② 유료판이 현행판의 지금 판을 바탕으로 했는가 */
  const paidRaw = readFileSync(join(CONTENT, d.paid), "utf8");
  const base = (paidRaw.match(/sha256 앞 16자리 ([0-9a-f]{16})/) || [])[1];
  const now = createHash("sha256").update(readFileSync(join(CONTENT, d.cur))).digest("hex").slice(0, 16);
  ok(base === now, `${d.paid} 가 현행판(${d.cur})의 지금 판을 바탕으로 한다`,
     `현행판이 바뀌었다(적어 둔 값 ${base} · 지금 ${now}). 그 개정을 유료판에도 넣었는지 확인하고, 넣었으면 유료판 머리 주석의 값을 ${now} 로 고쳐라.`);
}

/* 공지 — 실사이트에 실으면 스테이징과 본문이 같아야 한다(링크만 다르다 — 스테이징은 Terms.html, 실사이트는 Terms-2027.html).
   처음 공지(notice.src.html · 2026-11-30)는 시행일을 미뤄도 글을 고치지 않는다 — 기록이다(CLAUDE.md 날짜 규칙). 연기는
   연기 공지(notice-delay.src.html · Notice-delay.html)가 알리고, 처음 공지 화면 위의 안내 상자가 그리로 잇는다. */
const noticeSrc = srcBody(join(CONTENT, "notice.src.html"));
const delayFile = join(CONTENT, "notice-delay.src.html");
const delaySrc = existsSync(delayFile) ? srcBody(delayFile) : null;
const pages = [["Notice.html", noticeSrc, "notice.src.html"], ...(delaySrc ? [["Notice-delay.html", delaySrc, "notice-delay.src.html"]] : [])];
for (const [name, src, srcName] of pages) {
  const stg = existsSync(join(STAGING, name)) ? pageBody(join(STAGING, name)) : null;
  ok(stg && stg === src, `스테이징 ${name} 본문이 원문(${srcName})과 같다`, stg ? firstDiff(src, stg) : `스테이징 ${name} 이 없다`);
  if (NOTICE_LIVE) {
    const live = existsSync(join(ROOT, name)) ? pageBody(join(ROOT, name)) : null;
    ok(live && live === src, `실사이트 ${name} 본문이 원문과 같다`, live ? firstDiff(src, live) : `실사이트 ${name} 이 없다`);
  }
}
if (!NOTICE_LIVE) ok(!existsSync(join(ROOT, "Notice.html")), "공지 전에는 실사이트에 Notice.html 이 없다");

/* 안내 상자(본문 밖 · .page-hero .notice-box)의 글과 링크 */
function box(file) {
  if (!existsSync(file)) return null;
  const b = new JSDOM(readFileSync(file, "utf8")).window.document.querySelector(".page-hero .notice-box");
  return b ? { text: norm(b.textContent), links: [...b.querySelectorAll("a")].map((x) => x.getAttribute("href")) } : null;
}

/* ③ 공고일 · 시행일 — 유료판 약관 · 방침과 처음 공지가 같은 공고일을 적고, 처음 공지가 시행일 30일 전까지다(현행 약관 제3조 —
   불리하거나 중대한 변경은 적용일 30일 전부터 공지). 공지를 올리는 날 공고일을 그날로 고치는데(CLAUDE.md '유료화 일정'), 한 곳만
   고치거나 30일을 넘겨 고치면 여기서 걸린다. 시행일은 서버의 약관 판(functions/index.js TERMS_VERSION — 결제 화면 확인 기록 ·
   통지 메일이 쓴다)과 같아야 하고, 영어 사전(legal.json)에 그 줄의 번역이 같은 날로 있어야 한다.
   시행일을 미뤘으면(2026-12-24 · 2027-01-01 → 2027-02-01) — 처음 공지의 시행일은 그대로 두고, 연기 공지가 새 시행일을 적고 처음
   시행일 전에 올라가야 한다(늦으면 처음 공지대로 시행된 것이 된다). 앞당기는 것은 받지 않는다 — 유예기간이 줄어 새로 공지해야 한다. */
{
  const KO = /공고일 (\d{4})년 (\d{1,2})월 (\d{1,2})일 · 시행일 (\d{4})년 (\d{1,2})월 (\d{1,2})일/;
  const day = (y, m, d) => Date.UTC(+y, +m - 1, +d);
  const iso = (ms) => new Date(ms).toISOString().slice(0, 10);
  const kd = (ms) => { const d = new Date(ms); return `${d.getUTCFullYear()}년 ${d.getUTCMonth() + 1}월 ${d.getUTCDate()}일`; };
  const DAY = 86400000;
  const got = {};
  for (const f of ["terms.paid.src.html", "privacy.paid.src.html", "notice.src.html", ...(delaySrc ? ["notice-delay.src.html"] : [])]) {
    const m = (srcBody(join(CONTENT, f)) || "").match(KO);
    if (ok(m, `${f} 에 '공고일 … · 시행일 …' 줄이 있다`)) got[f] = [day(m[1], m[2], m[3]), day(m[4], m[5], m[6])];
  }
  const tp = got["terms.paid.src.html"], pp = got["privacy.paid.src.html"], first = got["notice.src.html"];
  if (tp && pp && first) {
    ok(tp[0] === pp[0] && pp[0] === first[0], "유료판 약관 · 방침과 처음 공지의 공고일이 같다",
       `약관 ${iso(tp[0])} · 방침 ${iso(pp[0])} · 공지 ${iso(first[0])}`);
    ok(tp[1] === pp[1], "유료판 약관 · 방침의 시행일이 같다", `약관 ${iso(tp[1])} · 방침 ${iso(pp[1])}`);
    const eff = tp[1];
    const gap = Math.round((eff - first[0]) / DAY);
    ok(gap >= 30, `공고일이 시행일 30일 전까지다(현행 약관 제3조) — 지금 ${gap}일`,
       `공고일 ${iso(first[0])} · 시행일 ${iso(eff)} — ${iso(eff - 30 * DAY)}까지 공지해야 한다. 늦어지면 시행일을 미루고 다시 공지한다`);
    ok(eff >= first[1], "시행일을 처음 공지한 날보다 앞당기지 않았다", `처음 공지 ${iso(first[1])} · 지금 ${iso(eff)} — 앞당기면 유예기간이 줄어 새로 공지해야 한다`);
    const delayed = eff !== first[1];
    const dl = got["notice-delay.src.html"];
    if (delayed) {
      if (ok(dl, "시행일을 미뤘으면 연기 공지(notice-delay.src.html)가 있다", `처음 공지 ${iso(first[1])} · 유료판 ${iso(eff)}`)) {
        ok(dl[1] === eff, "연기 공지의 시행일이 유료판 시행일과 같다", `연기 공지 ${iso(dl[1])} · 유료판 ${iso(eff)}`);
        ok(dl[0] >= first[0] && dl[0] < first[1], "연기 공지를 처음 공지 뒤, 처음 시행일 전에 올렸다",
           `처음 공고 ${iso(first[0])} · 연기 공고 ${iso(dl[0])} · 처음 시행일 ${iso(first[1])}`);
        for (const [s, what] of [[`변경 전 시행일: ${kd(first[1])}`, "변경 전 시행일"], [`변경 후 시행일: ${kd(eff)}`, "변경 후 시행일"],
                                 [`${kd(first[0])}에 공지한`, "처음 공지한 날"], [`${kd(eff - DAY)}까지는 현행 이용약관과 개인정보 처리방침이 적용`, "시행일 전날까지 현행 약관"]])
          ok(delaySrc.includes(s), `연기 공지가 ${what}을 적는다 — "${s}"`);
      }
      /* 처음 공지 · 약관 화면 · 개정 전문 화면의 안내 상자가 연기를 알린다 */
      const want = [[join(STAGING, "Notice.html"), `이 공지의 시행일은 ${kd(eff)}로 연기되었습니다.`, "Notice-delay.html", "스테이징 Notice.html"]];
      if (NOTICE_LIVE) {
        want.push([join(ROOT, "Notice.html"), `이 공지의 시행일은 ${kd(eff)}로 연기되었습니다.`, "/Notice-delay.html", "실사이트 Notice.html"]);
        if (!PAID_LIVE) for (const [d, h] of [["Terms", "이용약관"], ["Privacy", "개인정보 처리방침"]]) {
          want.push([join(ROOT, `${d}.html`), `${h}이 개정되어 ${kd(eff)}부터 시행합니다. 시행일은 ${kd(first[1])}에서 연기되었습니다.`, "/Notice-delay.html", `실사이트 ${d}.html`]);
          want.push([join(ROOT, `${d}-2027.html`), `${kd(eff)}부터 시행합니다. 시행일은 ${kd(first[1])}에서 연기되었습니다.`, "/Notice-delay.html", `실사이트 ${d}-2027.html`]);
        }
      }
      for (const [file, text, href, label] of want) {
        const bx = box(file);
        ok(bx && bx.text.includes(text) && bx.links.includes(href), `${label} 안내 상자가 연기를 알리고 연기 공지로 잇는다`,
           bx ? `상자 "${bx.text}" · 링크 ${bx.links.join(" ")}` : "안내 상자가 없다");
      }
    } else {
      ok(!dl, "시행일을 미루지 않았으면 연기 공지가 없다", "notice-delay.src.html 을 지우거나 유료판 시행일을 확인한다");
    }
    const fn = readFileSync(join(ROOT, "functions/index.js"), "utf8");
    const ver = (fn.match(/^const TERMS_VERSION = "(\d{4}-\d{2}-\d{2})";/m) || [])[1];
    ok(ver === iso(eff), "시행일이 서버의 약관 판(TERMS_VERSION)과 같다", `원문 ${iso(eff)} · 서버 ${ver}`);
    /* 통지 메일 — 앞서 알린 판(TERMS_NOTICED)의 끝이 처음 공지의 시행일이면 '시행일 연기 안내'를 쓴다. 처음 공지한 날(TERMS_POSTED)도 같아야 한다. */
    const noticed = (((fn.match(/^const TERMS_NOTICED = Object\.freeze\(\[([^\]]*)\]\);/m) || [])[1] || "").match(/\d{4}-\d{2}-\d{2}/g)) || [];
    ok(delayed ? noticed[noticed.length - 1] === iso(first[1]) : noticed.length === 0,
       delayed ? "서버의 앞서 알린 판(TERMS_NOTICED) 끝이 처음 공지의 시행일이다" : "시행일을 미루지 않았으면 서버의 앞서 알린 판(TERMS_NOTICED)이 비어 있다",
       `TERMS_NOTICED [${noticed.join(", ")}] · 처음 공지 시행일 ${iso(first[1])}`);
    const posted = (fn.match(/^const TERMS_POSTED = "(\d{4}-\d{2}-\d{2})";/m) || [])[1];
    ok(posted === iso(first[0]), "처음 공지한 날이 서버의 TERMS_POSTED 와 같다", `원문 ${iso(first[0])} · 서버 ${posted}`);
    /* 공고일 줄의 영어 — 파일마다 그 파일의 날짜로 */
    const dict = JSON.parse(readFileSync(join(ROOT, "scripts/i18n/legal.json"), "utf8"));
    const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
    const en = (ms) => { const d = new Date(ms); return `${MONTHS[d.getUTCMonth()]} ${d.getUTCDate()}, ${d.getUTCFullYear()}`; };
    for (const [f, [nd, ed]] of Object.entries(got)) {
      const line = ((srcBody(join(CONTENT, f)) || "").match(/공고일 [^·]*· 시행일 [^·]*(· 최초 시행일 [^·]*?)?(?= 제1조| 주식회사| KOSAI| 코사이|$)/) || [""])[0].trim();
      const keys = Object.keys(dict).filter((k) => k.startsWith("공고일 ") && line.startsWith(k));
      const k = keys.sort((a, b) => b.length - a.length)[0];
      ok(k && dict[k].includes(`Announced ${en(nd)}`) && dict[k].includes(`Effective ${en(ed)}`),
         `${f} 의 공고일 줄에 같은 날의 영어가 있다(scripts/i18n/legal.json)`, k ? `${k} → ${dict[k]}` : `사전에 '${line.slice(0, 40)}…' 가 없다`);
    }
  }
}

/* 9월 개정에서 들어온 것들. 본문 비교로 이미 걸리지만, 이 이름들이 로그에
   찍혀야 무엇을 잃을 뻔했는지 다음 사람이 안다. 유료판은 같은 뜻을 더 구체적인 말로
   담았다(청약철회 제한 요건 → 전자상거래법 제17조제2항제5호 · 가분적 콘텐츠 → 이용 기간에 따라 나눌 수 있는 디지털콘텐츠). */
const NINE = ["고의 또는 중대한 과실", "경과조치", "유사투자자문업", "데이터 출처", "시험 사용 상품", "가분적 콘텐츠"];
const NINE_PAID = ["고의 또는 중대한 과실", "경과조치", "유사투자자문업", "데이터 출처", "제17조제2항제5호", "나눌 수 있는 디지털콘텐츠"];
const liveTerms = readFileSync(join(ROOT, "Terms.html"), "utf8");
const stgTerms = readFileSync(join(STAGING, "Terms.html"), "utf8");
for (const k of PAID_LIVE ? NINE_PAID : NINE)
  ok(liveTerms.includes(k), `실사이트 약관에 "${k}" 가 남아 있다`, "9월 개정 내용이다. 옛 판으로 되돌아갔는지 확인하라");
for (const k of NINE_PAID)
  ok(stgTerms.includes(k), `스테이징 약관에 "${k}" 가 남아 있다`, "9월 개정 내용이다. 유료판에서 빠졌는지 확인하라");

console.log(`통과 ${pass} · 실패 ${fail}`);
process.exit(fail ? 1 : 0);
