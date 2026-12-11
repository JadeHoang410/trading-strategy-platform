# Paper trading setup on Windows (about 45 minutes, once)

The robot runs on your laptop once a day after the US market closes. It talks to **IB Gateway**, Interactive Brokers' small login app, which must be open and logged in to your **paper** account.

## 1. Get your paper account login (5 min)
1. Log in to the IBKR Client Portal (interactivebrokers.co.uk) with your normal login.
2. Go to **Settings → Account Settings → Paper Trading Account** and create or reset it.
3. Note the **paper username** (different from your normal one) and set its password. Paper account numbers start with **DU**.

## 2. Install IB Gateway (10 min)
1. Download **IB Gateway (stable)** for Windows from the Interactive Brokers website and install it.
2. Open it, choose **IB API** and **Paper Trading**, and log in with the paper username.
3. Go to **Configure → Settings → API → Settings** and check:
   - Socket port: **4002**
   - **Read-Only API: unticked** (otherwise no orders can be sent)
   - **Allow connections from localhost only: ticked**
4. Go to **Configure → Settings → Lock and Exit** and set **Auto restart**, so it stays logged in through the week. You will still need to log in again about once a week.

## 3. Get the code (10 min)
Open **Anaconda Prompt** and run:
```
cd %USERPROFILE%\Documents
git clone https://github.com/JadeHoang410/trading-strategy-platform
cd trading-strategy-platform
pip install -r requirements.txt
```

## 4. Test the connection (2 min, sends no orders)
With IB Gateway open and logged in:
```
python src\live\check_connection.py
```
You should see `Connected to DU... (PAPER)` and an account value (paper accounts start with about $1,000,000).

## 5. Dry run (5 min, sends no orders)
```
python src\live\trader.py
```
It downloads today's prices, finds the strategy's signals, applies the risk limits and prints the orders it **would** send.

## 6. First real paper orders
```
python src\live\trader.py --submit
```
Orders are market-on-open: they wait overnight and fill at the next US open (14:30 UK time). Check them in IB Gateway or the IBKR app.

## 7. Run it every weekday automatically (10 min)
1. Open `run_daily.bat` in Notepad and check that the two paths match your computer.
2. Open **Task Scheduler → Create Basic Task**: name "Trading robot", trigger **Weekly, Monday to Friday, 22:30**, action **Start a program** → choose `run_daily.bat`.
3. Under the task's **Conditions**, tick **Wake the computer to run this task**.
4. IB Gateway must be open and logged in at 22:30. Results go to `live\run_log.txt`; every order and account value goes to `live\ledger.db`.

## Safety switches
| Switch | How |
|---|---|
| Stop everything | Create an empty file `live\KILL_SWITCH`. The robot sends nothing until you delete it |
| Automatic stop | If the account falls more than 3% between runs, the robot creates `KILL_SWITCH` itself |
| Paper only | In paper mode the robot refuses to trade any account that is not a DU... paper account |
| Live trading | Blocked until `live\LIVE_SIGNOFF.md` exists. See `docs/go_live_checklist.md` |
| Risk limits | `live\config.yaml`: max 10% per position, $20,000 per order, 10 new orders a day, no stocks under $3 |

## Note on the example strategy
`strategies/ipo_drop_bounce_paper.yaml` is there only to test the plumbing: that hypothesis **failed** its backtest. Replace it in `live\config.yaml` with a strategy that has passed its holdout test.
