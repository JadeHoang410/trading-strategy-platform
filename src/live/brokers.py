"""Broker connections. The trader only uses this small interface, so brokers can be swapped.

FakeBroker: in-memory, for tests and dry runs.
IBKRBroker: Interactive Brokers via TWS or IB Gateway running on the same computer (library: ib_async).
    Ports: IB Gateway paper 4002, TWS paper 7497 (live: 4001 / 7496).
    Safety: in paper mode it refuses any account that is not a paper account (paper account IDs start with 'DU').
"""
import math


class FakeBroker:
    def __init__(self, cash=100_000.0):
        self.cash, self.positions_, self.orders, self.next_id, self.paper = cash, {}, [], 1, True

    def connect(self):
        return self

    def disconnect(self):
        pass

    def account(self):
        value = self.cash + sum(q * p for q, p in self.positions_.values())
        return {"account_id": "FAKE", "net_liq": value, "cash": self.cash}

    def positions(self):
        return {t: {"shares": q, "avg_cost": p} for t, (q, p) in self.positions_.items() if q}

    def place(self, ticker, side, shares, stop_price=None):
        oid = self.next_id
        self.next_id += 1
        self.orders.append(dict(id=oid, ticker=ticker, side=side, shares=shares, stop_price=stop_price, status="submitted"))
        return oid

    def fill_at_open(self, open_prices):
        """Test helper: fill queued orders at the given opening prices."""
        for o in self.orders:
            if o["status"] != "submitted" or o["ticker"] not in open_prices:
                continue
            px = open_prices[o["ticker"]]
            q, avg = self.positions_.get(o["ticker"], (0, 0.0))
            if o["side"] == "BUY":
                self.cash -= o["shares"] * px
                self.positions_[o["ticker"]] = (q + o["shares"], px)
            else:
                self.cash += min(o["shares"], q) * px
                self.positions_[o["ticker"]] = (q - min(o["shares"], q), avg)
            o["status"], o["fill_price"] = "filled", px


class IBKRBroker:
    def __init__(self, host="127.0.0.1", port=4002, client_id=17, mode="paper"):
        self.host, self.port, self.client_id, self.mode = host, port, client_id, mode
        self.ib = None

    def connect(self):
        from ib_async import IB
        self.ib = IB()
        self.ib.connect(self.host, self.port, clientId=self.client_id, timeout=20)
        accounts = self.ib.managedAccounts()
        self.account_id = accounts[0]
        self.paper = self.account_id.startswith("DU")
        if self.mode == "paper" and not self.paper:
            self.ib.disconnect()
            raise RuntimeError(f"Paper mode but connected to {self.account_id}, which is not a paper account (DU...). "
                               "Log in to IB Gateway with your paper username, or use the paper port.")
        return self

    def disconnect(self):
        if self.ib:
            self.ib.disconnect()

    def account(self):
        vals = {v.tag: v.value for v in self.ib.accountSummary(self.account_id) if v.currency in ("USD", "BASE", "")}
        return {"account_id": self.account_id, "net_liq": float(vals.get("NetLiquidation", "nan")),
                "cash": float(vals.get("TotalCashValue", "nan"))}

    def positions(self):
        out = {}
        for p in self.ib.positions(self.account_id):
            if p.contract.secType == "STK" and p.position:
                out[p.contract.symbol] = {"shares": p.position, "avg_cost": p.avgCost}
        return out

    def place(self, ticker, side, shares, stop_price=None):
        """Market order at the next open (time in force OPG). For buys, an optional stop-loss
        child order (good till cancelled) is sent with it and becomes active once the buy fills."""
        from ib_async import MarketOrder, Stock, StopOrder
        contract = Stock(ticker, "SMART", "USD")
        self.ib.qualifyContracts(contract)
        parent = MarketOrder(side, shares, tif="OPG", account=self.account_id)
        if side == "BUY" and stop_price and math.isfinite(stop_price):
            parent.transmit = False
            trade = self.ib.placeOrder(contract, parent)
            child = StopOrder("SELL", shares, round(stop_price, 2), tif="GTC", account=self.account_id,
                              parentId=trade.order.orderId, transmit=True)
            self.ib.placeOrder(contract, child)
        else:
            trade = self.ib.placeOrder(contract, parent)
        self.ib.sleep(1)
        return trade.order.orderId

    def cancel_stops(self, ticker):
        """Before a time-based exit, cancel the resting stop so the position is not sold twice."""
        for t in self.ib.openTrades():
            if t.contract.symbol == ticker and t.order.orderType == "STP":
                self.ib.cancelOrder(t.order)


