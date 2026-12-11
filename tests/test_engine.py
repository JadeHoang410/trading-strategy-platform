"""Engine tests on made-up prices, where the right answer is known in advance."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from backtest import Costs, check_expr, run  # noqa: E402
from features import add_features  # noqa: E402

DATES = pd.bdate_range("2024-01-01", periods=30)


def make(closes, opens=None, lows=None, highs=None, ticker="AAA"):
    closes = np.asarray(closes, float)
    opens = closes if opens is None else np.asarray(opens, float)
    return pd.DataFrame({"date": DATES[:len(closes)], "ticker": ticker, "open": opens, "close": closes,
                         "high": closes * 1.01 if highs is None else highs, "low": closes * 0.99 if lows is None else lows,
                         "volume": 1e6})


STRAT = {"filters": ["ret_1d <= -0.10"], "exit": {"hold_days": 3}, "sizing": {"per_position": 0.5, "max_positions": 2},
         "costs": {"commission_per_share": 0, "min_commission": 0, "slippage_bps": 0}, "capital": 10_000}


def closes_with_drop():
    c = [100.0] * 30
    c[10] = 85.0                         # -15% on day 10: signal at its close
    for i in range(11, 30):
        c[i] = 90.0
    return c


def test_buys_at_next_open_not_signal_close():
    px = make(closes_with_drop(), opens=[x + 1 for x in closes_with_drop()])
    trades, _ = run(add_features(px), STRAT, DATES[0], DATES[-1])
    t = trades.iloc[0]
    assert t.signal_date == DATES[10]
    assert t.entry_date == DATES[11]                  # next day
    assert t.entry_price == pytest.approx(91.0)       # next day's open, not the signal-day close of 85


def test_exits_after_hold_days_at_close():
    trades, _ = run(add_features(make(closes_with_drop())), STRAT, DATES[0], DATES[-1])
    t = trades.iloc[0]
    assert t.exit_date == DATES[13] and t.exit_reason == "time"   # entry day 11 = day 1, exit at close of day 3


def test_stop_loss_uses_stop_price_or_worse_open():
    c = closes_with_drop()
    lows = np.array(c) * 0.99
    lows[12] = 70.0                                   # intraday crash on day 12
    s = {**STRAT, "exit": {"hold_days": 10, "stop_loss": -0.10}}
    trades, _ = run(add_features(make(c, lows=lows)), s, DATES[0], DATES[-1])
    t = trades.iloc[0]
    assert t.exit_reason == "stop loss" and t.exit_date == DATES[12]
    assert t.exit_price == pytest.approx(90.0 * 0.9)


def test_costs_reduce_returns():
    free, _ = run(add_features(make(closes_with_drop())), STRAT, DATES[0], DATES[-1])
    paid_s = {**STRAT, "costs": {"commission_per_share": 0.005, "min_commission": 1, "slippage_bps": 25}}
    paid, _ = run(add_features(make(closes_with_drop())), paid_s, DATES[0], DATES[-1])
    assert paid.net_return.iloc[0] < free.net_return.iloc[0]
    assert free.net_return.iloc[0] == pytest.approx(0.0)


def test_ibkr_commission_min_and_cap():
    c = Costs(commission_per_share=0.005, min_commission=1.0, max_commission_pct=0.01)
    assert c.commission(10, 50) == 1.0                # minimum $1
    assert c.commission(1000, 50) == 5.0              # $0.005 a share
    assert c.commission(1000, 0.2) == pytest.approx(2.0)  # capped at 1% of trade value


def test_max_positions_respected():
    px = pd.concat([make(closes_with_drop(), ticker=t) for t in "ABCDE"])
    trades, _ = run(add_features(px), {**STRAT, "sizing": {"per_position": 0.1, "max_positions": 2}}, DATES[0], DATES[-1])
    assert len(trades) == 2


def test_features_use_past_data_only():
    c = list(range(100, 130))
    f = add_features(make(c))
    # changing a future price must not change today's features
    c2 = c.copy(); c2[20] = 999
    f2 = add_features(make(c2))
    cols = ["ret_1d", "ret_5d", "sma_20", "rsi_14", "drawdown_from_high", "dollar_volume_20d"]
    pd.testing.assert_frame_equal(f.loc[:19, cols], f2.loc[:19, cols])


@pytest.mark.parametrize("bad", ["__import__('os').system('ls')", "close.apply(print)", "nonexistent > 1", "open; import os"])
def test_unsafe_or_unknown_formulas_rejected(bad):
    with pytest.raises(ValueError):
        check_expr(bad, ["close", "open"])


def test_scientific_notation_allowed():
    assert check_expr("dollar_volume_20d >= 2e6", ["dollar_volume_20d"])


def test_exit_at_next_open_matches_live_timing():
    c = closes_with_drop()
    opens = [x + 0.5 for x in c]
    s = {**STRAT, "exit": {"hold_days": 3, "at": "next_open"}}
    trades, _ = run(add_features(make(c, opens=opens)), s, DATES[0], DATES[-1])
    t = trades.iloc[0]
    assert t.exit_date == DATES[14] and t.exit_price == pytest.approx(90.5)   # open of the day after day 3
