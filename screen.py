"""Keeps the ATM screen after market hours. Past days come from the ATM candle
files in logs/ or atm_days/; the last live screen is kept in logs/last_screen.csv."""
import glob
import os
from datetime import date

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
FOLDERS = [os.path.join(HERE, "logs"), os.path.join(HERE, "atm_days")]
LAST = os.path.join(HERE, "logs", "last_screen.csv")


def from_candles(df, day):
    """The same table as the live screen, as it stood at the close of `day`."""
    df = df.assign(d=df.t.dt.date).sort_values("t")
    rows = {}
    for (symbol, side), f in df.groupby(["symbol", "side"]):
        today, before = f[f.d == day], f[f.d < day]
        if today.empty:
            continue
        prev = float(before.close.iloc[-1]) if len(before) else None
        change = lambda x: round((float(x) / prev - 1) * 100, 1) if prev else None
        r = rows.setdefault(symbol, {"Stock": symbol, "ATM Strike": float(f.strike.iloc[0])})
        last, lot = float(today.close.iloc[-1]), float(f.lot.iloc[0])
        r.update({f"{side} LTP": last, f"{side} Change %": change(last), f"{side} Max %": change(today.high.max()),
                  f"{side} Volume": int(today.volume.sum()), f"{side} Contracts": int(today.volume.sum() / lot)})
    columns = ["Stock", "ATM Strike"] + [f"{s} {c}" for s in ("CE", "PE")
                                         for c in ("LTP", "Change %", "Max %", "Volume", "Contracts")]
    return pd.DataFrame(sorted(rows.values(), key=lambda r: r["Stock"])).reindex(columns=columns)


def saved_days(folders=None):
    """{day: file}, newest first."""
    found = {}
    for folder in folders or FOLDERS:
        for path in glob.glob(os.path.join(folder, "????-??-??_atm.csv.gz")):
            found.setdefault(os.path.basename(path)[:10], path)
    return dict(sorted(found.items(), reverse=True))


def load_day(path):
    day = date.fromisoformat(os.path.basename(path)[:10])
    return from_candles(pd.read_csv(path, parse_dates=["t"], dtype={"sid": str}), day)


def keep(rows, session, at, path=LAST):
    """Called after each live scan. Never replaces a good screen with a blank one."""
    df = pd.DataFrame(rows)
    if df.empty or df.get("CE Change %", pd.Series(dtype=float)).notna().sum() == 0:
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    df.assign(session=str(session), at=f"{at:%H:%M}").to_csv(path + ".tmp", index=False)
    os.replace(path + ".tmp", path)


def last(path=LAST):
    """(session, time, table) of the last live screen, or None."""
    if not os.path.exists(path):
        return None
    df = pd.read_csv(path)
    return str(df.session.iloc[0]), str(df["at"].iloc[0]), df.drop(columns=["session", "at"])
