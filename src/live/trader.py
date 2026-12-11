"""Daily trading run. Schedule it once a day after the US market closes (e.g. 22:30 UK time).

    python src/live/trader.py --config live/config.yaml            # dry run: prints orders, sends nothing
    python src/live/trader.py --config live/config.yaml --submit   # sends orders to the broker

Each run:
 1. Stops if the kill switch file exists.
 2. Connects to the broker; checks it is a paper account in paper mode; checks the daily loss limit.
 3. Reconciles the ledger with the broker: which buys filled, which positions were sold or stopped out.
 4. Refreshes prices and checks they are up to date.
 5. Exits: positions that have been held for the strategy's holding period -> sell at the next open.
 6. Entries: today's signals -> sized -> risk limits -> buy at the next open (with a stop-loss if the strategy has one).
 7. Records every order, rejection and account value in live/ledger.db.
"""
import argparse
import sqlite3
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import yaml

SRC = Path(__file__).resolve().parents[1]
ROOT = SRC.parent
sys.path.insert(0, str(SRC))
sys.path.insert(0, str(SRC / "live"))
from backtest import evaluate_filters  # noqa: E402
from features import add_features  # noqa: E402
from risk import RiskLimits, approve_buys, check_daily_loss, kill_switch_on  # noqa: E402

LIVE = ROOT / "live"
SCHEMA = """
create table if not exists runs (run_time text, mode text, account_id text, net_liq real, status text, notes text);
create table if not exists lots (id integer primary key, strategy text, ticker text, signal_date text, entry_date text,
    shares integer, ref_price real, entry_price real, stop_price real, stop_order_id text, status text, exit_signal_date text,
    exit_date text, exit_price real, exit_reason text);
create table if not exists orders (run_time text, strategy text, ticker text, side text, shares integer, ref_price real,
    stop_price real, status text, reason text, broker_order_id integer);
"""


def ledger(path=LIVE / "ledger.db"):
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.executescript(SCHEMA)
    return con


# ---------- data ----------
def live_features(strategy, today=None):
    """Recent prices + features for the strategy's universe (IPO universe: IPOs of the last ~15 months)."""
    import data
    if strategy["universe"] != "ipo":
        raise NotImplementedError("Only the 'ipo' universe is built so far")
    today = pd.Timestamp(today or date.today())
    rows = []
    for m in pd.period_range(today - pd.DateOffset(months=15), today, freq="M"):
        d = data._get_json(f"https://api.nasdaq.com/api/ipo/calendar?date={m}")["data"]
        rows += (d.get("priced") or {}).get("rows") or []
    cal = pd.DataFrame(rows).rename(columns={"proposedTickerSymbol": "ticker", "companyName": "company",
                                             "proposedSharePrice": "ipo_price", "pricedDate": "ipo_date",
                                             "dollarValueOfSharesOffered": "deal_size"})
    cal["ipo_date"] = pd.to_datetime(cal.ipo_date, format="%m/%d/%Y")
    cal["ipo_price"] = pd.to_numeric(cal.ipo_price, errors="coerce")
    cal["deal_size_musd"] = pd.to_numeric(cal.deal_size.str.replace(r"[$,]", "", regex=True), errors="coerce") / 1e6
    cal = cal[~(cal.company.str.contains(data.SPAC_WORDS, case=False, regex=True) | cal.ticker.str.endswith("U", na=False))]
    cal = cal[evaluate_filters(cal, strategy.get("universe_filters"))].drop_duplicates("ticker", keep="last")
    name = f"live_{today:%Y%m%d}"
    px = data.prices(cal.ticker.tolist() + ["SPY"], start=(today - pd.Timedelta(days=500)).strftime("%Y-%m-%d"), name=name)
    spy = px[px.ticker == "SPY"].dropna(subset=["date"])
    feats = add_features(px[px.ticker != "SPY"], cal[["ticker", "ipo_date", "ipo_price", "deal_size_musd"]])
    return feats, sorted(spy.date.unique())


def check_fresh(trading_days, today=None):
    last = pd.Timestamp(trading_days[-1])
    today = pd.Timestamp(today or date.today())
    if (today - last).days > 4:
        raise RuntimeError(f"Latest price is {last.date()}: data is stale, no orders sent.")
    return last


def next_trading_day(trading_days, d):
    later = [x for x in trading_days if x > pd.Timestamp(d)]
    return later[0] if later else None


def trading_days_held(trading_days, entry_date, asof):
    return sum(1 for x in trading_days if pd.Timestamp(entry_date) <= x <= pd.Timestamp(asof))


