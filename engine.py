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
RULE_VERSION = "v3"
THRESHOLD = 100.0        # % gain over yesterday's last 5m candle close
STRIKE_BAND = 0.10       # strikes within 10% of the stock price
MIN_BASE = 2.0           # ignore options that closed below Rs 2 yesterday
MIN_ENTRY = 5.0          # Tradable: entry premium at least Rs 5
MIN_CROSS_LOTS = 10      # Tradable: lots traded in the crossing candle
TARGET_PCT = 50.0        # sell when the option is this % above the entry price
STOP_PCT = 10.0          # stop loss, % below the entry price
MAX_FILL_DELAY = 10      # minutes; for the "5 min later" comparison only
LAST_ENTRY = time(14, 30)
DAY_EXIT = time(15, 10)  # target not hit: sell at the close of the 15:10 candle
COST_PCT = 2.0           # assumed round-trip cost, % of entry premium
# -------------------------------------------------------------------
NEAR_PCT = 50.0          # "Approaching" tab, display only
MAX_CANDIDATES = 200
SESSION_START, SESSION_DONE = time(9, 15), time(15, 45)
LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "paper_trades.csv")

LOG_COLS = ["rule", "date", "symbol", "side", "strike", "expiry", "security_id",
            "primary", "tradable", "why_not", "base", "cross_time", "cross_lots",
            "lot", "entry", "stop", "target", "status", "exit_time", "exit", "ret",
            "unclear", "capital", "pnl", "pnl_delayed",
            "candle_stop", "candle_status", "candle_exit", "pnl_candle"]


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
        body = {"securityId": str(sid), "exchangeSegment": segment,
                "instrument": instrument, "interval": interval, "oi": instrument == "OPTSTK",
                "fromDate": f"{start} 09:15:00", "toDate": f"{end} 15:45:00"}
        return to_frame(self._post("candle", "/charts/intraday", body))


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
                (ch.INSTRUMENT == "OPTSTK") | ((ch.INSTRUMENT == "EQUITY") & (ch.SERIES == "EQ")))])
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
    return opts, dict(zip(e.UNDERLYING_SYMBOL, e.SECURITY_ID))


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


def run_trade(m, start, entry, level, lot, session, now, stop=None, stop_from=None):
    """One lot bought at `entry` in the 1-minute candle starting at `start`.
    Sold at the stop, the target, or the close of the 15:10 candle. When one
    minute touches both stop and target, the stop is counted (worst case).
    Default stop is STOP_PCT below entry, active at once. A given `stop` is
    active from `stop_from`."""
    end = datetime.combine(session, DAY_EXIT) + timedelta(minutes=5)
    held = m[(m.t >= start) & (m.t < end)]
    target = entry * (1 + TARGET_PCT / 100)
    if stop is None:
        stop = entry * (1 - STOP_PCT / 100)
    status = when = price = None
    unclear = "No"
    for c in held.itertuples():
        up = c.high >= target
        down = c.low <= stop and (stop_from is None or c.t >= stop_from)
        if c.t == start and c.open < level:
            # Bought partway through this minute, so its low may be from before.
            if down:
                unclear = "Yes"
                down = c.open > stop or c.close <= stop
        elif c.open >= target:
            status, when, price = "TARGET", c.t, c.open
            break
        if up and down:
            unclear = "Yes"
        if down:
            first = c.t == start
            status, when, price = "STOP", c.t, stop if first else min(stop, c.open)
            break
        if up:
            status, when, price = "TARGET", c.t, target
            break
    if status is None:
        price = held.close.iloc[-1]
        status, when = ("DAY EXIT", held.t.iloc[-1]) if now >= end else ("OPEN", None)
    price = float(price)
    return dict(status=status, exit_time=when, exit=round(price, 2), stop=round(stop, 2),
                target=round(target, 2), ret=round((price / entry - 1) * 100, 1),
                unclear=unclear, capital=round(entry * lot),
                pnl=round((price - entry) * lot - entry * lot * COST_PCT / 100))


NO_TRADE = dict(entry=None, stop=None, target=None, exit_time=None, exit=None, ret=None,
                unclear=None, capital=None, pnl=None, pnl_delayed=None,
                candle_stop=None, candle_status=None, candle_exit=None, pnl_candle=None)


