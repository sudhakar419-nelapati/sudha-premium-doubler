"""Premium Doubler: finds F&O stock options trading >= +100% over yesterday's
last 5-minute candle, and paper-logs what happened next.
Market data only. This file contains no order endpoints."""
import base64
import csv
import io
import json
import os
import threading
import time as _time
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import requests

IST = ZoneInfo("Asia/Kolkata")
API = "https://api.dhan.co/v2"
MASTER_URL = "https://images.dhan.co/api-data/api-scrip-master-detailed.csv"

# ---- Paper-test rules. Do not change these during a test; if you must,
# change RULE_VERSION too so old and new rows are never mixed. ----
RULE_VERSION = "v5"
THRESHOLD = 100.0        # % gain over yesterday's last 5m candle close
STRIKE_BAND = 0.10       # strikes within 10% of the stock price
MIN_BASE = 2.0           # ignore options that closed below Rs 2 yesterday
MIN_ENTRY = 5.0          # Tradable: entry premium at least Rs 5
MIN_CROSS_LOTS = 10      # Tradable: lots traded in the crossing candle
EMA_LEN = 21             # stop: a 5-minute candle closing below the option's EMA21
MAX_FILL_DELAY = 10      # minutes; for the "5 min later" comparison only
LAST_ENTRY = time(14, 30)
DAY_EXIT = time(15, 10)  # still open: sell at the close of the 15:10 candle
COST_PCT = 2.0           # assumed round-trip cost, % of entry premium
# -------------------------------------------------------------------
MIN_OI_CHG = 0.5         # OI change below this % is called Neutral (label only)
NEAR_PCT = 50.0          # "Approaching" tab, display only
MAX_CANDIDATES = 200
SESSION_START, SESSION_DONE = time(9, 15), time(15, 45)
LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "paper_trades.csv")

LOG_COLS = ["rule", "date", "symbol", "side", "strike", "expiry", "security_id",
            "primary", "tradable", "why_not", "base", "cross_time", "cross_lots",
            "lot", "entry", "stop", "target", "status", "exit_time", "exit", "ret",
            "unclear", "capital", "pnl", "pnl_delayed",
            "candle_stop", "candle_status", "candle_exit", "pnl_candle",
            "close_time", "close_entry", "close_status", "close_exit", "pnl_close",
            "buildup_before", "buildup", "fut_price_chg", "fut_oi_chg",
            "opt_buildup", "opt_oi_chg", "fut_oi_x", "opt_oi_x",
            "ema_gap", "best",
            "verdict", "checks", "after3_entry", "after3_status", "pnl_after3",
            "sig_stop", "sig_status", "sig_exit", "sig_exit_time", "sig_pnl",
            "sig_15m", "sig_30m", "sig_45m", "sig_60m", "fut_at_signal",
            "pnl_15m", "pnl_30m", "pnl_45m", "pnl_60m", "pct_delayed",
            "pnl_5m", "pnl_10m", "next_entry", "next_5m", "next_10m",
            "next_15m", "next_30m", "next_45m",
            "pull_time", "pull_entry", "pull_stop", "pull_status", "pull_exit",
            "pull_exit_time", "pull_pnl", "pull_5m", "pull_10m", "pull_15m", "pull_30m", "pull_45m"]


def now_ist():
    return datetime.now(IST).replace(tzinfo=None)


class DhanError(RuntimeError):
    pass


class Dhan:
    """Read-only client with pacing: quotes 1/s, candles under 5/s."""

    def __init__(self, client_id, token):
        self.s = requests.Session()
        self.s.headers.update({"access-token": token, "client-id": client_id,
                               "Content-Type": "application/json",
                               "Accept": "application/json"})
        self.next_ok = {"quote": 0.0, "candle": 0.0}

    def _post(self, kind, path, body):
        gap = 1.2 if kind == "quote" else 0.3
        for attempt in range(4):
            wait = self.next_ok[kind] - _time.monotonic()
            if wait > 0:
                _time.sleep(wait)
            self.next_ok[kind] = _time.monotonic() + gap
            try:
                r = self.s.post(API + path, json=body, timeout=20)
            except requests.RequestException as e:
                if attempt == 3:
                    raise DhanError(f"Network error on {path}: {type(e).__name__}")
                _time.sleep(2 ** attempt)
                continue
            if r.status_code == 429 or r.status_code >= 500:
                _time.sleep(2 ** (attempt + 1))
                continue
            if r.status_code in (401, 403):
                raise DhanError("Dhan rejected the login. Access token expired or "
                                "Data API not active.")
            if r.status_code != 200:
                raise DhanError(f"Dhan {path} returned {r.status_code}: {r.text[:200]}")
            return r.json()
        raise DhanError(f"Dhan {path} kept refusing requests (rate limit or outage).")

    def quotes(self, segment, ids):
        out = {}
        for i in range(0, len(ids), 1000):
            body = {segment: [int(x) for x in ids[i:i + 1000]]}
            data = self._post("quote", "/marketfeed/quote", body).get("data") or {}
            out.update({str(k): v for k, v in (data.get(segment) or {}).items()})
        return out

    def candles(self, sid, segment, instrument, start, end, interval="5"):
        # Dhan leaves out the 9:15 candle of the first day asked for. So ask from
        # the day before and cut back to `start`.
        body = {"securityId": str(sid), "exchangeSegment": segment,
                "instrument": instrument, "interval": interval,
                "oi": instrument in ("OPTSTK", "FUTSTK"),
                "fromDate": f"{start - timedelta(days=1)} 09:15:00", "toDate": f"{end} 15:45:00"}
        df = to_frame(self._post("candle", "/charts/intraday", body))
        return df[df.t.dt.date >= start].reset_index(drop=True)


def to_frame(d):
    cols = ["open", "high", "low", "close", "volume"]
    if not d or not d.get("timestamp"):
        return pd.DataFrame({"t": pd.Series(dtype="datetime64[ns]"),
                             **{c: pd.Series(dtype=float) for c in cols + ["oi"]}})
    df = pd.DataFrame({c: d[c] for c in cols})
    oi = d.get("open_interest") or []
    df["oi"] = oi if len(oi) == len(df) else float("nan")
    ts = pd.to_datetime(pd.Series(d["timestamp"]), unit="s", utc=True)
    df.insert(0, "t", ts.dt.tz_convert(IST).dt.tz_localize(None))
    df = df[(df.t.dt.time >= SESSION_START) & (df.t.dt.time < SESSION_DONE)]
    return df.sort_values("t").drop_duplicates("t").reset_index(drop=True)


