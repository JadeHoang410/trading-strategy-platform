"""Try variations of a strategy on the development period only.

    python src/sweep.py strategies/ipo_drop_bounce.yaml

Testing many variants makes it likely that one looks good by luck. So the sweep reports how many
variants were tried, and judges each on the median trade and on results without its 5 best trades,
not only on the average (which a single meme-stock spike can carry).
"""
import copy
import itertools
import sys
from pathlib import Path

import pandas as pd
import yaml

from run import ROOT, backtest

GRID = {  # dotted path in the strategy file -> values to try
    "drop": [-0.10, -0.15, -0.20],
    "exit.hold_days": [1, 3, 5, 10, 20],
    "exit.stop_loss": [None, -0.15],
}


def set_path(d, path, value):
    if path == "drop":  # replace the ret_1d threshold in the filters
        d["filters"] = [f"ret_1d <= {value}" if f.replace(" ", "").startswith("ret_1d<=") else f for f in d["filters"]]
        return
    *keys, last = path.split(".")
    for k in keys:
        d = d.setdefault(k, {})
    d[last] = value


def main(path):
    base = yaml.safe_load(Path(path).read_text())
    rows = []
    combos = list(itertools.product(*GRID.values()))
    for combo in combos:
        s = copy.deepcopy(base)
        for k, v in zip(GRID, combo):
            set_path(s, k, v)
        trades, equity, m, _ = backtest(s, "development")
        n = trades.net_return.sort_values()
        rows.append({**dict(zip(GRID, combo)), "trades": m["trades"], "cagr": m["cagr"], "spy_cagr": m["spy_cagr"],
                     "sharpe": m["sharpe"], "max_drawdown": m["max_drawdown"], "win_rate": m.get("win_rate"),
                     "avg_trade": m.get("avg_trade_net"), "median_trade": m.get("median_trade_net"),
                     "avg_trade_without_best_5": n.iloc[:-5].mean() if len(n) > 5 else None,
                     "p_value": m.get("avg_trade_p_value")})
        print(len(rows), "/", len(combos), end="\r")
    out = pd.DataFrame(rows).sort_values("sharpe", ascending=False)
    dest = ROOT / "outputs" / base["name"] / "sweep_development.csv"
    dest.parent.mkdir(parents=True, exist_ok=True)
    out.to_csv(dest, index=False)
    print(f"\n{len(combos)} variants tried on development years only")
    print(out.round(3).to_string(index=False))
    return out


if __name__ == "__main__":
    main(sys.argv[1])
