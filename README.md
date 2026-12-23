# Premium Doubler (paper only)

Lists F&O stock options up 100% or more from yesterday's last 5-minute candle.
It has no order code.

## Run in IntelliJ
1. Unzip, then File > Open > the `premium-doubler` folder (Python plugin needed).
2. File > Project Structure > SDK: add a new Python virtual environment.
3. Copy your existing `config/.env` into this project's `config` folder. It needs
   `DHAN_CLIENT_ID=...` and `DHAN_ACCESS_TOKEN=...`
4. In the Terminal tab: `pip install -r requirements.txt pytest`
5. Offline check, no Dhan calls: `python -m pytest tests`
6. First live check: `python run_log.py`
7. Dashboard: `streamlit run app.py` (not the green Run button on app.py)

## Run on Streamlit Cloud
Push to a private repo, set main file `app.py`, and add the same two names in Secrets.
Cloud storage is wiped on restart, so download `paper_trades.csv` from the Paper log
tab and commit it, or run `python run_log.py` on the laptop each evening.

You can also leave the token out of Secrets and paste it in the left sidebar. With
`APP_PIN` set, the app remembers it until the app restarts.

Optional: add `APP_PIN = "..."` in Secrets. The dashboard then asks for it before
loading anything, so a public link does not expose it or use your Dhan quota.

## Paper rule v5
- Base: close of yesterday's last 5-minute candle, at least Rs 2.
- Universe: nearest expiry, strikes within 10% of the stock price.
- Buy: 1 lot when the option reaches +100%, up to the 14:30 candle. If it opened above
  that, the opening price of that minute is used.
- Sell: no target. Stop loss when a 5-minute candle closes below the option's own EMA21, sold
  at the next minute's open; else the close of the 15:10 candle.
- `best` = highest gain while the trade was open, recorded to choose a target later.
- `ema_gap` = how far EMA21 was below the entry price when bought: the rough risk.
- Options with fewer than 21 earlier 5-minute candles are not traded (`NO EMA`).
- P&L: rupees for 1 lot after 2% assumed cost.
- Compared on the same trades: stop at the low of the 100% candle; buying after a 5-minute
  candle closes above +100%; buying 5 minutes later.
- Signal (label only, made from 3 trades, unproven): read when the 3rd candle closes. Volume:
  candles 2-3 average above candle 1. Price: candle 3 closes above entry. OI: no premium fall
  with OI rising. 3 of 3 = STRONG BUY, 2 = WATCH, else AVOID. `pnl_after3` = bought at that time.
- Signal trade (the CE and PE tables): bought at the next minute's open after the 3rd candle
  closes; stop at that candle's low; else the close of the 15:10 candle. `sig_15m` to `sig_60m`
  = holding for that long, ignoring the stop. The main rule v5 is still logged unchanged.
- Build-up (label only, never a filter): stock futures price and OI against yesterday's last
  candle, read when the 100% candle closes. OI is this month plus next month, so expiry-week
  rollover is not mistaken for exits. OI change under 0.5% = Neutral.
- OI delta x: OI change in the 100% candle divided by the average 5-minute OI change over
  the 20 candles before it. +3 = added at 3 times the usual pace, -3 = removed.
- Tradable: 10+ lots in the signal candle and entry premium of Rs 5 or more.
- One trade per stock and side: the first strike to reach +100%.

## Daily research log
`python run_log.py` after 3:45 pm also writes `logs/<date>_signals.csv` and
`logs/<date>_candles.csv`. They only record; they never change a trade.
- `before_` columns were known before the signal candle: the only ones usable as filters.
- `sig_` columns were known when that candle closed: usable only for a later entry.
- `after_` columns are results.

## Raw OI and volume
Each evening `run_log.py` also saves `logs/<date>_raw.csv.gz` (whole-day 5-minute candles with
volume and OI for every F&O stock, its two nearest futures, and every option that doubled or
came close) and `logs/<date>_market.csv.gz` (end-of-day volume and OI of all scanned options).
Stocks that did not double are kept on purpose: without them no pattern can be proved.

## 5-min detail
Volume and OI for every 5-minute candle from the 100% candle onwards. Saved each evening in
`logs/<date>_profile.csv`, so any past day can be opened. If a day is not saved, the app
asks Dhan for it, which works only until that option expires.

## Limits
- Run `run_log.py` the same evening. Overnight, Dhan can drop the previous close, and only
  options already in `paper_trades.csv` can then be rechecked.
- Options that did not trade yesterday have no base and are left out.
- On corporate-action days (split, bonus) strikes are adjusted, so gains can be false.
- Dhan allows one quote request per second per account. Running this beside another
  Dhan app can slow both.
