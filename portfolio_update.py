"""Adds one finished day of patterns A, B and C to their portfolios.

    python portfolio_update.py               the last day saved in logs/
    python portfolio_update.py 2026-12-28    a given day

run_log.py does this by itself. Run it by hand only if that step failed.
No Dhan token is needed. Saved trades are never changed."""
import glob
import os
import sys

import pandas as pd

import engine as en
import patterns
import portfolio as pf

LOGS = os.path.join(pf.HERE, "logs")


def update(day, conf=None, expiry_of=None, prev_stocks=None):
    conf = conf or pf.config()
    if str(day) < conf["start_date"]:
        return f"{day} is before the official start ({conf['start_date']}), so nothing was added."
    rows = patterns.day_trades(day, LOGS, expiry_of, prev_stocks)
    n, differ = pf.add_trades(rows)
    pf.mark_session(day, len(rows))
    count = pd.Series([r["portfolio_id"] for r in rows]).value_counts() if rows else {}
    return (f"Portfolios {day}: " + ", ".join(f"{conf['portfolios'][p]['short']} {count.get(p, 0)}" for p in pf.IDS[1:])
            + f" trades. {n} new." + (f" {len(differ)} saved trades would differ now. The saved ones were kept." if differ else ""))


def expiries(master):
    o = master[0]
    return dict(zip(o.sid.astype(str), o.expiry.astype(str)))


if __name__ == "__main__":
    done = sorted(os.path.basename(f)[:10] for f in glob.glob(os.path.join(LOGS, "????-??-??_atm.csv.gz")))
    if not done:
        raise SystemExit("No saved day in logs. Run run_log.py first.")
    day = sys.argv[1] if len(sys.argv) > 1 else done[-1]
    now = en.now_ist()
    if day == str(now.date()) and now.time() < en.SESSION_DONE:
        raise SystemExit("The market is still open. Run it after 3:45 pm.")
    try:
        print(update(day))
    except (ValueError, FileNotFoundError) as e:
        raise SystemExit(f"NOT ADDED: {e}")