# ---------- reconciliation ----------
def reconcile(con, broker_positions, trading_days, feats):
    """Update the ledger from what the broker actually holds."""
    opens = feats.set_index(["ticker", "date"]).open if len(feats) else pd.Series(dtype=float)
    lots = pd.read_sql("select * from lots where status in ('submitted','open','exit submitted')", con)
    for lot in lots.itertuples():
        held = broker_positions.get(lot.ticker, {}).get("shares", 0)
        if lot.status == "submitted":
            entry = next_trading_day(trading_days, lot.signal_date)
            if held >= lot.shares:
                con.execute("update lots set status='open', entry_date=?, entry_price=? where id=?",
                            (str(entry.date()), broker_positions[lot.ticker]["avg_cost"], lot.id))
            elif entry is not None and entry < trading_days[-1]:
                con.execute("update lots set status='not filled' where id=?", (lot.id,))
        elif lot.status in ("open", "exit submitted") and held < lot.shares:
            if lot.status == "exit submitted":
                d = next_trading_day(trading_days, lot.exit_signal_date)
                px, reason = opens.get((lot.ticker, d)), "time"
            else:  # sold without our exit order: the stop-loss fired
                d, px, reason = trading_days[-1], lot.stop_price, "stop loss (price approximate)"
            con.execute("update lots set status='closed', exit_date=?, exit_price=?, exit_reason=? where id=?",
                        (str(pd.Timestamp(d).date()) if d is not None else None, px, reason, lot.id))
    con.commit()


