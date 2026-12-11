"""Risk limits that sit outside every strategy. A strategy can ask for an order; only these rules let it through."""
from dataclasses import dataclass
from pathlib import Path

KILL_SWITCH = Path(__file__).resolve().parents[2] / "live" / "KILL_SWITCH"


@dataclass
class RiskLimits:
    max_position_pct: float = 0.10       # one position at most 10% of account value
    max_gross_exposure_pct: float = 1.0  # all positions together at most 100% (no leverage)
    max_order_value: float = 20_000      # hard $ cap per order, whatever the account size
    max_daily_loss_pct: float = 0.03     # account down 3% since the last run -> kill switch
    max_new_orders_per_day: int = 10
    min_price: float = 3.0               # no penny stocks


def kill_switch_on():
    return KILL_SWITCH.exists()


def trip_kill_switch(reason):
    KILL_SWITCH.parent.mkdir(parents=True, exist_ok=True)
    KILL_SWITCH.write_text(reason)


def check_daily_loss(limits, net_liq, previous_net_liq):
    if previous_net_liq and net_liq < previous_net_liq * (1 - limits.max_daily_loss_pct):
        trip_kill_switch(f"Account fell from {previous_net_liq:,.0f} to {net_liq:,.0f} "
                         f"(more than {limits.max_daily_loss_pct:.0%}). Delete this file to resume after review.")
        return False
    return True


def approve_buys(limits, orders, net_liq, current_exposure, held):
    """orders: list of dicts with ticker, shares, ref_price. Returns (approved, rejected with reasons)."""
    approved, rejected, exposure = [], [], current_exposure
    for o in orders:
        value = o["shares"] * o["ref_price"]
        reason = None
        if o["ticker"] in held:
            reason = "already held"
        elif o["ref_price"] < limits.min_price:
            reason = f"price below ${limits.min_price}"
        elif value > limits.max_order_value:
            reason = f"order ${value:,.0f} above cap ${limits.max_order_value:,.0f}"
        elif value > limits.max_position_pct * net_liq:
            reason = f"position above {limits.max_position_pct:.0%} of account"
        elif exposure + value > limits.max_gross_exposure_pct * net_liq:
            reason = "total exposure limit"
        elif len(approved) >= limits.max_new_orders_per_day:
            reason = "daily order count limit"
        elif o["shares"] < 1:
            reason = "zero shares"
        if reason:
            rejected.append({**o, "reason": reason})
        else:
            approved.append(o)
            exposure += value
    return approved, rejected
