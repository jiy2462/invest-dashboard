// 알림 거르기 규칙. 실행: node --test tests/ts/trade_inbox.test.ts
import assert from "node:assert/strict";
import { test } from "node:test";
import { accountNo, judge, skipReason } from "../../supabase/functions/trade-inbox/filter.ts";

const fill = (no: string) =>
  `한국투자증권\n[한국투자증권 체결안내]14:06\n*계좌번호:${no}\n*매매구분:현금매수체결\n*종목명:TIGER 미국S&P500(360750)\n*체결수량:4주`;
const SKIP = { "11****22-01": "가족 계좌" };

test("거르기로 한 계좌의 체결 알림만 거른다", () => {
  assert.equal(judge("kis", "", fill("11****22-01")).action, "keep");
  assert.equal(skipReason(fill("11****22-01"), SKIP), "거르기로 한 계좌: 가족 계좌");
  assert.equal(skipReason(fill("11****22-22"), SKIP), "");
  assert.equal(skipReason("*계좌번호:11****22-012", SKIP), "");
});

test("설정이 없거나 계좌번호가 없으면 거르지 않는다", () => {
  assert.equal(skipReason(fill("11****22-01"), undefined), "");
  assert.equal(skipReason(fill("11****22-01"), null), "");
  assert.equal(skipReason("BTC 매수 체결", SKIP), "");
  assert.equal(skipReason("계좌번호 constructor", SKIP), "");
});

test("증권사마다 다른 계좌번호 표기를 읽는다", () => {
  assert.equal(accountNo("계좌번호 : 3030**00-01\n종목명"), "3030**00-01");
  assert.equal(accountNo("* 계좌번호 : 11****22-01 * 입금액"), "11****22-01");
});
