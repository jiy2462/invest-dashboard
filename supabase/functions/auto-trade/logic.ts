// 자동매매 계산 규칙 (네트워크 없음). Deno(Edge Function)와 Node 시험 둘 다에서 돈다.

export type Side = "buy" | "sell";
export type Session = "open" | "close";
export type Job = "open" | "close" | "check_open" | "check_close";

export const KST_OFFSET_MIN = 9 * 60;

/** 지금 한국 시각을 { date: "YYYY-MM-DD", ymd: "YYYYMMDD", minutes: 하루 중 분, weekday: 0=일 } 로. */
export function kstNow(now: Date = new Date()) {
  const k = new Date(now.getTime() + KST_OFFSET_MIN * 60_000);
  const date = k.toISOString().slice(0, 10);
  return {
    date,
    ymd: date.replaceAll("-", ""),
    minutes: k.getUTCHours() * 60 + k.getUTCMinutes(),
    weekday: k.getUTCDay(),
  };
}

/** 단일가 시간(분 단위, 끝은 포함 안 함). 이 안에서만 주문을 낸다. */
export const WINDOWS: Record<Session, [number, number]> = {
  open: [8 * 60 + 30, 9 * 60],          // 08:30~09:00 시가 단일가
  close: [15 * 60 + 20, 15 * 60 + 30],  // 15:20~15:30 종가 단일가
};

/** 예약 실행 시각 근처인지. 예약 실행이 늦게 돌면(서버 지연) 주문하지 않는다. 끝나기 1분 전까지만. */
export function inWindow(session: Session, minutes: number): boolean {
  const [a, b] = WINDOWS[session];
  return minutes >= a && minutes < b - 1;
}

/** KRX 주식 호가 단위 (2023-01 개편, 코스피·코스닥 같음). ETF는 2,000원 이상 5원이지만
 *  주식 단위(10·50·100…)는 모두 5의 배수라 ETF에도 유효한 가격이 된다. */
export function stockTick(price: number): number {
  if (price < 2000) return 1;
  if (price < 5000) return 5;
  if (price < 20000) return 10;
  if (price < 50000) return 50;
  if (price < 200000) return 100;
  if (price < 500000) return 500;
  return 1000;
}

export const GOLD_TICK = 10;

/**
 * 단일가에서 종가(시가)로 확실히 체결되도록 넉넉한 지정가를 만든다.
 * 매수 = 기준가 × (1 + 여유%), 매도 = 기준가 × (1 − 여유%). 호가 단위에 맞추고 상·하한가를 넘지 않게.
 * 단일가 매매에서는 더 유리한 지정가도 결정된 가격 하나로 체결되므로, 지정가는 상한(하한) 역할만 한다.
 */
export function limitPrice(opts: {
  side: Side;
  ref: number;          // 예상체결가(없으면 현재가)
  bufferPct: number;    // 1 = 1%
  upper?: number;       // 상한가
  lower?: number;       // 하한가
  tick: (p: number) => number;
}): number {
  const { side, ref, bufferPct, upper, lower, tick } = opts;
  if (!(ref > 0)) throw new Error("기준 가격을 받지 못했어요");
  const raw = side === "buy" ? ref * (1 + bufferPct / 100) : ref * (1 - bufferPct / 100);
  const t = tick(raw);
  let p = side === "buy" ? Math.floor(raw / t) * t : Math.ceil(raw / t) * t;
  if (upper && upper > 0 && p > upper) p = upper;
  if (lower && lower > 0 && p < lower) p = lower;
  return p;
}

/** 장중 시험 주문용: 체결되지 않을 낮은(매수) 가격. 기준가 × 0.95, 하한가보다 낮지 않게. */
export function testBuyPrice(ref: number, lower: number | undefined, tick: (p: number) => number): number {
  const raw = ref * 0.95;
  const t = tick(raw);
  let p = Math.floor(raw / t) * t;
  if (lower && lower > 0 && p < lower) p = Math.ceil(lower / t) * t;
  return p;
}

export function toNum(v: unknown): number {
  if (v === null || v === undefined || v === "") return 0;
  const n = Number(String(v).replaceAll(",", "").trim());
  return Number.isFinite(n) ? n : 0;
}

/** 체결 조회 결과로 상태를 정한다. 장이 끝난 뒤(check 작업)에 부른다. */
export function settle(orderQty: number, filledQty: number): "filled" | "partial" | "unfilled" {
  if (filledQty >= orderQty - 1e-9) return "filled";
  if (filledQty > 0) return "partial";
  return "unfilled";
}

/** "12345678-01" / "1234567801" → { cano, prdt } */
export function splitKisAccount(acct: string): { cano: string; prdt: string } {
  const digits = (acct || "").replace(/[^0-9]/g, "");
  if (digits.length !== 10) throw new Error("한국투자증권 계좌번호는 숫자 10자리(앞 8자리-뒤 2자리)여야 해요");
  return { cano: digits.slice(0, 8), prdt: digits.slice(8) };
}

export type Settings = { enabled: boolean; dry_run: boolean; buffer_pct: number; max_order_krw: number };

export const DEFAULT_SETTINGS: Settings = { enabled: false, dry_run: true, buffer_pct: 1, max_order_krw: 3_000_000 };

export function cleanSettings(v: unknown): Settings {
  const o = (v && typeof v === "object" ? v : {}) as Record<string, unknown>;
  const buf = toNum(o.buffer_pct);
  const max = toNum(o.max_order_krw);
  return {
    enabled: o.enabled === true,
    dry_run: o.dry_run === undefined ? DEFAULT_SETTINGS.dry_run : o.dry_run === true,
    buffer_pct: buf > 0 && buf <= 5 ? buf : DEFAULT_SETTINGS.buffer_pct,
    max_order_krw: max > 0 ? max : DEFAULT_SETTINGS.max_order_krw,
  };
}

/** 1회 최대 금액은 매수에만 적용한다(잘못 넣은 큰 매수 방지). 매도는 매도 가능 수량(보유)까지만 나간다. */
export function overBuyLimit(side: Side, amount: number, maxKrw: number): boolean {
  return side === "buy" && amount > maxKrw;
}

export function jobSession(job: Job): Session {
  return job === "open" || job === "check_open" ? "open" : "close";
}
