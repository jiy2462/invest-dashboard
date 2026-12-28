"""자동매매(예약 주문): 예약 저장·검사, 설정, 서버 함수(auto-trade) 호출.

실제 주문은 Supabase Edge Function `auto-trade`가 평일 정해진 시각에 낸다
(supabase/functions/auto-trade, 예약 실행은 supabase/009_auto_trade_cron.sql).
이 모듈은 화면이 쓰는 DB 읽기·쓰기와 검사 규칙만 담는다.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from lib.db import get_client, secret

KST = ZoneInfo("Asia/Seoul")
SETTINGS_KEY = "auto_trade"
DEFAULTS = {"enabled": False, "dry_run": True, "buffer_pct": 1.0, "max_order_krw": 3_000_000}

ACCOUNTS = {
    "kis_isa": {"label": "한투 ISA", "unit": "주"},
    "kis_pension": {"label": "한투 연금저축", "unit": "주"},
    "nh_gold": {"label": "NH 금현물", "unit": "g"},
}
GOLD_SYMBOL, GOLD_NAME = "M04020000", "KRX 금현물"

SESSIONS = {"close": "종가 (15:20~15:30)", "open": "시가 (08:30~09:00)"}
# 서버가 주문을 내는 시각 (예약 실행 시각)
RUN_AT = {"open": time(8, 40), "close": time(15, 21)}

STATUS = {
    "pending": ("대기", "#8E8E93"),
    "ordered": ("주문 접수", "#FF9500"),
    "filled": ("체결", "#34C759"),
    "partial": ("일부 체결", "#F5B400"),
    "unfilled": ("미체결 취소", "#8E8E93"),
    "failed": ("실패", "#FF3B30"),
    "canceled": ("예약 취소", "#8E8E93"),
    "skipped": ("건너뜀", "#8E8E93"),
    "simulated": ("모의 실행", "#5856D6"),
    "test": ("시험 주문", "#5AC8FA"),
}


def now_kst() -> datetime:
    return datetime.now(KST)


# ── 설정 ──────────────────────────────────────────────────
def clean(value) -> dict:
    v = value if isinstance(value, dict) else {}
    out = dict(DEFAULTS)
    out["enabled"] = v.get("enabled") is True
    out["dry_run"] = DEFAULTS["dry_run"] if "dry_run" not in v else v.get("dry_run") is True
    try:
        b = float(v.get("buffer_pct", DEFAULTS["buffer_pct"]))
        out["buffer_pct"] = b if 0 < b <= 5 else DEFAULTS["buffer_pct"]
    except (TypeError, ValueError):
        pass
    try:
        m = float(v.get("max_order_krw", DEFAULTS["max_order_krw"]))
        out["max_order_krw"] = m if m > 0 else DEFAULTS["max_order_krw"]
    except (TypeError, ValueError):
        pass
    return out


def load_settings() -> dict:
    rows = get_client().table("app_settings").select("*").eq("key", SETTINGS_KEY).execute().data or []
    return clean(rows[0]["value"] if rows else None)


def save_settings(cfg: dict) -> dict:
    cfg = clean(cfg)
    get_client().table("app_settings").upsert({"key": SETTINGS_KEY, "value": cfg}, on_conflict="key").execute()
    return cfg


def mode_label(cfg: dict) -> str:
    if not cfg["enabled"]:
        return "꺼짐"
    return "모의 실행" if cfg["dry_run"] else "실제 주문"


# ── 예약 ──────────────────────────────────────────────────
def code_of(symbol: str) -> str:
    """'360750.KS' → '360750'. 금현물은 그대로."""
    s = (symbol or "").strip().upper()
    if s.startswith("M0"):
        return s
    return s.split(".")[0]


def is_weekday(d: date) -> bool:
    return d.weekday() < 5


def default_date(now: datetime | None = None) -> date:
    """오늘 종가 주문이 아직 가능하면 오늘, 아니면 다음 평일."""
    now = now or now_kst()
    d = now.date()
    if is_weekday(d) and now.time() < RUN_AT["close"]:
        return d
    d += timedelta(days=1)
    while not is_weekday(d):
        d += timedelta(days=1)
    return d


def validate(trade_date: date, account: str, symbol: str, side: str, qty: float, session: str,
             now: datetime | None = None) -> str | None:
    """예약할 수 없으면 이유를, 괜찮으면 None."""
    now = now or now_kst()
    if account not in ACCOUNTS:
        return "계좌를 골라 주세요."
    if side not in ("buy", "sell"):
        return "매수·매도를 골라 주세요."
    if session not in SESSIONS:
        return "주문 시점을 골라 주세요."
    code = code_of(symbol)
    if account == "nh_gold":
        if code != GOLD_SYMBOL:
            return "금현물 계좌는 KRX 금현물(M04020000)만 주문할 수 있어요."
    elif not (len(code) == 6 and code.isalnum()):
        return "종목코드 6자리를 찾지 못했어요. 종목을 다시 골라 주세요."
    if not qty or qty <= 0 or float(qty) != int(qty):
        return "수량은 1 이상의 정수로 넣어 주세요."
    if not is_weekday(trade_date):
        return "주말에는 주문할 수 없어요."
    if trade_date < now.date():
        return "지난 날짜예요."
    if trade_date == now.date() and now.time() >= RUN_AT[session]:
        at = RUN_AT[session].strftime("%H:%M")
        return f"오늘 {SESSIONS[session].split(' ')[0]} 주문 시각({at})이 지났어요. 다음 거래일로 예약해 주세요."
    return None


def estimate_price(account: str, symbol: str) -> float | None:
    """예약할 때 금액을 미리 가늠할 시세(네이버). 못 받으면 None — 그때는 검사를 건너뛴다."""
    try:
        if account == "nh_gold":
            from lib import market
            return market.auto_price("MANUAL:KRX 금현물")
        from lib import live_quote
        return float(live_quote.fetch_naver(f"{code_of(symbol)}.KS").price)
    except Exception:
        return None


def over_limit(cfg: dict, side: str, qty: float, price: float | None) -> str | None:
    """매수 예약이 1회 최대 매수금액을 넘을 것 같으면 이유를. 매도는 보유 수량까지만 나가므로 한도를 두지 않는다."""
    if side != "buy" or not price or price <= 0:
        return None
    est = float(price) * float(qty) * (1 + float(cfg.get("buffer_pct", DEFAULTS["buffer_pct"])) / 100)
    limit = float(cfg.get("max_order_krw", DEFAULTS["max_order_krw"]))
    if est > limit:
        return (f"주문금액이 약 {est:,.0f}원(지정가 여유 포함)으로 1회 최대 매수금액 {limit:,.0f}원을 넘어서 "
                f"그대로 두면 주문이 나가지 않아요. 아래 '설정 · 연결 시험'에서 한도를 올리거나 수량을 줄여 주세요.")
    return None


def add_order(trade_date: date, account: str, symbol: str, name: str, side: str, qty: float, session: str,
              memo: str = "") -> dict:
    row = {"trade_date": trade_date.isoformat(), "account": account, "symbol": code_of(symbol),
           "name": name or None, "side": side, "qty": int(qty), "session": session, "status": "pending",
           "memo": memo.strip() or None}
    return get_client().table("auto_orders").insert(row).execute().data[0]


def cancel_order(order_id: int) -> None:
    """대기 중인 예약만 취소한다(이미 주문된 것은 증권사 앱에서)."""
    get_client().table("auto_orders").update({"status": "canceled", "message": "예약을 취소했어요"}) \
        .eq("id", order_id).eq("status", "pending").execute()


COLUMNS = ["id", "created_at", "trade_date", "account", "symbol", "name", "side", "qty", "session", "status",
           "ref_price", "order_price", "order_no", "filled_qty", "avg_price", "message", "memo"]


def load_orders(limit: int = 300) -> pd.DataFrame:
    rows = get_client().table("auto_orders").select("*").order("trade_date", desc=True) \
        .order("id", desc=True).limit(limit).execute().data or []
    df = pd.DataFrame(rows)
    for c in COLUMNS:
        if c not in df.columns:
            df[c] = None
    if not df.empty:
        df["trade_date"] = pd.to_datetime(df["trade_date"]).dt.date
    return df


def next_run(df: pd.DataFrame, now: datetime | None = None) -> str:
    """대기 중인 예약 가운데 가장 먼저 실행될 때 (예: '오늘 15:21 · 2건')."""
    now = now or now_kst()
    if df.empty:
        return "예약 없음"
    pend = df[df["status"] == "pending"]
    if pend.empty:
        return "예약 없음"
    when = sorted((datetime.combine(r.trade_date, RUN_AT[r.session], KST), r.session) for r in pend.itertuples())
    first, _ = when[0]
    n = sum(1 for w, _ in when if w == first)
    if first.date() == now.date():
        day = "오늘"
    elif first.date() == now.date() + timedelta(days=1):
        day = "내일"
    else:
        day = f"{first.month}/{first.day}"
    return f"{day} {first:%H:%M} · {n}건"


def holding_options() -> list[dict]:
    """포트폴리오에 있는 국내 종목(.KS/.KQ) — 종목 고르기 첫 화면용."""
    rows = get_client().table("assets").select("*").execute().data or []
    out = [{"symbol": r["symbol"], "name": r.get("name") or r["symbol"]} for r in rows
           if str(r.get("symbol", "")).endswith((".KS", ".KQ"))]
    return sorted(out, key=lambda r: r["name"])


# ── 서버 함수 호출 (연결 시험·시험 주문) ─────────────────────
class FunctionError(Exception):
    pass


def call_function(job: str, payload: dict | None = None, timeout: float = 60) -> dict:
    base, token = secret("SUPABASE_URL").rstrip("/"), secret("AUTO_TRADE_TOKEN")
    if not base or not token:
        raise FunctionError("Streamlit Secrets에 AUTO_TRADE_TOKEN이 없어요. 설정 안내를 따라 넣어 주세요.")
    try:
        r = requests.post(f"{base}/functions/v1/auto-trade?job={job}", json=payload or {},
                          headers={"x-cron-token": token}, timeout=timeout)
    except requests.RequestException as e:
        raise FunctionError(f"서버 함수에 연결하지 못했어요: {e}") from e
    try:
        data = r.json()
    except ValueError:
        data = {}
    if r.status_code == 404:
        raise FunctionError("서버 함수 auto-trade가 아직 배포되지 않았어요.")
    if r.status_code >= 400:
        raise FunctionError(data.get("error") or f"서버 함수 오류 {r.status_code}")
    return data
