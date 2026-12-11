"""Run a strategy file: backtest on the development period, then the holdout period.

    python src/run.py strategies/ipo_drop_bounce.yaml [--holdout]

The holdout is only run with --holdout, so tuning happens on development years alone.
"""
import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
import yaml

from backtest import evaluate_filters, run
from features import add_features
from metrics import by_year, summarise

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
_CACHE = {}


def load_universe(strategy):
    key = (strategy["universe"], tuple(strategy.get("universe_filters") or []))
    if key in _CACHE:
        return _CACHE[key]
    if strategy["universe"] != "ipo":
        raise NotImplementedError("Only the 'ipo' universe is built so far")
    uni = pd.read_csv(ROOT / "data" / "ipo_universe.csv", parse_dates=["ipo_date"], converters={"ticker": str})
    seen = uni[uni.status == "ok"]
    seen = seen[evaluate_filters(seen, strategy.get("universe_filters"))]
    px = pd.read_parquet(RAW / "ipo_prices.parquet")
    px = px[px.ticker.isin(seen.ticker)]
    feats = add_features(px, seen[["ticker", "ipo_date", "ipo_price", "deal_size_musd"]])
    _CACHE[key] = (feats, uni)
    return feats, uni


def survivorship(uni, strategy, start, end):
    """IPOs in the period that pass the universe filters but have no usable prices."""
    u = uni[(uni.ipo_date >= pd.Timestamp(start) - pd.Timedelta(days=365)) & (uni.ipo_date <= pd.Timestamp(end))]
    u = u[evaluate_filters(u, strategy.get("universe_filters"))]
    return dict(ipos_in_scope=len(u), ipos_without_prices=int((u.status != "ok").sum()),
                share_unseen=float((u.status != "ok").mean()) if len(u) else 0.0)


def backtest(strategy, period):
    start, end = strategy["periods"][period]
    feats, uni = load_universe(strategy)
    trades, equity = run(feats, strategy, start, end)
    bench = pd.read_parquet(RAW / "benchmark.parquet").dropna(subset=["date"]).set_index("date").close
    s = summarise(trades, equity, bench)
    s["survivorship"] = survivorship(uni, strategy, start, end)
    return trades, equity, s, bench


def save(strategy, period, trades, equity, s, bench):
    out = ROOT / "outputs" / strategy["name"] / period
    out.mkdir(parents=True, exist_ok=True)
    trades.to_csv(out / "trades.csv", index=False)
    equity.to_csv(out / "equity.csv")
    by_year(trades).to_csv(out / "by_year.csv")
    (out / "summary.json").write_text(json.dumps(s, indent=2, default=str))
    b = bench.reindex(equity.index).ffill()
    fig, ax = plt.subplots(figsize=(8, 3.5))
    ax.plot(equity.index, equity / equity.iloc[0], label=strategy["name"])
    ax.plot(b.index, b / b.iloc[0], label="S&P 500 (SPY)", color="grey")
    ax.set_title(f"{strategy['name']}: {period} ({s['start']} to {s['end']})", fontsize=10)
    ax.legend(frameon=False, fontsize=8)
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(out / "equity.png", dpi=140)
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("strategy")
    ap.add_argument("--holdout", action="store_true", help="also run the holdout period (do this once, at the end)")
    a = ap.parse_args()
    strategy = yaml.safe_load(Path(a.strategy).read_text())
    for period in ["development"] + (["holdout"] if a.holdout else []):
        trades, equity, s, bench = backtest(strategy, period)
        save(strategy, period, trades, equity, s, bench)
        print(f"\n== {strategy['name']} | {period} ==")
        for k, v in s.items():
            print(f"  {k:28s} {v:.4f}" if isinstance(v, float) else f"  {k:28s} {v}")
        print(by_year(trades).round(3).to_string())


if __name__ == "__main__":
    main()
