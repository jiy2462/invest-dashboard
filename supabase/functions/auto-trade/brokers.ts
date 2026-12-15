// deno-lint-ignore-file no-explicit-any
// 증권사 API: 한국투자증권 KIS Developers(국내주식) · NH투자증권 나무 플러그(KRX 금현물).
// 두 곳 모두 고정 IP 등록이 필요 없어서 Supabase Edge Function에서 바로 부를 수 있다.
//
// 토큰은 DB(broker_tokens)에 만료시각과 함께 저장해 재사용한다.
//   - NH는 토큰을 새로 받을 때마다 카카오톡 보안 알림이 온다 → 꼭 재사용.
//   - KIS는 토큰 발급이 1분에 1번으로 제한된다.
import { GOLD_TICK, splitKisAccount, stockTick, toNum, type Side } from "./logic.ts";

export type Quote = { ref: number; current: number; expected: number; upper: number; lower: number };
export type Placed = { orderNo: string; orgNo?: string; raw: unknown };
export type Exec = {
  orderNo: string; orgNo?: string; symbol: string; side: Side | ""; qty: number;
  filled: number; avg: number; remaining: number; reason?: string;
};

export interface TokenStore {
  get(name: string): Promise<{ token: string; expires_at: string } | null>;
  set(name: string, token: string, expiresAt: Date): Promise<void>;
  drop(name: string): Promise<void>;
}

export interface Broker {
  key: string;
  unit: string;
  tick: (p: number) => number;
  quote(symbol: string): Promise<Quote>;
  orderable(symbol: string, side: Side, price: number): Promise<number>;
  order(symbol: string, side: Side, qty: number, price: number): Promise<Placed>;
  executions(ymd: string): Promise<Exec[]>;
  cancel(o: { orderNo: string; orgNo?: string; symbol: string; qty: number }): Promise<unknown>;
  cash(): Promise<number>;
}

export class BrokerError extends Error {}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const MARGIN_MS = 10 * 60_000; // 만료 10분 전이면 새로 받는다
// 한투는 초당 호출 수를 제한한다(신규 신청 뒤 며칠은 초당 3건). 호출 사이를 띄우고, 초과(EGW00201)면 잠시 뒤 다시 한다.
export const KIS_GAP_MS = 350;
const KIS_RATE_RETRIES = 3;

async function cachedToken(store: TokenStore, name: string, issue: () => Promise<{ token: string; expiresIn: number }>) {
  const saved = await store.get(name);
  if (saved && new Date(saved.expires_at).getTime() - Date.now() > MARGIN_MS) return saved.token;
  const { token, expiresIn } = await issue();
  await store.set(name, token, new Date(Date.now() + expiresIn * 1000));
  return token;
}

// ── 한국투자증권 ──────────────────────────────────────────
const KIS_URL = "https://openapi.koreainvestment.com:9443";

export class Kis implements Broker {
  unit = "주";
  tick = stockTick;
  key: string;
  private appkey: string;
  private appsecret: string;
  private store: TokenStore;
  private fetcher: typeof fetch;
  private cano: string;
  private prdt: string;
  private last = 0;
  gapMs = KIS_GAP_MS;

  constructor(key: string, appkey: string, appsecret: string, account: string, store: TokenStore,
              fetcher: typeof fetch = fetch) {
    this.key = key;
    this.appkey = appkey;
    this.appsecret = appsecret;
    this.store = store;
    this.fetcher = fetcher;
    ({ cano: this.cano, prdt: this.prdt } = splitKisAccount(account));
  }

  private token(): Promise<string> {
    return cachedToken(this.store, this.key, async () => {
      await this.pace();
      const res = await this.fetcher(`${KIS_URL}/oauth2/tokenP`, {
        method: "POST",
        headers: { "content-type": "application/json; charset=utf-8" },
        body: JSON.stringify({ grant_type: "client_credentials", appkey: this.appkey, appsecret: this.appsecret }),
      });
      const j = await res.json().catch(() => ({}));
      if (!j.access_token) {
        throw new BrokerError(`한국투자증권 토큰 발급 실패: ${j.error_description ?? j.msg1 ?? res.status}`);
      }
      return { token: j.access_token, expiresIn: toNum(j.expires_in) || 86400 };
    });
  }

  private async pace() {
    const wait = this.last + this.gapMs - Date.now();
    if (wait > 0) await sleep(wait);
    this.last = Date.now();
  }