def parse_master(text_or_buf):
    need = ["EXCH_ID", "SEGMENT", "SECURITY_ID", "INSTRUMENT", "UNDERLYING_SYMBOL",
            "SERIES", "LOT_SIZE", "SM_EXPIRY_DATE", "STRIKE_PRICE", "OPTION_TYPE"]
    buf = io.StringIO(text_or_buf) if isinstance(text_or_buf, str) else text_or_buf
    try:
        parts = []
        for ch in pd.read_csv(buf, usecols=need, dtype=str, chunksize=100_000):
            parts.append(ch[(ch.EXCH_ID == "NSE") & (
                ch.INSTRUMENT.isin(["OPTSTK", "FUTSTK"]) | ((ch.INSTRUMENT == "EQUITY") & (ch.SERIES == "EQ")))])
    except ValueError as e:
        raise DhanError(f"Dhan's instrument file has changed its columns: {e}")
    m = pd.concat(parts)
    o = m[(m.INSTRUMENT == "OPTSTK") & ~m.UNDERLYING_SYMBOL.str.contains("NSETEST", na=True)]
    opts = pd.DataFrame({
        "sid": o.SECURITY_ID, "symbol": o.UNDERLYING_SYMBOL,
        "expiry": pd.to_datetime(o.SM_EXPIRY_DATE).dt.date,
        "strike": o.STRIKE_PRICE.astype(float), "side": o.OPTION_TYPE,
        "lot": o.LOT_SIZE.astype(float)}).reset_index(drop=True)
    e = m[m.INSTRUMENT == "EQUITY"].drop_duplicates("UNDERLYING_SYMBOL")
    f = m[m.INSTRUMENT == "FUTSTK"].assign(x=lambda d: pd.to_datetime(d.SM_EXPIRY_DATE).dt.date)
    futs = {}
    for r in f.sort_values("x").itertuples():
        futs.setdefault(r.UNDERLYING_SYMBOL, []).append((r.x, r.SECURITY_ID))
    return opts, dict(zip(e.UNDERLYING_SYMBOL, e.SECURITY_ID)), futs


def load_master():
    try:
        r = requests.get(MASTER_URL, timeout=90)
        r.raise_for_status()
    except requests.RequestException as e:
        raise DhanError(f"Could not download Dhan's instrument list: {type(e).__name__}")
    return parse_master(io.BytesIO(r.content))


def tv_link(symbol, expiry, side, strike):
    root = symbol.replace("&", "_").replace("-", "_")
    k = f"{strike:g}" if strike < 1e5 else f"{strike:.0f}"
    return (f"https://www.tradingview.com/chart/?symbol=NSE:{root}"
            f"{expiry:%y%m%d}{side[0]}{k}&interval=5")


def fixed_stop_trade(m, start, entry, lot, session, now, stop, stop_from):
    """Candle-low comparison. Stop is a fixed price, active from `stop_from`."""
    end = datetime.combine(session, DAY_EXIT) + timedelta(minutes=5)
    held = m[(m.t >= start) & (m.t < end)]
    hit = held[(held.t >= stop_from) & (held.low <= stop)]
    if len(hit):
        status, price, when = "STOP", min(stop, hit.open.iloc[0]), hit.t.iloc[0]
    else:
        price = held.close.iloc[-1]
        status, when = ("DAY EXIT", held.t.iloc[-1]) if now >= end else ("OPEN", None)
    return dict(status=status, exit_time=when, exit=round(float(price), 2), pnl=rupees(price, entry, lot))


def rupees(price, entry, lot):
    return round((float(price) - entry) * lot - entry * lot * COST_PCT / 100)


def ema_trade(m, five, start, entry, lot, session, now):
    """Main rule. One lot bought at `entry` in the 1-minute candle at `start`.
    Sold at the next minute's open after a 5-minute candle closes below EMA21,
    else at the close of the 15:10 candle. There is no target. EMA21 is of the
    option's own 5-minute closes, so the stop rises with the price."""
    five_min = timedelta(minutes=5)
    f = five[five.t + five_min <= now].sort_values("t").reset_index(drop=True)
    known = f.t + five_min <= start  # candles already closed when bought
    if known.sum() < EMA_LEN:
        return None
    ema = f.close.ewm(span=EMA_LEN, adjust=False).mean()
    after = f[~known & (f.t.dt.date == session)]
    under = after[after.close < ema[after.index]]
    sell = under.t.iloc[0] + five_min if len(under) else None
    end = datetime.combine(session, DAY_EXIT) + five_min
    held = m[(m.t >= start) & (m.t < end)]
    out = held[held.t >= sell] if sell is not None else held.iloc[:0]
    if len(out):
        status, when, price = "STOP", out.t.iloc[0], out.open.iloc[0]
        held = held[held.t < when]
    else:
        price = held.close.iloc[-1]
        status, when = ("DAY EXIT", held.t.iloc[-1]) if now >= end else ("OPEN", None)
    price = float(price)
    upto = f.t + five_min <= (when if when is not None else now)
    return dict(status=status, exit_time=when, exit=round(price, 2),
                best=round((max(held.high.max(), price) / entry - 1) * 100, 1),
                stop=round(float(ema[upto].iloc[-1]), 2),  # EMA21 now, or at the exit
                ema_gap=round((ema[known].iloc[-1] / entry - 1) * 100, 1),
                ret=round((price / entry - 1) * 100, 1), unclear="No",
                capital=round(entry * lot), pnl=rupees(price, entry, lot))


NO_TRADE = dict(entry=None, stop=None, target=None, exit_time=None, exit=None, ret=None,
                unclear=None, capital=None, pnl=None, pnl_delayed=None,
                candle_stop=None, candle_status=None, candle_exit=None, pnl_candle=None,
                close_time=None, close_entry=None, close_status=None, close_exit=None,
                pnl_close=None, ema_gap=None, best=None,
                verdict=None, checks=None, after3_entry=None, after3_status=None,
                pnl_after3=None, sig_stop=None, sig_status=None, sig_exit=None,
                sig_exit_time=None, sig_pnl=None, sig_15m=None, sig_30m=None, sig_45m=None,
                sig_60m=None, pnl_15m=None, pnl_30m=None, pnl_45m=None, pnl_60m=None, pct_delayed=None,
                pnl_5m=None, pnl_10m=None, next_entry=None, next_5m=None, next_10m=None,
                next_15m=None, next_30m=None, next_45m=None, pull_time=None,
                pull_entry=None, pull_stop=None, pull_status=None, pull_exit=None,
                pull_exit_time=None, pull_pnl=None, pull_5m=None, pull_10m=None,
                pull_15m=None, pull_30m=None, pull_45m=None)


