"""Strategy lab: write a hypothesis as a strategy file, backtest it, and only then look at the holdout.

    streamlit run app.py
"""
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st
import yaml

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))
from features import FEATURES  # noqa: E402
from metrics import by_year  # noqa: E402
from run import backtest  # noqa: E402

STRATS = ROOT / "strategies"
LOG = ROOT / "outputs" / "holdout_log.csv"

st.set_page_config(page_title="Strategy lab", layout="wide")
st.title("Strategy lab")
st.caption("Write the hypothesis as rules → backtest on development years → look at the holdout once → paper trade.")

files = sorted(p.name for p in STRATS.glob("*.yaml"))
left, right = st.columns([2, 3])

with left:
    choice = st.selectbox("Strategy file", files)
    text = st.text_area("Strategy (edit and save as a new file to keep the original)",
                        (STRATS / choice).read_text(), height=520)
    new_name = st.text_input("Save as", value=choice)
    if st.button("Save"):
        yaml.safe_load(text)  # fails loudly on invalid YAML
        (STRATS / new_name).write_text(text)
        st.success(f"Saved {new_name}")
    with st.expander("Features you can use in filters"):
        st.table(pd.DataFrame(FEATURES.items(), columns=["Feature", "Meaning"]))


def config_hash(s):
    keep = {k: v for k, v in s.items() if k not in ("description", "periods")}
    return hashlib.sha1(json.dumps(keep, sort_keys=True, default=str).encode()).hexdigest()[:10]


def show(strategy, period):
    with st.spinner(f"Backtesting {period} years..."):
        trades, equity, s, bench = backtest(strategy, period)
    b = bench.reindex(equity.index).ffill()
    c = st.columns(5)
    c[0].metric("Return a year", f"{s['cagr']:.1%}", f"{s['cagr'] - s['spy_cagr']:+.1%} vs S&P 500")
    c[1].metric("Sharpe", f"{s['sharpe']:.2f}", f"S&P 500 {s['spy_sharpe']:.2f}", delta_color="off")
    c[2].metric("Worst fall", f"{s['max_drawdown']:.0%}", f"S&P 500 {s['spy_max_drawdown']:.0%}", delta_color="off")
    c[3].metric("Trades", s["trades"], f"win rate {s.get('win_rate', 0):.0%}", delta_color="off")
    c[4].metric("Median trade", f"{s.get('median_trade_net', 0):.1%}", f"p = {s.get('avg_trade_p_value', 1):.2f}", delta_color="off")
    st.line_chart(pd.DataFrame({"Strategy": equity / equity.iloc[0], "S&P 500": b / b.iloc[0]}))
    sv = s["survivorship"]
    if sv["share_unseen"] > 0.2:
        st.warning(f"{sv['share_unseen']:.0%} of IPOs in scope have no price data (mostly delisted). "
                   "The backtest cannot see them, so results are likely too good.")
    else:
        st.info(f"{sv['share_unseen']:.0%} of IPOs in scope have no price data.")
    if len(trades) > 5:
        n = trades.net_return.sort_values()
        st.write(f"Average trade **{n.mean():.2%}**; without the 5 best trades **{n.iloc[:-5].mean():.2%}**.")
    st.subheader("By year")
    st.dataframe(by_year(trades).style.format({"avg_net": "{:.2%}", "median_net": "{:.2%}", "win_rate": "{:.0%}"}))
    st.subheader("Trades")
    st.dataframe(trades, height=260)


with right:
    try:
        strategy = yaml.safe_load(text)
    except yaml.YAMLError as e:
        st.error(f"Strategy file is not valid YAML: {e}")
        st.stop()
    tab_dev, tab_hold = st.tabs(["Development", "Holdout"])
    with tab_dev:
        if st.button("Backtest development years", type="primary"):
            try:
                show(strategy, "development")
            except ValueError as e:
                st.error(str(e))
    with tab_hold:
        h = config_hash(strategy)
        log = pd.read_csv(LOG) if LOG.exists() else pd.DataFrame(columns=["time", "name", "config_hash"])
        seen = int((log.config_hash == h).sum())
        st.write("The holdout years are the test you only get once. Every look is logged; "
                 "after the first, the holdout is no longer an unseen test for this exact strategy.")
        if seen:
            st.warning(f"This exact strategy's holdout has been viewed {seen} time(s) before.")
        if st.checkbox("I have finished tuning on the development years") and st.button("Run holdout"):
            pd.concat([log, pd.DataFrame([{"time": datetime.now().isoformat(timespec="seconds"),
                                           "name": strategy["name"], "config_hash": h}])]).to_csv(LOG, index=False)
            show(strategy, "holdout")
