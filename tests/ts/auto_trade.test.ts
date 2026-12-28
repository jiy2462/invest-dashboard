// 자동매매 함수 시험 (네트워크 없음): node --experimental-strip-types --test tests/ts/
import assert from "node:assert/strict";
import { test } from "node:test";

import { findExec, Kis, NhGold, type TokenStore } from "../../supabase/functions/auto-trade/brokers.ts";
import {
  cleanSettings, inWindow, kstNow, limitPrice, overBuyLimit, settle, splitKisAccount, stockTick, testBuyPrice,
} from "../../supabase/functions/auto-trade/logic.ts";

test("한국 시각과 단일가 시간", () => {
  const k = kstNow(new Date("2026-12-15T06:21:05Z"));
  assert.equal(k.date, "2026-12-15");
  assert.equal(k.ymd, "20261215");
  assert.equal(k.minutes, 15 * 60 + 21);
  assert.equal(k.weekday, 2);
  assert.ok(inWindow("close", 15 * 60 + 21));
  assert.ok(inWindow("close", 15 * 60 + 28));
  assert.ok(!inWindow("close", 15 * 60 + 29)); // 끝나기 1분 전부터는 안 냄
  assert.ok(!inWindow("close", 15 * 60 + 40)); // 예약 실행이 늦게 돌면 안 냄
  assert.ok(inWindow("open", 8 * 60 + 40));
  assert.ok(!inWindow("open", 9 * 60 + 5));
});

test("호가 단위와 지정가", () => {
  assert.equal(stockTick(1999), 1);
  assert.equal(stockTick(15_000), 10);
  assert.equal(stockTick(98_000), 100);
  assert.equal(stockTick(600_000), 1000);
  // 금 단축어 예시: 160,090원 × 1.01 → 161,690원 (10원 단위)
  assert.equal(limitPrice({ side: "buy", ref: 160_090, bufferPct: 1, upper: 177_540, tick: () => 10 }), 161_690);
  // 매도는 × 0.99, 올림
  assert.equal(limitPrice({ side: "sell", ref: 160_090, bufferPct: 1, lower: 144_090, tick: () => 10 }), 158_490);
  // 상한가를 넘으면 상한가로
  assert.equal(limitPrice({ side: "buy", ref: 20_000, bufferPct: 1, upper: 20_150, tick: stockTick }), 20_150);
  // ETF 2만원대: 20,195 × 1.01 = 20,396.95 → 50원 단위 내림 20,350
  assert.equal(limitPrice({ side: "buy", ref: 20_195, bufferPct: 1, tick: stockTick }), 20_350);
  assert.throws(() => limitPrice({ side: "buy", ref: 0, bufferPct: 1, tick: stockTick }));
  assert.equal(testBuyPrice(100_000, 70_000, stockTick), 95_000);
  assert.equal(testBuyPrice(100_000, 97_000, stockTick), 97_000);
});

test("설정·계좌번호·체결 상태", () => {
  assert.deepEqual(cleanSettings(null), { enabled: false, dry_run: true, buffer_pct: 1, max_order_krw: 3_000_000 });
  assert.deepEqual(cleanSettings({ enabled: true, dry_run: false, buffer_pct: 9, max_order_krw: "5,000,000" }),
                   { enabled: true, dry_run: false, buffer_pct: 1, max_order_krw: 5_000_000 });
  assert.deepEqual(splitKisAccount("12345678-22"), { cano: "12345678", prdt: "22" });
  assert.throws(() => splitKisAccount("1234"));
  assert.equal(settle(10, 10), "filled");
  assert.equal(settle(10, 3), "partial");
  assert.equal(settle(10, 0), "unfilled");
});

test("체결 내역에서 주문 찾기", () => {
  const rows = [
    { orderNo: "0000117057", symbol: "069500", side: "buy" as const, qty: 3, filled: 3, avg: 41_000, remaining: 0 },
    { orderNo: "0000117058", symbol: "360750", side: "sell" as const, qty: 2, filled: 0, avg: 0, remaining: 2 },
  ];
  assert.equal(findExec(rows, { orderNo: "117057", symbol: "069500", side: "buy", qty: 3 })?.avg, 41_000);
  assert.equal(findExec(rows, { orderNo: "999", symbol: "360750", side: "sell", qty: 2 })?.orderNo, "0000117058");
  assert.equal(findExec(rows, { orderNo: "999", symbol: "360750", side: "buy", qty: 2 }), undefined);
});

function memStore(): TokenStore & { issued: number; data: Map<string, { token: string; expires_at: string }> } {
  const data = new Map<string, { token: string; expires_at: string }>();
  return {
    issued: 0, data,
    async get(n) { return data.get(n) ?? null; },
    async set(n, token, exp) { this.issued++; data.set(n, { token, expires_at: exp.toISOString() }); },
    async drop(n) { data.delete(n); },
  };
}

type Call = { url: string; init: RequestInit };