def close_entry_trade(m, five, level, lot, session, now):
    """Comparison only: wait for a 5-minute candle to CLOSE at or above +100%,
    then buy at the next minute's open. Same EMA21 stop and day exit."""
    out = dict(close_time=None, close_entry=None, close_exit=None, pnl_close=None)
    closes = m.groupby(m.t.dt.floor("5min")).close.last()
    for t, close in closes.items():
        end = t + timedelta(minutes=5)
        if t.time() > LAST_ENTRY or now < end:
            break
        if close < level:
            continue
        out["close_time"] = t
        later = m[m.t >= end]
        if len(later) and later.t.iloc[0] - end <= timedelta(minutes=5):
            n = later.iloc[0]
            v = ema_trade(m, five, n.t, float(n.open), lot, session, now)
            return dict(out, close_entry=round(float(n.open), 2), close_status=v["status"],
                        close_exit=v["exit"], pnl_close=v["pnl"])
        gone = now > end + timedelta(minutes=6)
        return dict(out, close_status="NO ENTRY" if gone else "WAITING")
    last = datetime.combine(session, LAST_ENTRY) + timedelta(minutes=5)
    return dict(out, close_status="NO ENTRY" if now >= last else "WAITING")


def holding(m, start, entry, lot, session, now, name, times=(15, 30, 45, 60)):
    """Rupees from simply holding for so many minutes, stop or no stop."""
    out, last = {}, datetime.combine(session, DAY_EXIT) + timedelta(minutes=5)
    for k in times:
        end = start + timedelta(minutes=k)
        if end <= now and end <= last:
            out[f"{name}_{k}m"] = rupees(m[(m.t >= start) & (m.t < end)].close.iloc[-1], entry, lot)
    return out


HOLD = (5, 10, 15, 30, 45)


def hold_fields(m, start, entry, lot, session, now):
    """Holding times for the trade at exactly +100%, and for the same trade
    bought at the next minute's open, which is nearer to what a person gets."""
    out = holding(m, start, entry, lot, session, now, "pnl", HOLD + (60,))
    later = m[m.t > start]
    if len(later) and later.t.iloc[0] - start <= timedelta(minutes=5):
        n = later.iloc[0]
        out["next_entry"] = round(float(n.open), 2)
        out.update(holding(m, n.t, float(n.open), lot, session, now, "next", HOLD))
    return out


def hold_table(t):
    """Average result per trade, same money in each, for every holding time."""
    rows = []
    for k in HOLD:
        a = (t[f"pnl_{k}m"] / t.capital * 100).dropna()
        b = (t[f"next_{k}m"] / (t.next_entry * t.lot) * 100).dropna()
        if len(a):
            rows.append({"Hold": f"{k} min", "Trades": len(a), "Win %": round((a > 0).mean() * 100),
                         "Avg %": round(a.mean(), 1), "Median %": round(a.median(), 1),
                         "Without best 5 %": round(a.sort_values()[:-5].mean(), 1) if len(a) > 5 else None,
                         "Win % (1 min later)": round((b > 0).mean() * 100) if len(b) else None,
                         "Avg % (1 min later)": round(b.mean(), 1) if len(b) else None})
    return pd.DataFrame(rows)


def signal_trade(m, start, entry, stop, lot, session, now):
    """The trade shown in the dashboard: bought right after the signal, stop at
    the low of the signal (3rd) candle, else sold at the close of the 15:10
    candle. The 15/30/45/60-minute figures are simply holding for that long,
    stop or no stop, so the holding times can be compared."""
    v = fixed_stop_trade(m, start, entry, lot, session, now, stop, start)
    out = dict(sig_stop=round(stop, 2), sig_status=v["status"], sig_pnl=v["pnl"],
               sig_exit=None if v["status"] == "OPEN" else v["exit"], sig_exit_time=v["exit_time"])
    return dict(out, **holding(m, start, entry, lot, session, now, "sig"))


def three_candle_verdict(m, five, t, entry, lot, session, now):
    """Label only. Read when the 3rd candle closes, the 100% candle being the 1st:
      Volume: candles 2 and 3 average more than candle 1
      Price:  candle 3 closes above the entry price
      OI:     neither candle 2 nor 3 has premium down with OI up (sellers adding)
    3 of 3 = STRONG BUY, 2 = WATCH, else AVOID. Also records buying at the next
    minute's open, whatever the label, so the labels can be compared fairly."""
    step = timedelta(minutes=5)
    out = dict({k: None for k in NO_TRADE if k.startswith("sig_")}, verdict="WAIT", checks=None,
               after3_entry=None, after3_status=None, pnl_after3=None)
    ready = t + 3 * step
    if now < ready:
        return out
    f = five.drop_duplicates("t").set_index("t").sort_index()
    f = f[f.index < ready]
    times = [t - step, t, t + step, t + 2 * step]
    vol = f.volume.reindex(times).fillna(0)
    close = f.close.reindex(times[1:], method="ffill")
    if "oi" not in f or not (f.oi > 0).any():
        return dict(out, verdict="NO OI")
    oi = f.oi.where(f.oi > 0).ffill().reindex(times[1:], method="ffill")
    volume = (vol.iloc[2] + vol.iloc[3]) / 2 > vol.iloc[1]
    price = close.iloc[2] > entry
    sellers = any(close.iloc[i] < close.iloc[i - 1] and oi.iloc[i] > oi.iloc[i - 1] for i in (1, 2))
    score = int(volume) + int(price) + int(not sellers)
    word = lambda x: "yes" if x else "no"
    out.update(verdict={3: "STRONG BUY", 2: "WATCH"}.get(score, "AVOID"),
               checks=f"Volume {word(volume)} / Price {word(price)} / OI {word(not sellers)}")
    later = m[m.t >= ready]
    if len(later) and later.t.iloc[0] - ready <= step:
        n = later.iloc[0]
        v = ema_trade(m, five, n.t, float(n.open), lot, session, now)
        if v:
            out.update(after3_entry=round(float(n.open), 2), after3_status=v["status"],
                       pnl_after3=v["pnl"])
            out.update(signal_trade(m, n.t, float(n.open), float(f.low.iloc[-1]), lot, session, now))
    return out


PULL_EMA = 5


