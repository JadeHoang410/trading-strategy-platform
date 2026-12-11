# Strategy lab: test a trading hypothesis before it touches real money

A platform for turning a trading idea into rules, backtesting it honestly, and only then trading it through Trading 212 (or Interactive Brokers). Strategies are short YAML files: change the formula or filters and re-run, with no code changes. The same engine will drive paper trading and then live trading.

> **Disclaimer:** a personal research and portfolio project, not investment advice. Backtests are not a guarantee of future results; the example strategy failed its own test. Use paper trading before risking real money.

**First hypothesis tested: "Buy a new US IPO after a 10% one-day fall, hold 5 days." Rejected.**

| | Development years (2016-2022) | Holdout years (2023-2026), looked at once |
|---|---|---|
| Strategy total return | -35% | **-67%** |
| S&P 500 (SPY) total return | +116% | +102% |
| Trades | 1,055 | 583 |
| Median trade after costs | -2.2% | -3.6% |
| Win rate | 43% | 40% |
| Average trade, and is it different from zero? | +0.5% (p = 0.78: no) | **-1.7% (p = 0.006: reliably negative)** |
| IPOs the backtest cannot see (delisted, no prices) | **51%** | 10% |

- **The development years' positive average is a lottery ticket.** Five trades carry it, including AMTD Digital's 2022 meme spike (+1,672% in one trade). Without the 5 best trades, the average trade loses 1.4%.
- **Tuning didn't rescue it.** I tried 30 variants on development years only (falls of 10/15/20%, holding 1-20 days, with and without a 15% stop). No variant had a positive median trade, and every variant lost money once its 5 best trades were removed. The best on paper (buy after a 20% fall) lost 20% in the holdout while the S&P 500 doubled.
- **The development years flatter every IPO strategy.** Half the IPOs from 2015-2022 have no price data, because they were delisted, and they are probably the ones that kept falling. Every result above for those years is likely better than reality would have been.
- **What the data says instead:** after a 10% fall, new IPOs tend to *keep* falling for a week. Trading that means short-selling new IPOs, with high borrow costs and squeeze risk (see AMTD), so it's not a strategy I would run.

The platform did its job: it rejected an idea before it cost money.

![Dashboard](docs/dashboard.png)

## How it works

```
strategies/*.yaml  ──►  features  ──►  signal engine  ──►  backtester  ──►  metrics vs S&P 500
 (your hypothesis)    (src/features)    (filters at       (next-open entry,    (development years;
                                         day t close)      costs, exits)        holdout once)
                                                                   │
                                             same signals ──► risk limits ──► broker: paper ──► live
```

A strategy is a file like this:

```yaml
name: ipo_drop_bounce
universe: ipo
universe_filters: [deal_size_musd >= 50, ipo_price >= 5]
filters:                       # all true at the close -> buy at the next open
  - trading_days_since_ipo >= 5
  - days_since_ipo <= 365
  - ret_1d <= -0.10
  - dollar_volume_20d >= 2e6
exit: {hold_days: 5, stop_loss: null, take_profit: null}
sizing: {per_position: 0.10, max_positions: 10}
costs: {commission_per_share: 0.005, min_commission: 1.0, slippage_bps: 25}
periods:
  development: [2016-01-01, 2022-12-31]
  holdout: [2023-01-01, 2026-11-30]
```

Filters can use any feature in `src/features.py`: returns, gaps, volume ratio, moving averages, RSI, drawdown from high, days since IPO, return since IPO price, deal size. Formulas may only use feature names, numbers and operators; anything else is rejected.

## Rules that keep the backtest honest

| Risk | What the platform does |
|---|---|
| Seeing the future | Signals use data up to day t's close; trades happen at day t+1's open. Tested: changing a future price never changes today's features |
| Ignoring costs | Commission (IBKR Pro: $0.005 a share, $1 minimum; Trading 212: none), currency conversion (Trading 212: 0.15% each way) and slippage on both sides |
| Tuning until something works | Tuning runs on development years only. The holdout runs only on request, and the dashboard logs every look at it |
| Luck from many tries | The sweep reports how many variants were tried, plus each variant's median trade and its result without the 5 best trades |
| Missing companies | Counts the IPOs the data cannot see, and warns when more than 20% are missing |
| Reused tickers | An IPO is dropped if its first price is more than 7 days from the IPO date (the ticker may now belong to a different company) |
| Delisted mid-trade | The position is sold at the last available price and flagged |

