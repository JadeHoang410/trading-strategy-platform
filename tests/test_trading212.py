"""Trading 212 connection against a fake server: URLs, login header, order signs, symbol mapping, no retries."""
import base64
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src" / "live"))
from brokers import Trading212Broker  # noqa: E402


class Resp:
    def __init__(self, data, code=200):
        self.data, self.status_code, self.content, self.text = data, code, b"x", str(data)

    def json(self):
        return self.data


class FakeServer:
    def __init__(self, fail_orders=False):
        self.calls, self.fail_orders = [], fail_orders

    def request(self, method, url, headers=None, json=None, timeout=None):
        self.calls.append((method, url, headers, json))
        path = url.split("/api/v0")[1]
        if path == "/equity/account/summary":
            return Resp({"id": 123, "currency": "GBP", "totalValue": 1000.0, "cash": {"availableToTrade": 400.0}})
        if path == "/equity/positions":
            return Resp([{"instrument": {"ticker": "ARM_US_EQ"}, "quantity": 5, "averagePricePaid": 120.0},
                         {"instrument": {"ticker": "VODl_EQ"}, "quantity": 100, "averagePricePaid": 0.7}])
        if path == "/equity/orders/market":
            return Resp({"error": "boom"}, 408) if self.fail_orders else Resp({"id": 77})
        if path == "/equity/orders/stop":
            return Resp({"id": 88})
        if path == "/equity/orders" and method == "GET":
            return Resp([{"id": 88, "type": "STOP", "ticker": "ARM_US_EQ"}, {"id": 89, "type": "STOP", "ticker": "X_US_EQ"}])
        if method == "DELETE":
            return Resp({})
        return Resp({}, 404)


def broker(mode="paper", **kw):
    return Trading212Broker(mode=mode, key="k", secret="s", session=FakeServer(**kw), fx_rate=1.25,
                            instruments={"ARM": "ARM_US_EQ", "X": "X_US_EQ"}).connect()


def test_paper_uses_practice_server_and_basic_auth():
    b = broker()
    method, url, headers, _ = b.session.calls[0]
    assert url.startswith("https://demo.trading212.com/api/v0/")
    assert headers["Authorization"] == "Basic " + base64.b64encode(b"k:s").decode()


def test_live_uses_live_server():
    assert broker("live").session.calls[0][1].startswith("https://live.trading212.com/")


def test_account_converted_to_usd_and_us_positions_only():
    b = broker()
    assert b.account()["net_liq"] == 1250.0 and b.account()["cash"] == 500.0
    assert b.positions() == {"ARM": {"shares": 5, "avg_cost": 120.0}}


def test_buy_positive_sell_negative():
    b = broker()
    b.place("ARM", "BUY", 3)
    b.place("ARM", "SELL", 3)
    bodies = [c[3] for c in b.session.calls if c[1].endswith("/orders/market")]
    assert [x["quantity"] for x in bodies] == [3, -3] and bodies[0]["ticker"] == "ARM_US_EQ"


def test_stop_is_sell_side_gtc():
    b = broker()
    b.place_stop("ARM", 5, 101.234)
    body = [c[3] for c in b.session.calls if c[1].endswith("/orders/stop")][0]
    assert body == {"ticker": "ARM_US_EQ", "quantity": -5, "stopPrice": 101.23, "timeValidity": "GOOD_TILL_CANCEL"}


def test_cancel_stops_only_for_that_ticker():
    b = broker()
    b.cancel_stops("ARM")
    deleted = [c[1] for c in b.session.calls if c[0] == "DELETE"]
    assert len(deleted) == 1 and deleted[0].endswith("/equity/orders/88")


def test_unknown_symbol_refused():
    with pytest.raises(KeyError):
        broker().place("NOPE", "BUY", 1)


def test_failed_order_is_not_retried():
    b = broker(fail_orders=True)
    with pytest.raises(RuntimeError):
        b.place("ARM", "BUY", 1)
    assert sum(1 for c in b.session.calls if c[1].endswith("/orders/market")) == 1


def test_missing_keys_explained(monkeypatch):
    monkeypatch.delenv("T212_API_KEY", raising=False)
    monkeypatch.delenv("T212_API_SECRET", raising=False)
    with pytest.raises(RuntimeError, match=".env"):
        Trading212Broker()


class LimitedOnce(FakeServer):
    def __init__(self):
        super().__init__()
        self.hit = False

    def request(self, method, url, headers=None, json=None, timeout=None):
        if not self.hit and url.endswith("/account/summary"):
            self.hit = True
            self.calls.append((method, url, headers, json))
            return Resp({}, 429)
        return super().request(method, url, headers, json, timeout)


def test_rate_limited_read_is_retried():
    b = Trading212Broker(key="k", secret="s", session=LimitedOnce(), fx_rate=1.0, instruments={}).connect()
    assert b.account_id == 123


def test_rate_limited_order_is_not_retried():
    class Limited(FakeServer):
        def request(self, method, url, headers=None, json=None, timeout=None):
            if url.endswith("/orders/market"):
                self.calls.append((method, url, headers, json))
                return Resp({}, 429)
            return super().request(method, url, headers, json, timeout)
    b = Trading212Broker(key="k", secret="s", session=Limited(), fx_rate=1.0, instruments={"ARM": "ARM_US_EQ"}).connect()
    with pytest.raises(RuntimeError, match="Rate limited"):
        b.place("ARM", "BUY", 1)
    assert sum(1 for c in b.session.calls if c[1].endswith("/orders/market")) == 1
