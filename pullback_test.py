"""EMA5 pullback after +100%, on days already in the log.

    python pullback_test.py

Uses the 1-minute candles in logs/ and asks Dhan for each option's 5-minute
candles, slowly (about 1 a second), so it can also run while the live app is open."""
import os
import shutil
import time as _time
from datetime import date, datetime, time, timedelta

import pandas as pd

import engine as en
from daily_log import LOG_DIR

COLS = [c for c in en.LOG_COLS if c.startswith("pull_")]


def fill(dhan, today, path=None, folder=None, pause=0.8):
    path, folder = path or en.LOG_FILE, folder or LOG_DIR
    log = en.read_log(path).astype(object)
    todo = log[(log.rule == en.RULE_VERSION) & (log.primary == "Yes") & log.entry.notna()
               & log.pull_status.isna() & log.status.isin(["STOP", "DAY EXIT"])
               & (log.expiry.astype(str) >= str(today))]
    done, notes = 0, []
    for day_text, g in todo.groupby("date"):
        name = os.path.join(folder, f"{day_text}_candles.csv")
        if not os.path.exists(name):
            notes.append(f"{day_text}: no saved 1-minute candles")
            continue
        ones, day = pd.read_csv(name, parse_dates=["t"]), date.fromisoformat(str(day_text))
        books = {str(k): d.sort_values("t") for k, d in ones.groupby("security_id")}
        print(f"{day_text}: {len(g)} options, about {len(g) * (pause + 0.3) / 60:.0f} minutes")
        for i, r in g.iterrows():
            m = books.get(str(r.security_id))
            if m is None:
                continue
            try:
                five = dhan.candles(r.security_id, "NSE_FNO", "OPTSTK", day - timedelta(days=8), day)
            except en.DhanError as e:
                if "login" in str(e):
                    raise
                notes.append(f"{day_text} {r.symbol}: {e}")
                continue
            v = en.ema_pullback(m, five, pd.Timestamp(f"{day_text} {r.cross_time}"), float(r.lot), day,
                                 datetime.combine(day, time(16)))
            for k in ("pull_time", "pull_exit_time"):
                v[k] = f"{v[k]:%H:%M}" if v[k] is not None else None
            for k in COLS:
                log.at[i, k] = v.get(k)
            done += 1
            _time.sleep(pause)
    if done:
        shutil.copy(path, path + ".bak")
        log.to_csv(path + ".tmp", index=False)
        os.replace(path + ".tmp", path)
    return done, notes


if __name__ == "__main__":
    try:
        n, notes = fill(en.Dhan(*en.credentials()), en.now_ist().date())
    except en.DhanError as e:
        raise SystemExit(f"STOPPED: {e}")
    print(f"Filled {n} options.")
    for x in notes[:5]:
        print("  Skipped", x)
    t = en.trades(en.read_log())
    t = t[t.pull_status.notna()]
    for day, g in t.groupby("date"):
        note = "  (INCOMPLETE day: only the most-traded options)" if str(day) == "2026-12-22" else ""
        print(f"\n=== {day}: buy at the EMA5 touch, exit below EMA5 ==={note}")
        print("  " + ", ".join(f"{v} {k}" for k, v in g.pull_status.value_counts().items()))
        x = en.pull_table(g)
        print(x.to_string(index=False) if len(x) else "  No trades.")
