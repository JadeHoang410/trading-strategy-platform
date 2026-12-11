# Paper trading setup on Windows with Trading 212 (about 30 minutes, once)

**Shortcut:** after step 1, put the project folder in Documents and double-click `setup_windows.bat`. It creates a separate Python environment, installs everything, opens Notepad for your key, tests the connection and does a dry run (no orders). Then double-click `schedule_daily.bat` to run the robot every weekday at 22:30. Steps 2-7 below are the same thing by hand.

The robot runs on your laptop once a day after the US market closes (21:00 UK time). It reads prices, finds the strategy's signals and sends market orders to your Trading 212 **Practice** account. Orders sent while the market is closed wait in a queue and fill when it next opens (14:30 UK time).

## 1. Create a Practice API key (5 min)
1. Open Trading 212 on the web and switch to your **Practice** account (top of the screen).
2. Go to **Settings → API (Beta) → Generate API key**.
3. Tick the permissions: account data, portfolio, orders (read and execute), metadata, history.
4. Optional but safer: restrict the key to your home IP address.
5. Copy the **API key** and the **API secret**. The secret is shown only once.

**Never paste the key or secret into a chat or a GitHub file.** It goes only in the `.env` file in step 3, which is never uploaded.

## 2. Get the code (10 min)
Open **Anaconda Prompt** and run:
```
cd %USERPROFILE%\Documents
git clone https://github.com/JadeHoang410/trading-strategy-platform
cd trading-strategy-platform
pip install -r requirements.txt
```

## 3. Save the key on your laptop (2 min)
In the `trading-strategy-platform` folder, create a file called `.env` (in Notepad: *Save as* → *All files* → `.env`) containing:
```
T212_API_KEY=paste-your-practice-key-here
T212_API_SECRET=paste-your-practice-secret-here
```

## 4. Test the connection (2 min, sends no orders)
```
python src\live\check_connection.py
```
You should see `Connected to account ... (PAPER / PRACTICE)`, your account value converted to USD, and the number of US stocks and ETFs the API can trade.

## 5. Dry run (5 min, sends no orders)
```
python src\live\trader.py
```
It downloads prices, finds the strategy's signals, applies the risk limits and prints the orders it **would** send.

## 6. First paper orders
```
python src\live\trader.py --submit
```
Check the orders in the Trading 212 app (Practice account → Orders). They fill at the next US open.

## 7. Run it every weekday automatically (10 min)
1. Open `run_daily.bat` in Notepad and check the two paths match your computer.
2. Open **Task Scheduler → Create Basic Task**: name "Trading robot", trigger **Weekly, Monday to Friday, 22:30**, action **Start a program** → choose `run_daily.bat`.
3. Under the task's **Conditions**, tick **Wake the computer to run this task**.
4. Results go to `live\run_log.txt`; every order and account value goes to `live\ledger.db`.

## How Trading 212 differs from the backtest
| | What happens | Effect |
|---|---|---|
| Entry and exit timing | Market orders queued after the close fill at the next open | Same as the backtest's `exit.at: next_open` |
| Stop-losses | Trading 212 needs the shares in the account before a sell stop can be placed, so the robot places the stop on the run after the buy fills | Unprotected from the open until ~22:30 on the first day |
| Costs | No commission; 0.15% currency conversion each way on US stocks from a GBP account | Set in the strategy: `commission_per_share: 0`, `fx_fee_bps: 15` |
| Duplicate orders | The API does not protect against sending the same order twice | The robot never retries a failed order; check the app before re-running after an error |
| Account types | API works for Invest and Stocks ISA accounts only | Use Invest (or ISA) for live |

## Safety switches
| Switch | How |
|---|---|
| Stop everything | Create an empty file `live\KILL_SWITCH`. The robot sends nothing until you delete it |
| Automatic stop | If the account falls more than 3% between runs, the robot creates `KILL_SWITCH` itself |
| Paper only | `mode: paper` in `live\config.yaml` only ever talks to the Practice server |
| Live trading | Blocked until `live\LIVE_SIGNOFF.md` exists. See `docs/go_live_checklist.md` |
| Risk limits | `live\config.yaml`: max 10% per position, $20,000 per order, 10 new orders a day, no stocks under $3 |

## Note on the example strategy
`strategies/ipo_drop_bounce_paper.yaml` is there only to test the plumbing: that hypothesis **failed** its backtest. Replace it in `live\config.yaml` with a strategy that has passed its holdout test.

## Using Interactive Brokers instead
Set `broker: ibkr` in `live\config.yaml`, run IB Gateway logged in to your paper account (API port 4002, Read-Only API unticked), and test with `python src\live\check_connection.py --broker ibkr`.