def ema_pullback(m, five, cross, lot, session, now):
    """Side test: after +100%, buy the moment the price comes back to EMA5.
    Live, price and EMA5 meet exactly at the last closed candle's EMA5, so that
    is the buying level and it is known beforehand.
      Buy:  after the 100% candle closes, and while the last closed candle is at
            or above EMA5, at that level (or at the open if it opens below it).
      Exit: at the next minute's open after a 5-minute candle closes below EMA5,
            the buying candle included. Once the buying candle has closed, a break
            of its low exits at once. Else the 15:10 close."""
    step, out = timedelta(minutes=5), {k: None for k in NO_TRADE if k.startswith("pull_")}
    f = five[five.t + step <= now].sort_values("t").reset_index(drop=True)
    if (f.t <= cross).sum() < PULL_EMA:
        return dict(out, pull_status="NO EMA")
    f["ema"] = f.close.ewm(span=PULL_EMA, adjust=False).mean()
    end = datetime.combine(session, DAY_EXIT) + step
    last = datetime.combine(session, LAST_ENTRY) + step
    day = m[(m.t >= cross + step) & (m.t < end)]
    start = entry = slot = None
    for t, g in day[day.t < last].groupby(day.t.dt.floor("5min")):
        closed = f[f.t + step <= t]
        if closed.empty or closed.t.iloc[-1] < cross or closed.close.iloc[-1] < closed.ema.iloc[-1]:
            continue
        level = float(closed.ema.iloc[-1])
        hit = g[g.low <= level]
        if len(hit):
            start, entry, slot = hit.t.iloc[0], float(min(level, hit.open.iloc[0])), t
            break
    if start is None:
        return dict(out, pull_status="NO TOUCH" if now >= last else "WAITING")
    out["pull_time"] = start
    if entry < MIN_ENTRY:
        return dict(out, pull_status="TOO CHEAP")
    under = f[(f.t >= slot) & (f.t.dt.date == session) & (f.close < f.ema)]
    sell = under.t.iloc[0] + step if len(under) else None
    low = float(day[(day.t >= slot) & (day.t < slot + step)].low.min()) if now >= slot + step else None
    status = price = when = None
    for x in day[day.t >= start].itertuples():
        if sell is not None and x.t >= sell:
            status, price = "EMA5 EXIT", x.open
        elif low is not None and x.t >= slot + step and x.low <= low:
            status, price = "STOP", min(low, x.open)
        if status:
            when = x.t
            break
    if status is None:
        price = day.close.iloc[-1]
        status, when = ("DAY EXIT", day.t.iloc[-1]) if now >= end else ("OPEN", None)
    out.update(pull_entry=round(entry, 2), pull_status=status, pull_pnl=rupees(price, entry, lot),
               pull_stop=None if low is None else round(low, 2),
               pull_exit=None if status == "OPEN" else round(float(price), 2), pull_exit_time=when)
    out.update(holding(m, start, entry, lot, session, now, "pull", HOLD))
    return out


def pull_table(t):
    """Result with the stop, and of simply holding, same money in every trade."""
    done = t[t.pull_status.isin(["STOP", "EMA5 EXIT", "DAY EXIT"])]
    money, rows = t.pull_entry * t.lot, []
    cols = [("EMA5 exit rule", "pull_pnl", done)] + [(f"Sell after {k} min", f"pull_{k}m", t) for k in HOLD]
    for name, col, g in cols:
        x = (g[col] / money[g.index] * 100).dropna()
        if len(x):
            rows.append({"Exit": name, "Trades": len(x), "Win %": round((x > 0).mean() * 100),
                         "Avg %": round(x.mean(), 1), "Median %": round(x.median(), 1),
                         "Without best 5 %": round(x.sort_values()[:-5].mean(), 1) if len(x) > 5 else None})
    return pd.DataFrame(rows)


def paper_trade(r, m, five, session, now):
    """Add the paper trade to a signal: 1-minute candles `m` for fills, and
    5-minute candles `five` for EMA21."""
    level = r["base"] * (1 + THRESHOLD / 100)
    m = m[(m.t.dt.date == session) & (m.t >= r["cross_time"])]
    hit = m[m.high >= level]
    if hit.empty:
        r.update(NO_TRADE, status="NO DATA")
        return
    c, lot = hit.iloc[0], r["lot"]
    # Bought at the +100% price, or at the open if it opened above that.
    entry = float(max(level, c.open))
    main = ema_trade(m, five, c.t, entry, lot, session, now)
    if main is None:  # no stop can be worked out, so no trade
        r.update(NO_TRADE, status="NO EMA", tradable="No",
                 why_not=", ".join(filter(None, [r["why_not"], "too few candles for EMA21"])))
        return
    r.update(main, entry=round(entry, 2))
    r.update(hold_fields(m, c.t, entry, lot, session, now))
    r.update(ema_pullback(m, five, r["cross_time"], lot, session, now))
    # Comparison: stop at the low of the 5-minute candle that reached +100%,
    # known, and so active, only once that candle closes.
    closes = r["cross_time"] + timedelta(minutes=5)
    low = float(m[m.t < closes].low.min())
    v = fixed_stop_trade(m, c.t, entry, lot, session, now, low, closes)
    r.update(candle_stop=round(low, 2), candle_status=v["status"],
             candle_exit=v["exit"], pnl_candle=v["pnl"])
    r.update(close_entry_trade(m, five, level, lot, session, now))
    r.update(three_candle_verdict(m, five, r["cross_time"], entry, lot, session, now))
    if entry < MIN_ENTRY:
        r["tradable"], r["why_not"] = "No", ", ".join(filter(None, [r["why_not"], "premium too low"]))
    later = m[m.t >= c.t + timedelta(minutes=5)]
    if len(later) and later.t.iloc[0] - c.t <= timedelta(minutes=MAX_FILL_DELAY):
        n = later.iloc[0]
        v = ema_trade(m, five, n.t, float(n.open), lot, session, now)
        r["pnl_delayed"], r["pct_delayed"] = v["pnl"], round(v["pnl"] / v["capital"] * 100, 2)


def evaluate(df, session, prev_session, lot, now):
    """Find the +100% signal in one contract's 5m candles.
    Returns None when it has no valid base or never reached the threshold."""
    y, d = df[df.t.dt.date == prev_session], df[df.t.dt.date == session]
    if y.empty or d.empty:
        return None
    base = float(y.close.iloc[-1])
    if base < MIN_BASE:
        return None
    level = base * (1 + THRESHOLD / 100)
    hit = d[d.high >= level]
    if hit.empty:
        return None
    c = hit.iloc[0]
    r = dict(NO_TRADE, base=base, last=float(d.close.iloc[-1]), day_high=float(d.high.max()),
             cross_time=c.t, cross_lots=c.volume / lot, lot=lot, status="NOT TRADED",
             lots_candle=d.volume.mean() / lot,
             cross_turnover=float(d[d.t <= c.t].volume.sum() * c.close))
    why = []
    if c.t.time() > LAST_ENTRY:
        r["status"] = "TOO LATE"
        why.append("too late")
    done = now >= c.t + timedelta(minutes=5)
    if done and r["cross_lots"] < MIN_CROSS_LOTS:
        why.append("thin volume")
    r["tradable"] = "No" if why else ("Yes" if done else "Wait")
    r["why_not"] = ", ".join(why)
    return r


def buildup_name(price_chg, oi_chg):
    """Standard reading of price and OI change since yesterday's last candle."""
    if price_chg is None or oi_chg is None:
        return None
    if abs(oi_chg) < MIN_OI_CHG or price_chg == 0:
        return "Neutral"
    if price_chg > 0:
        return "Long build-up" if oi_chg > 0 else "Short covering"
    return "Short build-up" if oi_chg > 0 else "Long unwinding"


