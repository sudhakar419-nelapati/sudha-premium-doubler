"""Does the STRONG BUY pattern work WITHOUT the 100% rule?

    python pattern_test.py 2026-12-23            one day
    python pattern_test.py 2026-12-22 2026-12-23   several days

Options: each stock's ATM CE and PE, fixed at the stock's opening price, so no
strike is chosen with hindsight. A trigger replaces "reached 100%": the first
5-minute candle with volume at least 5 times the average of the 20 before it,
premium up, and 10 or more lots. Then the same three checks on candles 1 to 3.
Bought at the next candle's open. Every label is traded, so they can be compared.
From the Upstox screen (ATM CE and PE, Change %, contracts), tested as trades:
  Top 10 gainers at 10:00   highest Change % from yesterday, 100+ contracts so far
  ... with other side down  the same, only if the stock's opposite ATM option is falling
  ATM reached +100%         the fixed ATM option doubles, bought at the next candle
Rules were fixed before any result was seen. Do not tune them on these days."""
import os
import sys
from datetime import date, datetime, time, timedelta

import pandas as pd

import engine as en
from daily_log import LOG_DIR, write

VOL_X = 5.0
MONEY = 10_000  # same money in every trade
STEP = timedelta(minutes=5)
TOP, CONTRACTS, LOOK_AT = 10, 100, time(10, 0)


def atm_options(master, opens, day):
    """The strike nearest the stock's opening price, nearest expiry, CE and PE."""
    o = master[0]
    o = o[(o.expiry >= day) & o.symbol.isin(list(opens))]
    o = o[o.expiry == o.groupby("symbol").expiry.transform("min")]
    o = o.assign(away=(o.strike - o.symbol.map(opens)).abs())
    return o.sort_values(["away", "strike"]).drop_duplicates(["symbol", "side"]).sort_values(["symbol", "side"])


def day_open(df, day):
    """The stock's first price of the day, from a candle no later than 9:30."""
    d = df[(df.t.dt.date == day) & (df.t.dt.time <= time(9, 30))].sort_values("t")
    return float(d.open.iloc[0]) if len(d) else None


def stock_opens(dhan, master, day, folder, progress=print):
    out, raw = {}, os.path.join(folder, f"{day}_raw.csv.gz")
    if os.path.exists(raw):
        r = pd.read_csv(raw, dtype={"security_id": str, "side": str, "expiry": str, "time": str},
                        low_memory=False)
        r = r[(r.kind == "stock") & (r.time <= "09:30")].sort_values("time").drop_duplicates("symbol")
        out = {k: float(v) for k, v in zip(r.symbol, r.open)}
        progress(f"  opening prices in the saved file: {len(out)} stocks")
    need = [s for s in sorted(master[0].symbol.unique()) if s in master[1] and s not in out]
    if need:
        progress(f"  fetching opening prices of {len(need)} stocks...")
    errors = []
    for s in need:
        try:
            x = day_open(dhan.candles(master[1][s], "NSE_EQ", "EQUITY", day, day), day)
        except en.DhanError as e:
            if "login" in str(e):
                raise
            errors.append(f"{s}: {e}")
            continue
        if x:
            out[s] = x
    if errors:
        progress(f"  {len(errors)} stocks failed, for example {errors[0]}")
    return out


def load(dhan_and_master, day, folder=LOG_DIR, progress=print):
    """ATM candles for the day, saved in logs/ so a second run needs no Dhan."""
    path = os.path.join(folder, f"{day}_atm.csv.gz")
    if os.path.exists(path):
        return pd.read_csv(path, parse_dates=["t"], dtype={"sid": str})
    dhan, master = dhan_and_master()
    live = master[0][master[0].expiry >= day]
    progress(f"{day}: Dhan's instrument list has {len(master[0])} stock options, {len(live)} usable")
    if live.empty:
        raise en.DhanError("Dhan's instrument list has no usable stock options right now. It may be "
                           "being updated. Wait 5 minutes and run this again.")
    opens = stock_opens(dhan, master, day, folder, progress)
    opts, parts, bad = atm_options(master, opens, day), [], 0
    progress(f"{day}: fetching {len(opts)} ATM options...")
    if opts.empty:
        raise en.DhanError(f"No ATM options found: {len(opens)} opening prices, for example "
                           f"{list(opens.items())[:2]}; option symbols, for example "
                           f"{list(live.symbol.unique()[:3])}.")
    for k, o in enumerate(opts.itertuples(), 1):
        if k % 100 == 0:
            progress(f"  {k} of {len(opts)}...")
        try:
            df = dhan.candles(o.sid, "NSE_FNO", "OPTSTK", day - timedelta(days=8), day)
        except en.DhanError as e:
            if "login" in str(e):
                raise
            bad += 1
            continue
        if len(df):
            parts.append(df.assign(sid=o.sid, symbol=o.symbol, side=o.side, strike=o.strike, lot=o.lot))
    if bad:
        progress(f"  {bad} could not be fetched")
    if not parts:
        raise en.DhanError(f"No option candles for {day}.")
    out = pd.concat(parts)
    os.makedirs(folder, exist_ok=True)
    write(out, path)
    return out