  private async call(method: "GET" | "POST", path: string, trId: string, params: Record<string, string>, retry = true,
                     rateTries = 0): Promise<any> {
    const tok = await this.token();
    await this.pace();
    const headers: Record<string, string> = {
      "content-type": "application/json; charset=utf-8",
      authorization: `Bearer ${tok}`,
      appkey: this.appkey,
      appsecret: this.appsecret,
      tr_id: trId,
      custtype: "P",
      tr_cont: "",
    };
    const url = method === "GET" ? `${KIS_URL}${path}?${new URLSearchParams(params)}` : `${KIS_URL}${path}`;
    const res = await this.fetcher(url, { method, headers, body: method === "POST" ? JSON.stringify(params) : undefined });
    const j = await res.json().catch(() => ({}));
    // 토큰이 만료·무효면 한 번만 새로 받아 다시 시도
    if (retry && (res.status === 401 || /EGW00121|EGW00123/.test(String(j.msg_cd)))) {
      await this.store.drop(this.key);
      return this.call(method, path, trId, params, false, rateTries);
    }
    if (/EGW00201/.test(String(j.msg_cd)) && rateTries < KIS_RATE_RETRIES) {
      await sleep(this.gapMs * 3 * (rateTries + 1));
      return this.call(method, path, trId, params, retry, rateTries + 1);
    }
    if (j.rt_cd !== "0") throw new BrokerError(`${j.msg1 ?? "응답 오류"}${j.msg_cd ? ` (${j.msg_cd})` : ""}`.trim());
    return j;
  }

  async quote(symbol: string): Promise<Quote> {
    const p = { FID_COND_MRKT_DIV_CODE: "J", FID_INPUT_ISCD: symbol };
    const price = (await this.call("GET", "/uapi/domestic-stock/v1/quotations/inquire-price", "FHKST01010100", p)).output ?? {};
    let expected = 0;
    try {
      const ex = await this.call("GET", "/uapi/domestic-stock/v1/quotations/inquire-asking-price-exp-ccn", "FHKST01010200", p);
      const o2 = Array.isArray(ex.output2) ? ex.output2[0] : ex.output2;
      expected = toNum(o2?.antc_cnpr);
    } catch { /* 예상체결가가 없으면 현재가로 */ }
    const current = toNum(price.stck_prpr);
    return { ref: expected > 0 ? expected : current, current, expected,
             upper: toNum(price.stck_mxpr), lower: toNum(price.stck_llam) };
  }

  async orderable(symbol: string, side: Side, price: number): Promise<number> {
    const acct = { CANO: this.cano, ACNT_PRDT_CD: this.prdt, PDNO: symbol };
    if (side === "buy") {
      const j = await this.call("GET", "/uapi/domestic-stock/v1/trading/inquire-psbl-order", "TTTC8908R", {
        ...acct, ORD_UNPR: String(price), ORD_DVSN: "00", CMA_EVLU_AMT_ICLD_YN: "N", OVRS_ICLD_YN: "N",
      });
      return toNum(j.output?.nrcvb_buy_qty);
    }
    const j = await this.call("GET", "/uapi/domestic-stock/v1/trading/inquire-psbl-sell", "TTTC8408R", acct);
    const o = Array.isArray(j.output) ? j.output[0] : (j.output ?? j.output1);
    return toNum(o?.ord_psbl_qty);
  }

  async order(symbol: string, side: Side, qty: number, price: number): Promise<Placed> {
    const j = await this.call("POST", "/uapi/domestic-stock/v1/trading/order-cash", side === "buy" ? "TTTC0012U" : "TTTC0011U", {
      CANO: this.cano, ACNT_PRDT_CD: this.prdt, PDNO: symbol,
      ORD_DVSN: "00",                       // 지정가
      ORD_QTY: String(Math.round(qty)), ORD_UNPR: String(price),
      EXCG_ID_DVSN_CD: "KRX",               // 한국거래소만: 15:30 뒤 넥스트레이드 애프터마켓으로 넘어가지 않게
      SLL_TYPE: side === "sell" ? "01" : "", CNDT_PRIC: "",
    });
    const o = j.output ?? {};
    if (!o.ODNO) throw new BrokerError(`주문번호를 받지 못했어요: ${j.msg1 ?? ""}`);
    return { orderNo: String(o.ODNO), orgNo: String(o.KRX_FWDG_ORD_ORGNO ?? ""), raw: j };
  }

