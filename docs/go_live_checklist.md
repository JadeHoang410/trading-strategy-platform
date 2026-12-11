# Go-live checklist

Live mode stays blocked until `live/LIVE_SIGNOFF.md` exists. Create it only when every line below is true, and copy the list into it with your answers.

| # | Check | Evidence |
|---|---|---|
| 1 | Strategy beat the S&P 500 after costs on development years **and** on the holdout, viewed once | `outputs/<strategy>/holdout/summary.json`; dashboard holdout log |
| 2 | Median trade positive and average trade positive without the 5 best trades | Dashboard |
| 3 | Fewer than 20% of the universe unseen (survivorship) | Dashboard warning |
| 4 | At least 1 month (ideally 3) of paper trading, at least 20 closed trades | `live/ledger.db`, table `lots` |
| 5 | Paper results within the range the backtest suggests (average trade, win rate) | Compare `lots` with the backtest's trades |
| 6 | No unexplained rejected or unfilled orders in the last 2 weeks | `live/ledger.db`, table `orders` |
| 7 | Kill switch tested: created the file, confirmed no orders were sent | `runs` table shows "stopped" |
| 8 | Starting amount small enough to lose entirely; risk limits lowered for live (e.g. max order $2,000) | `live/config.yaml` |
| 9 | Switch-off rule written down in advance, e.g. "stop if live loses more than 10%, or 3 months below the backtest's worst quarter" | This file |

Then in `live/config.yaml` set `mode: live`, and in `.env` replace the Practice key with a key created in your **real-money** Trading 212 account (Invest or Stocks ISA). With Interactive Brokers: port **4001** and your live login in IB Gateway.