def paper_trade(r, m, session, now):
    """Add the paper trade to a signal, using its 1-minute candles."""
    level = r["base"] * (1 + THRESHOLD / 100)
    m = m[(m.t.dt.date == session) & (m.t >= r["cross_time"])]
    hit = m[m.high >= level]
    if hit.empty:
        r.update(NO_TRADE, status="NO DATA")
        return
    c = hit.iloc[0]
    # Bought at the +100% price, or at the open if it opened above that.
    entry = float(max(level, c.open))
    r["entry"] = round(entry, 2)
    r.update(run_trade(m, c.t, entry, level, lot=r["lot"], session=session, now=now))
    # Same trade, but the stop is the low of the 5-minute candle that reached
    # +100%. That low is only known, and so only active, once the candle closes.
    closes = r["cross_time"] + timedelta(minutes=5)
    low = float(m[m.t < closes].low.min())
    v = run_trade(m, c.t, entry, level, r["lot"], session, now, stop=low, stop_from=closes)
    r.update(candle_stop=round(low, 2), candle_status=v["status"],
             candle_exit=v["exit"], pnl_candle=v["pnl"])
    if entry < MIN_ENTRY:
        r["tradable"], r["why_not"] = "No", ", ".join(filter(None, [r["why_not"], "premium too low"]))
    later = m[m.t >= c.t + timedelta(minutes=5)]
    if len(later) and later.t.iloc[0] - c.t <= timedelta(minutes=MAX_FILL_DELAY):
        n = later.iloc[0]
        r["pnl_delayed"] = run_trade(m, n.t, float(n.open), 0, r["lot"], session, now)["pnl"]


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


class Scanner:
    def __init__(self, dhan, master_loader=load_master, clock=now_ist, saved=saved_options):
        self.dhan, self.load, self.clock, self.saved = dhan, master_loader, clock, saved
        self.lock = threading.Lock()
        self.master = self.master_day = None
        self.cache, self.result, self.scanned = {}, None, None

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

    def _scan(self, now):
        if self.master_day != now.date():
            self.master, self.cache = self.load(), {}
            self.master_day = now.date()
        opts, eq = self.master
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
                cands.append((num(x["volume"]) * ltp, o, x))
            pc = refs[0]
            g = (ltp / pc - 1) * 100
            if not late and NEAR_PCT <= g < THRESHOLD and pc >= MIN_BASE:
                near.append(dict(symbol=o.symbol, side=o.side, strike=o.strike,
                                 chart=tv_link(o.symbol, o.expiry, o.side, o.strike),
                                 yclose=pc, premium=ltp, gain=round(g, 1),
                                 lots=round(num(x["volume"]) / o.lot)))
        cands.sort(key=lambda c: -c[0])
        dropped = max(0, len(cands) - MAX_CANDIDATES)
        cands = cands[:MAX_CANDIDATES]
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
                    df = self.dhan.candles(o.sid, "NSE_FNO", "OPTSTK", prev, session)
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
                paper_trade(r, m, session, now)
            if r["status"] == "NO DATA":
                failed += 1
            elif final:  # finished day: no need to ask again
                self.cache[key] = ((session, r["cross_time"]), m)
        rows.sort(key=lambda r: (r["cross_time"], r["gain"]), reverse=True)  # newest first
        near.sort(key=lambda r: -r["gain"])
        return dict(session=session, prev=prev, at=now, rows=rows, near=near,
                    scanned=len(opts), stocks=opts.symbol.nunique(),
                    dropped=dropped, failed=failed, final=final,
                    saved_only=not good)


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
            if c in ("cross_time", "exit_time") and v is not None:
                v = f"{v:%H:%M}"
            if c == "cross_lots":
                v = round(v, 1)
            rec[c] = "" if v is None else v
        old[(r["rule"], r["date"], str(r["security_id"]))] = rec
    tmp = path + ".tmp"
    with open(tmp, "w", newline="") as f:
        w = csv.DictWriter(f, LOG_COLS)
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
    for c in ("pnl", "pnl_delayed", "pnl_candle", "capital", "ret"):
        t[c] = pd.to_numeric(t[c], errors="coerce")
    return t


def totals(t, col="pnl"):
    status = t.candle_status if col == "pnl_candle" else t.status
    v = t[status != "OPEN"][col].dropna()
    return dict(trades=len(v), pnl=float(v.sum()),
                win=float((v > 0).mean() * 100) if len(v) else 0.0)


def by_group(t, keys):
    c = t[t.status != "OPEN"]
    if c.empty:
        return pd.DataFrame()
    g = c.groupby(keys)
    out = pd.DataFrame({"Trades": g.size(), "Target hit": g.status.apply(lambda x: (x == "TARGET").sum()),
                        "Stop hit": g.status.apply(lambda x: (x == "STOP").sum()),
                        "Wins": g.pnl.apply(lambda x: (x > 0).sum()),
                        "Capital": g.capital.sum(), "P&L": g.pnl.sum()}).reset_index()
    done = c[c.candle_status != "OPEN"]
    out["P&L candle SL"] = out[keys[0]].map(done.groupby(keys[0]).pnl_candle.sum())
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