def clean(df):
    return df.sort_values("t").drop_duplicates("t").reset_index(drop=True)


def trade(f, n, day):
    """Buy at the open of candle n; EMA21 stop, else the 15:10 close. In %."""
    entry = float(f.open[n])
    if entry < en.MIN_ENTRY or n < en.EMA_LEN:
        return None
    ema = f.close.ewm(span=en.EMA_LEN, adjust=False).mean()
    held = f[(f.index >= n) & (f.t.dt.date == day) & (f.t.dt.time <= en.DAY_EXIT)]
    if held.empty:
        return None
    under = held[held.close < ema[held.index]]
    out, why = float(held.close.iloc[-1]), "DAY EXIT"
    if len(under) and under.index[0] + 1 in held.index:
        out, why = float(f.open[under.index[0] + 1]), "STOP"
    pct = lambda x: (x / entry - 1) * 100 - en.COST_PCT
    hold = lambda m: pct(float(held[held.t < f.t[n] + timedelta(minutes=m)].close.iloc[-1]))
    before = f[f.t.dt.date < day]
    return dict(date=str(day), symbol=f.symbol.iloc[0], side=f.side.iloc[0], strike=f.strike.iloc[0],
                bought=f"{f.t[n]:%H:%M}",
                up_from_yday=round((entry / float(before.close.iloc[-1]) - 1) * 100) if len(before) else None,
                entry=entry, exit=out, status=why, ema21=round(pct(out), 1), m15=round(hold(15), 1),
                m30=round(hold(30), 1), m60=round(hold(60), 1),
                best=round((held.high.max() / entry - 1) * 100, 1))


def change_before(f, day, t):
    """Change % from yesterday's last candle, and lots traded, known at time t."""
    y, d = f[f.t.dt.date < day], f[(f.t.dt.date == day) & (f.t < t)]
    if y.empty or d.empty:
        return None, 0
    return (d.close.iloc[-1] / y.close.iloc[-1] - 1) * 100, d.volume.sum() / f.lot.iloc[0]


def other_side_down(books, f, day, t):
    o = books.get((f.symbol.iloc[0], "PE" if f.side.iloc[0] == "CE" else "CE"))
    chg = change_before(o, day, t)[0] if o is not None else None
    return chg is not None and chg < 0


def upstox_ideas(books, day):
    look, rank, doubled = datetime.combine(day, LOOK_AT), [], []
    for key, f in books.items():
        chg, lots = change_before(f, day, look)
        at = f.index[f.t == look]
        if chg is not None and chg > 0 and lots >= CONTRACTS and len(at) and f.open[at[0]] >= en.MIN_ENTRY:
            rank.append((chg, key, at[0]))
        y = f[f.t.dt.date < day]
        if len(y) and y.close.iloc[-1] >= en.MIN_BASE:
            hit = f[(f.t.dt.date == day) & (f.high >= 2 * y.close.iloc[-1]) & (f.t.dt.time <= en.LAST_ENTRY)]
            if len(hit) and hit.index[0] + 1 in f.index:
                doubled.append(trade(f, hit.index[0] + 1, day))
    rank.sort(key=lambda x: (-x[0], x[1]))
    top = [(trade(books[k], n, day), other_side_down(books, books[k], day, look)) for _, k, n in rank[:TOP]]
    keep = lambda rows: pd.DataFrame([x for x in rows if x])
    return {"Top 10 gainers at 10:00": keep([x for x, _ in top]),
            "... with other side down": keep([x for x, o in top if o]),
            "ATM reached +100%": keep(doubled)}


