"""자동매매 탭: 예약 검사 규칙과 화면 (네트워크 불필요). 서버 함수(TypeScript)는 Node로 시험한다."""
import os
import shutil
import subprocess
from datetime import date, datetime

import pytest

from lib import auto_trade as at
from tests import fakes
from tests.test_pages import run

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TUE_10 = datetime(2026, 12, 15, 10, 0, tzinfo=at.KST)   # 화요일 10:00
TUE_1530 = datetime(2026, 12, 15, 15, 30, tzinfo=at.KST)
FRI_16 = datetime(2026, 12, 18, 16, 0, tzinfo=at.KST)


def test_default_date():
    assert at.default_date(TUE_10) == date(2026, 12, 15)
    assert at.default_date(TUE_1530) == date(2026, 12, 16)
    assert at.default_date(FRI_16) == date(2026, 12, 21)  # 금요일 장 뒤 → 다음 월요일


@pytest.mark.parametrize("args, now, err", [
    ((date(2026, 12, 15), "kis_isa", "360750.KS", "buy", 3, "close"), TUE_10, None),
    ((date(2026, 12, 15), "nh_gold", "M04020000", "sell", 10, "close"), TUE_10, None),
    ((date(2026, 12, 15), "kis_isa", "360750.KS", "buy", 3, "close"), TUE_1530, "주문 시각(15:21)이 지났어요"),
    ((date(2026, 12, 15), "kis_isa", "360750.KS", "buy", 3, "open"), TUE_10, "주문 시각(08:40)이 지났어요"),
    ((date(2026, 12, 19), "kis_isa", "360750.KS", "buy", 3, "close"), TUE_10, "주말"),
    ((date(2026, 12, 14), "kis_isa", "360750.KS", "buy", 3, "close"), TUE_10, "지난 날짜"),
    ((date(2026, 12, 16), "nh_gold", "360750.KS", "buy", 3, "close"), TUE_10, "금현물 계좌는"),
    ((date(2026, 12, 16), "kis_pension", "", "buy", 3, "close"), TUE_10, "종목코드 6자리"),
    ((date(2026, 12, 16), "kis_pension", "069500", "buy", 1.5, "close"), TUE_10, "정수"),
])
def test_validate(args, now, err):
    got = at.validate(*args, now=now)
    assert (got is None) if err is None else (err in got)


def test_settings_and_next_run():
    fakes.install()
    assert at.load_settings() == at.DEFAULTS  # 처음엔 꺼짐 + 모의 실행
    assert at.mode_label(at.load_settings()) == "꺼짐"
    at.save_settings({"enabled": True, "dry_run": False, "buffer_pct": 9, "max_order_krw": 2_000_000})
    cfg = at.load_settings()
    assert (cfg["enabled"], cfg["dry_run"], cfg["buffer_pct"], cfg["max_order_krw"]) == (True, False, 1.0, 2_000_000)
    assert at.mode_label(cfg) == "실제 주문"

    assert at.next_run(at.load_orders(), TUE_10) == "예약 없음"
    at.add_order(date(2026, 12, 16), "kis_isa", "360750.KS", "TIGER 미국S&P500", "buy", 2, "close")
    at.add_order(date(2026, 12, 16), "nh_gold", "M04020000", "KRX 금현물", "buy", 10, "close")
    at.add_order(date(2026, 12, 17), "kis_pension", "069500", "KODEX 200", "sell", 1, "open")
    df = at.load_orders()
    assert list(df["symbol"]) == ["360750", "M04020000", "069500"]
    assert at.next_run(df, TUE_10) == "내일 15:21 · 2건"
    at.cancel_order(int(df["id"].iloc[0]))
    df = at.load_orders()
    assert df["status"].tolist() == ["canceled", "pending", "pending"]
    assert at.next_run(df, TUE_10) == "내일 15:21 · 1건"


def test_over_limit_buy_only():
    cfg = {"buffer_pct": 1.0, "max_order_krw": 3_000_000}
    assert at.over_limit(cfg, "buy", 100, 24_000) is None                      # 약 242만 원
    assert "1회 최대 매수금액" in at.over_limit(cfg, "buy", 200, 24_000)       # 약 485만 원
    assert at.over_limit(cfg, "sell", 818, 24_575) is None                     # 매도는 한도 없음
    assert at.over_limit(cfg, "buy", 200, None) is None                        # 시세를 못 받으면 건너뜀


