// 자동매매(예약 주문) 함수.
//
// Supabase 예약 실행(pg_cron, supabase/009_auto_trade_cron.sql)이 평일 정해진 시각에 부른다.
//   job=open        08:40  시가 단일가 예약 주문 (08:30~09:00)
//   job=check_open  09:01  시가 주문 체결 확인, 남은 수량 취소
//   job=close       15:21  종가 단일가 예약 주문 (15:20~15:30)
//   job=check_close 15:35  종가 주문 체결 확인, 남은 수량 취소(장 마감 뒤 미체결은 삭제)
// 대시보드 '자동매매' 탭에서 부르는 것:
//   job=ping        연결 시험(토큰·시세·주문가능금액만, 주문 없음)
//   job=test_order  장중 시험 주문: 체결되지 않을 낮은 가격으로 1주(1g) 매수 → 바로 취소
//
// 인증: 헤더 x-cron-token = Edge Function 시크릿 AUTO_TRADE_TOKEN. (JWT 확인은 끈다)
// 증권사 키(Edge Function 시크릿, 저장소에는 절대 넣지 않음):
//   KIS_ISA_APPKEY / KIS_ISA_APPSECRET / KIS_ISA_ACCOUNT (12345678-01)
//   KIS_PENSION_APPKEY / KIS_PENSION_APPSECRET / KIS_PENSION_ACCOUNT      (연금저축 1, 세액공제용)
//   KIS_PENSION2_APPKEY / KIS_PENSION2_APPSECRET / KIS_PENSION2_ACCOUNT   (연금저축 비과세)
//   NH_APPKEY / NH_APPSECRET / (선택) NH_ACCOUNT — 없으면 계좌 목록에서 운영 계좌를 찾는다
import { createClient } from "npm:@supabase/supabase-js@2";
import { type Broker, findExec, Kis, NhGold, type TokenStore } from "./brokers.ts";
import {
  cleanSettings, inWindow, type Job, jobSession, kstNow, limitPrice, settle, type Session, testBuyPrice,
  WINDOWS,
} from "./logic.ts";

const db = createClient(Deno.env.get("SUPABASE_URL")!, Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!);
const env = (k: string) => (Deno.env.get(k) ?? "").trim();
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

const LABELS: Record<string, string> = {
  kis_isa: "한투 ISA", kis_pension: "한투 연금저축(세액공제)", kis_pension2: "한투 연금저축 비과세", nh_gold: "NH 금현물",
};
const SAMPLE: Record<string, string> = { kis_isa: "069500", kis_pension: "069500", kis_pension2: "069500", nh_gold: "M04020000" };
// 한투 계좌별 시크릿 이름 앞부분
const KIS_PREFIX: Record<string, string> = { kis_isa: "KIS_ISA", kis_pension: "KIS_PENSION", kis_pension2: "KIS_PENSION2" };

const store: TokenStore = {
  async get(name) {
    const { data } = await db.from("broker_tokens").select("token, expires_at").eq("name", name).maybeSingle();
    return data;
  },
  async set(name, token, expiresAt) {
    await db.from("broker_tokens").upsert({ name, token, expires_at: expiresAt.toISOString(), updated_at: new Date().toISOString() });
  },
  async drop(name) {
    await db.from("broker_tokens").delete().eq("name", name);
  },
};

function broker(account: string): Broker | null {
  if (account in KIS_PREFIX) {
    const p = KIS_PREFIX[account];
    // 연금저축 키를 따로 넣지 않았으면 ISA 키를 같이 쓴다(계좌번호는 따로)
    const key = env(`${p}_APPKEY`) || env("KIS_ISA_APPKEY");
    const secret = env(`${p}_APPSECRET`) || env("KIS_ISA_APPSECRET");
    const acct = env(`${p}_ACCOUNT`);
    if (!key || !secret || !acct) return null;
    return new Kis(account === "kis_isa" || env(`${p}_APPKEY`) ? account : "kis_isa", key, secret, acct, store);
  }
  if (account === "nh_gold") {
    if (!env("NH_APPKEY") || !env("NH_APPSECRET")) return null;
    return new NhGold("nh_gold", env("NH_APPKEY"), env("NH_APPSECRET"), env("NH_ACCOUNT"), store);
  }
  return null;
}

type Row = {
  id: number; trade_date: string; account: string; symbol: string; name: string | null; side: "buy" | "sell";
  qty: number; session: Session; status: string; order_no: string | null; org_no: string | null; log: unknown[];
};

const nowIso = () => new Date().toISOString();
const msg = (e: unknown) => (e instanceof Error ? e.message : String(e));

async function update(row: Row, patch: Record<string, unknown>, note?: string) {
  if (note) row.log = [...(row.log ?? []), { at: nowIso(), note }];
  await db.from("auto_orders").update({ ...patch, log: row.log }).eq("id", row.id);
}

async function settings() {
  const { data } = await db.from("app_settings").select("value").eq("key", "auto_trade").maybeSingle();
  return cleanSettings(data?.value);
}

