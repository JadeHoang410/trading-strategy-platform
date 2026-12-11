"""Daily trading run against a pretend broker: signal -> buy -> fill -> hold -> sell, plus the safety stops."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "src" / "live"))
import risk  # noqa: E402
from brokers import FakeBroker  # noqa: E402
from features import add_features  # noqa: E402
from trader import ledger, run_once  # noqa: E402

DATES = pd.bdate_range("2026-03-02", periods=20)
STRAT = {"name": "t", "universe": "ipo", "filters": ["ret_1d <= -0.10"], "rank_by": "ret_1d",
         "exit": {"hold_days": 3, "at": "next_open"}, "sizing": {"per_position": 0.1, "max_positions": 5}}


def feats():
    c = np.full(len(DATES), 50.0)
    c[5] = 42.0                     # -16% on day 5
    c[6:] = 44.0
    px = pd.DataFrame({"date": DATES, "ticker": "IPOX", "open": c + 0.5, "high": c * 1.01, "low": c * 0.99,
                       "close": c, "volume": 1e6})
    return add_features(px)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(risk, "KILL_SWITCH", tmp_path / "KILL_SWITCH")
    sf = tmp_path / "s.yaml"
    sf.write_text(yaml.safe_dump(STRAT))
    cfg = {"mode": "paper", "ledger": str(tmp_path / "ledger.db"), "strategies": [{"file": str(sf), "allocation": 1.0}],
           "risk": {"max_daily_loss_pct": 0.03}}
    return cfg, FakeBroker(100_000), feats()


def day(cfg, broker, f, i, submit=True):
    upto = f[f.date <= DATES[i]]
    return run_once(cfg, broker, submit=submit, today=DATES[i], feats_override=(upto, list(DATES[:i + 1])))


def test_full_cycle_buy_hold_sell(setup):
    cfg, broker, f = setup
    s = day(cfg, broker, f, 5)                                  # signal day
    assert [b["ticker"] for b in s["buys"]] == ["IPOX"] and s["buys"][0]["shares"] == int(10_000 // 42)
    broker.fill_at_open({"IPOX": 44.5})                         # fills at day 6 open
    for i in (6, 7):
        assert day(cfg, broker, f, i)["exits"] == []            # held days 1-2
    assert [e["ticker"] for e in day(cfg, broker, f, 8)["exits"]] == ["IPOX"]   # day 3 done -> sell next open
    broker.fill_at_open({"IPOX": 44.5})
    day(cfg, broker, f, 9)
    lot = pd.read_sql("select * from lots", ledger(Path(cfg["ledger"]))).iloc[0]
    assert lot.status == "closed" and lot.entry_date == str(DATES[6].date()) and lot.exit_date == str(DATES[9].date())


def test_dry_run_sends_nothing(setup):
    cfg, broker, f = setup
    s = day(cfg, broker, f, 5, submit=False)
    assert s["buys"] and broker.orders == []


def test_kill_switch_blocks_everything(setup):
    cfg, broker, f = setup
    risk.trip_kill_switch("test")
    assert day(cfg, broker, f, 5)["status"].startswith("stopped") and broker.orders == []


def test_daily_loss_trips_kill_switch(setup):
    cfg, broker, f = setup
    day(cfg, broker, f, 4)                                      # records account value 100,000
    broker.cash = 95_000                                        # -5% overnight
    assert day(cfg, broker, f, 5)["status"] == "stopped: daily loss limit"
    assert risk.kill_switch_on() and broker.orders == []


def test_risk_limits_reject_oversized_and_held():
    lim = risk.RiskLimits(max_order_value=5_000)
    ok, rej = risk.approve_buys(lim, [{"ticker": "A", "shares": 200, "ref_price": 50},
                                      {"ticker": "B", "shares": 10, "ref_price": 50},
                                      {"ticker": "C", "shares": 100, "ref_price": 2}], 100_000, 0, {"B"})
    assert ok == [] and [r["reason"][:5] for r in rej] == ["order", "alrea", "price"]


def test_live_requires_next_open_exits(setup, tmp_path):
    cfg, broker, f = setup
    sf = tmp_path / "close.yaml"
    sf.write_text(yaml.safe_dump({**STRAT, "exit": {"hold_days": 3}}))
    cfg["strategies"] = [{"file": str(sf)}]
    with pytest.raises(ValueError, match="next_open"):
        day(cfg, broker, f, 5)


def test_stale_data_sends_no_orders(setup):
    cfg, broker, f = setup
    with pytest.raises(RuntimeError, match="stale"):
        run_once(cfg, broker, submit=True, today=DATES[5] + pd.Timedelta(days=10),
                 feats_override=(f[f.date <= DATES[5]], list(DATES[:6])))
    assert broker.orders == []


class StopAfterFillBroker(FakeBroker):
    """Like Trading 212: stop-losses can only be placed once the shares are held."""
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.stops = []

    def place_stop(self, ticker, shares, stop_price):
        assert self.positions().get(ticker, {}).get("shares", 0) >= shares, "no shares yet"
        self.stops.append((ticker, shares, stop_price))
        return 99


def test_stop_placed_on_run_after_fill(setup, tmp_path):
    cfg, _, f = setup
    sf = tmp_path / "stop.yaml"
    sf.write_text(yaml.safe_dump({**STRAT, "exit": {"hold_days": 3, "at": "next_open", "stop_loss": -0.15}}))
    cfg["strategies"] = [{"file": str(sf)}]
    b = StopAfterFillBroker(100_000)
    day(cfg, b, f, 5)
    assert b.stops == []                                  # not yet: buy still queued
    b.fill_at_open({"IPOX": 44.5})
    day(cfg, b, f, 6)
    assert b.stops and b.stops[0][0] == "IPOX" and b.stops[0][2] == pytest.approx(42 * 0.85)


def test_broker_error_logged_not_fatal(setup):
    cfg, _, f = setup

    class Failing(FakeBroker):
        def place(self, *a, **k):
            raise RuntimeError("market closed for this stock")
    s = day(cfg, Failing(100_000), f, 5)
    assert s["buys"] == [] and "broker error" in s["rejected"][0]["reason"]
    orders = pd.read_sql("select status from orders", ledger(Path(cfg["ledger"])))
    assert orders.status.tolist() == ["failed"]
