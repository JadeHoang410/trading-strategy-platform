"""Backtest engine. A strategy is a YAML file; this engine runs any of them the same way.

Day t close: evaluate the strategy's filters -> candidate list, ranked.
Day t+1 open: buy candidates while there is cash and room (max positions), paying slippage and commission.
Each day: check stop loss / take profit on the day's low / high; exit after N trading days.
Positions are valued at each close; if a stock stops trading mid-hold, it is sold at its last close (flagged).
"""
import re
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

ALLOWED = re.compile(r"^[\w\s.<>=!&|()+\-*/%,]+$")


def check_expr(expr, columns):
    """Formulas may use feature names, numbers and operators only: no function calls or attributes."""
    if not ALLOWED.match(expr) or "__" in expr:
        raise ValueError(f"Formula not allowed: {expr}")
    names = set(re.findall(r"[A-Za-z_]\w*", expr)) - {"and", "or", "not", "True", "False", "e"}
    unknown = [n for n in names if n not in columns and not re.fullmatch(r"\d*e\d*", n)]
    if unknown:
        raise ValueError(f"Unknown feature(s) {unknown} in: {expr}")
    return expr


def evaluate_filters(df, filters):
    mask = pd.Series(True, index=df.index)
    for f in filters or []:
        mask &= df.eval(check_expr(f, df.columns)).fillna(False).astype(bool)
    return mask


@dataclass
class Costs:
    commission_per_share: float = 0.005   # IBKR Pro fixed pricing, US stocks
    min_commission: float = 1.0
    max_commission_pct: float = 0.01
    slippage_bps: float = 10
    fx_fee_bps: float = 0                 # currency conversion on each trade, e.g. 15 for Trading 212 GBP -> USD

    def commission(self, shares, price):
        return min(max(shares * self.commission_per_share, self.min_commission), self.max_commission_pct * shares * price)


@dataclass
class Trade:
    ticker: str
    signal_date: pd.Timestamp
    entry_date: pd.Timestamp
    entry_price: float
    shares: int
    entry_cost: float
    exit_date: pd.Timestamp = None
    exit_price: float = None
    exit_cost: float = 0.0
    exit_reason: str = ""
    days_held: int = 0
    meta: dict = field(default_factory=dict)


def run(df, strategy, start, end):
    """df: features table (all tickers). strategy: dict from YAML. Returns (trades DataFrame, daily equity Series)."""
    ex = strategy.get("exit", {})
    hold, stop, take = ex.get("hold_days"), ex.get("stop_loss"), ex.get("take_profit")
    exit_at = ex.get("at", "close")  # "close": sell at the close of the last day; "next_open": at the next open (as live)
    if exit_at not in ("close", "next_open"):
        raise ValueError("exit.at must be 'close' or 'next_open'")
    sz = strategy.get("sizing", {})
    per_pos, max_pos = sz.get("per_position", 0.1), sz.get("max_positions", 10)
    costs = Costs(**strategy.get("costs", {}))
    slip = (costs.slippage_bps + costs.fx_fee_bps) / 1e4
    cash = float(strategy.get("capital", 100_000))

    df = df[(df.date >= pd.Timestamp(start) - pd.Timedelta(days=10)) & (df.date <= pd.Timestamp(end))]
    df = df.assign(signal=evaluate_filters(df, strategy.get("filters")))
    rank = strategy.get("rank_by", "ret_1d")
    ascending = strategy.get("rank_ascending", True)
    bars = {d: g.set_index("ticker") for d, g in df.groupby("date")}
    dates = [d for d in sorted(bars) if d >= pd.Timestamp(start)]

    open_pos, closed, equity, pending = {}, [], {}, []
    last_close = {}
    for d in dates:
        bar = bars[d]
        # 1. buy yesterday's signals at today's open
        for cand in pending:
            if len(open_pos) >= max_pos or cand.ticker in open_pos or cand.ticker not in bar.index:
                continue
            px = bar.at[cand.ticker, "open"] * (1 + slip)
            if not np.isfinite(px) or px <= 0:
                continue
            value = sum(t.shares * last_close.get(t.ticker, t.entry_price) for t in open_pos.values()) + cash
            shares = int(min(per_pos * value, cash) // px)
            if shares < 1:
                continue
            fee = costs.commission(shares, px)
            cash -= shares * px + fee
            cand.entry_date, cand.entry_price, cand.shares, cand.entry_cost = d, px, shares, fee
            open_pos[cand.ticker] = cand
        pending = []
        # 2. manage open positions
        for tk, t in list(open_pos.items()):
            if tk not in bar.index:
                continue
            row = bar.loc[tk]
            exit_px, reason = None, ""
            if exit_at == "next_open" and hold is not None and t.days_held >= hold:
                exit_px, reason = row.open, "time"   # live trading: sell order queued after the close, filled at the open
            else:
                t.days_held += 1
            if exit_px is not None:
                pass
            elif stop is not None and row.low <= t.entry_price * (1 + stop):
                exit_px, reason = min(row.open, t.entry_price * (1 + stop)), "stop loss"
            elif take is not None and row.high >= t.entry_price * (1 + take):
                exit_px, reason = max(row.open, t.entry_price * (1 + take)), "take profit"
            elif exit_at == "close" and hold is not None and t.days_held >= hold:
                exit_px, reason = row.close, "time"
            if exit_px is not None:
                exit_px *= (1 - slip)
                fee = costs.commission(t.shares, exit_px)
                cash += t.shares * exit_px - fee
                t.exit_date, t.exit_price, t.exit_cost, t.exit_reason = d, exit_px, fee, reason
                closed.append(open_pos.pop(tk))
        # 3. positions whose stock stopped trading: sell at last close
        for tk, t in list(open_pos.items()):
            if tk not in bar.index and t.days_held > 0 and (d - t.entry_date).days > 10:
                px = last_close[tk] * (1 - slip)
                fee = costs.commission(t.shares, px)
                cash += t.shares * px - fee
                t.exit_date, t.exit_price, t.exit_cost, t.exit_reason = d, px, fee, "stopped trading"
                closed.append(open_pos.pop(tk))
        for tk in bar.index:
            last_close[tk] = bar.at[tk, "close"]
        # 4. today's signals, for tomorrow's open
        sig = bar[bar.signal]
        if len(sig):
            sig = sig.sort_values(rank, ascending=ascending)
            pending = [Trade(tk, d, None, None, 0, 0.0, meta={rank: sig.at[tk, rank]}) for tk in sig.index]
        equity[d] = cash + sum(t.shares * last_close.get(t.ticker, t.entry_price) for t in open_pos.values())

    trades = pd.DataFrame([{
        "ticker": t.ticker, "signal_date": t.signal_date, "entry_date": t.entry_date, "entry_price": t.entry_price,
        "exit_date": t.exit_date, "exit_price": t.exit_price, "shares": t.shares, "days_held": t.days_held,
        "exit_reason": t.exit_reason, "costs": t.entry_cost + t.exit_cost,
        "gross_return": (t.exit_price / (1 - slip)) / (t.entry_price / (1 + slip)) - 1,  # before slippage and fees
        "net_return": (t.shares * t.exit_price - t.exit_cost) / (t.shares * t.entry_price + t.entry_cost) - 1,
        **t.meta} for t in closed])
    return trades, pd.Series(equity, name="equity")
