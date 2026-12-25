"""Pattern A signals on screen, live and for saved days. Display only.

The official record is still made by run_log.py in the evening. The rule comes
from patterns.py and is not repeated or changed here.

Few requests: the main scan already holds every option's high, low and volume.
Only a PE whose low is over 30% below its high can have signalled, so candles are
fetched for those alone, at most once per 5-minute candle."""
from datetime import datetime, time, timedelta

import numpy as np
import pandas as pd

import engine as en
import patterns

SLOTS, IX, N = patterns.SLOTS, patterns.IX, patterns.N
RULE = patterns.RULES["P2"]
LIMIT = 45  # most candle requests in one refresh


def grid(df):
    """One option's 5-minute candles of one day as slot arrays."""
    k = df.t.dt.floor("5min").dt.strftime("%H:%M").map(IX)
    z = k.notna()
    out = {}
    for c in ("open", "high", "low", "close", "volume"):
        a = np.full(N, np.nan)
        a[k[z].astype(int).values] = df[c][z].values
        out[c] = a
    return out


def follow(df, lot, prev_close, now=None):
    """The option's Pattern A trade so far, or None. `now` = only candles closed by then."""
    if now is not None:
        df = df[df.t.dt.floor("5min") + timedelta(minutes=5) <= now]
    if df.empty or not prev_close >= 2:
        return None
    g = grid(df)
    o, h, l, c, v = (g[x] for x in ("open", "high", "low", "close", "volume"))
    closed = N if now is None else sum(1 for s in SLOTS if datetime.combine(now.date(), time.fromisoformat(s))
                                       + timedelta(minutes=5) <= now)
    top = np.fmax.accumulate(np.nan_to_num(h))
    traded = np.cumsum(np.nan_to_num(v)) / lot
    for s in range(IX[RULE["window"][0]] - 1, IX[RULE["window"][1]]):
        if not c[s] >= 5 or traded[s] < 100 or not 1 - c[s] / top[s] > .30 or not (c[s] / o[s] - 1) * 100 <= -10:
            continue
        k = s + 1
        if k < closed and not o[k] > 0:
            continue  # no candle after it: the rule waits for the next signal
        r = dict(signal=SLOTS[s], day_high=top[s], fall=(c[s] / o[s] - 1) * 100, below=(1 - c[s] / top[s]) * 100,
                 buy_time=SLOTS[k], buy=None, sell_time=None, sell=None, last=None, status="BUY NOW")
        avg = lambda j: (h[j] + l[j] + c[j]) / 3
        j0 = next((j for j in range(k, min(k + 3, N - 1)) if v[j] > 0), None)
        if j0 is None:
            return None if closed >= k + 3 else r
        end = min(j0 + RULE["hold"] - 1, N - 1)
        r.update(buy_time=SLOTS[j0], buy=avg(j0), sell_time=SLOTS[min(end + 1, N - 1)], status="HOLDING")
        r["last"] = pd.Series(c).ffill().iloc[-1]
        j = next((j for j in range(j0 + 1, N) if v[j] > 0 and (j > end or j == N - 1)), None)
        if j is not None:
            r.update(sell_time=SLOTS[j], sell=avg(j), last=None, status="SOLD")
        return r
    return None


def finish(rows):
    """Adds P&L after 2% cost and puts the newest signal first."""
    for r in rows:
        x = r["sell"] if r["sell"] is not None else r["last"]
        r["pct"] = (x / r["buy"] - 1) * 100 - 2 if r["buy"] and x else None
        r["pnl"] = r["pct"] / 100 * r["buy"] * r["lot"] if r["pct"] is not None else None
    return sorted(rows, key=lambda r: (r["signal"], r["symbol"]), reverse=True)


def candidates(market, atm):
    """ATM PEs that can have signalled, from the quotes the main scan already has."""
    opts, quotes = market
    strike = {r["Stock"]: r["ATM Strike"] for r in atm}
    o = opts[(opts.side == "PE") & (opts.strike == opts.symbol.map(strike))]
    out = []
    for r in o.itertuples():
        q = quotes.get(str(r.sid)) or {}
        x = q.get("ohlc") or {}
        hi, lo = en.num(x.get("high")), en.num(x.get("low"))
        if hi > 0 and 0 < lo < .7 * hi and en.num(q.get("volume")) >= 100 * r.lot:
            out.append((lo / hi, r, q))
    return [(r, q) for _, r, q in sorted(out, key=lambda z: z[0])]


def live(dhan, market, atm, now, store):
    """(rows, waiting). `store` keeps today's results between refreshes.
    A held trade is priced from the scan's own quotes, so it needs one more
    request only for its buying candle and one for its selling candle."""
    day, bucket = now.date(), (now.hour, now.minute // 5)
    if store.get("day") != day:
        store.clear()
        store.update(day=day, seen={}, done=set())
    seen, done, jobs = store["seen"], store["done"], []
    for r, q in candidates(market, atm):
        sid, old = str(r.sid), seen.get(str(r.sid))
        if sid in done or (old and old["bucket"] == bucket):
            continue
        t = old and old["trade"]
        ltp, high = en.num(q.get("last_price")), en.num(q["ohlc"].get("high"))
        if t and t["status"] == "HOLDING":
            t["last"] = ltp or t["last"]
            due = datetime.combine(day, time.fromisoformat(t["sell_time"])) + timedelta(minutes=5)
            if now < due:
                continue
        jobs.append((0 if t else 1, ltp / high, r, q))  # open trades first, then the deepest falls
    jobs.sort(key=lambda x: x[:2])
    waiting = max(0, len(jobs) - LIMIT)
    for _, _, r, q in jobs[:LIMIT]:
        try:
            df = dhan.candles(r.sid, "NSE_FNO", "OPTSTK", day, day)
        except en.DhanError as e:
            if "login" in str(e):
                raise
            waiting += 1
            continue
        t = follow(df, r.lot, en.num(q["ohlc"].get("close")) or 2, now)
        if t:
            t.update(symbol=r.symbol, strike=r.strike, side="PE", lot=r.lot,
                     chart=en.tv_link(r.symbol, r.expiry, "PE", r.strike))
        seen[str(r.sid)] = dict(bucket=bucket, trade=t)
        if (t is None and now.time() >= time(10, 1)) or (t and t["status"] == "SOLD"):
            done.add(str(r.sid))  # nothing new can happen to it today
    return finish([dict(x["trade"]) for x in seen.values() if x["trade"]]), waiting


def saved(path, day, expiry_of=None):
    """All Pattern A signals of a finished day, from its saved ATM file."""
    a = pd.read_csv(path, parse_dates=["t"], dtype={"sid": str})
    a = a[a.side == "PE"]
    d = a.t.dt.strftime("%Y-%m-%d")
    prev = a[d < day].sort_values("t").groupby("sid").close.last()
    rows = []
    for sid, g in a[d == day].groupby("sid"):
        x = g.iloc[0]
        t = follow(g, x.lot, prev.get(sid, float("nan")))
        if t:
            e = (expiry_of or {}).get(sid)
            rows.append(dict(t, symbol=x.symbol, strike=x.strike, side="PE", lot=x.lot,
                             chart=en.tv_link(x.symbol, pd.Timestamp(e).date(), "PE", x.strike) if e else None))
    return finish(rows)
