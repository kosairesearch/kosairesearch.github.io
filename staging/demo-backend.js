/* ============================================================
   KOSAI — 스테이징 모의 백엔드 (demo-backend.js 로 복사됨)
   ------------------------------------------------------------
   ⚠️ 스테이징 전용. 실제 사이트에는 절대 올라가지 않는다.

   결제 키와 서버가 아직 없어 가입 흐름을 눌러볼 수가 없었다. 그래서
   구독 상태를 브라우저(localStorage)에 두고 서버 흉내를 낸다.
     · 로그인은 진짜다(파이어베이스). 구독만 가짜다.
     · 돈은 오가지 않는다. 카드도 묻지 않는다.
     · 브라우저를 지우면 구독도 사라진다.

   서버(functions/index.js)와 같은 규칙을 지킨다 — 그래야 미리보기가
   출시 후와 같은 화면을 보여준다. 규칙은 2026-11-24 요금제 개편 명세를 따른다
   (사장 "요금제는 1개 14900원. 열람은 무제한. 7일 이내 환불할 때는 이용일수만
   차감하고 환불. 7일 이후 환불은 이용일수 차감하고 결제가격의 10%만큼 떼고 환불.").
     · 요금제는 멤버십 하나(member · 월 14,900원). 요금제 변경(업그레이드 ·
       다운그레이드 · 변경 예약 · 차액 결제)은 없다. 옛 시연 기록의 basic · pro 는
       member 로 읽는다(payment-config.js planOf).
     · 하루 한도는 없다. 대신 자동 수집 제한(약관 제9조③) — 최근 60분 안에
       새로 연 서로 다른 종목이 60개에 이르면 61번째 새 종목부터 거절한다
       (resource-exhausted). 오늘 이미 연 종목을 다시 여는 것은 언제나 된다.
     · 환불은 refundQuote 한 곳에서 센다 — 미리 보기 · 실행 · 회원 탈퇴가 같은 값을 쓴다.
   ============================================================ */
import { app, auth, isConfigured, SOCIAL } from "./firebase-config.js?v=7b8f27a5";
import { onAuthStateChanged }
  from "https://www.gstatic.com/firebasejs/10.12.2/firebase-auth.js";
import { PLANS, PLAN, planOf, BURST_WINDOW_MIN, BURST_MAX } from "./payment-config.js?v=da400e2b";

const SUB_KEY = "kos-demo-sub", READ_KEY = "kos-demo-reads", PAY_KEY = "kos-demo-pays",
      FB_KEY = "kos-demo-reasons";

/* 유료 구간 키 — scripts/report_split.py 의 PAID_KEYS 와 같아야 한다(새 형식은 scripts/report_store.py 의 GATED_KEYS — 공개 파일에 없고 서버에서 받는다).
   여기서만 다르면 미리보기가 실제와 다른 걸 잠그게 된다. */
const PAID_KEYS = ["earnings", "industry", "outlook", "valuation_comment",
                   "bull", "bear", "risks", "checkpoints", "verdict", "recent", "desc"];

/* 화면에 보여 줄 결제 내역 줄 수. 서버 PAYMENT_PAGE 와 같아야 한다 —
   다르면 미리보기에서 보이던 줄이 실제에서 안 보인다. */
const PAYMENT_PAGE = 24;

/* 서버가 돌려주는 거절 문구 — 서버(functions/index.js burstMessage · requestRefund)와 같은 글이다.
   자동 수집 제한은 화면의 말(lang)로 준다. */
const MSG = {
  burst: { ko: "짧은 시간에 리포트를 너무 많이 열어 열람이 잠시 제한되었습니다. 잠시 후 다시 이용하여 주시기 바랍니다.",
           en: "You opened too many reports in a short time, so viewing is paused for a while. Please try again shortly." },
  noRefund: "환불 가능한 금액이 없습니다.",
};
/* 환불 사유(reason) — 서버 refundQuote 가 카드 취소 사유와 결제 내역에 적는 글과 같다. 화면은 why 로 이름표를 고른다. */
const REASON = {
  withdraw: "청약철회(7일 이내·미열람)",
  early: "7일 이내 환불(이용일수 차감)",
  late: "7일 경과 환불(이용일수·위약금 차감)",
};
const langNow = () => (window.KOSi18n && window.KOSi18n.lang === "en" ? "en" : "ko");

const read = (k, d) => { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch (e) { return d; } };
const write = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} };
const kstDay = () => new Date(Date.now() + 9 * 3600e3).toISOString().slice(0, 10);
const err = (code, msg) => { const e = new Error(msg); e.code = code; return e; };

/* 한 달 뒤의 결제일 오전 9시(한국 시간) — 서버 functions/index.js 의 addMonth 와 같은 계산(2026-11-25). day 를 주면 그 날
   (그 달에 없으면 말일), 주지 않으면 from 의 한국 날짜. 31일 결제는 짧은 달에 말일, 그다음 달에 다시 31일이다(billingDay). */
function addMonth(from, day = 0) {
  const k = new Date(from + 9 * 3600e3);
  const y = k.getUTCFullYear(), m = k.getUTCMonth() + 1;
  const last = new Date(Date.UTC(y, m + 1, 0)).getUTCDate();
  return Date.UTC(y, m, Math.min(day || k.getUTCDate(), last), 9) - 9 * 3600e3;
}
const kstDom = (ms) => new Date(ms + 9 * 3600e3).getUTCDate();
function activeNow(s) {
  return !!(s && s.status === "active" && s.currentPeriodEnd > Date.now());
}
function pay(entry) {
  const list = read(PAY_KEY, []);
  list.unshift({ createdAt: Date.now(), paidAt: Date.now(), ...entry });
  write(PAY_KEY, list);
}