## Run it

```bash
pip install -r requirements.txt
python src/data.py                                   # IPO calendar (Nasdaq) + prices (Yahoo), cached
python src/run.py strategies/ipo_drop_bounce.yaml    # development years
python src/sweep.py strategies/ipo_drop_bounce.yaml  # 30 variants, development years only
python src/run.py strategies/ipo_drop_bounce.yaml --holdout   # once, at the end
streamlit run app.py                                 # dashboard
python -m pytest tests                               # 31 tests: engine, trading run, Trading 212 connection
python src/live/trader.py                            # daily run, dry (add --submit to send orders)
```

## Roadmap

| Phase | Status |
|---|---|
| 1. Strategy files, features, backtester, sweep, holdout | Done |
| 2. Dashboard: edit a strategy, backtest, holdout log | Done |
| 3. Paper trading: daily run after the US close → today's signals → risk limits → orders queued for the next open in a Trading 212 Practice account (or IBKR paper); ledger of every order and fill | Built and tested against a simulated broker and a fake Trading 212 server; laptop setup: [`docs/paper_trading_setup.md`](docs/paper_trading_setup.md) |
| 4. Live, small: blocked in code until a sign-off file exists; checklist with a pre-agreed switch-off rule | [`docs/go_live_checklist.md`](docs/go_live_checklist.md) |
| More universes | S&P 500 and ETFs (needs a survivorship-free member list) |

## Paper and live trading (phase 3)

The same strategy files drive a daily trading run (`src/live/trader.py`), scheduled after the US close:

1. **Kill switch check:** a file `live/KILL_SWITCH` stops all orders. The run creates it automatically if the account falls more than 3% between runs.
2. **Account check:** paper mode only ever talks to the Trading 212 Practice server (or, with IBKR, refuses any account that isn't a `DU...` paper account). Live mode is blocked until a sign-off file exists.
3. **Reconcile:** works out which of yesterday's orders filled and which positions were sold or stopped out.
4. **Exits:** positions that have reached their holding period are sold at the next open.
5. **Entries:** today's signals are sized, then pass risk limits (10% per position, $20,000 per order, 10 orders a day, no stocks under $3, no leverage). They go out as market orders queued for the next open. If the strategy has a stop-loss, it is placed as soon as the shares are held. A failed order is logged and never retried automatically, because the Trading 212 API doesn't protect against duplicate orders.
6. **Record:** every order, rejection and account value goes into `live/ledger.db`.

Live orders can only fill at the open, so backtests of live strategies use `exit.at: next_open` (sell at the open after the holding period) and the live run refuses strategies without it. **31 tests** cover the engine, a full buy → hold → sell cycle against a simulated broker, the kill switch, the daily loss limit, risk rejections, stale data, broker errors, and the Trading 212 connection against a fake server (practice vs live server, login header, buy and sell signs, stops, no retries).

## Limits

- **Free data.** Yahoo Finance has no prices for most delisted stocks, the main reason for the survivorship warning. A paid survivorship-free source (e.g. Norgate, CRSP) would remove it.
- **Daily data only.** Fills at the open and close are assumed, with slippage. Real fills on volatile IPOs can be worse.
- **No short-selling or borrow costs** in the engine yet.
- **IPO calendar:** Nasdaq's calendar from 2015; SPACs are excluded by name, which may miss a few.

## Files

| | |
|---|---|
| `src/data.py` | IPO calendar, prices, survivorship check |
| `src/features.py` | Features available to strategies |
| `src/backtest.py` | Engine: signals, entries, exits, costs, formula safety |
| `src/metrics.py` | Results vs S&P 500, trade statistics |
| `src/run.py`, `src/sweep.py` | Run one strategy; sweep variants |
| `app.py` | Streamlit dashboard |
| `strategies/` | Strategy files |
| `outputs/<strategy>/` | Trades, equity curve, by-year results, summary, chart |
| `tests/test_engine.py` | Look-ahead, costs, exits, stop loss, position limits, formula safety |
| `src/live/` | Daily trading run, risk limits, broker connections (simulated, Trading 212, Interactive Brokers), connection check |
| `live/config.yaml` | Paper or live, port, which strategies, risk limits |
| `tests/test_trader.py`, `tests/test_trading212.py` | Full trading cycle against a simulated broker; safety switches; Trading 212 connection against a fake server |
