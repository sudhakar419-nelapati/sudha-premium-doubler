"""Rebuilds a missed day from Dhan's candles, when run_log.py was not run.

    python recover.py              the last trading day
    python recover.py 2026-12-23   a given day
    add --holiday to run it during the day on a market holiday

Checks every option near the stock price one by one, so it takes 40-60 minutes.
Works only while that day's options have not expired. Same rules as the live scan."""
import sys
from datetime import date, time, timedelta

import pandas as pd

import daily_log
import engine as en
import pattern_test
import scorecard


def trading_days(dhan, now):
    df = dhan.candles(13, "IDX_I", "INDEX", now.date() - timedelta(days=15), now.date())
    return sorted(d for d in set(df.t.dt.date)
                  if d < now.date() or now.time() >= en.SESSION_DONE)


def options_near(dhan, master, day, prev, progress=print):
    """Nearest-expiry options with strikes in the live scan's price band."""
    opts, eq, _ = master
    opts = opts[opts.expiry >= day]
    opts = opts[opts.expiry == opts.groupby("symbol").expiry.transform("min")]
    lo, hi, failed = {}, {}, []
    for s in sorted(opts.symbol.unique()):
        if s not in eq:
            continue
        try:
            df = dhan.candles(eq[s], "NSE_EQ", "EQUITY", prev, day)
        except en.DhanError as e:
            if "login" in str(e):
                raise
            failed.append(s)
            continue
        p = [df[df.t.dt.date == d].close.iloc[-1] for d in (prev, day) if (df.t.dt.date == d).any()]
        if p:
            lo[s], hi[s] = min(p) * (1 - en.STRIKE_BAND), max(p) * (1 + en.STRIKE_BAND)
    opts = opts[opts.symbol.isin(list(lo))]
    opts = opts[(opts.strike >= opts.symbol.map(lo)) & (opts.strike <= opts.symbol.map(hi))]
    return opts, failed


def recover(dhan, master, day, prev, now, progress=print):
    opts, failed = options_near(dhan, master, day, prev, progress)
    progress(f"{len(opts)} options to check in {opts.symbol.nunique()} stocks")
    doubled, kept, missed, seen, error = [], {}, len(failed), 0, ""
    for n, o in enumerate(opts.itertuples(), 1):
        if n % 250 == 0:
            progress(f"  {n} of {len(opts)} checked, {len(doubled)} doubled so far")
        try:
            df = dhan.candles(o.sid, "NSE_FNO", "OPTSTK", min(prev, day - timedelta(days=8)), day)
        except en.DhanError as e:
            if "login" in str(e):
                raise
            missed, error = missed + 1, str(e)
            d = None
        else:
            d = df[df.t.dt.date == day]
            seen += len(d) > 0
        if n == 300 and seen < 30:
            raise en.DhanError(f"Only {seen} of the first 300 options have candles for {day}. Dhan is not "
                               f"giving this day now. {error or 'Replies were empty.'} Try again later.")
        if d is None:
            continue
        y, d = df[df.t.dt.date == prev], df[df.t.dt.date == day]
        if y.empty or d.empty or y.close.iloc[-1] < en.MIN_BASE:
            continue
        if d.high.max() >= 1.6 * y.close.iloc[-1]:  # doubled or came close
            kept[o.sid] = df
        if en.evaluate(df, day, prev, o.lot, now) is not None:
            doubled.append(o.sid)
    if not doubled:
        return None, None, missed
    # Hand the doubled options to the normal scan, so every rule is the same.
    s = en.Scanner(dhan, lambda: master, lambda: now,
                   lambda _: opts[opts.sid.isin(doubled)][["sid", "symbol", "expiry", "strike", "side", "lot"]])
    s._need_master(now)
    s.cache.update({sid: ((day, "final"), df) for sid, df in kept.items()})
    s.sessions = lambda _: (day, prev)
    return s, s.scan(), missed


if __name__ == "__main__":
    now = en.now_ist()
    holiday = "--holiday" in sys.argv  # no live market today, so nothing to slow down
    sys.argv = [x for x in sys.argv if x != "--holiday"]
    if time(8, 0) <= now.time() < en.SESSION_DONE and now.weekday() < 5 and not holiday:
        raise SystemExit("Not started: this would still be running in market hours and slow the "
                         "live app. Run it before 8:00 am or after 3:45 pm. "
                         "On a market holiday add --holiday at the end.")
    try:
        dhan = en.Dhan(*en.credentials())
        days = trading_days(dhan, now)
        day = date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else days[-1]
        if day not in days[1:]:
            raise SystemExit(f"{day} is not a recent finished trading day. Choose from {days[1:]}")
        prev = days[days.index(day) - 1]
        log = en.read_log()
        if ((log.rule == en.RULE_VERSION) & (log.date.astype(str) == str(day))).any():
            print(f"Note: {day} already has some rows. They will be updated, not doubled up.")
        print(f"Rebuilding {day}, compared with {prev}. Leave this window open.")
        s, res, missed = recover(dhan, en.load_master(), day, prev, now)
        if missed:
            print(f"{missed} instruments could not be fetched")
        if res is None:
            raise SystemExit("No option doubled that day. Nothing saved.")
        en.save_log(res["rows"])
        t = en.trades(en.read_log())
        t = t[t.date.astype(str) == str(day)]
        print(f"\nSaved {day}: {len(res['rows'])} options doubled")
        print(en.compare(t).to_string(index=False))
        print(en.by_verdict(t).to_string(index=False))
        n, problems = daily_log.save_day(s, res)
        print(f"Daily files saved for {n} signals")
        print("Saving OI and volume of all F&O stocks, about 5 minutes...")
        n, bad = daily_log.save_raw(dhan, s.master, daily_log.scanned_options(s), day)
        base = pattern_test.run(day, pattern_test.load(lambda: (dhan, s.master), day))
        base = base["Any ATM at 10:00 (no signal)"]
        if len(base):
            scorecard.save_baseline(day, base)
        print(f"Saved {n} instruments. Finished: upload paper_trades.csv and logs.")
    except en.DhanError as e:
        raise SystemExit(f"STOPPED: {e}")