def change_at(frames, session, prev, t, include):
    """(price %, OI %) from yesterday's last candle to the candle at t, or to
    the one before it if include is False. Price is from the first frame. OI is
    summed over all, so positions rolled to next month do not look like exits."""
    old = new = 0.0
    price = None
    for i, df in enumerate(frames):
        y = df[(df.t.dt.date == prev) & (df.oi > 0)]
        d = df[(df.t.dt.date == session) & ((df.t <= t) if include else (df.t < t))]
        d = d[d.oi > 0]
        if i == 0:
            if y.empty or d.empty:
                return None, None
            price = (d.close.iloc[-1] / y.close.iloc[-1] - 1) * 100
        elif y.empty:
            continue
        old += y.oi.iloc[-1]
        new += d.oi.iloc[-1] if len(d) else y.oi.iloc[-1]
    return round(price, 2), round((new / old - 1) * 100, 2)


def oi_delta_x(frames, t):
    """OI change in the candle at t, divided by the average size of the 5-minute
    OI change over the 20 candles before it. +3 = OI added at 3x the usual pace,
    -3 = OI removed at 3x the usual pace."""
    step = oi_total(frames).diff().dropna()
    usual = step[step.index < t].tail(20).abs()
    if t not in step.index or len(usual) < 10 or usual.mean() == 0:
        return None
    return round(float(step[t] / usual.mean()), 1)


def oi_total(frames):
    """OI summed over contracts at each candle, carrying the last value forward."""
    parts = [d[d.oi > 0].drop_duplicates("t").set_index("t").oi for d in frames if "oi" in d]
    parts = [p for p in parts if len(p)]
    if not parts:
        return pd.Series(dtype=float, index=pd.DatetimeIndex([]))
    return pd.concat(parts, axis=1).sort_index().ffill().dropna().sum(axis=1)


def times_usual(x):
    """Each value against the average size of the 20 before it."""
    usual = x.abs().shift(1).rolling(20, min_periods=10).mean()
    return (x / usual.where(usual > 0)).round(1)


def profile(option, futures, t, lot, now):
    """One row per finished 5-minute candle from the 100% candle to the close.
    Labels compare each candle with the one before it, not with yesterday."""
    o = option.drop_duplicates("t").set_index("t")
    out = pd.DataFrame({"price": o.close, "price_chg": (o.close.pct_change() * 100).round(1),
                        "volume": (o.volume / lot).round(1), "volume_x": times_usual(o.volume)})
    oi = oi_total([option]).reindex(o.index).ffill()
    out["oi"], out["oi_chg"] = (oi / lot).round(1), (oi.diff() / lot).round(1)
    out["oi_x"] = times_usual(oi.diff())
    names = ["fut_price", "fut_chg", "fut_oi_chg", "fut_oi_x", "fut_label"]
    out[names] = None
    if futures and len(futures[0]):
        f = futures[0].drop_duplicates("t").set_index("t").close
        step = oi_total(futures).diff()
        out["fut_price"] = f.reindex(o.index)
        out["fut_chg"] = (f.pct_change() * 100).round(2).reindex(o.index)
        out["fut_oi_chg"] = (step / lot).round(1).reindex(o.index)
        out["fut_oi_x"] = times_usual(step).reindex(o.index)
        out["fut_label"] = [candle_label(p, q) for p, q in zip(out.fut_chg, out.fut_oi_chg)]
    out.insert(7, "label", [candle_label(p, q) for p, q in zip(out.price_chg, out.oi_chg)])
    keep = (out.index >= t) & (out.index.date == t.date()) & (out.index + timedelta(minutes=5) <= now)
    out = out[keep]
    out.insert(0, "time", [f"{x:%H:%M}" for x in out.index])
    return out.reset_index(drop=True)


def candle_label(price_chg, oi_chg):
    if pd.isna(price_chg) or pd.isna(oi_chg):
        return None
    if price_chg == 0 or oi_chg == 0:
        return "Neutral"
    if price_chg > 0:
        return "Long build-up" if oi_chg > 0 else "Short covering"
    return "Short build-up" if oi_chg > 0 else "Long unwinding"


def fetch_profile(dhan, futs, r, now):
    """r needs symbol, security_id, lot, date and cross_time ('HH:MM')."""
    t = datetime.fromisoformat(f"{r['date']} {r['cross_time']}")
    day, start = t.date(), t.date() - timedelta(days=8)
    option = dhan.candles(r["security_id"], "NSE_FNO", "OPTSTK", start, day)
    if option.empty:
        raise DhanError("Dhan has no candles for this option now.")
    live = [sid for x, sid in futs if x >= day][:2]
    futures = [dhan.candles(sid, "NSE_FNO", "FUTSTK", start, day) for sid in live]
    return profile(option, futures, t, float(r["lot"]), now)


def buildup(dhan, futs, option, session, prev, t):
    """Build-up fields for one signal. Uses the two nearest futures months."""
    live = [sid for x, sid in futs if x >= session][:2]
    frames = [dhan.candles(sid, "NSE_FNO", "FUTSTK", prev, session) for sid in live]
    out = dict(NO_BUILDUP)
    if frames:
        out["buildup_before"] = buildup_name(*change_at(frames, session, prev, t, False))
        p, o = change_at(frames, session, prev, t, True)
        out.update(fut_price_chg=p, fut_oi_chg=o, buildup=buildup_name(p, o),
                   fut_oi_x=oi_delta_x(frames, t))
        near = frames[0][(frames[0].t <= t) & (frames[0].t.dt.date == session)]
        if len(near):
            out["fut_at_signal"] = float(near.close.iloc[-1])
    if "oi" not in option:
        return out
    p, o = change_at([option], session, prev, t, True)
    out.update(opt_oi_chg=o, opt_buildup=buildup_name(p, o), opt_oi_x=oi_delta_x([option], t))
    return out


NO_BUILDUP = dict.fromkeys(["buildup_before", "buildup", "fut_price_chg", "fut_oi_chg",
                            "opt_buildup", "opt_oi_chg", "fut_oi_x", "opt_oi_x", "fut_at_signal"])


def pick_primary(rows):
    """One contract per stock and side, using only what was known at the cross:
    first to cross, then most rupees traded up to that candle."""
    best = {}
    for r in rows:
        key = (r["symbol"], r["side"])
        rank = (r["cross_time"], -r["cross_turnover"])
        if key not in best or rank < best[key][0]:
            best[key] = (rank, r)
    chosen = {id(v[1]) for v in best.values()}
    for r in rows:
        r["primary"] = "Yes" if id(r) in chosen else "No"
    return rows


def num(x):
    try:
        return float(x or 0)
    except (TypeError, ValueError):
        return 0.0


