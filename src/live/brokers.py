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