function fakeFetch(route: (url: URL, body: any, headers: Record<string, string>) => unknown) {
  const calls: Call[] = [];
  const f = (async (input: string | URL, init: RequestInit = {}) => {
    calls.push({ url: String(input), init });
    const url = new URL(String(input));
    const body = init.body ? JSON.parse(String(init.body)) : null;
    const out = route(url, body, (init.headers ?? {}) as Record<string, string>);
    const [status, json] = Array.isArray(out) ? out : [200, out];
    return new Response(JSON.stringify(json), { status });
  }) as typeof fetch;
  return { f, calls };
}

test("한국투자증권: 시세 → 지정가 주문(KRX) → 체결 조회 → 취소", async () => {
  const store = memStore();
  const { f, calls } = fakeFetch((url, body, h) => {
    const p = url.pathname;
    if (p === "/oauth2/tokenP") return { access_token: "T1", expires_in: 86400 };
    assert.equal(h.authorization, "Bearer T1");
    if (p.endsWith("/inquire-price")) return { rt_cd: "0", output: { stck_prpr: "41000", stck_mxpr: "53300", stck_llam: "28700" } };
    if (p.endsWith("/inquire-asking-price-exp-ccn")) return { rt_cd: "0", output1: {}, output2: { antc_cnpr: "41100" } };
    if (p.endsWith("/inquire-psbl-order")) return { rt_cd: "0", output: { nrcvb_buy_qty: "12", ord_psbl_cash: "500000" } };
    if (p.endsWith("/order-cash")) {
      assert.equal(h.tr_id, "TTTC0012U");
      assert.deepEqual([body.CANO, body.ACNT_PRDT_CD, body.ORD_DVSN, body.ORD_QTY, body.ORD_UNPR, body.EXCG_ID_DVSN_CD],
                       ["12345678", "22", "00", "3", "41500", "KRX"]);
      return { rt_cd: "0", msg1: "주문 전송 완료", output: { KRX_FWDG_ORD_ORGNO: "06010", ODNO: "0000117057" } };
    }
    if (p.endsWith("/inquire-daily-ccld")) {
      assert.equal(url.searchParams.get("INQR_STRT_DT"), "20261215");
      return { rt_cd: "0", output1: [{ odno: "0000117057", pdno: "069500", sll_buy_dvsn_cd: "02", ord_qty: "3",
                                       tot_ccld_qty: "1", avg_prvs: "41120", rmn_qty: "2" }] };
    }
    if (p.endsWith("/order-rvsecncl")) {
      assert.deepEqual([body.ORGN_ODNO, body.KRX_FWDG_ORD_ORGNO, body.RVSE_CNCL_DVSN_CD, body.QTY_ALL_ORD_YN], ["0000117057", "06010", "02", "Y"]);
      return { rt_cd: "0", output: { ODNO: "0000117060" } };
    }
    return [404, {}];
  });
  const kis = new Kis("kis_pension", "AK", "AS", "12345678-22", store, f);
  kis.gapMs = 0;
  const q = await kis.quote("069500");
  assert.deepEqual(q, { ref: 41_100, current: 41_000, expected: 41_100, upper: 53_300, lower: 28_700 });
  const price = limitPrice({ side: "buy", ref: q.ref, bufferPct: 1, upper: q.upper, lower: q.lower, tick: kis.tick });
  assert.equal(price, 41_500); // 41,511 → 50원 단위 내림
  assert.equal(await kis.orderable("069500", "buy", price), 12);
  const placed = await kis.order("069500", "buy", 3, price);
  assert.deepEqual([placed.orderNo, placed.orgNo], ["0000117057", "06010"]);
  const ex = findExec(await kis.executions("20261215"), { orderNo: placed.orderNo, symbol: "069500", side: "buy", qty: 3 });
  assert.deepEqual([ex?.filled, ex?.avg, ex?.remaining], [1, 41_120, 2]);
  await kis.cancel({ orderNo: placed.orderNo, orgNo: placed.orgNo, symbol: "069500", qty: 2 });
  assert.equal(store.issued, 1); // 토큰은 한 번만 받는다
  assert.equal(calls.filter((c) => c.url.includes("/oauth2/")).length, 1);
});

test("한국투자증권: 오류 메시지를 그대로 보여 준다", async () => {
  const { f } = fakeFetch((url) => url.pathname === "/oauth2/tokenP"
    ? { access_token: "T", expires_in: 86400 }
    : { rt_cd: "1", msg_cd: "APBK0919", msg1: "장운영시간이 아닙니다." });
  const kis = new Kis("kis_isa", "AK", "AS", "1234567801", memStore(), f);
  kis.gapMs = 0;
  await assert.rejects(kis.order("069500", "buy", 1, 40_000), /장운영시간이 아닙니다\. \(APBK0919\)/);
});