def test_page_add_and_cancel(monkeypatch):
    monkeypatch.setattr(at, "now_kst", lambda: TUE_10)
    monkeypatch.setattr(at, "estimate_price", lambda account, symbol: 24_000.0)
    page = run("auto_trade")
    assert not page.exception
    assert "꺼짐" in " ".join(m.value for m in page.markdown)
    fakes.TABLES["assets"].append({"symbol": "360750.KS", "name": "TIGER 미국S&P500", "currency": "KRW"})
    page.run()
    assert page.selectbox(key="at-pick").options == ["TIGER 미국S&P500 · 360750"]
    page.number_input(key="at-qty").set_value(3)
    page.button(key="at-add").click().run()
    assert not page.exception
    rows = fakes.TABLES["auto_orders"]
    assert len(rows) == 1 and rows[0]["symbol"] == "360750" and rows[0]["qty"] == 3 and rows[0]["trade_date"] == "2026-12-15"
    assert rows[0]["session"] == "close" and rows[0]["side"] == "buy" and rows[0]["status"] == "pending"
    assert "오늘 15:21" in " ".join(m.value for m in page.markdown)

    # 금현물: 종목은 고정, 단위는 g
    page.selectbox(key="at-account").set_value("nh_gold").run()
    assert page.number_input(key="at-qty").label == "수량 (g)"
    page.number_input(key="at-qty").set_value(10)
    page.segmented_control(key="at-side").set_value("sell")
    page.button(key="at-add").click().run()
    assert fakes.TABLES["auto_orders"][1]["symbol"] == "M04020000"
    assert fakes.TABLES["auto_orders"][1]["side"] == "sell"

    # 예약 취소 → 기록 표로
    page.button(key=f"at-cancel-{rows[0]['id']}").click().run()
    assert fakes.TABLES["auto_orders"][0]["status"] == "canceled"
    assert len(page.dataframe) == 1


def test_page_blocks_big_buy_and_shows_missed(monkeypatch):
    monkeypatch.setattr(at, "now_kst", lambda: TUE_10)
    monkeypatch.setattr(at, "estimate_price", lambda account, symbol: 24_000.0)
    fakes.TABLES["assets"].append({"symbol": "360750.KS", "name": "TIGER 미국S&P500", "currency": "KRW"})
    fakes.TABLES["auto_orders"].append({
        "id": 1, "trade_date": "2026-12-15", "account": "kis_isa", "symbol": "357870", "name": "TIGER CD금리투자KIS(합성)",
        "side": "sell", "qty": 234, "session": "close", "status": "failed", "memo": None,
        "message": "주문금액 13,267,800원이 1회 최대 금액(3,000,000원)을 넘어요"})
    page = run("auto_trade")
    assert not page.exception
    assert any("오늘 예약 1건이 주문되지 않았어요" in e.value and "TIGER CD금리" in e.value for e in page.error)
    page.number_input(key="at-qty").set_value(200)
    page.button(key="at-add").click().run()
    assert len(fakes.TABLES["auto_orders"]) == 1                               # 큰 매수는 예약 안 됨
    assert any("1회 최대 매수금액" in w.value for w in page.warning)
    page.segmented_control(key="at-side").set_value("sell")
    page.button(key="at-add").click().run()
    assert len(fakes.TABLES["auto_orders"]) == 2                               # 같은 수량 매도는 예약됨


def test_page_rejects_past_close(monkeypatch):
    monkeypatch.setattr(at, "now_kst", lambda: TUE_1530)
    page = run("auto_trade")
    page.selectbox(key="at-account").set_value("nh_gold").run()
    assert page.date_input(key="at-date").value == date(2026, 12, 16)  # 장 뒤에는 다음 거래일이 기본
    page.date_input(key="at-date").set_value(date(2026, 12, 15)).run()
    page.button(key="at-add").click().run()
    assert not fakes.TABLES["auto_orders"]
    assert any("15:21" in w.value for w in page.warning)
    page.date_input(key="at-date").set_value(date(2026, 12, 16)).run()
    page.button(key="at-add").click().run()
    assert len(fakes.TABLES["auto_orders"]) == 1 and fakes.TABLES["auto_orders"][0]["trade_date"] == "2026-12-16"


def test_settings_form_and_ping_without_secret(monkeypatch):
    monkeypatch.setattr(at, "now_kst", lambda: TUE_10)
    page = run("auto_trade")
    page.toggle(key="at-enabled").set_value(True)
    [b for b in page.button if b.label == "설정 저장"][0].click().run()
    assert at.load_settings()["enabled"] is True
    assert "모의 실행" in " ".join(m.value for m in page.markdown)
    page.button(key="at-ping").click().run()
    assert any("AUTO_TRADE_TOKEN" in e.value for e in page.error)


@pytest.mark.skipif(not shutil.which("node"), reason="node가 없으면 서버 함수 시험은 건너뜀")
def test_server_function_typescript():
    out = subprocess.run(["node", "--experimental-strip-types", "--no-warnings", "--test",
                          os.path.join(ROOT, "tests", "ts", "auto_trade.test.ts")],
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stdout[-3000:] + out.stderr[-2000:]
