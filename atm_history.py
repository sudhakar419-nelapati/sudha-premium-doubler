"""Saves every trading day of the current monthly series for opening-price ATM
options: 5-minute price, volume and OI. Run it before the series expires.

    python atm_history.py

For each day: every F&O stock, the strike nearest that day's opening price, CE
and PE, with that day's and the previous day's candles. Files go to atm_days/,
one per day. If interrupted, run it again: it continues where it stopped."""
import os
import pickle
from datetime import date, time, timedelta

import pandas as pd

import engine as en
from daily_log import write
from pattern_test import atm_options

HERE = os.path.dirname(os.path.abspath(__file__))
OUT, WORK = os.path.join(HERE, "atm_days"), os.path.join(HERE, "atm_work")
COLS = ["sid", "symbol", "side", "strike", "lot", "t", "open", "high", "low", "close", "volume", "oi"]


def last_tuesday(year, month):
    d = date(year + month // 12, month % 12 + 1, 1) - timedelta(days=1)
    return d - timedelta(days=(d.weekday() - 1) % 7)


def series_start(expiry):
    """The day after the previous monthly expiry."""
    first = expiry.replace(day=1) - timedelta(days=1)
    return last_tuesday(first.year, first.month) + timedelta(days=1)


def keep(folder, name, end, fetch):
    """Fetch once, then reuse the saved copy. A copy from an earlier night is
    fetched again unless it already reaches `end`."""
    path, mark = os.path.join(folder, f"{name}.pkl"), os.path.join(folder, f"started_{end}")
    if not os.path.exists(mark):
        open(mark, "w").close()
    if os.path.exists(path):
        with open(path, "rb") as f:
            x = pickle.load(f)
        if os.path.getmtime(path) >= os.path.getmtime(mark) or (len(x) and x.t.max().date() >= end):
            return x
    x = fetch()
    with open(path + ".tmp", "wb") as f:
        pickle.dump(x, f)
    os.replace(path + ".tmp", path)
    return x


def build(dhan, master, start, end, out=OUT, work=WORK, progress=print):
    os.makedirs(out, exist_ok=True)
    os.makedirs(work, exist_ok=True)
    opts, eq, _ = master
    failed, opens, days = [], {}, set()
    names = [s for s in sorted(opts.symbol.unique()) if s in eq]
    progress(f"Step 1 of 2: opening prices of {len(names)} stocks")
    for s in names:
        try:
            f = keep(work, f"stock_{eq[s]}", end, lambda: dhan.candles(eq[s], "NSE_EQ", "EQUITY",
                                                                 start - timedelta(days=7), end))
        except en.DhanError as e:
            if "login" in str(e):
                raise
            failed.append(s)
            continue
        f = f.reset_index(drop=True)
        early = f[f.t.dt.time <= time(9, 30)]
        first = early.groupby(early.t.dt.date).open.first()
        for d, p in first.items():
            opens.setdefault(d, {})[s] = float(p)
        days |= set(f.t.dt.date)
    # a real session has most stocks trading
    days = sorted(d for d in days if len(opens.get(d, {})) >= 0.5 * len(names))
    picks = {d: atm_options(master, opens[d], d) for d in days if start <= d <= end}
    need = sorted({sid for p in picks.values() for sid in p.sid})
    if picks:
        progress(f"Days found: {min(picks)} to {max(picks)}")
    progress(f"{len(picks)} trading days. Step 2 of 2: {len(need)} options, "
             f"about {len(need) * .33 / 60:.0f} minutes")
    books = {}
    for n, sid in enumerate(need, 1):
        if n % 200 == 0:
            progress(f"  {n} of {len(need)}...")
        try:
            books[sid] = keep(work, f"opt_{sid}", end, lambda: dhan.candles(
                sid, "NSE_FNO", "OPTSTK", start - timedelta(days=7), end))
        except en.DhanError as e:
            if "login" in str(e):
                raise
            failed.append(sid)
    saved = 0
    for d, p in picks.items():
        before = [x for x in days if x < d]
        want = {d, before[-1]} if before else {d}
        parts = []
        for o in p.itertuples():
            f = books.get(o.sid)
            if f is None or f.empty:
                continue
            f = f[f.t.dt.date.isin(want)]
            if (f.t.dt.date == d).any():
                parts.append(f.assign(sid=o.sid, symbol=o.symbol, side=o.side, strike=o.strike, lot=o.lot))
        if parts:
            write(pd.concat(parts)[COLS], os.path.join(out, f"{d}_atm.csv.gz"))
            saved += 1
    return saved, failed


if __name__ == "__main__":
    now = en.now_ist()
    if time(8, 30) <= now.time() < en.SESSION_DONE and now.weekday() < 5:
        raise SystemExit("Not started: it would slow the live app. Run it before 8:30 am or after 3:45 pm.")
    end = now.date() if now.time() >= en.SESSION_DONE else now.date() - timedelta(days=1)
    try:
        master = en.load_master()
        live = master[0][master[0].expiry >= end]
        expiry = live.expiry.min()
        start = series_start(expiry)
        print(f"Series expiring {expiry}: {start} to {end}")
        n, failed = build(en.Dhan(*en.credentials()), master, start, end)
    except en.DhanError as e:
        raise SystemExit(f"STOPPED, run it again to continue: {e}")
    size = sum(os.path.getsize(os.path.join(OUT, x)) for x in os.listdir(OUT)) / 1e6
    print(f"Saved {n} days in atm_days ({size:.0f} MB)."
          + (f" {len(failed)} instruments failed: run it again to retry them." if failed else ""))
