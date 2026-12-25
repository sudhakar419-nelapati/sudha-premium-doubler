"""Has rule v5 passed? Pass marks agreed on 24 Dec 2026, before the test began.
DO NOT change anything here during the test. A new trading rule means a new
RULE_VERSION and a new START, with the count back at zero.

Every trade counts as the same amount of money, after costs. Only Tradable
trades, one per stock and side per day, from START onwards."""
import os

import pandas as pd

import engine as en
from daily_log import LOG_DIR

RULE, START = "v5", "2026-12-24"
SESSIONS, TRADES, BEST = 40, 200, 5
EARLY = 20  # stop early here if profit, late entry and without-best are all negative
BASELINE = os.path.join(LOG_DIR, "baseline.csv")


def save_baseline(day, trades, path=None):
    """One row per day: buying every opening-price ATM option at 10:00."""
    path = path or BASELINE
    old = read_baseline(path)
    new = pd.DataFrame([dict(date=str(day), trades=len(trades), avg=trades.ema21.mean())])
    out = pd.concat([x for x in (old[old.date != str(day)], new) if len(x)]).sort_values("date")
    out.to_csv(path + ".tmp", index=False)
    os.replace(path + ".tmp", path)


def read_baseline(path=None):
    path = path or BASELINE
    if not os.path.exists(path):
        return pd.DataFrame({"date": pd.Series(dtype=str), "trades": pd.Series(dtype=float),
                             "avg": pd.Series(dtype=float)})
    return pd.read_csv(path, dtype={"date": str})


def score(log, baseline, now):
    """Returns (verdict, summary line, table of checks)."""
    log = log[(log.rule == RULE) & (log.date.astype(str) >= START)]
    if now.time() < en.SESSION_DONE:  # today is not finished
        log = log[log.date.astype(str) < str(now.date())]
    days = sorted(log.date.astype(str).unique())
    t = log[(log.primary == "Yes") & (log.tradable == "Yes") & log.status.isin(["STOP", "DAY EXIT"])]
    pct = pd.to_numeric(t.pnl) / pd.to_numeric(t.capital) * 100
    late = pd.to_numeric(t.pct_delayed, errors="coerce").dropna()
    day_of = t.date.astype(str)
    n = len(t)
    avg = lambda x: float(x.mean()) if len(x) else None
    show = lambda x: "-" if x is None else f"{x:+.1f}% per trade"
    word = lambda x: "-" if x is None else "Yes" if x else "No"
    profit, delayed = avg(pct), avg(late)
    without = avg(pct.sort_values()[:-BEST]) if n > BEST else None
    first = avg(pct[day_of.isin(days[:SESSIONS // 2])])
    last = avg(pct[day_of.isin(days[-(SESSIONS // 2):])]) if len(days) >= SESSIONS else None
    b = baseline[baseline.date.isin(days) & (baseline.trades > 0)]
    base = float((b.avg * b.trades).sum() / b.trades.sum()) if len(b) else None
    same = avg(pct[day_of.isin(b.date)])  # compared only on days that have both
    long_enough = len(days) >= SESSIONS and n >= TRADES
    above = lambda x: None if x is None else x > 0
    beats = None if base is None or same is None else same > base
    steady = None if last is None else first is not None and first > 0 and last > 0
    checks = [
        ("Length", f"{SESSIONS} sessions and {TRADES} trades", f"{len(days)} sessions, {n} trades", long_enough),
        ("Profit after costs", "above 0%", show(profit), above(profit)),
        ("Realistic entry, bought 5 min later", "above 0%", show(delayed), above(delayed)),
        (f"Without the best {BEST} trades", "above 0%", show(without), above(without)),
        ("Steady: first 20 and last 20 sessions", "both above 0%",
         f"{show(first)} / {show(last)}", steady),
        ("Better than no signal", f"above {show(base)}", show(same), beats)]
    if long_enough:
        verdict = "PASSED" if all(c[3] for c in checks) else "FAILED"
    elif len(days) >= EARLY and all(x is not None and x < 0 for x in (profit, delayed, without)):
        verdict = "FAILED"
    else:
        verdict = "TESTING"
    line = {"TESTING": f"Session {len(days)} of {SESSIONS}. Paper only: no real trades.",
            "FAILED": "This rule did not meet the agreed marks. Do not trade it.",
            "PASSED": "All agreed marks met on paper. Real fills can still be worse."}[verdict]
    return verdict, line, pd.DataFrame([dict(zip(("Check", "Needed", "Now"), c[:3]), **{"OK so far": word(c[3])})
                                        for c in checks])
