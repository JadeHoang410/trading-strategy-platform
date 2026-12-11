"""Performance measures for a backtest, always shown next to simply holding the S&P 500 (SPY)."""
import numpy as np
import pandas as pd
from scipy import stats


def summarise(trades, equity, bench_close):
    eq = equity.dropna()
    if eq.empty:
        return {}
    days = (eq.index[-1] - eq.index[0]).days or 1
    r = eq.pct_change().dropna()
    b = bench_close.reindex(eq.index).ffill()
    br = b.pct_change().dropna()
    dd = eq / eq.cummax() - 1
    out = {
        "start": eq.index[0].date(), "end": eq.index[-1].date(),
        "total_return": eq.iloc[-1] / eq.iloc[0] - 1,
        "cagr": (eq.iloc[-1] / eq.iloc[0]) ** (365.25 / days) - 1,
        "sharpe": np.sqrt(252) * r.mean() / r.std() if r.std() > 0 else np.nan,
        "max_drawdown": dd.min(),
        "spy_total_return": b.iloc[-1] / b.iloc[0] - 1,
        "spy_cagr": (b.iloc[-1] / b.iloc[0]) ** (365.25 / days) - 1,
        "spy_sharpe": np.sqrt(252) * br.mean() / br.std(),
        "spy_max_drawdown": (b / b.cummax() - 1).min(),
        "trades": len(trades),
    }
    if len(trades):
        n = trades.net_return
        t, p = stats.ttest_1samp(n, 0) if len(n) > 2 else (np.nan, np.nan)
        out.update({
            "win_rate": (n > 0).mean(),
            "avg_trade_net": n.mean(), "median_trade_net": n.median(), "avg_trade_gross": trades.gross_return.mean(),
            "avg_trade_t_stat": t, "avg_trade_p_value": p,
            "best_trade": n.max(), "worst_trade": n.min(),
            "costs_share_of_gross_profit": trades.costs.sum() / max(1e-9, (trades.shares * trades.entry_price * trades.gross_return).clip(lower=0).sum()),
            "stopped_trading_exits": int((trades.exit_reason == "stopped trading").sum()),
        })
    return out


def by_year(trades):
    if trades.empty:
        return pd.DataFrame()
    t = trades.assign(year=pd.to_datetime(trades.entry_date).dt.year)
    return t.groupby("year").net_return.agg(trades="size", avg_net="mean", median_net="median",
                                             win_rate=lambda s: (s > 0).mean())