let user = null;
const listeners = new Set();
let resolveReady;
const ready = new Promise((r) => { resolveReady = r; });

/* 구독 문서의 요금제 — 옛 시연 기록(basic · pro)도 member 로 읽는다. 모르는 값이면 null. */
const planIdOf = (sub) => (sub ? ((planOf(sub.plan) || {}).id || null) : null);

function snapshot() {
  /* 로그인 없이는 구독도 없다. 서버에서 구독은 subscriptions/{uid} 라 로그인이
     전제인데, 여기서는 브라우저에 두다 보니 로그인 전에도 '구독 있음'으로 답했다.
     파이어베이스가 저장된 세션을 되살리는 몇백 밀리초 동안 화면은 '구독은 있는데
     로그인은 안 된 사람'을 보고, 리포트를 열려다 로그인 페이지로 튕긴다. */
  const sub = user ? read(SUB_KEY, null) : null;
  return { user, sub, active: activeNow(sub), plan: planIdOf(sub), plans: PLANS };
}
function emit() { const s = snapshot(); listeners.forEach((fn) => { try { fn(s); } catch (e) {} }); }

/* 인증 확인 전 미리보기 — 이 브라우저가 로그인 상태였다고 기억하면(kos-signed=1, auth-state.js 가
   로그인·로그아웃 때 적는다) 저장된 구독을 그대로 답한다. 멤버십 페이지가 첫 그림에 '구독하기'를
   그렸다가 파이어베이스가 세션을 되살린 뒤 '이용 중'으로 바꾸던 것을 없앤다(2026-09-24 사장:
   "아주 잠깐 구독이 안 되어 있는 것처럼 되어 있다가 구독으로 뜨는데"). snapshot() 은 그대로다 —
   종목 페이지는 '구독은 있는데 로그인은 안 된 사람'을 보면 로그인으로 보내므로 거기엔 쓰지 않는다.
   기억이 틀리면(세션 만료) 확인이 끝난 뒤 진짜 상태로 다시 그려진다. */
function peek() {
  let hinted = false; try { hinted = localStorage.getItem("kos-signed") === "1"; } catch (e) {}
  if (user || !hinted) return snapshot();
  const sub = read(SUB_KEY, null);
  return { user: null, provisional: true, sub, active: activeNow(sub), plan: planIdOf(sub), plans: PLANS };
}

if (isConfigured) {
  onAuthStateChanged(auth, (u) => { user = u || null; emit(); resolveReady(snapshot()); });
} else {
  resolveReady(snapshot());
}

/* ── 열람 기록 ─────────────────────────────────────────────────
   하루 문서 하나에 둔다 — { day, tickers, opens, last }. 서버의 report_reads/{uid}_{날짜}와 같은 모양이다.
     tickers  오늘 연 종목(다시 열 때는 막지 않는다)
     opens    새로 연 종목과 그 시각({ t, at }) — 자동 수집 제한의 창(최근 60분)을 센다
     last     마지막으로 연 시각(다시 연 것도) — 시간을 앞으로 돌릴 때(advance) 이 문서가 어느 날의 것인지 정한다
   날이 바뀌면(한국 시간 자정) 문서가 새로 시작되어 창도 빈다. 명세가 허용한 단순화이고, 서버도
   같은 식이다("하루 문서를 쓰는 지금 구조라면 날이 바뀌면 창이 비어도 된다"). */
function todayReads() {
  const r = read(READ_KEY, null);
  if (!r || r.day !== kstDay()) return { day: kstDay(), tickers: [], opens: [], last: 0 };
  return { day: r.day, tickers: r.tickers || [], opens: r.opens || [], last: r.last || 0 };
}
const windowStart = (now) => now - BURST_WINDOW_MIN * 60e3;

/* 최근 60분 안에 새로 연 종목 수 — 화면 시험과 콘솔 확인용 */
function opensInWindow(now = Date.now()) {
  const since = windowStart(now);
  return todayReads().opens.filter((o) => o.at > since).length;
}

/* 열람을 남긴다. 서버 getReport 의 자동 수집 제한과 같은 규칙.
     · 오늘 이미 연 종목 — 언제나 허용(새로고침 · 다른 기기 · 뒤로 가기)
     · 새 종목 — 최근 60분 안에 새로 연 종목이 60개에 이르렀으면 거절(61번째부터)
   돌려주는 값 — { ok, used(오늘 연 종목 수) } · 거절이면 { ok: false, waitMs }. 서버 recordRead 와 같은 모양. */
