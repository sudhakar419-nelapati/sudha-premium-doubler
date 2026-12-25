"""Chartink PE scanner (failed breakout) on one year of 5-minute cash candles.

    python chartink_pe_test.py

First run downloads about 1 year for every F&O stock (about 10 minutes, saved in
data_cash/, and it continues where it stopped). Later runs need no Dhan.

Scanner, all on 5-minute candles ([0] = signal candle, [-1] = the one before):
  1. [-1] EMA9 > EMA21            2. [-1] EMA50 > EMA200
  3. [-1] close > highest high of the 20 candles before it
  4. [-1] close > open            5. [0] close < open
  6. [0] close < EMA21
Trade: sell (or buy a PE) at the next candle's open. Figures are the stock's
FALL, so plus = the PE side was right. 'vs market' = fall beyond the average F&O
stock over the same minutes.

Pass marks, set before seeing any result, on the 30-minute figure:
  100+ signals; average fall 0.15% or more; also 0.10% or more vs market;
  t-value 2 or more; and a fall vs market in both halves of the year."""
import os
from datetime import datetime, time, timedelta

import numpy as np
import pandas as pd

import engine as en

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data_cash")
HOLDS = {"15 min": 3, "30 min": 6, "60 min": 12}
DAYS, CHUNK = 365, 80
LAST_SIGNAL = time(14, 25)


def signals(f):
    """True on the candle where all six conditions are met."""
    c, o = f.close, f.open
    e = {n: c.ewm(span=n, adjust=False).mean() for n in (9, 21, 50, 200)}
    top = f.high.rolling(20).max().shift(2)
    ok = ((e[9] > e[21]).shift(1, fill_value=False) & (e[50] > e[200]).shift(1, fill_value=False)
          & (c.shift(1) > top) & (c.shift(1) > o.shift(1)) & (c < o) & (c < e[21]))
    ok[:200] = False  # EMA200 needs history
    return ok & (f.t.dt.time <= LAST_SIGNAL)


def falls(f):
    """% fall from the next candle's open, for each holding time, same day only."""
    out = pd.DataFrame({"t": f.t})
    entry = f.open.shift(-1)
    for name, n in HOLDS.items():
        whole = f.t.shift(-n) == f.t + timedelta(minutes=5 * n)
        out[name] = ((1 - f.close.shift(-n) / entry) * 100).where(whole)
    day = f.t.dt.date
    end = f.close.where(f.t.dt.time == en.DAY_EXIT).groupby(day).transform("max")
    same = f.t.shift(-1) == f.t + timedelta(minutes=5)
    out["till 3:15"] = ((1 - end / entry) * 100).where(same & (f.t.dt.time < en.DAY_EXIT))
    return out


def study(stocks):
    """stocks: {symbol: candles}. One row per signal."""
    hits, total, count = [], None, None
    cols = list(HOLDS) + ["till 3:15"]
    for symbol, f in stocks.items():
        f = f.sort_values("t").drop_duplicates("t").reset_index(drop=True)
        if len(f) < 400:
            continue
        r = falls(f)
        s = r[signals(f)]
        if len(s):
            hits.append(s.assign(symbol=symbol))
        x = r.set_index("t")[cols]
        total = x.fillna(0) if total is None else total.add(x.fillna(0), fill_value=0)
        n = x.notna().astype(float)
        count = n if count is None else count.add(n, fill_value=0)
    if not hits:
        return pd.DataFrame()
    h = pd.concat(hits).sort_values("t").reset_index(drop=True)
    market = (total / count.where(count >= 20)).reindex(h.t).reset_index(drop=True)
    for c in cols:
        h[c + " vs"] = h[c] - market[c]
    return h


def table(h):
    rows = []
    for c in list(HOLDS) + ["till 3:15"]:
        x, v = h[c].dropna(), h[c + " vs"].dropna()
        if x.empty:
            continue
        daily = v.groupby(h.t.dt.date).mean()  # signals of one day move together
        tval = daily.mean() / (daily.std() / np.sqrt(len(daily))) if len(daily) > 2 and daily.std() > 0 else np.nan
        rows.append({"Hold": c, "Signals": len(x), "Fell %": round((x > 0).mean() * 100),
                     "Avg fall %": round(x.mean(), 3), "Median %": round(x.median(), 3),
                     "vs market %": round(v.mean(), 3), "t-value": round(tval, 1)})
    return pd.DataFrame(rows)