# ---------- main run ----------
def run_once(cfg, broker, submit=False, today=None, feats_override=None):
    now = datetime.now().isoformat(timespec="seconds")
    con = ledger(Path(cfg.get("ledger", LIVE / "ledger.db")))
    limits = RiskLimits(**cfg.get("risk", {}))
    log = []

    def record_run(status, notes, acct=None):
        con.execute("insert into runs values (?,?,?,?,?,?)", (now, cfg["mode"], (acct or {}).get("account_id"),
                                                              (acct or {}).get("net_liq"), status, notes))
        con.commit()

    if kill_switch_on():
        record_run("stopped", "kill switch is on")
        return {"status": "stopped: kill switch is on"}
    broker.connect()
    try:
        acct = broker.account()
        prev = con.execute("select net_liq from runs where net_liq is not null order by run_time desc limit 1").fetchone()
        if not check_daily_loss(limits, acct["net_liq"], prev[0] if prev else None):
            record_run("stopped", "daily loss limit hit: kill switch turned on", acct)
            return {"status": "stopped: daily loss limit"}
        positions = broker.positions()
        summary = {"status": "ok", "account": acct, "exits": [], "buys": [], "rejected": []}

        for item in cfg["strategies"]:
            strategy = yaml.safe_load((ROOT / item["file"]).read_text())
            ex = strategy.get("exit", {})
            if ex.get("at") != "next_open":
                raise ValueError(f"{strategy['name']}: live trading needs exit.at: next_open, to match the backtest")
            feats, trading_days = feats_override if feats_override is not None else live_features(strategy, today)
            last = check_fresh(trading_days, today)
            reconcile(con, positions, trading_days, feats)

            # stop-losses for newly filled buys, on brokers that need shares in hand first (Trading 212)
            if submit and hasattr(broker, "place_stop"):
                need = pd.read_sql("select * from lots where strategy=? and status='open' and stop_price is not null "
                                   "and stop_order_id is null", con, params=(strategy["name"],))
                for lot in need.itertuples():
                    try:
                        sid = broker.place_stop(lot.ticker, lot.shares, lot.stop_price)
                        con.execute("update lots set stop_order_id=? where id=?", (str(sid), lot.id))
                    except Exception as e:  # noqa: BLE001
                        summary.setdefault("warnings", []).append(f"stop for {lot.ticker} not placed: {e}")

            # exits
            lots = pd.read_sql("select * from lots where strategy=? and status='open'", con, params=(strategy["name"],))
            for lot in lots.itertuples():
                if ex.get("hold_days") and trading_days_held(trading_days, lot.entry_date, last) >= ex["hold_days"]:
                    oid, status, note = None, "dry run", "holding period done"
                    if submit:
                        try:
                            if hasattr(broker, "cancel_stops"):
                                broker.cancel_stops(lot.ticker)
                            oid = broker.place(lot.ticker, "SELL", lot.shares)
                            status = "submitted"
                            con.execute("update lots set status='exit submitted', exit_signal_date=? where id=?",
                                        (str(last.date()), lot.id))
                        except Exception as e:  # noqa: BLE001  one failed order must not stop the run
                            status, note = "failed", f"{note}; {e}"
                    con.execute("insert into orders values (?,?,?,?,?,?,?,?,?,?)", (now, strategy["name"], lot.ticker, "SELL",
                                lot.shares, None, None, status, note, oid))
                    summary["exits"].append({"ticker": lot.ticker, "shares": lot.shares})

            # entries
            today_rows = feats[feats.date == last]
            sig = today_rows[evaluate_filters(today_rows, strategy.get("filters"))]
            sig = sig.sort_values(strategy.get("rank_by", "ret_1d"), ascending=strategy.get("rank_ascending", True))
            n_open = con.execute("select count(*) from lots where strategy=? and status in ('submitted','open','exit submitted')",
                                 (strategy["name"],)).fetchone()[0]
            room = max(0, strategy["sizing"]["max_positions"] - n_open)
            budget = acct["net_liq"] * item.get("allocation", 1.0) * strategy["sizing"]["per_position"]
            stop = ex.get("stop_loss")
            wanted = [{"ticker": r.ticker, "ref_price": float(r.close), "shares": int(budget // r.close),
                       "stop_price": float(r.close) * (1 + stop) if stop else None}
                      for r in sig.head(room).itertuples()]
            exposure = sum(abs(p["shares"]) * p["avg_cost"] for p in positions.values())
            ok, rejected = approve_buys(limits, wanted, acct["net_liq"], exposure, set(positions))
            placed, failed = [], []
            for o in ok:
                oid, status, note = None, "dry run", ""
                if submit:
                    try:
                        oid = broker.place(o["ticker"], "BUY", o["shares"], o["stop_price"])
                        status = "submitted"
                        stop_id = "attached" if o["stop_price"] and not hasattr(broker, "place_stop") else None
                        con.execute("insert into lots (strategy,ticker,signal_date,shares,ref_price,stop_price,stop_order_id,status) "
                                    "values (?,?,?,?,?,?,?,'submitted')", (strategy["name"], o["ticker"], str(last.date()),
                                                                           o["shares"], o["ref_price"], o["stop_price"], stop_id))
                    except Exception as e:  # noqa: BLE001
                        status, note = "failed", str(e)
                if status != "failed":
                    placed.append(o)
                else:
                    failed.append({**o, "reason": f"broker error: {note}"})
                con.execute("insert into orders values (?,?,?,?,?,?,?,?,?,?)", (now, strategy["name"], o["ticker"], "BUY",
                            o["shares"], o["ref_price"], o["stop_price"], status, note, oid))
            ok = placed
            for o in rejected:
                con.execute("insert into orders values (?,?,?,?,?,?,?,?,?,?)", (now, strategy["name"], o["ticker"], "BUY",
                            o["shares"], o["ref_price"], o["stop_price"], "rejected", o["reason"], None))
            summary["buys"] += ok
            summary["rejected"] += rejected + failed   # failed ones are already logged as 'failed' above
        record_run("ok" if submit else "dry run", f"{len(summary['buys'])} buys, {len(summary['exits'])} exits, "
                   f"{len(summary['rejected'])} rejected", acct)
        return summary
    finally:
        broker.disconnect()


def load_env(path=ROOT / ".env"):
    """Read KEY=value lines from .env (never committed) into the environment."""
    import os
    if path.exists():
        for line in path.read_text().splitlines():
            k, sep, v = line.partition("=")
            if sep and not k.strip().startswith("#"):
                os.environ.setdefault(k.strip(), v.strip())


def make_broker(cfg):
    from brokers import IBKRBroker, Trading212Broker
    load_env()
    if cfg.get("broker", "trading212") == "trading212":
        return Trading212Broker(mode=cfg["mode"])
    c = cfg["connection"]
    return IBKRBroker(c.get("host", "127.0.0.1"), c["port"], c.get("client_id", 17), cfg["mode"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(LIVE / "config.yaml"))
    ap.add_argument("--submit", action="store_true", help="send orders (otherwise dry run)")
    a = ap.parse_args()
    cfg = yaml.safe_load(Path(a.config).read_text())
    if cfg["mode"] == "live" and not (LIVE / "LIVE_SIGNOFF.md").exists():
        sys.exit("Live mode needs live/LIVE_SIGNOFF.md (see docs/go_live_checklist.md). Use paper mode.")
    broker = make_broker(cfg)
    s = run_once(cfg, broker, submit=a.submit)
    print(yaml.safe_dump(s, sort_keys=False, default_flow_style=False))


if __name__ == "__main__":
    main()