def one_option(f, day):
    """The first trigger of the day in one option, its label and its result."""
    f = clean(f)
    lot = float(f.lot.iloc[0])
    usual = f.volume.shift(1).rolling(20).mean()
    oi = f.oi.where(f.oi > 0).ffill()
    today = f.t.dt.date == day
    trig = f[today & (f.volume >= VOL_X * usual) & (usual > 0) & (f.close > f.close.shift(1))
             & (f.volume >= en.MIN_CROSS_LOTS * lot) & (f.t.dt.time <= en.LAST_ENTRY)]
    if trig.empty or not (f.t.dt.date < day).any():
        return None
    i = trig.index[0]
    at = {x: k for k, x in f.t.items()}
    a, b, n = (at.get(f.t[i] + k * STEP) for k in (1, 2, 3))
    if b is None or n is None:  # did not trade when the signal or the buy was due
        return None
    second = f.volume[a] if a is not None else 0
    a = i if a is None else a
    volume = (second + f.volume[b]) / 2 > f.volume[i]
    price = f.close[b] > f.close[i]
    sellers = any(f.close[y] < f.close[x] and oi[y] > oi[x] for x, y in ((i, a), (a, b)))
    score = int(volume) + int(price) + int(not sellers)
    r = trade(f, n, day)
    return r and dict(r, label={3: "STRONG BUY", 2: "WATCH"}.get(score, "AVOID"))


def everyone(books, day):
    """Baseline: buy every ATM option at 10:00 with no signal at all."""
    look, out = datetime.combine(day, LOOK_AT), []
    for f in books.values():
        at = f.index[f.t == look]
        if len(at):
            out.append(trade(f, at[0], day))
    return pd.DataFrame([x for x in out if x])


def line(name, g):
    if not len(g):
        return {"Rule": name, "Trades": 0}
    return {"Rule": name, "Trades": len(g), "Win %": round((g.ema21 > 0).mean() * 100),
            "Avg %": round(g.ema21.mean(), 1), "Median %": round(g.ema21.median(), 1),
            "Without best %": round(g.ema21.sort_values()[:-1].mean(), 1) if len(g) > 1 else None,
            f"P&L Rs ({MONEY // 1000}k each)": round(g.ema21.sum() * MONEY / 100),
            "15M %": round(g.m15.mean(), 1), "30M %": round(g.m30.mean(), 1),
            "1H %": round(g.m60.mean(), 1)}


def run(day, data):
    """All rules on one day: {name: trades}."""
    books = {(f.symbol.iloc[0], f.side.iloc[0]): f for f in (clean(d) for _, d in data.groupby("sid"))}
    r = pd.DataFrame([x for f in books.values() if (x := one_option(f, day))])
    out = {k: r[r.label == k] if len(r) else r for k in ("STRONG BUY", "WATCH", "AVOID")}
    if len(out["STRONG BUY"]):
        s = out["STRONG BUY"]
        ok = [other_side_down(books, books[(x.symbol, x.side)], day,
                              datetime.fromisoformat(f"{day} {x.bought}")) for x in s.itertuples()]
        out["STRONG BUY, other side down"] = s[ok]
    out.update(upstox_ideas(books, day))
    out["Any ATM at 10:00 (no signal)"] = everyone(books, day)
    return out


def table(results):
    t = pd.DataFrame([line(k, g) for k, g in results.items()])
    return t.astype(object).where(lambda x: x.notna(), "-")


if __name__ == "__main__":
    days = [date.fromisoformat(x) for x in sys.argv[1:]]
    if not days:
        raise SystemExit("Give a day, for example: python pattern_test.py 2026-12-23")
    now, box = en.now_ist(), {}

    def connect():
        if time(9, 0) <= now.time() < en.SESSION_DONE and now.weekday() < 5:
            raise SystemExit("Not started: needs Dhan, and the market is open. Run it after 3:45 pm.")
        if not box:
            box["x"] = (en.Dhan(*en.credentials()), en.load_master())
        return box["x"]

    try:
        for d in days:
            if d >= now.date() and now.time() < en.SESSION_DONE:
                raise SystemExit(f"{d} is not finished yet.")
            res = run(d, load(connect, d))
            print(f"\n=== {d}: ATM options, EMA21 stop, after costs ===")
            print(table(res).to_string(index=False))
            keep = [g.assign(rule=k) for k, g in res.items() if len(g)]
            if keep:
                pd.concat(keep).to_csv(os.path.join(LOG_DIR, f"{d}_pattern_test.csv"), index=False)
            for k in ("STRONG BUY", "Top 10 gainers at 10:00"):
                if len(res[k]):
                    print(f"\n{k}:")
                    print(res[k].drop(columns=["date", "label"], errors="ignore")
                          .sort_values("ema21", ascending=False).to_string(index=False))
    except en.DhanError as e:
        raise SystemExit(f"STOPPED: {e}")
