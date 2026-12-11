"""Features every strategy can use in its filters and formulas, one row per stock per day.

All features at day t use only data up to the close of day t. Trades are placed at the next open,
so no strategy can see the future.
"""
import numpy as np
import pandas as pd

FEATURES = {
    "open, high, low, close, volume": "Daily prices (split-adjusted) and shares traded",
    "ret_1d, ret_5d, ret_20d": "Return over the last 1, 5, 20 trading days (0.10 = +10%)",
    "gap": "Today's open vs yesterday's close",
    "dollar_volume_20d": "Average daily traded value over 20 days, $",
    "volume_ratio": "Today's volume / 20-day average volume",
    "sma_20, sma_50": "Simple moving averages of the close",
    "rsi_14": "Relative strength index, 14 days (0-100)",
    "high_since_listing": "Highest close since the stock started trading",
    "drawdown_from_high": "Close vs highest close since listing (-0.30 = 30% below)",
    "days_since_ipo": "Calendar days since the IPO date",
    "trading_days_since_ipo": "Trading days since the first price",
    "ret_since_ipo": "Close vs IPO offer price",
    "ipo_price, deal_size_musd": "IPO offer price and deal size ($m)",
}


def rsi(close, n=14):
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def add_features(px, info=None):
    """px: long table (date, ticker, open, high, low, close, volume). info: one row per ticker (optional)."""
    px = px.dropna(subset=["date", "close"]).sort_values(["ticker", "date"]).copy()
    g = px.groupby("ticker", sort=False)
    c = g.close
    px["ret_1d"] = c.pct_change(1)
    px["ret_5d"] = c.pct_change(5)
    px["ret_20d"] = c.pct_change(20)
    px["gap"] = px.open / c.shift(1) - 1
    px["dollar_volume_20d"] = (px.close * px.volume).groupby(px.ticker).transform(lambda s: s.rolling(20, min_periods=5).mean())
    px["volume_ratio"] = px.volume / g.volume.transform(lambda s: s.rolling(20, min_periods=5).mean())
    px["sma_20"] = c.transform(lambda s: s.rolling(20).mean())
    px["sma_50"] = c.transform(lambda s: s.rolling(50).mean())
    px["rsi_14"] = c.transform(rsi)
    px["high_since_listing"] = c.cummax()
    px["drawdown_from_high"] = px.close / px.high_since_listing - 1
    px["trading_days_since_ipo"] = g.cumcount()
    if info is not None:
        px = px.merge(info, on="ticker", how="left")
        px["days_since_ipo"] = (px.date - px.ipo_date).dt.days
        px["ret_since_ipo"] = px.close / px.ipo_price - 1
    return px.reset_index(drop=True)
