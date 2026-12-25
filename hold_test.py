"""What if we buy at 100% and sell after 5, 10 or 15 minutes?

    python hold_test.py

Uses only paper_trades.csv and the 1-minute candles in logs/. No Dhan calls, so
it is safe in market hours. Fills the holding columns for older days too."""
import os
import shutil
from datetime import date, datetime, time

import pandas as pd

import engine as en
from daily_log import LOG_DIR

COLS = ["pnl_60m", "next_entry"] + [f"{a}_{k}m" for a in ("pnl", "next") for k in en.HOLD]


def fill(path=None, folder=None):
    path, folder = path or en.LOG_FILE, folder or LOG_DIR
    log = en.read_log(path).astype(object)
    todo = log[(log.rule == en.RULE_VERSION) & (log.primary == "Yes") & log.entry.notna()
               & log.pnl_5m.isna() & log.status.isin(["STOP", "DAY EXIT"])]
    done, missing = 0, set()
    for day_text, g in todo.groupby("date"):
        name = os.path.join(folder, f"{day_text}_candles.csv")
        if not os.path.exists(name):
            missing.add(str(day_text))
            continue
        ones, day = pd.read_csv(name, parse_dates=["t"]), date.fromisoformat(str(day_text))
        books = {str(k): d.sort_values("t") for k, d in ones.groupby("security_id")}
        for i, r in g.iterrows():
            m = books.get(str(r.security_id))
            if m is None:
                continue
            m = m[m.t >= pd.Timestamp(f"{day_text} {r.cross_time}")]
            hit = m[m.high >= float(r.base) * (1 + en.THRESHOLD / 100)]
            if hit.empty:
                continue
            c = hit.iloc[0]
            entry = float(max(float(r.base) * (1 + en.THRESHOLD / 100), c.open))
            v = en.hold_fields(m, c.t, entry, float(r.lot), day, datetime.combine(day, time(16)))
            for k in COLS:
                log.at[i, k] = v.get(k)
            done += 1
    if done:
        shutil.copy(path, path + ".bak")
        log.to_csv(path + ".tmp", index=False)
        os.replace(path + ".tmp", path)
    return done, sorted(missing)


if __name__ == "__main__":
    n, missing = fill()
    print(f"Filled {n} trades." + (f" No saved candles for {', '.join(missing)}." if missing else ""))
    t = en.trades(en.read_log())
    t = t[t.pnl_5m.notna()]
    if t.empty:
        raise SystemExit("No trades with saved 1-minute candles.")
    for day, g in t.groupby("date"):
        note = "  (INCOMPLETE day: only the most-traded options)" if str(day) == "2026-12-22" else ""
        print(f"\n=== {day}: buy at 100%, sell after ... {note}")
        print(en.hold_table(g).to_string(index=False))
        early = g[g.cross_time.astype(str) < "09:30"]
        for name, x in (("reached 100% before 9:30", early), ("reached 100% later", g.drop(early.index))):
            if len(x):
                print(f"  Only options that {name}:")
                print("  " + en.hold_table(x).to_string(index=False).replace("\n", "\n  "))
