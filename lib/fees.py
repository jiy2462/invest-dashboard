"""매매 수수료율(증권사별)과 ETF 연보수(종목별).

- 매매 수수료: 거래를 입력할 때 계좌의 증권사 요율로 수수료 금액을 자동 계산해 넣는다
  (알림에 실제 수수료가 적혀 있으면 그 값을 쓴다). 배당에는 붙이지 않는다.
- 연보수: ETF 시세(기준가)에 이미 매일 녹아 있는 비용이라 포트폴리오 손익에서 또 빼지 않는다.
  보유 현황에 '1년에 대략 얼마 나가는지' 보여 주고, 백테스트의 비용 가정에 쓴다.

매매 수수료는 증권사마다 '적용 시작일'과 매수·매도 요율을 따로 둘 수 있다(거래일에 맞는 줄을 쓴다).
기본값은 사용자가 알려 준 요율(2026-11-13, 메리츠는 2026-12-29)이고, 포트폴리오 → 설정에서 고치면
app_settings `cost_rates`에 저장된다.
"""
from __future__ import annotations

import math
from datetime import date

import pandas as pd

# app_settings: {"broker_rates": [{broker, from: "YYYY-MM-DD"|None, buy: %, sell: %}], "expense": {티커: %}}
# (예전 모양 {"brokers": {증권사: %}}도 읽는다: 매수·매도 같은 요율, 처음부터 적용)
SETTINGS_KEY = "cost_rates"

# 증권사별 매매 수수료율 (%, 거래금액 기준). from이 None이면 처음부터.
DEFAULT_BROKER_RATES: list[dict] = [
    {"broker": "한국투자증권", "from": None, "buy": 0.0146, "sell": 0.0146},   # 국내 ETF (TIGER 미국S&P500 등)
    # 메리츠증권 해외 ETF (QQQM, GLDM, SPYM, SGOV): 2026년까지 매수 0%, 매도는 미국 SEC 수수료 0.002%만.
    # 2027년부터 매수 0.01%, 매도 0.01% + SEC 0.002% = 0.012%.
    {"broker": "메리츠증권", "from": None, "buy": 0.0, "sell": 0.002},
    {"broker": "메리츠증권", "from": "2027-01-01", "buy": 0.01, "sell": 0.012},
    {"broker": "NH투자증권", "from": None, "buy": 0.22, "sell": 0.22},        # KRX 금현물
]
SCHEDULED = {"메리츠증권"}   # 예전 한 줄 요율을 저장해 둔 경우에도 기본 일정으로 바꿔 넣는 증권사
SIDE_LABEL = {"buy": "매수", "sell": "매도"}

# 종목별 ETF 연보수 (%, 1년)
DEFAULT_EXPENSE: dict[str, float] = {
    "360750.KS": 0.0939,   # TIGER 미국S&P500
    "357870.KS": 0.0543,   # TIGER CD금리투자KIS(합성)
    "379810.KS": 0.1447,   # KODEX 미국나스닥100 (매수 예정)
    "QQQM": 0.15,
    "SPYM": 0.02,
    "GLDM": 0.10,
    "SGOV": 0.09,
}


def _clean(d, upper: bool = False) -> dict[str, float]:
    out: dict[str, float] = {}
    for k, v in (d or {}).items():
        if k is None or (isinstance(k, float) and math.isnan(k)):
            continue
        try:
            x = float(v)
        except (TypeError, ValueError):
            continue
        k = str(k).strip()
        if k and math.isfinite(x) and x >= 0:
            out[k.upper() if upper else k] = x
    return out


def _day(v) -> str | None:
    """적용 시작일을 'YYYY-MM-DD'로. 비었거나 못 읽으면 None(처음부터)."""
    if v is None or (isinstance(v, float) and math.isnan(v)) or str(v).strip() in ("", "None", "NaT"):
        return None
    try:
        return pd.Timestamp(v).date().isoformat()
    except Exception:
        return None


def _pct(v) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) and x >= 0 else None


def clean_rows(rows) -> list[dict]:
    """요율 줄 목록을 정리한다: 증권사·요율이 빈 줄은 빼고, 매도 요율이 비면 매수 요율과 같게."""
    out: list[dict] = []
    for r in rows or []:
        b = r.get("broker")
        if b is None or (isinstance(b, float) and math.isnan(b)) or not str(b).strip():
            continue
        buy, sell = _pct(r.get("buy")), _pct(r.get("sell"))
        if buy is None and sell is None:
            continue
        out.append({"broker": str(b).strip(), "from": _day(r.get("from")),
                    "buy": buy if buy is not None else sell, "sell": sell if sell is not None else buy})
    return sorted(out, key=lambda r: (r["broker"], r["from"] or ""))


def merge(saved: dict | None) -> dict:
    """저장된 값이 있으면 그것을, 없으면 기본값을 쓴다. {"broker_rates": [...], "expense": {...}}"""
    saved = saved or {}
    if "broker_rates" in saved:
        rows = clean_rows(saved["broker_rates"])
    elif "brokers" in saved:   # 예전 모양: 증권사별 한 요율. 일정이 정해진 증권사는 기본 일정으로 바꾼다
        old = _clean(saved["brokers"])
        rows = [{"broker": b, "from": None, "buy": r, "sell": r} for b, r in old.items()
                if _norm(b) not in {_norm(x) for x in SCHEDULED}]
        rows = clean_rows(rows + [dict(r) for r in DEFAULT_BROKER_RATES if r["broker"] in SCHEDULED])
    else:
        rows = clean_rows([dict(r) for r in DEFAULT_BROKER_RATES])
    expense = _clean(saved["expense"], upper=True) if "expense" in saved else dict(DEFAULT_EXPENSE)
    return {"broker_rates": rows, "expense": expense}