test("한국투자증권: 초당 호출 초과(EGW00201)면 잠시 뒤 다시 시도한다", async () => {
  let n = 0;
  const { f } = fakeFetch((url) => {
    if (url.pathname === "/oauth2/tokenP") return { access_token: "T", expires_in: 86400 };
    n += 1;
    return n < 3 ? { rt_cd: "1", msg_cd: "EGW00201", msg1: "초당 거래건수를 초과하였습니다." }
                 : { rt_cd: "0", output: { stck_prpr: "100", stck_mxpr: "130", stck_llam: "70" } };
  });
  const kis = new Kis("kis_isa", "AK", "AS", "1234567801", memStore(), f);
  kis.gapMs = 1;
  const q = await kis.quote("069500");
  assert.equal(q.current, 100);
  assert.ok(n >= 3);
});

test("1회 최대 금액은 매수에만 적용", () => {
  assert.equal(overBuyLimit("buy", 3_000_001, 3_000_000), true);
  assert.equal(overBuyLimit("buy", 3_000_000, 3_000_000), false);
  assert.equal(overBuyLimit("sell", 19_509_300, 3_000_000), false); // 2026-12-28 ISA 매도가 막혔던 경우
});

test("NH 금현물: 토큰 재사용, 계좌 찾기, 주문·체결·취소", async () => {
  const store = memStore();
  const { f, calls } = fakeFetch((url, body) => {
    const p = url.pathname;
    if (p === "/oauth2/token") {
      assert.equal(url.searchParams.get("appsecretkey"), "NS");
      return { access_token: "N1", token_type: "Bearer", expires_in: 86400 };
    }
    if (p === "/n2/acctinfo") return { rsp_cd: "00000", Output_0: [{ acct_no: "99900000003", acct_type: "03" },
                                                                    { acct_no: "20700000001", acct_type: "01" }] };
    if (p.endsWith("/goldCurrent")) return { rsp_msg: "조회완료", Output_0: { stck_prpr: 160_050, antc_cnpr: 160_090,
                                                                                 stck_mxpr: 177_540, stck_llam: 145_260 } };
    if (p.endsWith("/goldOrderableQuantity")) {
      assert.deepEqual(body.Input_0, { act_no: "20700000001", sby_dit_cd: "2", orr_pr: 161_690, iem_cd: "M04020000" });
      return { Output_0: { orr_pbl_qty: 30, orr_pbl_amt: 4_900_000 } };
    }
    if (p.endsWith("/goldBuy")) {
      assert.deepEqual(body.Input_0, { act_no: "20700000001", iem_cd: "M04020000", orr_qty: 10, orr_pr: 161_690,
                                       orr_cnd_dit_cd: "00", ivs_uag_yn: "2" });
      return { rsp_msg: "매수주문이 완료되었습니다.", Output_0: { mkt_orr_no: 5512 } };
    }
    if (p.endsWith("/goldExecution")) return { rsp_msg: "조회완료", Output_0: [
      { itg_orr_no: 5512, iem_cd: "M04020000", sby_dit_cd_nm: "현금매수", orr_qty: 10, tot_cns_qty: 10,
        cns_avg_uit_pr: 160_120, ny_cns_qty: 0 }] };
    if (p.endsWith("/goldCancel")) return { rsp_msg: "주문가능수량이 없습니다." };
    return [404, {}];
  });
  const nh = new NhGold("nh_gold", "NK", "NS", "", store, f);
  const q = await nh.quote("M04020000");
  const price = limitPrice({ side: "buy", ref: q.ref, bufferPct: 1, upper: q.upper, lower: q.lower, tick: nh.tick });
  assert.equal(price, 161_690);
  assert.equal(await nh.orderable("M04020000", "buy", price), 30);
  const placed = await nh.order("M04020000", "buy", 10, price);
  assert.equal(placed.orderNo, "5512");
  const ex = findExec(await nh.executions("20261215"), { orderNo: "5512", symbol: "M04020000", side: "buy", qty: 10 });
  assert.deepEqual([ex?.side, ex?.filled, ex?.avg, ex?.remaining], ["buy", 10, 160_120, 0]);
  // 취소할 게 없으면 블록이 없어 오류 → 체결 확인 쪽에서 무시한다
  await assert.rejects(nh.cancel({ orderNo: "5512", symbol: "M04020000", qty: 0 }), /주문가능수량이 없습니다/);
  assert.equal(store.issued, 1); // NH는 토큰을 새로 받을 때마다 카톡 보안 알림 → 한 번만
  assert.equal(calls.filter((c) => c.url.includes("/oauth2/")).length, 1);

  // 다음 실행(새 객체)도 저장된 토큰을 그대로 쓴다
  const again = new NhGold("nh_gold", "NK", "NS", "20700000001", store, f);
  await again.quote("M04020000");
  assert.equal(store.issued, 1);
});

test("NH: HTTP 200이어도 블록이 없으면 실패로 본다", async () => {
  const { f } = fakeFetch((url) => url.pathname === "/oauth2/token"
    ? { access_token: "N", expires_in: 86400 }
    : { rsp_cd: "40310", rsp_msg: "주문가능시간이 아닙니다." });
  const nh = new NhGold("nh_gold", "NK", "NS", "20700000001", memStore(), f);
  await assert.rejects(nh.order("M04020000", "buy", 1, 150_000), /주문가능시간이 아닙니다\. \(40310\)/);
});
