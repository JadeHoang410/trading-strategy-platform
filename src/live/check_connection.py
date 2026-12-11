"""First test on your laptop: can Python reach your broker? Reads the account only, sends no orders.

    python src/live/check_connection.py                    # Trading 212 Practice account (keys in .env)
    python src/live/check_connection.py --broker ibkr      # Interactive Brokers paper via IB Gateway
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from trader import make_broker  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--broker", default="trading212", choices=["trading212", "ibkr"])
ap.add_argument("--port", type=int, default=4002)
a = ap.parse_args()
b = make_broker({"broker": a.broker, "mode": "paper", "connection": {"port": a.port}}).connect()
try:
    acct = b.account()
    print(f"Connected to account {acct['account_id']} ({'PAPER / PRACTICE' if b.paper else 'LIVE'})")
    print(f"Account value: ${acct['net_liq']:,.2f} (converted to USD)   Cash: ${acct['cash']:,.2f}")
    print(f"Positions: {b.positions() or 'none'}")
    if hasattr(b, "_instruments"):
        print(f"US stocks and ETFs tradable through the API: {len(b._instruments):,}")
finally:
    b.disconnect()
