"""임시: 백테스트 직접 입력 티커가 실제 야후 데이터로 인식되는지 확인 (병합 전 삭제)."""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lib import backtest as bt  # noqa: E402

for q in ["VT", "vt", "SPY", "005930", "삼성전자", "360750", "AAPL", "NOPE123"]:
    r = bt.resolve_ticker(q)
    print(f"{q!r:12} -> key={r.key} first={r.first} err={r.error}")

hist = bt.fetch_history(bt.needed_tickers({"T:VT", "US_STOCK"}))
run = bt.run_backtest([bt.Portfolio("VT 100", {"T:VT": 100}), bt.Portfolio("SPY 50 VT 50", {"US_STOCK": 50, "T:VT": 50})],
                      date(2010, 1, 1), date(2026, 12, 1), 10_000_000, 0, "yearly", "KRW", hist)
for res in run.results:
    print(res.name, "CAGR", round(res.stats["cagr"] * 100, 2), "MDD", round(res.stats["mdd"] * 100, 1),
          "start", res.sim.index[0].date())
print(run.sources.to_string())
print(run.notes)