def verdict(h):
    x, v = h["30 min"].dropna(), h["30 min vs"].dropna()
    days = sorted(h.t.dt.date.unique())
    mid = days[len(days) // 2]
    d = h.t.dt.date
    a, b = h.loc[d < mid, "30 min vs"].mean(), h.loc[d >= mid, "30 min vs"].mean()
    t = table(h).set_index("Hold")["t-value"].get("30 min", np.nan)
    checks = [("100+ signals", len(x), len(x) >= 100),
              ("Average fall 0.15%+", f"{x.mean():.3f}%", x.mean() >= .15),
              ("vs market 0.10%+", f"{v.mean():.3f}%", v.mean() >= .10),
              ("t-value 2+", t, bool(t >= 2)),
              ("Both halves of the year", f"{a:.3f}% / {b:.3f}%", bool(a > 0 and b > 0))]
    return all(c[2] for c in checks), pd.DataFrame(
        [(a, b, "Yes" if c else "No") for a, b, c in checks], columns=["Check (30 min)", "Result", "Passed"])


def download(dhan, equities, today, folder=DATA, progress=print):
    os.makedirs(folder, exist_ok=True)
    todo = [s for s in sorted(equities) if not os.path.exists(os.path.join(folder, f"{s}.pkl"))]
    if todo:
        progress(f"Downloading {len(todo)} stocks. It continues where it stopped if interrupted.")
    failed = []
    for n, s in enumerate(todo, 1):
        parts, start = [], today - timedelta(days=DAYS)
        try:
            while start < today:
                end = min(start + timedelta(days=CHUNK), today)
                parts.append(dhan.candles(equities[s], "NSE_EQ", "EQUITY", start, end))
                start = end + timedelta(days=1)
        except en.DhanError as e:
            if "login" in str(e):
                raise
            failed.append(s)
            continue
        f = pd.concat([p for p in parts if len(p)]) if any(len(p) for p in parts) else parts[0]
        f = f[["t", "open", "high", "low", "close", "volume"]]
        path = os.path.join(folder, f"{s}.pkl")
        f.to_pickle(path + ".tmp")
        os.replace(path + ".tmp", path)
        if n % 20 == 0:
            progress(f"  {n} of {len(todo)}...")
    if failed:
        progress(f"  {len(failed)} stocks failed: {', '.join(failed[:5])}. Run again to retry.")


if __name__ == "__main__":
    now = en.now_ist()
    marker = os.path.join(DATA, "complete.txt")
    if not os.path.exists(marker):
        if time(9, 0) <= now.time() < en.SESSION_DONE and now.weekday() < 5:
            raise SystemExit("Not started: the download would slow the live app. Run it after 3:45 pm.")
        try:
            dhan = en.Dhan(*en.credentials())
            opts, eq, _ = en.load_master()
            names = {s: eq[s] for s in opts.symbol.unique() if s in eq}
            download(dhan, names, now.date())
        except en.DhanError as e:
            raise SystemExit(f"STOPPED, run it again to continue: {e}")
        if all(os.path.exists(os.path.join(DATA, f"{s}.pkl")) for s in names):
            open(marker, "w").write(str(now))
    stocks = {x[:-4]: pd.read_pickle(os.path.join(DATA, x)) for x in sorted(os.listdir(DATA)) if x.endswith(".pkl")}
    h = study(stocks)
    if h.empty:
        raise SystemExit("The scanner gave no signals.")
    print(f"\n{len(stocks)} stocks, {h.t.min():%d %b %Y} to {h.t.max():%d %b %Y}: {len(h)} signals on "
          f"{h.t.dt.date.nunique()} days\n")
    print(table(h).to_string(index=False))
    ok, checks = verdict(h)
    print(f"\n{'PASSED: worth testing on PE options' if ok else 'FAILED: the stock does not fall enough for a PE'}")
    print(checks.to_string(index=False))
    h.to_csv(os.path.join(DATA, "signals.csv"), index=False)
    print("\nEvery signal is in data_cash/signals.csv. Check two or three against Chartink.")