function consume(ticker) {
  const now = Date.now();
  const r = todayReads();
  if (!r.tickers.includes(ticker)) {
    const recent = r.opens.filter((o) => o.at > windowStart(now));
    if (recent.length >= BURST_MAX) {
      /* 창에서 하나가 빠지면 다시 열린다 — 그때까지 남은 시간(서버가 오류 세부에 주는 waitMs 와 같다) */
      const oldest = recent.map((o) => o.at).sort((a, b) => a - b)[recent.length - BURST_MAX];
      return { ok: false, waitMs: Math.max(0, oldest + BURST_WINDOW_MIN * 60e3 - now) };
    }
    r.tickers.push(ticker);
    r.opens = [...recent, { t: ticker, at: now }];   // 창에서 빠진 기록은 버린다 — 문서가 하루 종일 자라지 않게
  }
  r.last = now;
  write(READ_KEY, r);
  /* 이번 이용 기간에 유료 영역을 연 적이 있는가를 따로 센다. 하루 기록은 자정에
     비므로 '결제 후 한 번도 안 열었는가'를 그것으로 답할 수 없다 — 환불(청약철회
     전액) 기준이 바로 그 질문이라 별도로 쌓아 둔다. 결제 시점에 0 으로 돌아간다.
     오늘 이미 연 종목을 다시 연 것도 센다 — 환불하고 같은 날 다시 결제한 사람이
     그 종목을 다시 열면 새 이용 기간에도 유료 영역을 연 것이다. */
  const sub = read(SUB_KEY, null);
  if (sub) { sub.readsSincePay = (sub.readsSincePay || 0) + 1; write(SUB_KEY, sub); }
  emit();
  return { ok: true, used: r.tickers.length };
}