// ── 예약 주문 내기 ────────────────────────────────────────
async function placeOrders(session: Session) {
  const k = kstNow();
  const cfg = await settings();
  const { data } = await db.from("auto_orders").select("*")
    .eq("trade_date", k.date).eq("session", session).eq("status", "pending").order("id");
  const rows = (data ?? []) as Row[];
  const out: Record<string, unknown>[] = [];
  for (const row of rows) {
    // 같은 예약이 두 번 주문되지 않게 먼저 '주문 중'으로 잡는다(이미 잡혔으면 건너뜀)
    const { data: claimed } = await db.from("auto_orders").update({ status: "ordered", ordered_at: nowIso() })
      .eq("id", row.id).eq("status", "pending").select("id");
    if (!claimed?.length) continue;
    const res = await placeOne(row, session, cfg, k.minutes);
    out.push({ id: row.id, ...res });
    await sleep(250); // 증권사 초당 호출 제한
  }
  return { job: session, date: k.date, count: rows.length, results: out };
}

async function placeOne(row: Row, session: Session, cfg: ReturnType<typeof cleanSettings>, minutes: number) {
  const fail = async (m: string, status = "failed") => {
    await update(row, { status, message: m, finished_at: nowIso() }, m);
    return { status, message: m };
  };
  if (!cfg.enabled) return fail("자동매매가 꺼져 있어 주문하지 않았어요", "skipped");
  if (!inWindow(session, minutes)) {
    const [a, b] = WINDOWS[session];
    const hm = (m: number) => `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
    return fail(`주문 시간(${hm(a)}~${hm(b - 1)})이 아니어서 주문하지 않았어요`);
  }
  const b = broker(row.account);
  if (!b) return fail(`${LABELS[row.account] ?? row.account} API 키가 아직 등록되지 않았어요`);
  try {
    const q = await b.quote(row.symbol);
    const price = limitPrice({ side: row.side, ref: q.ref, bufferPct: cfg.buffer_pct, upper: q.upper, lower: q.lower, tick: b.tick });
    const base = { ref_price: q.ref, order_price: price };
    const note = `기준가 ${q.ref.toLocaleString()}원(${q.expected > 0 ? "예상체결가" : "현재가"}) → 지정가 ${price.toLocaleString()}원`;
    // 주문금액 한도는 두지 않는다(사용자 요청). 매수 가능 수량(예수금)·매도 가능 수량(보유)만 확인한다.
    const can = await b.orderable(row.symbol, row.side, price);
    if (can < row.qty) {
      await update(row, base, note);
      return fail(`${row.side === "buy" ? "매수" : "매도"} 가능 수량이 ${can}${b.unit}뿐이라 주문하지 않았어요`);
    }
    if (cfg.dry_run) {
      await update(row, { ...base, status: "simulated", finished_at: nowIso(),
                          message: `모의 실행: ${price.toLocaleString()}원에 주문했을 거예요` }, note);
      return { status: "simulated", price };
    }
    const placed = await b.order(row.symbol, row.side, row.qty, price);
    await update(row, { ...base, order_no: placed.orderNo, org_no: placed.orgNo ?? null,
                        message: `주문 접수 (주문번호 ${placed.orderNo})` }, note);
    return { status: "ordered", price, order_no: placed.orderNo };
  } catch (e) {
    return fail(msg(e));
  }
}

// ── 장 마감 뒤 체결 확인 ──────────────────────────────────
async function checkOrders(session: Session) {
  const k = kstNow();
  // 예약일이 지났는데 한 번도 실행되지 않은 예약(휴장일, 예약 실행 멈춤 등)
  await db.from("auto_orders").update({ status: "failed", message: "예약일에 실행되지 않았어요", finished_at: nowIso() })
    .lt("trade_date", k.date).eq("status", "pending");
  const { data } = await db.from("auto_orders").select("*")
    .eq("trade_date", k.date).eq("session", session).eq("status", "ordered").order("id");
  const rows = (data ?? []) as Row[];
  const byAccount = new Map<string, Row[]>();
  for (const r of rows) byAccount.set(r.account, [...(byAccount.get(r.account) ?? []), r]);
  const out: Record<string, unknown>[] = [];
  for (const [account, list] of byAccount) {
    const b = broker(account);
    if (!b) continue;
    let execs;
    try {
      execs = await b.executions(k.ymd);
    } catch (e) {
      for (const r of list) await update(r, { message: `체결 확인 실패: ${msg(e)}` }, `체결 확인 실패: ${msg(e)}`);
      continue;
    }
    for (const r of list) {
      const ex = findExec(execs, { orderNo: r.order_no ?? "", symbol: r.symbol, side: r.side, qty: r.qty });
      if (!ex) {
        await update(r, { status: "failed", finished_at: nowIso(),
                          message: r.order_no ? "체결 내역에서 주문을 찾지 못했어요(증권사 앱에서 확인해 주세요)"
                                              : "주문이 접수되지 않았어요" }, "체결 내역 없음");
        out.push({ id: r.id, status: "failed" });
        continue;
      }
      let cancelNote = "";
      if (ex.remaining > 0) {
        try {
          await b.cancel({ orderNo: r.order_no ?? ex.orderNo, orgNo: r.org_no ?? undefined, symbol: r.symbol, qty: ex.remaining });
          cancelNote = `남은 ${ex.remaining}${b.unit} 취소`;
        } catch (e) {
          cancelNote = `남은 수량 취소 응답: ${msg(e)}`; // 장이 끝나 이미 없어진 주문이면 여기로 온다
        }
        await sleep(250);
      }
      const status = settle(r.qty, ex.filled);
      const text = status === "filled"
        ? `체결 ${ex.filled}${b.unit} · 평균 ${ex.avg.toLocaleString()}원`
        : status === "partial"
        ? `일부 체결 ${ex.filled}/${r.qty}${b.unit} · 평균 ${ex.avg.toLocaleString()}원 · ${cancelNote}`
        : `미체결${ex.reason ? ` (${ex.reason})` : ""} · ${cancelNote || "장 마감으로 소멸"}`;
      await update(r, { status, filled_qty: ex.filled, avg_price: ex.avg || null, message: text, finished_at: nowIso() }, text);
      out.push({ id: r.id, status, filled: ex.filled, avg: ex.avg });
    }
  }
  return { job: `check_${session}`, date: k.date, results: out };
}

// ── 대시보드에서 부르는 시험 ───────────────────────────────
async function ping() {
  const out: Record<string, unknown> = {};
  for (const account of Object.keys(LABELS)) {
    const b = broker(account);
    if (!b) {
      out[account] = { ok: false, error: "API 키가 등록되지 않았어요" };
      continue;
    }
    try {
      const q = await b.quote(SAMPLE[account]);
      const cash = await b.cash();
      out[account] = { ok: true, sample: SAMPLE[account], price: q.current, expected: q.expected, cash };
    } catch (e) {
      out[account] = { ok: false, error: msg(e) };
    }
  }
  return { job: "ping", results: out };
}

async function testOrder(account: string, symbol: string) {
  const k = kstNow();
  if (k.weekday === 0 || k.weekday === 6 || k.minutes < 9 * 60 || k.minutes >= 15 * 60 + 15) {
    return { ok: false, error: "시험 주문은 평일 09:00~15:15(장중)에만 할 수 있어요" };
  }
  const b = broker(account);
  if (!b) return { ok: false, error: "API 키가 등록되지 않았어요" };
  const steps: string[] = [];
  const { data: rows } = await db.from("auto_orders").insert({
    trade_date: k.date, account, symbol, side: "buy", qty: 1, session: "close", status: "test", memo: "장중 시험 주문",
  }).select("*");
  const row = (rows?.[0] ?? null) as Row | null;
  try {
    const q = await b.quote(symbol);
    const price = testBuyPrice(q.current || q.ref, q.lower, b.tick);
    steps.push(`현재가 ${q.current.toLocaleString()}원 → 시험 지정가 ${price.toLocaleString()}원(체결 안 되는 가격)`);
    const placed = await b.order(symbol, "buy", 1, price);
    steps.push(`주문 접수: 주문번호 ${placed.orderNo}`);
    await sleep(1500);
    await b.cancel({ orderNo: placed.orderNo, orgNo: placed.orgNo, symbol, qty: 1 });
    steps.push("취소 접수");
    if (row) await update(row, { order_no: placed.orderNo, order_price: price, ref_price: q.current, finished_at: nowIso(),
                                 message: steps.join(" · ") });
    return { ok: true, steps };
  } catch (e) {
    steps.push(`실패: ${msg(e)}`);
    if (row) await update(row, { message: steps.join(" · "), finished_at: nowIso() });
    return { ok: false, steps, error: msg(e) };
  }
}

function reply(status: number, data: unknown): Response {
  return new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json; charset=utf-8" } });
}

Deno.serve(async (req: Request) => {
  const url = new URL(req.url);
  let body: Record<string, unknown> = {};
  try {
    if (req.method === "POST") body = await req.json();
  } catch { /* 빈 본문 */ }
  const expected = env("AUTO_TRADE_TOKEN");
  const given = req.headers.get("x-cron-token") ?? "";
  if (!expected || given !== expected) return reply(401, { ok: false, error: "비밀번호가 맞지 않아요." });

  const job = String(url.searchParams.get("job") ?? body.job ?? "");
  try {
    if (["open", "close"].includes(job)) return reply(200, await placeOrders(job as Session));
    if (["check_open", "check_close"].includes(job)) return reply(200, await checkOrders(jobSession(job as Job)));
    if (job === "ping") return reply(200, await ping());
    if (job === "test_order") {
      const account = String(body.account ?? url.searchParams.get("account") ?? "");
      const symbol = String(body.symbol ?? url.searchParams.get("symbol") ?? SAMPLE[account] ?? "");
      return reply(200, await testOrder(account, symbol));
    }
    return reply(400, { ok: false, error: `모르는 작업: ${job}` });
  } catch (e) {
    return reply(500, { ok: false, error: msg(e) });
  }
});