  async executions(ymd: string): Promise<Exec[]> {
    const j = await this.call("GET", "/uapi/domestic-stock/v1/trading/inquire-daily-ccld", "TTTC0081R", {
      CANO: this.cano, ACNT_PRDT_CD: this.prdt, INQR_STRT_DT: ymd, INQR_END_DT: ymd,
      SLL_BUY_DVSN_CD: "00", PDNO: "", CCLD_DVSN: "00", INQR_DVSN: "00", INQR_DVSN_3: "00",
      ORD_GNO_BRNO: "", ODNO: "", INQR_DVSN_1: "", CTX_AREA_FK100: "", CTX_AREA_NK100: "", EXCG_ID_DVSN_CD: "KRX",
    });
    return (j.output1 ?? []).map((r: Record<string, unknown>) => ({
      orderNo: String(r.odno ?? ""), orgNo: String(r.orgn_odno ?? ""), symbol: String(r.pdno ?? ""),
      side: r.sll_buy_dvsn_cd === "02" ? "buy" : r.sll_buy_dvsn_cd === "01" ? "sell" : "",
      qty: toNum(r.ord_qty), filled: toNum(r.tot_ccld_qty), avg: toNum(r.avg_prvs), remaining: toNum(r.rmn_qty),
      reason: toNum(r.rjct_qty) > 0 ? "거부" : undefined,
    }));
  }

  cancel(o: { orderNo: string; orgNo?: string; symbol: string; qty: number }) {
    return this.call("POST", "/uapi/domestic-stock/v1/trading/order-rvsecncl", "TTTC0013U", {
      CANO: this.cano, ACNT_PRDT_CD: this.prdt, KRX_FWDG_ORD_ORGNO: o.orgNo ?? "", ORGN_ODNO: o.orderNo,
      ORD_DVSN: "00", RVSE_CNCL_DVSN_CD: "02", ORD_QTY: "0", ORD_UNPR: "0", QTY_ALL_ORD_YN: "Y", EXCG_ID_DVSN_CD: "KRX",
    });
  }

  async cash(): Promise<number> {
    const j = await this.call("GET", "/uapi/domestic-stock/v1/trading/inquire-psbl-order", "TTTC8908R", {
      CANO: this.cano, ACNT_PRDT_CD: this.prdt, PDNO: "069500", ORD_UNPR: "0", ORD_DVSN: "01",
      CMA_EVLU_AMT_ICLD_YN: "N", OVRS_ICLD_YN: "N",
    });
    return toNum(j.output?.ord_psbl_cash);
  }
}

// ── NH투자증권 나무 플러그 (KRX 금현물) ─────────────────────
const NH_URL = "https://api.nhplug.com:8443";

export class NhGold implements Broker {
  unit = "g";
  tick = () => GOLD_TICK;
  key: string;
  private appkey: string;
  private appsecret: string;
  private store: TokenStore;
  private fetcher: typeof fetch;
  private account: string;

  constructor(key: string, appkey: string, appsecret: string, account: string, store: TokenStore,
              fetcher: typeof fetch = fetch) {
    this.key = key;
    this.appkey = appkey;
    this.appsecret = appsecret;
    this.store = store;
    this.fetcher = fetcher;
    this.account = (account || "").replace(/[^0-9]/g, "");
  }

  private token(): Promise<string> {
    return cachedToken(this.store, this.key, async () => {
      const q = new URLSearchParams({ appkey: this.appkey, appsecretkey: this.appsecret,
                                      grant_type: "client_credentials", scope: "oob" });
      const res = await this.fetcher(`${NH_URL}/oauth2/token?${q}`, {
        method: "POST", headers: { "content-type": "application/x-www-form-urlencoded" },
      });
      const j = await res.json().catch(() => ({}));
      if (!j.access_token) throw new BrokerError(`NH 토큰 발급 실패: ${j.rsp_msg ?? j.error_description ?? res.status}`);
      return { token: j.access_token, expiresIn: toNum(j.expires_in) || 86400 };
    });
  }

  /** 성공 판정: HTTP 200 + 기대한 블록. 블록이 없으면 rsp_msg를 오류로 보여 준다. */
  private async call(path: string, input: Record<string, unknown>, block: string | null = "Output_0", retry = true): Promise<any> {
    const tok = await this.token();
    const res = await this.fetcher(`${NH_URL}${path}`, {
      method: "POST",
      headers: { "content-type": "application/json; charset=utf-8", authorization: `Bearer ${tok}` },
      body: JSON.stringify({ Input_0: input }),
    });
    if (res.status === 401 && retry) {
      await this.store.drop(this.key);
      return this.call(path, input, block, false);
    }
    const j = await res.json().catch(() => ({}));
    if (res.status !== 200) throw new BrokerError(`NH 서버 오류 ${res.status}: ${j.rsp_msg ?? ""}`.trim());
    if (block && (j[block] === undefined || j[block] === null || j[block] === "")) {
      throw new BrokerError(`${j.rsp_msg ?? "응답에 내용이 없어요"}${j.rsp_cd ? ` (${j.rsp_cd})` : ""}`);
    }
    return j;
  }

