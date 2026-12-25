"""Packs the stock candles that atm_history.py saved into one file to upload.

    python export_stocks.py      (after atm_history.py; about a minute)

Writes atm_days/stocks.csv.gz: 5-minute price and volume of every F&O stock."""
import os

import pandas as pd

import atm_history as ah
import engine as en
from daily_log import write


def pack(equities, work=ah.WORK, out=ah.OUT):
    parts = []
    for symbol, sid in sorted(equities.items()):
        path = os.path.join(work, f"stock_{sid}.pkl")
        if os.path.exists(path):
            f = pd.read_pickle(path)
            if len(f):
                parts.append(f[["t", "open", "high", "low", "close", "volume"]].assign(symbol=symbol))
    if not parts:
        return 0
    os.makedirs(out, exist_ok=True)
    write(pd.concat(parts), os.path.join(out, "stocks.csv.gz"))
    return len(parts)


if __name__ == "__main__":
    try:
        opts, eq, _ = en.load_master()
    except en.DhanError as e:
        raise SystemExit(f"STOPPED: {e}")
    n = pack({s: eq[s] for s in opts.symbol.unique() if s in eq})
    print(f"Packed {n} stocks in atm_days/stocks.csv.gz" if n else "No stock candles found: run atm_history.py first.")
