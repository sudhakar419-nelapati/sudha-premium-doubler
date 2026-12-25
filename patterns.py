"""Patterns A, B and C for one finished day, from the files run_log.py saves.
FROZEN on 25 Dec 2026 for the 40-session paper test: do not change a number here.

A  before 10:00, PE over 30% below its day high and a 5-min candle down 10%+; sell after 45 min
B  before 10:00, stock up over 1% and its 5-min candle down 0.35%+; buy PE; sell at +20%, else ~3:15
C  10:00-12:00, stock rose over 0.5% in 9:20-9:30 and the CE makes a shooting star; sell at +30%, else ~3:15

Fills: average of high, low and close of the first candle that really traded after
the signal. Dhan's candle open is not used: it is usually the previous close."""
import os
from datetime import date

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
SLOTS = pd.date_range("2026-01-01 09:15", "2026-01-01 15:10", freq="5min").strftime("%H:%M").tolist()
IX, N = {t: i for i, t in enumerate(SLOTS)}, len(SLOTS)
RULES = {"P2": dict(code="A", ce=False, window=("09:20", "09:55"), hold=9, target=None),
         "P3": dict(code="B", ce=False, window=("09:20", "09:55"), hold=99, target=.20),
         "P4": dict(code="C", ce=True, window=("10:00", "11:55"), hold=99, target=.30)}
VERSION = "v1"


def stock_candles(day, folder):
    """5-minute stock candles of `day` from the evening files, or None."""
    path = os.path.join(folder, f"{day}_raw.csv.gz")
    if os.path.exists(path):
        r = pd.read_csv(path, low_memory=False)
        r = r[r.kind == "stock"]
        if len(r):
            return r[["symbol", "time", "open", "close"]]
    path = os.path.join(HERE, "atm_days", "stocks.csv.gz")
    if os.path.exists(path):
        r = pd.read_csv(path)
        r = r[r.t.str[:10] == str(day)]
        if len(r):
            return r.assign(time=r.t.str[11:16])[["symbol", "time", "open", "close"]]
    return None


def _ago(x, n):
    return np.concatenate([np.full((len(x), n), np.nan), x[:, :-n]], 1)


def _ff(x):
    return pd.DataFrame(x).ffill(axis=1).values


def day_trades(day, folder=None, expiry_of=None, prev_stocks=None):
    """All trades of A, B and C on `day`, as ledger rows."""
    folder, day = folder or os.path.join(HERE, "logs"), str(day)
    a = pd.read_csv(os.path.join(folder, f"{day}_atm.csv.gz"), parse_dates=["t"], dtype={"sid": str})
    a["date"] = a.t.dt.strftime("%Y-%m-%d")
    cur = a[a.date == day].sort_values(["sid", "t"])
    before = sorted(x for x in a.date.unique() if x < day)
    if cur.empty or not before:
        raise ValueError(f"The ATM file for {day} has no candles for that day or the day before.")
    prev = before[-1]
    now, last = stock_candles(day, folder), prev_stocks if prev_stocks is not None else stock_candles(prev, folder)
    if now is None or last is None:
        raise ValueError(f"Stock candles are missing for {day if now is None else prev}.")
    m = cur.drop_duplicates("sid")[["sid", "symbol", "side", "strike", "lot"]].reset_index(drop=True)
    row, M = {s: i for i, s in enumerate(m.sid)}, len(m)

    def grid(col):
        g = np.full((M, N), np.nan)
        k = cur.t.dt.floor("5min").dt.strftime("%H:%M").map(IX)
        z = k.notna()
        g[cur.sid[z].map(row).values, k[z].values.astype(int)] = cur[col][z].values
        return g
    O, H, L, C, V = (grid(c) for c in ("open", "high", "low", "close", "volume"))
    pc = m.sid.map(a[a.date == prev].sort_values("t").groupby("sid").close.last()).values[:, None]
    w = now.pivot_table(index="symbol", columns=now.time.map(IX), values=["open", "close"])
    stock = lambda c: w[c].reindex(columns=range(N)).reindex(m.symbol).values
    SO, SC = stock("open"), stock("close")
    sprev = m.symbol.map(last.sort_values("time").groupby("symbol").close.last()).values[:, None]
    F, SF, ce, K = _ff(C), _ff(SC), (m.side == "CE").values[:, None], np.arange(N)
    with np.errstate(all="ignore"):
        ok = (np.cumsum(np.nan_to_num(V), 1) / m.lot.values[:, None] >= 100) & (F >= 5) & (pc >= 2) & ~np.isnan(C)
        top = np.fmax.accumulate(np.nan_to_num(H), 1)
        rng = np.where(H > L, H - L, np.nan)
        upper, lower = (H - np.maximum(O, C)) / rng, (np.minimum(O, C) - L) / rng
        usual = pd.DataFrame(np.nan_to_num(H - L).T).rolling(6, min_periods=6).mean().values.T
        rise = ((SF[:, 2] / SF[:, 0] - 1) * 100)[:, None]
        sig = {"P2": (1 - F / top > .30) & ((C / O - 1) * 100 <= -10) & ~ce,
               "P3": ((SF / sprev - 1) * 100 > 1.0) & ((SC / SO - 1) * 100 <= -.35) & ~ce,
               "P4": (upper >= .55) & (lower <= .15) & (_ago(C / _ago(F, 4) - 1, 1) > 0) & (rng >= usual)
                     & (rise > .5) & (K >= 3) & ce}
    can = np.zeros((M, N), bool)
    can[:, 1:] = ok[:, :-1]
    can &= O > 0
    can[:, -1] = False
    out = []
    for pid, r in RULES.items():
        e = np.zeros((M, N), bool)
        e[:, 1:] = (sig[pid] & ok)[:, :-1]
        e &= can
        lo, hi = IX[r["window"][0]], IX[r["window"][1]] + 1
        for i in np.where(e[:, lo:hi].any(1))[0]:
            k = lo + int(e[i, lo:hi].argmax())
            t = _follow(H[i], L[i], C[i], V[i], F[i], k, r["hold"], r["target"])
            if t is None:
                continue
            o = m.iloc[i]
            out.append(dict(portfolio_id=pid,
                            trade_id=f"{r['code']}-{day.replace('-', '')}-{o.symbol}-{o.strike:g}{o.side}",
                            mode="PAPER", date=day, symbol=o.symbol, side=o.side, strike=o.strike,
                            expiry=(expiry_of or {}).get(o.sid, ""), security_id=o.sid, lot=int(o.lot),
                            signal_time=SLOTS[k - 1], status="CLOSED", rule=VERSION, **t))
    return out


def _follow(h, l, c, v, f, k, hold, target):
    avg = lambda j: (h[j] + l[j] + c[j]) / 3
    j0 = next((j for j in range(k, min(k + 3, N - 1)) if v[j] > 0), None)
    if j0 is None:
        return None  # nobody traded within three candles: no fill
    e, end = avg(j0), min(j0 + hold - 1, N - 1)
    for j in range(j0 + 1, N):
        if not v[j] > 0:
            continue
        if target and j <= end and h[j] >= e * (1 + target) * 1.005:  # must trade through the target
            x, why = e * (1 + target), "target"
            break
        if j > end or j == N - 1:
            x, why = avg(j), "time"
            break
    else:
        j, x, why = N - 1, f[N - 1], "time"
    return dict(entry_time=SLOTS[j0], entry=round(float(e), 4), exit_time=SLOTS[j], exit=round(float(x), 4), reason=why)
