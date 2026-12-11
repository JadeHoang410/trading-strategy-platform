"""Data layer: US IPO calendar (Nasdaq) and daily prices (Yahoo Finance), cached locally.

Survivorship check: Yahoo has no prices for most delisted stocks, and a delisted ticker can be
reused by a different company. So for every IPO we record whether prices were found AND whether
the first price is within 7 days of the IPO date. IPOs failing either test are excluded and counted:
they are the companies a backtest cannot see, and the README reports how many there are.
"""
import json
import time
import urllib.request
from pathlib import Path

import pandas as pd
import yfinance as yf

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
RAW.mkdir(parents=True, exist_ok=True)
SPAC_WORDS = r"acquisition|blank check|merger corp|spac\b|capital corp\b|holdings corp\.? (?:i|ii|iii|iv|v)\b"


def _get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
    for i in range(4):
        try:
            return json.loads(urllib.request.urlopen(req, timeout=30).read())
        except Exception:
            time.sleep(2 * (i + 1))
    raise RuntimeError(url)


def ipo_calendar(start="2015-01", end=None):
    """Every priced US IPO, month by month."""
    path = RAW / "ipo_calendar.csv"
    if path.exists():
        return pd.read_csv(path, parse_dates=["ipo_date"], converters={"ticker": str})
    rows = []
    for m in pd.period_range(start, end or pd.Timestamp.today().strftime("%Y-%m"), freq="M"):
        d = _get_json(f"https://api.nasdaq.com/api/ipo/calendar?date={m}")["data"]
        for r in (d.get("priced") or {}).get("rows") or []:
            rows.append(r)
        time.sleep(0.3)
    df = pd.DataFrame(rows).rename(columns={"proposedTickerSymbol": "ticker", "companyName": "company",
                                            "proposedExchange": "exchange", "proposedSharePrice": "ipo_price",
                                            "pricedDate": "ipo_date", "dollarValueOfSharesOffered": "deal_size"})
    df["ipo_date"] = pd.to_datetime(df.ipo_date, format="%m/%d/%Y")
    df["ipo_price"] = pd.to_numeric(df.ipo_price, errors="coerce")
    df["deal_size_musd"] = pd.to_numeric(df.deal_size.str.replace(r"[$,]", "", regex=True), errors="coerce") / 1e6
    df["is_spac"] = df.company.str.contains(SPAC_WORDS, case=False, regex=True) | df.ticker.str.endswith("U", na=False)
    df = df.dropna(subset=["ticker"]).drop_duplicates(["ticker", "ipo_date"])
    df = df[["ticker", "company", "exchange", "ipo_date", "ipo_price", "deal_size_musd", "is_spac"]]
    df.to_csv(path, index=False)
    return df


def prices(tickers, start="2015-01-01", name="prices", batch=200):
    """Daily OHLCV (split and dividend adjusted), long format, cached to parquet."""
    path = RAW / f"{name}.parquet"
    have = pd.read_parquet(path) if path.exists() else pd.DataFrame()
    todo = sorted(set(tickers) - set(have.ticker.unique() if len(have) else []))
    parts = [have]
    for i in range(0, len(todo), batch):
        chunk = todo[i:i + batch]
        raw = yf.download(chunk, start=start, auto_adjust=True, progress=False, group_by="ticker", threads=True)
        for t in chunk:
            try:
                d = raw[t] if isinstance(raw.columns, pd.MultiIndex) else raw
            except KeyError:
                continue
            d = d.dropna(subset=["Close"])
            if len(d):
                d = d.rename(columns=str.lower)[["open", "high", "low", "close", "volume"]]
                parts.append(d.assign(ticker=t).reset_index().rename(columns={"Date": "date"}))
        pd.concat([p for p in parts if len(p)], ignore_index=True).to_parquet(path, index=False)  # save as we go
        print(f"  prices {min(i + batch, len(todo))}/{len(todo)}")
    got = set().union(*[set(p.ticker) for p in parts if len(p)])
    missing = [t for t in todo if t not in got]  # recorded with no date so they are not retried
    parts.append(pd.DataFrame({"ticker": missing, "date": pd.NaT}))
    out = pd.concat([p for p in parts if len(p)], ignore_index=True)
    out.to_parquet(path, index=False)
    return out


def build_ipo_universe():
    """IPO list + prices + survivorship check. Writes data/ipo_universe.csv and data/raw/ipo_prices.parquet."""
    cal = ipo_calendar()
    non_spac = cal[~cal.is_spac]
    px = prices(non_spac.ticker.unique().tolist(), name="ipo_prices")
    first = px.dropna(subset=["date"]).groupby("ticker").date.min().rename("first_price_date")
    uni = non_spac.merge(first, on="ticker", how="left")
    uni["gap_days"] = (uni.first_price_date - uni.ipo_date).dt.days
    uni["status"] = "ok"
    uni.loc[uni.first_price_date.isna(), "status"] = "no prices (likely delisted)"
    uni.loc[uni.first_price_date.notna() & ~uni.gap_days.between(-1, 7), "status"] = "ticker reused or relisted"
    # same ticker IPO'd twice: keep the latest (Yahoo holds only the current company's history)
    uni = uni.sort_values("ipo_date").drop_duplicates("ticker", keep="last")
    uni.to_csv(ROOT / "data" / "ipo_universe.csv", index=False)
    return uni


def benchmark(ticker="SPY"):
    return prices([ticker], name="benchmark")


if __name__ == "__main__":
    uni = build_ipo_universe()
    benchmark()
    print(uni.status.value_counts())
    print(pd.crosstab(uni.ipo_date.dt.year, uni.status))