  private async act(): Promise<string> {
    if (this.account) return this.account;
    const j = await this.call("/n2/acctinfo", {});
    const rows: Record<string, unknown>[] = Array.isArray(j.Output_0) ? j.Output_0 : [j.Output_0];
    const live = rows.find((r) => r.acct_type === "01") ?? rows.find((r) => r.acct_type === "02");
    if (!live?.acct_no) throw new BrokerError("NH 계좌 목록에서 운영 계좌를 찾지 못했어요");
    this.account = String(live.acct_no);
    return this.account;
  }

  async quote(symbol: string): Promise<Quote> {
    const o = (await this.call("/krgold/quote/v1/goldCurrent", { iem_cd: symbol })).Output_0;
    const expected = toNum(o.antc_cnpr), current = toNum(o.stck_prpr);
    return { ref: expected >= 1 ? expected : current, current, expected,
             upper: toNum(o.stck_mxpr), lower: toNum(o.stck_llam) };
  }

  async orderable(symbol: string, side: Side, price: number): Promise<number> {
    const o = (await this.call("/krgold/inquiry/v1/goldOrderableQuantity", {
      act_no: await this.act(), sby_dit_cd: side === "sell" ? "1" : "2", orr_pr: price, iem_cd: symbol,
    })).Output_0;
    return toNum(o.orr_pbl_qty);
  }

  async order(symbol: string, side: Side, qty: number, price: number): Promise<Placed> {
    const j = await this.call(side === "buy" ? "/krgold/order/v1/goldBuy" : "/krgold/order/v1/goldSell", {
      act_no: await this.act(), iem_cd: symbol, orr_qty: Math.round(qty), orr_pr: price,
      orr_cnd_dit_cd: "00", ivs_uag_yn: "2",
    });
    const no = j.Output_0?.mkt_orr_no;
    if (!no) throw new BrokerError(`주문번호를 받지 못했어요: ${j.rsp_msg ?? ""}`);
    return { orderNo: String(no), raw: j };
  }

  async executions(ymd: string): Promise<Exec[]> {
    const j = await this.call("/krgold/inquiry/v1/goldExecution", {
      orr_dt: ymd, act_no: await this.act(), orr_mkt_cd: "08", ost_cns_dit: "0",
    }, null);
    const rows: Record<string, unknown>[] = Array.isArray(j.Output_0) ? j.Output_0 : j.Output_0 ? [j.Output_0] : [];
    return rows.map((r) => {
      const nm = String(r.sby_dit_cd_nm ?? "");
      return {
        orderNo: String(r.itg_orr_no ?? ""), orgNo: String(r.org_itg_orr_no ?? ""), symbol: String(r.iem_cd ?? ""),
        side: /매수/.test(nm) ? "buy" : /매도/.test(nm) ? "sell" : "",
        qty: toNum(r.orr_qty), filled: toNum(r.tot_cns_qty), avg: toNum(r.cns_avg_uit_pr),
        remaining: toNum(r.ny_cns_qty), reason: String(r.orr_rjt_rsn_cd_nm ?? "").trim() || undefined,
      } as Exec;
    });
  }

  async cancel(o: { orderNo: string; symbol: string; qty: number }) {
    return this.call("/krgold/order/v1/goldCancel", {
      act_no: await this.act(), org_mkt_orr_no: Number(o.orderNo), all_pat_dit_cd: "1", iem_cd: o.symbol,
    });
  }

  async cash(): Promise<number> {
    const o = (await this.call("/krgold/inquiry/v1/goldDepositAndBalance", { act_no: await this.act() })).Output_0;
    return toNum(o.orr_pbl_amt4);
  }
}

/** 체결 조회 결과에서 우리 주문을 찾는다: 주문번호가 같거나(앞 0 무시), 원주문번호가 같거나,
 *  번호로 못 찾으면 같은 종목·방향·수량의 주문이 하나뿐일 때 그것. */
export function findExec(rows: Exec[], o: { orderNo: string; symbol: string; side: Side; qty: number }): Exec | undefined {
  const norm = (s: string | undefined) => (s ?? "").replace(/^0+/, "");
  const no = norm(o.orderNo);
  const byNo = rows.filter((r) => norm(r.orderNo) === no);
  if (byNo.length) return byNo[0];
  const byOrg = rows.filter((r) => norm(r.orgNo) === no && r.orgNo);
  if (byOrg.length) return byOrg[0];
  const same = rows.filter((r) => r.symbol === o.symbol && r.side === o.side && Math.abs(r.qty - o.qty) < 1e-9);
  return same.length === 1 ? same[0] : undefined;
}