def load() -> dict:
    from lib import portfolio as pf
    try:
        return merge(pf.get_setting(SETTINGS_KEY))
    except Exception:
        return merge(None)


def save(broker_rates: list[dict], expense: dict) -> None:
    from lib import portfolio as pf
    pf.set_setting(SETTINGS_KEY, {"broker_rates": clean_rows(broker_rates), "expense": _clean(expense, upper=True)})


# ── 매매 수수료 ─────────────────────────────────────────────

def _norm(s) -> str:
    return "".join(str(s or "").split()).upper()


def broker_rate(rates: dict, broker, side: str = "buy", on: date | None = None) -> float | None:
    """증권사의 매수/매도 수수료율(%). on(거래일)에 적용되는 줄 중 시작일이 가장 늦은 줄을 쓴다.

    on이 None이면 가장 나중에 시작하는 줄(앞으로 계속 쓸 요율)을 쓴다. 요율이 없으면 None.
    """
    b = _norm(broker)
    if not b:
        return None
    key = "sell" if side == "sell" else "buy"
    day = on.isoformat() if isinstance(on, date) else (_day(on) if on is not None else None)
    rows = [r for r in rates.get("broker_rates", []) if _norm(r["broker"]) == b
            and (day is None or (r["from"] or "") <= day)]
    if not rows:
        return None
    return float(max(rows, key=lambda r: r["from"] or "")[key])


def account_broker(account_id, accounts: pd.DataFrame) -> str | None:
    if account_id is None or accounts is None or accounts.empty:
        return None
    try:
        hit = accounts[accounts["id"] == account_id]
    except Exception:
        return None
    if hit.empty or pd.isna(hit["broker"].iloc[0]):
        return None
    return str(hit["broker"].iloc[0])


def rate_for_account(account_id, accounts: pd.DataFrame, rates: dict, side: str = "buy",
                     on: date | None = None) -> float | None:
    """계좌 증권사의 거래일·매수/매도별 수수료율(%). 계좌를 안 골랐거나 요율이 없는 증권사면 None."""
    return broker_rate(rates, account_broker(account_id, accounts), side, on)


def rates_text(rates: dict) -> str:
    """'메리츠증권 매수 0%·매도 0.002% → 2027-01-01부터 매수 0.01%·매도 0.012%, …' 한 줄 요약."""
    by: dict[str, list[dict]] = {}
    for r in rates.get("broker_rates", []):
        by.setdefault(r["broker"], []).append(r)
    parts = []
    for b, rows in by.items():
        segs = []
        for r in sorted(rows, key=lambda r: r["from"] or ""):
            rate = f"{r['buy']:g}%" if r["buy"] == r["sell"] else f"매수 {r['buy']:g}%·매도 {r['sell']:g}%"
            segs.append(f"{r['from']}부터 {rate}" if r["from"] else rate)
        parts.append(f"{b} " + " → ".join(segs))
    return ", ".join(parts)


def trade_fee(quantity: float, price: float, rate_pct: float | None, currency: str) -> float:
    """거래금액 × 요율. 원화는 원 미만을 버리고(증권사 관행), 외화는 센트 단위로 반올림한다."""
    if not rate_pct or quantity <= 0 or price <= 0:
        return 0.0
    raw = quantity * price * rate_pct / 100
    if currency == "KRW":
        return float(math.floor(raw + 1e-9))
    return round(raw + 1e-12, 2)


def fee_hint(rate_pct: float | None, fee: float, currency: str, side: str | None = None) -> str:
    """입력칸 아래 한 줄 설명."""
    if rate_pct is None:
        return "이 계좌 증권사의 수수료율이 없어 0으로 넣어요. ‘설정 → 수수료·연보수’에서 정할 수 있어요."
    amt = f"₩{fee:,.0f}" if currency == "KRW" else f"{fee:,.2f} {currency}"
    what = f"{SIDE_LABEL[side]} " if side in SIDE_LABEL else ""
    return f"수수료를 비워 두면 거래일 기준 {what}요율 {rate_pct:g}%로 계산한 {amt}을 넣어요."


# ── 연보수 ─────────────────────────────────────────────────

def expense_of(symbol: str, rates: dict) -> float | None:
    return rates.get("expense", {}).get(str(symbol).upper())


def yearly_cost(held: pd.DataFrame, rates: dict) -> tuple[pd.Series, float, float]:
    """보유 종목(symbol, value_krw)별 연보수율, 1년 예상 비용(원), 연보수가 있는 종목의 평가금액 합.

    연보수는 ETF 기준가에 매일 조금씩 녹아 있어 수익률에 이미 반영돼 있다. 여기 금액은 '참고용'이다.
    """
    if held is None or held.empty:
        return pd.Series(dtype=float), 0.0, 0.0
    er = held["symbol"].map(lambda s: expense_of(s, rates))
    has = er.notna()
    cost = float((held.loc[has, "value_krw"] * er[has] / 100).sum())
    return er, cost, float(held.loc[has, "value_krw"].sum())