def usable_refs(quotes):
    """Which quote fields still hold the PREVIOUS day's close? After hours Dhan
    can roll them to today's close. The official close is an average, so it still
    differs a little from the last price: only a day-sized gap counts."""
    found = {"close": [], "net": []}
    for x in quotes.values():
        ltp, close = num(x.get("last_price")), num((x.get("ohlc") or {}).get("close"))
        if ltp <= 0 or num(x.get("volume")) <= 0:
            continue
        found["close"].append(abs(close / ltp - 1) if close > 0 else 0)
        found["net"].append(abs(num(x.get("net_change")) / ltp))
    return {k for k, v in found.items() if v and pd.Series(v).median() > 0.05}


def saved_options(session):
    """Contracts already in paper_trades.csv for this session."""
    log = read_log()
    log = log[(log.rule == RULE_VERSION) & (log.date.astype(str) == str(session))]
    return pd.DataFrame({"sid": log.security_id.astype(str), "symbol": log.symbol,
                         "expiry": pd.to_datetime(log.expiry).dt.date,
                         "strike": log.strike.astype(float), "side": log.side,
                         "lot": pd.to_numeric(log.lot)}).dropna()


def atm_screen(opts, quotes, stocks, ids, prev_ok):
    """One row per stock: the CE and PE nearest its opening price, side by side.
    Uses quotes the scan already has. Max % is the day's high against yesterday."""
    rows = []
    for symbol, g in opts.groupby("symbol"):
        x = stocks.get(str(ids.get(symbol))) or {}
        ref = num((x.get("ohlc") or {}).get("open")) or num(x.get("last_price"))
        if ref <= 0:
            continue
        strike = min(sorted(g.strike.unique()), key=lambda k: abs(k - ref))
        row = {"Stock": symbol, "Stock Open": ref, "ATM Strike": strike}
        for side in ("CE", "PE"):
            o = g[(g.strike == strike) & (g.side == side)]
            q = (quotes.get(str(o.sid.iloc[0])) or {}) if len(o) else {}
            h, ltp, vol = q.get("ohlc") or {}, num(q.get("last_price")), num(q.get("volume"))
            prev = num(h.get("close")) if prev_ok else 0
            row[f"{side} LTP"] = ltp or None
            row[f"{side} Change %"] = round((ltp / prev - 1) * 100, 1) if prev > 0 and ltp > 0 else None
            row[f"{side} Max %"] = round((num(h.get("high")) / prev - 1) * 100, 1) if prev > 0 and vol > 0 else None
            row[f"{side} Volume"] = int(vol)
            row[f"{side} Contracts"] = int(vol / o.lot.iloc[0]) if len(o) else 0
        rows.append(row)
    return rows