/* 봉인한 리포트의 회원 전용 구간 — 진짜 함수 getReport(결제를 켜기 전에는 로그인 회원에게 준다). 실패 코드는 그대로 넘긴다. */
async function serverPaid(ticker, lang) {
  try {
    const m = await import("https://www.gstatic.com/firebasejs/10.12.2/firebase-functions.js");
    const call = m.httpsCallable(m.getFunctions(app, SOCIAL.functionsRegion || "asia-northeast3"), "getReport");
    const r = await call({ ticker, lang: lang === "en" ? "en" : "ko" });
    return (r && r.data && r.data.paid) || {};
  } catch (e) {
    throw err(String((e && e.code) || "internal").replace(/^functions\//, ""), (e && e.message) || "요청에 실패했습니다.");
  }
}

async function fetchPaid(ticker, opts = {}) {
  const st = snapshot();
  if (!st.user) throw err("unauthenticated", "로그인이 필요합니다.");
  if (!st.active) throw err("permission-denied", "멤버십이 필요합니다.");

  // 실제로는 Firestore 에 있다. 정적 파일에 남은 전문(옛 꼴)이 있으면 거기서 유료 구간만 골라 오고,
  // 봉인한 리포트(2026-12-03 — 공개 파일에 회원 전용 구간이 없다)는 진짜 서버(getReport)에서 받는다 —
  // 결제를 켜기 전에는 로그인 회원에게 주므로 시연의 '구독'과 관계없이 로그인만 진짜면 된다.
  const res = await fetch(`../data/reports_v2/${encodeURIComponent(ticker)}.json`, { cache: "no-cache" });
  if (!res.ok) throw err("not-found", "리포트를 찾을 수 없습니다.");
  const rep = await res.json();
  let paid = {};
  PAID_KEYS.forEach((k) => { if (rep[k] != null) paid[k] = rep[k]; });
  if (!Object.keys(paid).length && rep && rep.gated) paid = await serverPaid(ticker, opts.lang || langNow());
  if (!Object.keys(paid).length) throw err("not-found", "유료 구간이 없습니다.");

  // 리포트가 있는 걸 확인한 뒤에 남긴다(없는 종목으로 창을 채우면 안 된다)
  const use = consume(ticker);
  if (!use.ok) {
    const e = err("resource-exhausted", MSG.burst[(opts.lang || langNow()) === "en" ? "en" : "ko"]);
    e.details = { waitMs: use.waitMs };
    throw e;
  }
  return { ticker, paid, plan: st.plan, used: use.used };
}

/* 결제 — 카드도 안 묻고 바로 구독을 만든다. planId 는 옛 주소(?plan=basic · pro)도
   그대로 넘어올 수 있어 planOf 로 읽는다. 요금제는 멤버십 하나다. */
function subscribe(planId) {
  const p = planOf(planId == null ? PLAN.id : planId);
  if (!p) throw new Error("plan");
  /* 이미 이용 중이면 새로 만들지 않는다(서버 confirmBilling 과 같다). 돈을 두
     번 받는 자리다.

     예외는 환불 완료(refundedAt) 하나뿐이다 — 돈을 이미 돌려줬으므로 다시
     시작하려면 새로 결제해야 하고, 그 구독은 자정까지만 살아 있다.

     해지 예약(cancelAtPeriodEnd)은 예외가 아니다. 남은 기간이 그대로 있는
     구독 위에 새 결제를 얹으면 이용 기간이 두 달 가까이 늘어나는데, 받은 돈
     기록은 새 한 건으로 갈아엎어져 첫 달 결제가 환불 대상에서 사라진다.
     되돌리는 길은 '해지 취소'(resumeSubscription)이며 공짜다. */
  const cur = read(SUB_KEY, null);
  if (activeNow(cur) && !cur.refundedAt) {
    throw new Error(cur.cancelAtPeriodEnd
      ? "해지가 예약된 구독이 있습니다. 구독 관리에서 해지를 취소해 주시기 바랍니다."
      : "이미 이용 중인 구독이 있습니다.");
  }
  const now = Date.now();
  /* 이용은 지금부터. 이전 구독과 겹치는 하루는 기간 끝에 붙인다
     (서버 confirmBilling 과 같다 — 그쪽 주석에 이유를 적어 두었다).

     환불한 날 다시 시작하는 사람이 여기로 온다. 리포트를 연 뒤 환불했다면 오늘
     몫은 이미 환불에서 차감했고 그 구독은 자정까지 살아 있다. 거기에 새 구독까지
     오늘부터 시작하니 같은 하루를 두 번 내는 셈인데, 그 하루를 앞에서 빼지 않고
     뒤에 붙여 돌려준다.

     이전 구독이 이미 끝났으면(청약철회로 전액 환불되어 그 자리에서 닫힌 경우,
     또는 처음 가입) 겹치는 하루가 없으므로 그냥 한 달이다. */
  const start = now;
  const end = addMonth(Math.max(now, (cur && cur.currentPeriodEnd) || 0));
  write(SUB_KEY, {
    status: "active", plan: p.id,
    currentPeriodStart: start, currentPeriodEnd: end,
    billingDay: kstDom(Math.max(now, (cur && cur.currentPeriodEnd) || 0)),   // 매월 같은 날(서버와 같다)
    cancelAtPeriodEnd: false,
    // 실제 서버는 카드사 이름을 모르면 비워 둔다(토스가 코드로만 준다).
    card: { company: "", issuerCode: "61", number: "0000-00**-****-0000" },
    startedAt: start,
    /* 이번 이용 기간에 받은 돈. 환불이 이 목록을 보고 계산하고, 취소도 결제 건마다
       나눠 낸다(서버 periodPayments · refundSources 와 같다). */
    periodPayments: [{ key: "demo-" + now, amount: p.price, from: start }],
    // 결제 후 연 리포트 수. 환불이 '결제 후 열람했는가'를 이걸로 판단한다.
    readsSincePay: 0,
  });
  pay({ amount: p.price, description: `${p.name} 월 구독 (모의)`, kind: "subscription", status: "paid", plan: p.id });
  emit();
}

/* 새 이용 기간을 연다. 갱신·재시도 성공·카드 재등록이 모두 여기를 지난다 —
   서버가 그 자리마다 같은 값을 쓰는 것과 짝을 맞춘다. 특히 refundDone·failedAt·
   retryCount 를 지우는 것이 중요하다(남으면 다음 환불이 건너뛴다). 옛 시연 기록의
   요금제(basic · pro)와 변경 예약(pendingPlan)은 여기서 멤버십으로 정리된다. */
function newPeriod(sub, at, day) {
  sub.status = "active";
  sub.plan = PLAN.id;
  delete sub.pendingPlan;
  sub.currentPeriodStart = at;
  /* 결제일 — 제때 갱신하면 구독의 결제일(day), 재시도 · 카드 재등록으로 되살리면 그날(서버 renewSubscriptions · confirmBilling 과 같다) */
  sub.billingDay = day || kstDom(at);
  sub.currentPeriodEnd = addMonth(at, sub.billingDay);
  sub.periodPayments = [{ key: "demo-" + at, amount: PLAN.price, from: at }];
  sub.readsSincePay = 0;
  delete sub.failedAt;
  delete sub.retryCount;
  delete sub.refundDone;
  write(SUB_KEY, sub);
  emit();
  return sub;
}

/* 카드가 거절된 뒤 며칠째에 다시 시도하는가. 서버 RETRY_DAYS 와 같아야 한다. */
const RETRY_DAYS = [1, 3, 5, 7];

/* 카드만 바꾸기. 결제는 하지 않는다(서버 confirmBilling updateMethod 와 같다).
   결제가 밀려 멈춘 구독이면 새 카드로 바로 받아 되살린다. */
function updateCard() {
  const sub = read(SUB_KEY, null);
  /* 환불이 끝난 구독에는 카드도 새로 걸지 않는다. 오늘 몫을 받은 환불은
     자정까지 살아 있어서 그 사이에 여기까지 올 수 있는데, 곧 끝날 구독에
     카드를 등록시키면 다음 달에 긁힐 것처럼 읽힌다. */
  if (sub && sub.refundedAt) throw new Error("환불이 완료된 구독입니다.");
  /* 카드를 바꿀 수 있는 상태는 둘뿐이다 — 이용 중이거나, 결제가 밀려 멈춰
     있거나(서버 confirmBilling updateMethod 와 같다). 이미 끝난 구독은 카드를
     새로 걸어도 다시 결제되지 않으므로, 되는 것처럼 보여 주면 안 된다. */
  if (!activeNow(sub) && !(sub && sub.status === "past_due")) {
    throw new Error("이용 중인 구독이 없습니다.");
  }
  const n = String(1000 + Math.floor(Math.random() * 9000));
  sub.card = { company: "", issuerCode: "61", number: `0000-00**-****-${n}` };
  if (sub.status === "past_due") {
    /* 결제가 밀려 멈춘 구독 — 새 카드로 멤버십 값을 받고 그 순간부터 새 이용 기간을
       연다. 갱신·재시도와 같은 함수를 지나므로 받은 돈도 연 리포트 수도 여기서 다시
       세고, 밀렸던 흔적(failedAt·retryCount)도 지운다 — 남겨 두면 다음 달 거절 때
       재시도 기회가 지난달에서 이어져 줄어든다. */
    pay({ amount: PLAN.price, description: `${PLAN.name} 월 구독 (모의)`, kind: "subscription", status: "paid", plan: PLAN.id });
    newPeriod(sub, Date.now());
    return;
  }
  write(SUB_KEY, sub);
  emit();
}

/* ── 환불 ──────────────────────────────────────────────────────
   서버 refundQuote 와 같은 식(2026-11-24 명세 3절). 미리 보기 · 실행 · 회원 탈퇴가
   모두 이 함수 하나를 쓴다 — 보여 준 금액과 실제로 돌려준 금액이 갈라질 자리가 없게.

     P        이번 이용 기간에 실제로 받은 돈(periodPayments 의 합 · 없으면 정가)
     total    이용 기간의 일수 = 끝나는 날 − 시작한 날(한국 시간 날짜 번호)
     elapsed  오늘 − 시작한 날
     usedDays 시작한 날부터 오늘까지(둘 다 포함) = min(total, elapsed + 1)
     within7  elapsed ≤ 7 — '결제일부터 7일 이내'(초일불산입 — 회원에게 유리한 쪽)
     viewed   이번 이용 기간에 리포트 유료 영역을 한 번이라도 열었는가(readsSincePay)
     fee      이용한 날의 이용료 = floor(P × usedDays ÷ total)
     penalty  위약금 = floor(P × 10%)

     7일 이내 · 열람 없음   P 전액        withdraw  이용은 지금 끝난다
     7일 이내 · 열람 있음   P − fee        early     오늘 자정까지 — 오늘 몫을 받았다
     7일 지남               P − fee − penalty (0원 아래면 0)  late   오늘 자정까지

   차감액은 내린다(1원 미만은 회원에게 유리하게). 0원이면 환불하지 않고,
   회원에게 더 청구하지도 않는다. */
const paidThisPeriod = (sub) =>
  ((sub && sub.periodPayments) || []).reduce((a, e) => a + (e.amount || 0), 0);

/* 한국 시간 기준으로 며칠째인가(1970-01-01 = 0). 날짜끼리 빼면 날 수가 된다.
   서버 kstDayNo 와 같은 식이어야 한다. */
const kstDayNo = (ms) => Math.floor((ms + 9 * 3600e3) / 86400e3);
/* 오늘이 끝나는 순간 = 내일 0시(KST). */
const kstEndOfToday = (ms = Date.now()) =>
  (kstDayNo(ms) + 1) * 86400e3 - 9 * 3600e3;

function refundQuote(sub, at = Date.now()) {
  const price = paidThisPeriod(sub) || PLAN.price;
  const startDay = kstDayNo(sub.currentPeriodStart);
  const totalDays = Math.max(1, kstDayNo(sub.currentPeriodEnd) - startDay);
  const elapsed = Math.max(0, kstDayNo(at) - startDay);
  const usedDays = Math.min(totalDays, elapsed + 1);
  const within7 = elapsed <= 7;
  const viewed = (sub.readsSincePay || 0) > 0;
  const base = { price, usedDays, totalDays };
  if (within7 && !viewed) {
    return { ...base, amount: price, why: "withdraw", reason: REASON.withdraw, fee: 0, penalty: 0, chargedToday: false };
  }
  const fee = Math.floor(price * usedDays / totalDays);
  // floor(P × 0.10) 와 같다 — 정수 나눗셈으로 적어 소수 오차가 끼지 않게 한다
  const penalty = within7 ? 0 : Math.floor(price / 10);
  const why = within7 ? "early" : "late";
  return { ...base, amount: Math.max(0, price - fee - penalty), why, reason: REASON[why],
           fee, penalty, chargedToday: true };
}

/* 이름이 있는 요청만 받는다. 모르는 이름(예전의 changePlan)은 거절한다 —
   예전에는 모르는 이름도 아래로 흘러가 '성공'을 돌려줬다. 서버에 없는 함수를 부르면
   실제로는 실패한다. */
const KNOWN = new Set(["refundPreview", "requestRefund", "listPayments", "submitForm",
                       "deleteAccount", "cancelSubscription", "resumeSubscription", "getUsage"]);

/* 구독 관리 버튼들. 서버 함수와 같은 이름·같은 규칙. */
async function call(name, arg) {
  if (!KNOWN.has(name)) throw err("not-found", `알 수 없는 요청입니다: ${name}`);
  /* 오늘 연 리포트 수 — 서버 getUsage 와 같은 모양({active, plan, used}). 하루 한도가 없어 limit 칸은 없다.
     지금 화면은 부르지 않는다(구독 칸에 한도 · 남은 수를 적지 않는다). */
  if (name === "getUsage") {
    const st = snapshot();
    if (!st.active) return { data: { active: false, plan: null, used: 0 } };
    return { data: { active: true, plan: st.plan, used: todayReads().tickers.length } };
  }
  /* 환불 견적. 돈을 건드리지 않고 계산만 한다(서버 refundPreview 와 같다).
     확인 창이 계산 내역(결제금액 · 이용일수 · 이용료 · 위약금 · 환불 금액)을 그대로 적는다. */
  if (name === "refundPreview") {
    const s0 = read(SUB_KEY, null);
    if (!s0 || !activeNow(s0)) throw err("failed-precondition", "이용 중인 구독이 없습니다.");
    if (s0.refundedAt) throw err("failed-precondition", "이미 환불이 완료되었습니다.");
    const q = refundQuote(s0);
    return { data: { amount: q.amount, why: q.why, reason: q.reason, chargedToday: q.chargedToday,
                     endsAt: q.chargedToday ? kstEndOfToday() : Date.now(),
                     price: q.price, usedDays: q.usedDays, totalDays: q.totalDays,
                     fee: q.fee, penalty: q.penalty } };
  }
  /* 결제 내역. 서버와 같은 이름·같은 모양으로 답한다 — 화면이 미리보기인지
     실제인지 따지지 않게 하려는 것이다.

     구독이 없어도 답한다. 아래 '구독 없으면 거절' 블록보다 위에 있어야 한다 —
     환불하고 나간 사람도 지난 내역은 볼 수 있어야 한다. */
  if (name === "listPayments") {
    return { data: { items: read(PAY_KEY, []).slice(0, PAYMENT_PAGE) } };
  }
  /* 해지·환불 사유. 미리보기에서는 메일을 보내지 않고 남겨만 둔다 —
     KOSDemo.reasons() 로 무엇이 접수됐는지 확인할 수 있다. */
  if (name === "submitForm") {
    const list = read(FB_KEY, []);
    list.unshift({ at: Date.now(), ...(arg || {}) });
    write(FB_KEY, list);
    console.log("[demo] 사유 접수", arg);
    return { data: { ok: true, demo: true } };
  }
  /* 탈퇴 — 미리보기에서는 실제 계정을 지우지 않는다. 스테이징은 진짜 파이어베이스
     계정으로 로그인하므로, 여기서 지우면 실제 계정이 사라진다.
     환불은 서버와 같은 기준으로 먼저 계산해 돌려준다(고지한 기준 그대로 · 0원이면 0). */
  if (name === "deleteAccount") {
    const s0 = read(SUB_KEY, null);
    let refunded = 0;
    if (s0 && activeNow(s0) && !s0.refundedAt) refunded = refundQuote(s0).amount;
    [SUB_KEY, READ_KEY, PAY_KEY].forEach((k) => localStorage.removeItem(k));
    emit();
    return { data: { ok: true, demo: true, refunded } };
  }
  const sub = read(SUB_KEY, null);
  /* 서버는 '문서가 있는가' 가 아니라 '지금 이용 중인가' 로 막는다(subActive).
     결제가 밀려 멈춘 구독이나 이미 끝난 구독에도 해지·환불이 되면, 미리보기에서는
     되는데 실제로는 거절당한다. 순서도 서버와 같게 둔다 — 이용 중이 아닌 것을
     먼저 보고, 그다음에 환불이 끝났는지 본다. */
  /* 결제가 밀려 멈춘 구독의 해지만 예외다. 재시도가 1·3·5·7일째에 카드를 다시
     긁으므로, 그만두겠다는 사람에게 멈출 방법이 있어야 한다(서버
     cancelSubscription 과 같다). 예약이 아니라 즉시 종료다 — 남겨서 지킬
     이용 기간이 없다. */
  if (name === "cancelSubscription" && sub && sub.status === "past_due") {
    sub.status = "expired";
    sub.cancelAtPeriodEnd = true;
    delete sub.pendingPlan;
    sub.canceledAt = Date.now();
    delete sub.failedAt;
    delete sub.retryCount;
    write(SUB_KEY, sub); emit();
    return { data: { ok: true, demo: true, stopped: true } };
  }
  if (!activeNow(sub)) throw err("failed-precondition", "이용 중인 구독이 없습니다.");
  /* 환불이 끝난 구독에는 아무것도 하지 않는다. 오늘 몫을 받은 환불은 자정까지
     살아 있어서, 그 사이에 해지·재환불을 또 누를 수 있다. 서버 refundedAlready
     와 같은 규칙이다. */
  if (sub.refundedAt) {
    throw err("failed-precondition", name === "requestRefund" ? "이미 환불이 완료되었습니다." : "환불이 완료된 구독입니다.");
  }
  let refunded = 0;                   // 환불액 — 화면이 얼마가 돌아가는지 말해야 한다
  let endsAt = 0;                     // 언제까지 볼 수 있는지 — 화면이 그대로 말한다
  let why = null;                     // 환불 사유(withdraw · early · late) — 서버 requestRefund 와 같이 돌려준다
  if (name === "cancelSubscription") { sub.cancelAtPeriodEnd = true; delete sub.pendingPlan; }
  else if (name === "resumeSubscription") sub.cancelAtPeriodEnd = false;
  else if (name === "requestRefund") {
    const q = refundQuote(sub);
    /* 계산한 금액이 0원이면 환불 신청을 실행하지 않는다(서버 failed-precondition).
       화면은 미리 보기에서 이미 '환불 가능한 금액이 없습니다' 와 해지를 안내한다. */
    if (q.amount <= 0) throw err("failed-precondition", MSG.noRefund);
    /* 확인 창에서 본 금액과 다르면 실행하지 않는다(서버와 같다). 창을 띄운 뒤
       리포트를 처음 열거나 날짜가 바뀌면 금액이 달라진다. */
    const expect = Number((arg || {}).expectAmount ?? NaN);
    if (Number.isFinite(expect) && expect !== q.amount) {
      throw err("failed-precondition",
        `환불 금액이 ${q.amount.toLocaleString("ko-KR")}원으로 변경되었습니다. 다시 확인해 주시기 바랍니다.`);
    }
    refunded = q.amount;
    why = q.why;
    /* 한 이용 기간에 결제가 여러 건일 수 있다(옛 시연 기록의 업그레이드 차액 등).
       카드사는 결제 건 하나를 그 건의 금액 안에서만 취소해 주므로, 최근 건부터
       차례로 각 건의 금액만큼 취소한다. 서버 doRefund 와 같은 규칙이다.

       내역도 건마다 남긴다 — 취소가 둘로 나가면 카드 명세서에도 둘로 찍힌다.
       내역에 적는 사유는 계산이 쓴 값(why)을 그대로 쓴다. */
    let rest = refunded;
    for (const src of (sub.periodPayments || []).slice().reverse()) {
      if (rest <= 0) break;
      const take = Math.min(rest, src.amount || 0);
      if (take <= 0) continue;
      pay({ amount: -take, description: `환불 · ${q.reason} (모의)`, kind: "refund",
            why: q.why, status: "refunded", plan: planIdOf(sub) || PLAN.id });
      rest -= take;
    }
    /* 오늘 몫을 받았으면(early · late) 오늘은 끝까지 쓰게 둔다. 청약철회(withdraw)면
       지금 끝낸다. status 를 "refunded" 로 적지 않는 이유는 서버와 같다 — activeNow 가
       status === "active" 를 요구해서, 그렇게 적으면 자정까지 열어 두려던 것이 그
       자리에서 끊긴다. 끝났다는 사실은 refundedAt 이 말한다. */
    sub.status = "active";
    sub.cancelAtPeriodEnd = true;
    delete sub.pendingPlan;
    sub.currentPeriodEnd = q.chargedToday ? kstEndOfToday() : Date.now();
    sub.refundedAt = Date.now();
    endsAt = sub.currentPeriodEnd;
  }
  write(SUB_KEY, sub);
  emit();
  /* amount 는 서버 requestRefund 가 쓰는 이름이다. 미리보기만 refunded 로
     주면 화면이 실제 서버에서는 금액을 못 읽는다 — 둘 다 담아 보낸다. */
  return { data: { ok: true, refunded, amount: refunded, why, endsAt } };
}

window.__KOSDEMO = true;
window.KOSDemo = {
  subscribe, updateCard, call,
  payments: () => read(PAY_KEY, []),
  reasons: () => read(FB_KEY, []),
  reset() { [SUB_KEY, READ_KEY, PAY_KEY, FB_KEY].forEach((k) => localStorage.removeItem(k)); emit(); },
  readsToday: () => todayReads().tickers.length,
  /* 최근 60분 안에 새로 연 종목 수 — 자동 수집 제한의 창이 얼마나 찼는지 */
  opensInWindow: () => opensInWindow(),
  /* 환불 견적을 돈을 건드리지 않고 바로 본다 — 콘솔 확인용(refundPreview 와 같은 값) */
  quote: () => { const s = read(SUB_KEY, null); return s ? refundQuote(s) : null; },
  /* ── 시간을 앞으로 돌린다 ──────────────────────────────
     브라우저에서는 내일이 될 때까지 기다릴 수가 없다. 그래서 반대로,
     저장된 시각들을 그만큼 과거로 민다 — 결과는 같다.

       KOSDemo.advance(1)        하루가 지난 것으로 친다
       KOSDemo.advance(31)       한 달이 지나 갱신일이 된 것으로 친다
       KOSDemo.advance(61/1440)  61분 — 자동 수집 제한의 창이 지난 것으로 친다

     열람 기록도 함께 민다. 안 그러면 '어제 연 것' 이 오늘 것으로 남는다. */
  advance(days) {
    const ms = Math.round(Number(days) * 86400e3);
    if (!Number.isFinite(ms) || ms <= 0) throw new Error("며칠을 넘길지 알려 주십시오 (예: advance(1))");
    const sub = read(SUB_KEY, null);
    if (sub) {
      for (const k of ["currentPeriodStart", "currentPeriodEnd", "startedAt", "failedAt", "refundedAt", "canceledAt"]) {
        if (typeof sub[k] === "number") sub[k] -= ms;
      }
      (sub.periodPayments || []).forEach((x) => { if (typeof x.from === "number") x.from -= ms; });
      write(SUB_KEY, sub);
    }
    /* 열람 기록이 어느 날의 것인지는 마지막으로 연 시각(last)을 민 자리로 다시 정한다. 예전에는 '지금 − 넘긴 시간'
       으로 정해서, 하루를 넘긴 뒤 20분을 더 넘기면 어제 기록이 오늘 것으로 되살아났다. last 가 없는 옛 기록은
       그날 정오에 연 것으로 친다. */
    const r = read(READ_KEY, null);
    if (r) {
      const last = (r.last || Date.parse(r.day + "T12:00:00+09:00")) - ms;
      write(READ_KEY, { ...r, last, day: new Date(last + 9 * 3600e3).toISOString().slice(0, 10),
                        opens: (r.opens || []).map((o) => ({ ...o, at: o.at - ms })) });
    }
    const pays = read(PAY_KEY, []);
    pays.forEach((x) => {
      if (typeof x.createdAt === "number") x.createdAt -= ms;
      if (typeof x.paidAt === "number") x.paidAt -= ms;
    });
    write(PAY_KEY, pays);
    emit();
    return `${days}일 지난 것으로 처리했습니다.`;
  },

  /* ── 매일 도는 갱신 배치를 한 번 돌린다 ────────────────
     서버 renewSubscriptions 와 같은 판단을 한다. 브라우저에는 크론이 없으므로
     콘솔에서 부른다.

       KOSDemo.runRenewal()             카드가 정상일 때
       KOSDemo.runRenewal({ decline: true })  카드가 거절될 때

     재시도를 보려면: 결제 → advance(31) → runRenewal({decline:true})
                      → advance(1) → runRenewal({decline:true}) … */
  runRenewal(opt) {
    const decline = !!(opt && opt.decline);
    const sub = read(SUB_KEY, null);
    if (!sub) return "구독 없음";
    const now = Date.now();

    // ① 오늘(한국 날짜) 끝나는 이용 중 구독 — 갱신한다(요금제는 멤버십 하나 · 옛 기록도 멤버십 값으로). 서버 renewSubscriptions 와 같이
    //    결제일 9시 전에 결제하고, 해지 예약은 기간이 실제로 끝난 뒤에만 닫는다.
    if (sub.status === "active" && kstDayNo(sub.currentPeriodEnd) <= kstDayNo(now)
        && !(sub.cancelAtPeriodEnd && sub.currentPeriodEnd > now)) {
      if (sub.cancelAtPeriodEnd) {
        sub.status = "expired"; write(SUB_KEY, sub); emit();
        return "해지 예약이라 결제 없이 종료했습니다.";
      }
      if (decline) {
        sub.status = "past_due"; sub.failedAt = now; sub.retryCount = 0;
        write(SUB_KEY, sub); emit();
        pay({ amount: PLAN.price, description: "정기결제 실패 (모의)", kind: "failed", status: "failed", plan: PLAN.id });
        return `카드가 거절되어 '결제 실패' 로 두었습니다. ${RETRY_DAYS.join("·")}일 뒤에 다시 시도합니다.`;
      }
      const late = kstDayNo(now) > kstDayNo(sub.currentPeriodEnd);   // 결제일을 넘겼으면 그날부터(서버와 같다)
      newPeriod(sub, now, late ? kstDom(now) : (sub.billingDay || kstDom(sub.currentPeriodEnd)));
      pay({ amount: PLAN.price, description: `${PLAN.name} 월 구독 (모의)`, kind: "subscription", status: "paid", plan: PLAN.id });
      return `${PLAN.name}으로 갱신했습니다.`;
    }

    // ② 카드가 거절돼 멈춘 구독 — 정해진 날에 다시 시도한다
    if (sub.status === "past_due") {
      const tried = sub.retryCount || 0;
      if (tried >= RETRY_DAYS.length) return "재시도를 모두 마쳤습니다.";
      const dayN = kstDayNo(now) - kstDayNo(sub.failedAt || now);
      if (dayN < RETRY_DAYS[tried]) {
        return `아직 ${RETRY_DAYS[tried]}일째가 아닙니다 (지금 ${dayN}일째). advance() 로 넘기십시오.`;
      }
      if (!decline) {
        newPeriod(sub, now);
        pay({ amount: PLAN.price, description: `${PLAN.name} 월 구독 (모의)`, kind: "subscription", status: "paid", plan: PLAN.id });
        return `${tried + 1}번째 재시도에서 결제됐습니다. 지금부터 새 이용 기간이 시작됩니다.`;
      }
      const next = tried + 1, done = next >= RETRY_DAYS.length;
      sub.retryCount = next;
      if (done) sub.status = "expired";
      write(SUB_KEY, sub); emit();
      pay({ amount: PLAN.price,
            description: done ? "정기결제 실패(최종) (모의)" : `정기결제 재시도 실패(${next}회) (모의)`,
            kind: "failed", status: "failed", plan: PLAN.id });
      return done ? "마지막 시도까지 실패해 이용을 종료했습니다."
                  : `${next}번째 재시도도 실패했습니다. ${RETRY_DAYS[next]}일째에 다시 시도합니다.`;
    }
    return "지금은 갱신할 것이 없습니다.";
  },

  /* 눌러 볼 수 없는 상태들 — 콘솔에서 만들어 화면을 확인한다.
     KOSDemo.simulate('past_due') / 'expired' */
  simulate(what) {
    const sub = read(SUB_KEY, null);
    if (!sub) throw new Error("구독 없음");
    if (what === "past_due") { sub.status = "past_due"; }
    else if (what === "expired") {
      /* 자연히 끝난 구독처럼 보이게 만든다. 끝나는 날만 과거로 밀면 방금 결제한
         구독에서는 시작일보다 종료일이 앞서는, 실제로는 있을 수 없는 값이 된다.
         화면이 그 값을 그대로 그리므로 앞뒤가 안 맞는 안내가 나온다. */
      const end = Date.now() - 1000;
      sub.status = "active";
      sub.currentPeriodEnd = end;
      sub.currentPeriodStart = Math.min(sub.currentPeriodStart, end - 30 * 86400e3);
    }
    else throw new Error("past_due | expired");
    write(SUB_KEY, sub); emit();
  },
};
window.KOSPaywall = {
  ready, isConfigured: true, state: snapshot, peek,
  onChange(fn) { listeners.add(fn); fn(snapshot()); return () => listeners.delete(fn); },
  fetchPaid,
};

// 본문이 먼저 그려졌을 수 있다 — 자리를 잡았다고 알린다(paywall.js 와 같은 신호).
document.dispatchEvent(new Event("kos-paywall-ready"));