class Trading212Broker:
    """Trading 212 public API (beta): Invest and Stocks ISA accounts.

    Paper mode uses the Practice (demo) server; live mode the real one. Keys come from the .env file
    (T212_API_KEY, T212_API_SECRET) and are created separately for Practice and Real money in the app.
    - Market orders sent while the market is closed are queued for the next open (same timing as the backtest).
    - A sell stop needs shares already held, so stop-losses are placed by the next run after a buy fills.
    - Orders are not idempotent: a failed request is never retried automatically, to avoid duplicate orders.
    - Values come back in the account currency (e.g. GBP); they are converted to USD for sizing US stocks.
    """
    BASE = {"paper": "https://demo.trading212.com/api/v0", "live": "https://live.trading212.com/api/v0"}
    MIN_GAP = {"/equity/account/summary": 5.1, "/equity/positions": 1.1, "/equity/orders": 5.1,
               "/equity/orders/market": 1.3, "/equity/orders/stop": 2.1, "/equity/metadata/instruments": 50.5}

    def __init__(self, mode="paper", key=None, secret=None, session=None, fx_rate=None, instruments=None):
        import base64
        import os
        if mode not in self.BASE:
            raise ValueError("mode must be paper or live")
        key, secret = key or os.environ.get("T212_API_KEY"), secret or os.environ.get("T212_API_SECRET")
        if not key or not secret:
            raise RuntimeError("Set T212_API_KEY and T212_API_SECRET in the .env file (see docs/paper_trading_setup.md)")
        self.mode, self.base, self.paper = mode, self.BASE[mode], mode == "paper"
        self.auth = "Basic " + base64.b64encode(f"{key}:{secret}".encode()).decode()
        self.session, self._fx, self._instruments, self._last = session, fx_rate, instruments, {}

    # --- HTTP with per-endpoint pacing; no automatic retries (orders are not idempotent) ---
    def _call(self, method, path, body=None):
        import time
        import requests
        key = path if path in self.MIN_GAP else path.rsplit("/", 1)[0]
        wait = self.MIN_GAP.get(key, 1.0) - (time.time() - self._last.get(key, 0))
        if wait > 0 and self.session is None:  # real calls respect rate limits; tests pass a fake session
            time.sleep(wait)
        s = self.session or requests
        for attempt in range(4):
            r = s.request(method, self.base + path, headers={"Authorization": self.auth}, json=body, timeout=30)
            self._last[key] = time.time()
            # Reads are safe to repeat: wait for the limit to reset and try again. Orders are never repeated.
            if r.status_code == 429 and method == "GET" and attempt < 3:
                reset = float(getattr(r, "headers", {}).get("x-ratelimit-reset", 0) or 0)
                if self.session is None:
                    time.sleep(min(60, max(1.0, reset - time.time() + 0.5)) if reset else 6)
                continue
            break
        if r.status_code == 429:
            raise RuntimeError(f"Rate limited on {path}; try again later")
        if r.status_code >= 400:
            raise RuntimeError(f"Trading 212 {method} {path} failed: {r.status_code} {getattr(r, 'text', '')[:200]}")
        return r.json() if getattr(r, "content", b"x") else None

    def connect(self):
        s = self._call("GET", "/equity/account/summary")
        self.account_id, self.currency = s.get("id"), s.get("currency", "USD")
        if self._fx is None:
            self._fx = 1.0 if self.currency == "USD" else self._usd_rate(self.currency)
        if self._instruments is None:
            self._instruments = self._load_instruments()
        return self

    def disconnect(self):
        pass

    @staticmethod
    def _usd_rate(ccy):
        import yfinance as yf
        px = yf.download(f"{ccy}USD=X", period="10d", progress=False, auto_adjust=True)["Close"].dropna()
        return float(px.iloc[-1].iloc[0] if hasattr(px.iloc[-1], "iloc") else px.iloc[-1])

    def _load_instruments(self):
        """US-listed stock and ETF symbols -> Trading 212 tickers (e.g. AAPL -> AAPL_US_EQ), cached for a day."""
        import json
        import time
        from pathlib import Path
        cache = Path(__file__).resolve().parents[2] / "live" / "t212_instruments.json"
        if cache.exists() and time.time() - cache.stat().st_mtime < 86400:
            return json.loads(cache.read_text())
        items = self._call("GET", "/equity/metadata/instruments")
        m = {i["shortName"]: i["ticker"] for i in items
             if i.get("currencyCode") == "USD" and i.get("type") in ("STOCK", "ETF") and i["ticker"].endswith("_US_EQ")}
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(m))
        return m

    def account(self):
        s = self._call("GET", "/equity/account/summary")
        return {"account_id": s.get("id"), "net_liq": s["totalValue"] * self._fx,
                "cash": s["cash"]["availableToTrade"] * self._fx, "currency": self.currency}

    def positions(self):
        out = {}
        for p in self._call("GET", "/equity/positions"):
            t = p["instrument"]["ticker"]
            if t.endswith("_US_EQ") and p.get("quantity"):
                out[t[:-len("_US_EQ")]] = {"shares": p["quantity"], "avg_cost": p["averagePricePaid"]}
        return out

    def _ticker(self, symbol):
        t = self._instruments.get(symbol)
        if not t:
            raise KeyError(f"{symbol} is not available on Trading 212")
        return t

    def place(self, ticker, side, shares, stop_price=None):
        """Market order; queued for the next open if the market is closed. stop_price is placed later (see class note)."""
        q = shares if side == "BUY" else -shares
        o = self._call("POST", "/equity/orders/market", {"ticker": self._ticker(ticker), "quantity": q, "extendedHours": False})
        return o.get("id")

    def place_stop(self, ticker, shares, stop_price):
        o = self._call("POST", "/equity/orders/stop", {"ticker": self._ticker(ticker), "quantity": -abs(shares),
                                                        "stopPrice": round(stop_price, 2), "timeValidity": "GOOD_TILL_CANCEL"})
        return o.get("id")

    def cancel_stops(self, ticker):
        t = self._ticker(ticker)
        for o in self._call("GET", "/equity/orders"):
            if o.get("instrument", {}).get("ticker", o.get("ticker")) == t and o.get("type") == "STOP":
                self._call("DELETE", f"/equity/orders/{o['id']}")
