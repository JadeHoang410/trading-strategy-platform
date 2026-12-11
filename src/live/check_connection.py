"""First test on your laptop: can Python reach IB Gateway? Reads the account only, sends no orders.

    python src/live/check_connection.py            # IB Gateway paper (port 4002)
    python src/live/check_connection.py --port 7497   # TWS paper
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from brokers import IBKRBroker  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--port", type=int, default=4002)
a = ap.parse_args()
b = IBKRBroker(port=a.port, mode="paper").connect()
try:
    acct = b.account()
    print(f"Connected to {acct['account_id']} ({'PAPER' if b.paper else 'LIVE'})")
    print(f"Account value: ${acct['net_liq']:,.2f}   Cash: ${acct['cash']:,.2f}")
    print(f"Positions: {b.positions() or 'none'}")
finally:
    b.disconnect()