class Scanner:
    def __init__(self, dhan, master_loader=load_master, clock=now_ist, saved=saved_options, limit=MAX_CANDIDATES):
        self.dhan, self.load, self.clock, self.saved = dhan, master_loader, clock, saved
        self.limit = limit  # None = check every option, for the evening run
        self.lock = threading.Lock()
        self.master = self.master_day = None
        self.cache, self.result, self.scanned = {}, None, None
        self.market = None  # last scanned options and their quotes, for the evening log

    def sessions(self, now):
        # Nifty candles tell us the last two trading days, holidays included.
        df = self.dhan.candles(13, "IDX_I", "INDEX",
                               now.date() - timedelta(days=12), now.date())
        days = sorted(set(df.t.dt.date))
        if len(days) < 2:
            raise DhanError("Dhan returned no recent Nifty candles.")
        return days[-1], days[-2]

    def scan(self, max_age=100):
        with self.lock:
            now = self.clock()
            if self.scanned and (now - self.scanned).total_seconds() < max_age:
                return self.result
            self.result = self._scan(now)
            self.scanned = self.clock()
            return self.result

    def _need_master(self, now):
        if self.master_day != now.date():
            self.master, self.cache = self.load(), {}
            self.master_day = now.date()

    def detail(self, r):
        """5-minute profile of one signal, fetched at most once per candle."""
        with self.lock:
            now = self.clock()
            self._need_master(now)
            old = str(r["date"]) != str(now.date()) or now.time() >= SESSION_DONE
            key = ("profile", str(r["security_id"]), str(r["date"]))
            bucket = "final" if old else (now.hour, now.minute // 5)
            hit = self.cache.get(key)
            if hit is None or hit[0] != bucket:
                hit = (bucket, fetch_profile(self.dhan, self.master[2].get(r["symbol"], []), r, now))
                self.cache[key] = hit
            return hit[1]

    def _scan(self, now):
        self._need_master(now)
        opts, eq, _ = self.master
        session, prev = self.sessions(now)
        opts = opts[opts.expiry >= session]
        # nearest expiry of each stock
        opts = opts[opts.expiry == opts.groupby("symbol").expiry.transform("min")]
        ids = {s: eq[s] for s in opts.symbol.unique() if s in eq}
        q = self.dhan.quotes("NSE_EQ", list(ids.values()))
        lo, hi = {}, {}
        for s, sid in ids.items():
            x = q.get(str(sid)) or {}
            p = [v for v in (num(x.get("last_price")), num((x.get("ohlc") or {}).get("close"))) if v > 0]
            if p:
                lo[s], hi[s] = min(p) * (1 - STRIKE_BAND), max(p) * (1 + STRIKE_BAND)
        opts = opts[opts.symbol.isin(list(lo))]
        opts = opts[(opts.strike >= opts.symbol.map(lo)) & (opts.strike <= opts.symbol.map(hi))]
        oq = self.dhan.quotes("NSE_FNO", list(opts.sid))
        if not oq:
            raise DhanError("Dhan returned no option quotes.")
        self.market = (opts, oq)
        late = now.date() > session or now.time() >= time(15, 25)
        if now.date() > session:
            good = set()  # overnight: Dhan's previous close is not reliable
        else:
            good = usable_refs(oq) if late else {"close", "net"}
        saved = self.saved(session) if late else None
        if not good and not len(saved):
            raise DhanError(
                f"The market is closed and Dhan no longer gives the close before {session}, so "
                "doubled options cannot be found now, and none were saved. "
                "Live scanning starts at 9:15 on the next trading day.")
        cands, near = [], []
        for o in opts.itertuples():
            x = oq.get(str(o.sid))
            if not x or num(x.get("volume")) <= 0:
                continue
            h = x.get("ohlc") or {}
            ltp, high = num(x.get("last_price")), num(h.get("high"))
            refs = [num(h.get("close"))] if "close" in good else []
            if "net" in good and x.get("net_change") is not None:
                refs.append(round(ltp - num(x["net_change"]), 2))
            refs = [v for v in refs if v > 0]
            if not refs or high <= 0:
                continue
            # Loose first pass only. Yesterday's real candle decides below.
            # 0.8: the official close can differ from the last candle.
            if high >= 0.8 * (1 + THRESHOLD / 100) * min(refs) and high >= MIN_BASE * 2:
                cands.append((num(x["volume"]) * ltp + (1e15 if high >= 0.95 * 2 * min(refs) else 0), o, x))
            pc = refs[0]
            g = (ltp / pc - 1) * 100
            if not late and NEAR_PCT <= g < THRESHOLD and pc >= MIN_BASE:
                near.append(dict(symbol=o.symbol, side=o.side, strike=o.strike,
                                 chart=tv_link(o.symbol, o.expiry, o.side, o.strike),
                                 yclose=pc, premium=ltp, gain=round(g, 1),
                                 lots=round(num(x["volume"]) / o.lot)))
        cands.sort(key=lambda c: -c[0])
        limit = self.limit or len(cands)
        dropped = max(0, len(cands) - limit)
        cands = cands[:limit]
        if saved is not None:  # always recheck what was logged during the day
            have = {str(o.sid) for _, o, _ in cands}
            cands += [(0, o, oq.get(o.sid) or {}) for o in saved.itertuples() if o.sid not in have]
        rows, failed = [], 0
        final = now.date() > session or now.time() >= SESSION_DONE
        bucket = "final" if final else (now.hour, now.minute // 5)
        for _, o, x in cands:
            key = self.cache.get(o.sid)
            stale = key is None or key[0] != (session, bucket)
            if not stale and evaluate(key[1], session, prev, o.lot, now) is None:
                # Not doubled in the stored candles, but the live high has moved
                # past them to +100%: fetch again now, not at the next candle.
                old = key[1][key[1].t.dt.date == prev]
                stale = len(old) > 0 and num((x.get("ohlc") or {}).get("high")) >= \
                    old.close.iloc[-1] * (1 + THRESHOLD / 100)
            if stale:
                try:
                    df = self.dhan.candles(o.sid, "NSE_FNO", "OPTSTK",
                                           min(prev, session - timedelta(days=8)), session)
                except DhanError as e:
                    if "login" in str(e):
                        raise
                    failed += 1
                    continue
                self.cache[o.sid] = key = ((session, bucket), df)
            r = evaluate(key[1], session, prev, o.lot, now)
            if r is None:
                continue
            ltp = num(x.get("last_price")) or r["last"]
            dep = x.get("depth") or {}
            bid = num((dep.get("buy") or [{}])[0].get("price"))
            ask = num((dep.get("sell") or [{}])[0].get("price"))
            r.update(rule=RULE_VERSION, date=str(session), symbol=o.symbol, side=o.side,
                     strike=o.strike, expiry=str(o.expiry), security_id=o.sid,
                     chart=tv_link(o.symbol, o.expiry, o.side, o.strike), premium=ltp,
                     gain=round((ltp / r["base"] - 1) * 100, 1),
                     max_gain=round((r["day_high"] / r["base"] - 1) * 100, 1),
                     spread=round((ask - bid) / ask * 100, 1) if bid > 0 and ask > 0 else None)
            rows.append(r)
        pick_primary(rows)
        for r in rows:
            if r["primary"] != "Yes" or r["status"] == "TOO LATE":
                continue
            key = "1m" + str(r["security_id"])
            closed = self.cache.get(key)
            if closed is not None and closed[0] == (session, r["cross_time"]):
                m = closed[1]
            else:
                try:
                    m = self.dhan.candles(r["security_id"], "NSE_FNO", "OPTSTK",
                                          session, session, interval="1")
                except DhanError as e:
                    if "login" in str(e):
                        raise
                    m = to_frame(None)
            if m.empty:
                r["status"] = "NO DATA"
            else:
                paper_trade(r, m, self.cache[r["security_id"]][1], session, now)
            if r["status"] == "NO DATA":
                failed += 1
            elif final:  # finished day: no need to ask again
                self.cache[key] = ((session, r["cross_time"]), m)
        for r in rows:
            r.update(NO_BUILDUP)
            # Read once, when the 100% candle has closed; then kept.
            if r["primary"] != "Yes" or now < r["cross_time"] + timedelta(minutes=5):
                continue
            key = ("buildup", r["security_id"], r["cross_time"])
            if key not in self.cache:
                try:
                    got = buildup(self.dhan, self.master[2].get(r["symbol"], []),
                                  self.cache[r["security_id"]][1], session, prev, r["cross_time"])
                except DhanError as e:
                    if "login" in str(e):
                        raise
                    continue  # stays blank, tried again on the next scan
                if got["buildup"] is None and now < r["cross_time"] + timedelta(minutes=15):
                    r.update(got)
                    continue
                self.cache[key] = got
            r.update(self.cache[key])
        rows.sort(key=lambda r: (r["cross_time"], r["gain"]), reverse=True)  # newest first
        near.sort(key=lambda r: -r["gain"])
        return dict(session=session, prev=prev, at=now, rows=rows, near=near,
                    scanned=len(opts), stocks=opts.symbol.nunique(),
                    dropped=dropped, failed=failed, final=final,
                    saved_only=not good, atm=atm_screen(opts, oq, q, ids, "close" in good))


def save_log(rows, path=LOG_FILE):
    """Insert or update by rule+date+contract. Older sessions are never altered."""
    old = {}
    if os.path.exists(path):
        with open(path, newline="") as f:
            for r in csv.DictReader(f):
                old[(r["rule"], r["date"], r["security_id"])] = r
    for r in rows:
        if r["status"] == "NO DATA":  # never overwrite a good row with a failed fetch
            continue
        rec = {}
        for c in LOG_COLS:
            v = r.get(c)
            if c in ("cross_time", "exit_time", "close_time", "sig_exit_time",
                     "pull_time", "pull_exit_time") and v is not None:
                v = f"{v:%H:%M}"
            if c == "cross_lots":
                v = round(v, 1)
            rec[c] = "" if v is None else v
        old[(r["rule"], r["date"], str(r["security_id"]))] = rec
    tmp = path + ".tmp"
    with open(tmp, "w", newline="") as f:
        w = csv.DictWriter(f, LOG_COLS, extrasaction="ignore")
        w.writeheader()
        w.writerows(sorted(old.values(), key=lambda r: (r["date"], str(r["cross_time"]), r["symbol"])))
    os.replace(tmp, path)


def market_not_open(now):
    return now.time() < SESSION_START or now.weekday() >= 5


def saved_session(path=None):
    """The last logged session, rebuilt from paper_trades.csv with no Dhan calls."""
    log = read_log(path) if path else read_log()
    log = log[log.rule == RULE_VERSION]
    if log.empty:
        return None
    day = log[log.date.astype(str) == log.date.astype(str).max()]
    rows = []
    for r in day.astype(object).where(day.notna(), None).to_dict("records"):
        expiry = pd.Timestamp(r["expiry"])
        r.update(cross_time=pd.Timestamp(f"{r['date']} {r['cross_time']}"),
                 why_not=r["why_not"] or "", strike=float(r["strike"]),
                 chart=tv_link(r["symbol"], expiry, r["side"], float(r["strike"])))
        rows.append(r)
    rows.sort(key=lambda r: r["cross_time"], reverse=True)
    return dict(session=str(day.date.iloc[0]), rows=rows, near=[])


def read_log(path=LOG_FILE):
    if not os.path.exists(path):
        return pd.DataFrame(columns=LOG_COLS)
    return pd.read_csv(path).reindex(columns=LOG_COLS)


def trades(log):
    """The paper trades that count: one per stock and side per day, tradable."""
    t = log[(log.rule == RULE_VERSION) & (log.primary == "Yes") & (log.tradable == "Yes")].copy()
    for c in ("pnl", "pnl_delayed", "pnl_candle", "pnl_close", "pnl_after3", "sig_pnl",
              "sig_15m", "sig_30m", "sig_45m", "sig_60m", "capital", "ret",
              "lot", "pnl_5m", "pnl_10m", "pnl_15m", "pnl_30m", "pnl_45m", "next_entry", "next_5m",
              "next_10m", "next_15m", "next_30m", "next_45m", "pull_entry", "pull_pnl",
              "pull_5m", "pull_10m", "pull_15m", "pull_30m", "pull_45m"):
        t[c] = pd.to_numeric(t[c], errors="coerce")
    return t


STATUS = {"pnl_candle": "candle_status", "pnl_close": "close_status",
          "pnl_after3": "after3_status", "sig_pnl": "sig_status"}


def totals(t, col="pnl"):
    status = t[STATUS.get(col, "status")]
    v = t[status != "OPEN"][col].dropna()
    return dict(trades=len(v), pnl=float(v.sum()),
                win=float((v > 0).mean() * 100) if len(v) else 0.0)


RULES = [("EMA21 stop (main rule)", "pnl"), ("Candle-low stop", "pnl_candle"),
         ("Buy after candle close", "pnl_close"),
         ("Bought 5 min later", "pnl_delayed")]


def compare(t):
    """All rules side by side, on trades that have finished under each rule."""
    out = []
    for name, col in RULES:
        v = totals(t, col)
        status = t[STATUS.get(col, "status")]
        x = t[status != "OPEN"][col].dropna()
        out.append({"Rule": name, "Trades": v["trades"], "Win %": round(v["win"]),
                    "P&L Rs": round(v["pnl"]), "Worst trade Rs": x.min() if len(x) else None})
    return pd.DataFrame(out)


def by_verdict(t):
    """Did the 3-candle label separate winners from losers? All bought right
    after the label, so every row is a trade that could really be taken."""
    rows = []
    for name in ("STRONG BUY", "WATCH", "AVOID"):
        g = t[t.verdict == name]
        a = totals(g, "sig_pnl")
        if len(g):
            done = g[g.sig_status != "OPEN"]
            rows.append({"Signal": name, "Closed trades": a["trades"], "Win %": round(a["win"]),
                         "P&L Rs": round(a["pnl"]), "Worst trade Rs": done.sig_pnl.min(),
                         "15M P&L": g.sig_15m.sum(), "30M P&L": g.sig_30m.sum(),
                         "45M P&L": g.sig_45m.sum(), "1H P&L": g.sig_60m.sum(),
                         "P&L with EMA21 stop": round(totals(g, "pnl_after3")["pnl"])})
    return pd.DataFrame(rows)


def strong_by_day(t):
    g = t[(t.verdict == "STRONG BUY") & (t.sig_status != "OPEN") & t.sig_pnl.notna()].groupby("date")
    return pd.DataFrame({"Trades": g.size(), "Wins": g.sig_pnl.apply(lambda x: (x > 0).sum()),
                         "P&L Rs": g.sig_pnl.sum()}).reset_index().rename(columns={"date": "Date"}).iloc[::-1]


def option_name(r):
    """'1300 CE', plus how far the strike was from the future at the signal."""
    text = f"{float(r['strike']):g} {r['side']}"
    fut = num(r.get("fut_at_signal"))
    if not fut > 0:
        return text
    away = (float(r["strike"]) / fut - 1) * 100 * (1 if r["side"] == "CE" else -1)
    return text + (" ATM" if abs(away) <= 1 else f" {'OTM' if away > 0 else 'ITM'} {abs(away):.0f}%")


def by_setup(t):
    """P&L by option side and futures build-up at the signal."""
    t = t[t.buildup.notna()]
    g = by_group(t.assign(setup=t.side + " · " + t.buildup.astype(str)), ["setup"])
    return g if g.empty else g.rename(columns={"setup": "Setup"}).sort_values("Trades", ascending=False)


def by_group(t, keys):
    c = t[t.status != "OPEN"]
    if c.empty:
        return pd.DataFrame()
    g = c.groupby(keys)
    out = pd.DataFrame({"Trades": g.size(), "Stop hit": g.status.apply(lambda x: (x == "STOP").sum()),
                        "Wins": g.pnl.apply(lambda x: (x > 0).sum()),
                        "Capital": g.capital.sum(), "P&L": g.pnl.sum()}).reset_index()
    done = c[c.candle_status != "OPEN"]
    out["P&L candle SL"] = out[keys[0]].map(done.groupby(keys[0]).pnl_candle.sum())
    done = c[c.close_status != "OPEN"]
    out["P&L after close"] = out[keys[0]].map(done.groupby(keys[0]).pnl_close.sum(min_count=1))
    out["P&L %"] = (out["P&L"] / out["Capital"] * 100).round(1)
    return out


def token_info(token):
    """Client ID and expiry written inside a Dhan token; (None, None) if unreadable."""
    try:
        part = token.split(".")[1]
        d = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
        cid = d.get("dhanClientId")
        exp = d.get("exp")
        exp = datetime.fromtimestamp(exp, IST).replace(tzinfo=None) if exp else None
        return (str(cid) if cid else None), exp
    except (IndexError, ValueError, TypeError, AttributeError, OverflowError, OSError):
        return None, None


def credentials(secrets=None):
    from dotenv import load_dotenv
    here = os.path.dirname(os.path.abspath(__file__))
    load_dotenv(os.path.join(here, "config", ".env"))
    load_dotenv(os.path.join(here, ".env"))
    get = lambda k: (secrets or {}).get(k) or os.getenv(k)
    cid, tok = get("DHAN_CLIENT_ID"), get("DHAN_ACCESS_TOKEN")
    if not cid or not tok:
        raise DhanError("Set DHAN_CLIENT_ID and DHAN_ACCESS_TOKEN in config/.env "
                        "or in Streamlit secrets.")
    return str(cid), str(tok)
