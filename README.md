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

## Paper rule v3
- Base: close of yesterday's last 5-minute candle, at least Rs 2.
- Universe: nearest expiry, strikes within 10% of the stock price.
- Buy: 1 lot when the option reaches +100%, up to the 14:30 candle. If it opened above
  that, the opening price of that candle is used.
- Sell: target +50% or stop loss -10% on the entry price, else the close of the 15:10
  candle. Checked on 1-minute candles. If a minute touches both, it counts as a stop.
- Second stop tracked on the same trades: low of the 5-minute candle that reached +100%,
  active once that candle closes (no stop before that).
- `unclear` = Yes in the log: the 1-minute candle cannot prove what came first.
- P&L: rupees for 1 lot after 2% assumed cost.
- "If bought 5 min later": same rule, bought about 5 minutes after the signal.
- Tradable: 10+ lots in the signal candle and entry premium of Rs 5 or more.
- One trade per stock and side: the first strike to reach +100%.

## Daily research log
`python run_log.py` after 3:45 pm also writes `logs/<date>_signals.csv` and
`logs/<date>_candles.csv`. They only record; they never change a trade.
- `before_` columns were known before the signal candle: the only ones usable as filters.
- `sig_` columns were known when that candle closed: usable only for a later entry.
- `after_` columns are results.

## Limits
- Run `run_log.py` the same evening. Overnight, Dhan can drop the previous close, and only
  options already in `paper_trades.csv` can then be rechecked.
- Options that did not trade yesterday have no base and are left out.
- On corporate-action days (split, bonus) strikes are adjusted, so gains can be false.
- Dhan allows one quote request per second per account. Running this beside another
  Dhan app can slow both.
