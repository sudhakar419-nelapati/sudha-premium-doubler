"""CE_SPIKE_FADES_BUY_PE: a separate 40-session paper test. PAPER ONLY.

    python ce_fade.py                 add the last day saved in logs/ (after run_log.py)
    python ce_fade.py 2026-12-28      add a given day
    python ce_fade.py --replay        rebuild the 25 Nov - 24 Dec replay (never counted)

It reads the evening files run_log.py saves. It needs no Dhan token, sends no
request, and has no code that can place an order. It reads patterns.py to see
what Patterns A and B did; it never writes to their files or changes them."""
import glob
import hashlib
import json
import math
import os
import sys
import warnings

import numpy as np
import pandas as pd

import patterns

HERE = os.path.dirname(os.path.abspath(__file__))
LOGS, OLD = os.path.join(HERE, "logs"), os.path.join(HERE, "atm_days")
CONFIG, LEDGER, SESSIONS, REPLAY, REPLAY_DAYS = (os.path.join(HERE, "ce_fade_" + x) for x in (
    "config.json", "signals.csv", "sessions.csv", "replay.csv", "replay_sessions.csv"))
REPORTS = os.path.join(HERE, "ce_fade_reports")
NAME = "CE_SPIKE_FADES_BUY_PE"

# FROZEN. The tests compare RULE_ID with the value below, so any change is caught.
RULES = dict(
    ce_rise=0.25,          # CE up 25%+ at the close of the candle before the fall
    rise_candles=6,        # against 6 candles (30 min) earlier; if the day is younger than that, yesterday's last close
    ce_fall=0.05,          # then the CE closes 5%+ lower in one 5-minute candle
    first="09:30", last="09:55",  # start of the falling candle, so it closes between 9:35 and 10:00
    iv_below=0.03,         # PE implied volatility 3%+ below its average at the closes of the first 3 candles
    iv_candles=3, rate=0.065,
    contracts=100, premium=5.0, prev_close=2.0,   # PE: contracts traded so far today, premium, yesterday's close
    hold=6,                # sold 6 candles (30 min) after the buy candle
    wait=3,                # the buy or the sale waits at most this many candles for a trade
    cost_pct=2.0)
RULE_ID = hashlib.sha256(json.dumps(RULES, sort_keys=True).encode()).hexdigest()[:12]
FROZEN_ID = "a577ee88b630"
SLOTS = pd.date_range("2026-01-01 09:15", "2026-01-01 15:25", freq="5min").strftime("%H:%M").tolist()
IX, N, LAST = {t: i for i, t in enumerate(SLOTS)}, len(SLOTS), SLOTS.index("15:10")
VIEWS = {"standalone": "A. Every signal", "managed": "B. Skips Pattern A conflicts"}
COLS = ["signal_id", "mode", "date", "symbol", "strike", "expiry", "lot", "pe_id", "ce_id", "signal_time", "signal_close", "rise_base",
        "ce_before", "ce_spike", "ce_rise_pct", "ce_after", "ce_fall_pct", "pe_signal_price", "pe_iv", "pe_iv_first15", "iv_dev_pct",
        "stock_price", "standalone", "managed", "skip_reason", "entry_time", "entry", "exit_time", "exit", "gross_pnl", "costs", "net_pnl",
        "gross_pct", "net_pct", "mfe_pct", "mae_pct", "pattern_a_conflict", "pattern_a_trade", "pattern_b_overlap", "pattern_b_trade", "rule_id", "marks"]


def config(path=CONFIG):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------- reading a day
def stock_closes(day, folder):
    d = patterns.stock_candles(day, folder)
    return None if d is None else d[["symbol", "time", "close"]]


def expiry_of(day, folder):
    """The nearest monthly expiry from the evening file. Stock options and futures share it."""
    path = os.path.join(folder, f"{day}_raw.csv.gz")
    if not os.path.exists(path):
        return None
    r = pd.read_csv(path, usecols=["kind", "expiry"], low_memory=False)
    x = sorted(e for e in r[r.kind.isin(["option", "future"])].expiry.dropna().unique() if e >= str(day))
    return x[0] if x else None


def _cdf(x):
    a = np.abs(x)
    t = 1 / (1 + .2316419 * a)
    y = 1 - np.exp(-a * a / 2) / math.sqrt(2 * math.pi) * t * (.31938153 + t * (-.356563782 + t * (
        1.781477937 + t * (-1.821255978 + t * 1.330274429))))
    return np.where(x >= 0, y, 1 - y)


def put_iv(price, stock, strike, years, rate=RULES["rate"]):
    """Black-Scholes volatility of a put, or NaN when the price does not give one. Never guessed."""
    price, stock, strike, years = np.broadcast_arrays(*(np.asarray(x, float) for x in (price, stock, strike, years)))
    lo, hi, disc = np.full(price.shape, .03), np.full(price.shape, 3.), np.exp(-rate * years)
    with np.errstate(all="ignore"):
        for _ in range(28):
            v = (lo + hi) / 2
            d1 = (np.log(stock / strike) + (rate + v * v / 2) * years) / (v * np.sqrt(years))
            low = strike * disc * _cdf(v * np.sqrt(years) - d1) - stock * _cdf(-d1) < price
            lo, hi = np.where(low, v, lo), np.where(low, hi, v)
        floor = np.maximum(strike * disc - stock, 0)
        good = (v > .04) & (v < 2.9) & (price > floor * 1.02) & (years > 0)
    return np.where(good, v, np.nan)


def _ff(x):
    return pd.DataFrame(x).ffill(axis=1).values


def _grid(d, ids, cols=("high", "low", "close", "volume")):
    row = {s: i for i, s in enumerate(ids)}
    k = d.t.dt.floor("5min").dt.strftime("%H:%M").map(IX)
    d = d.assign(k=k, r=d.sid.map(row))
    d = d[d.k.notna() & d.r.notna()].groupby(["r", "k"], as_index=False).agg(high=("high", "max"), low=("low", "min"), close=("close", "last"), volume=("volume", "sum"))
    out = []
    for c in cols:
        g = np.full((len(ids), N), np.nan)
        g[d.r.values.astype(int), d.k.values.astype(int)] = d[c].values
        out.append(g)
    return out


# ---------------------------------------------------------------- the rule
def day_signals(day, folder=LOGS, expiry=None, mode="PAPER", leave_out=(), prev_stocks=None, rivals=None):
    """(rows, facts). One row per stock: its first qualifying signal of the day, traded or skipped with the reason."""
    day, R = str(day), RULES
    a = pd.read_csv(os.path.join(folder, f"{day}_atm.csv.gz"), parse_dates=["t"], dtype={"sid": str})
    a = a[~a.symbol.isin(leave_out)].sort_values(["sid", "t"], kind="stable")
    d = a.t.dt.strftime("%Y-%m-%d")
    cur, before = a[d == day], sorted(x for x in d.unique() if x < day)
    if cur.empty or not before:
        raise ValueError(f"The option file for {day} has no candles for that day or the day before.")
    stocks, expiry = stock_closes(day, folder), expiry or expiry_of(day, folder)
    if stocks is None:
        raise ValueError(f"Stock candles are missing for {day}.")
    if not expiry:
        raise ValueError(f"The expiry date for {day} was not saved, so implied volatility cannot be worked out.")
    prev = a[d == before[-1]].groupby("sid").close.last()
    m = cur.drop_duplicates("sid")[["sid", "symbol", "side", "strike", "lot"]]
    p = m[m.side == "PE"].merge(m[m.side == "CE"][["symbol", "strike", "sid"]], on=["symbol", "strike"], suffixes=("", "_ce")).reset_index(drop=True)
    if rivals is None:   # what Patterns A and B did in the same evening files: read only
        rivals = patterns.day_trades(day, folder, prev_stocks=prev_stocks)
    A = {t["security_id"]: t for t in rivals if t["portfolio_id"] == "P2"}
    B = {t["security_id"]: t for t in rivals if t["portfolio_id"] == "P3"}
    H, L, C, V = _grid(cur[cur.side == "PE"], p.sid.tolist())
    CC = _grid(cur[cur.side == "CE"], p.sid_ce.tolist(), ("close",))[0]
    V = np.nan_to_num(V)
    pc, cpc, lot = p.sid.map(prev).values[:, None], p.sid_ce.map(prev).values[:, None], p.lot.values[:, None].astype(float)
    fill = lambda x, y: np.where(np.isnan(_ff(x)), y, _ff(x))
    F, CF = fill(C, pc), fill(CC, cpc)
    w = stocks.assign(k=stocks.time.map(IX)).dropna(subset=["k"]).pivot_table(index="symbol", columns="k", values="close")
    S = _ff(w.reindex(columns=range(N)).reindex(p.symbol).values)
    K = np.arange(N)
    n = R["rise_candles"]
    base = np.concatenate([np.repeat(cpc, n + 1, 1), CF[:, :-(n + 1)]], 1)       # 30 min before the candle that precedes the fall
    spike = np.concatenate([np.full((len(p), 1), np.nan), CF[:, :-1]], 1)
    secs = (pd.Timestamp(f"{expiry} 15:30") - pd.Timestamp(day)).total_seconds() - (9.25 * 3600 + 300 * (K + 1))
    iv = put_iv(F, S, p.strike.values[:, None], secs[None, :] / (365 * 86400))
    with np.errstate(all="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # a PE with no volatility at all
        first = np.nanmean(iv[:, :R["iv_candles"]], 1)[:, None]
        rise, fall = spike / base - 1, CF / spike - 1
        window = (K >= IX[R["first"]]) & (K <= IX[R["last"]])
        shape = (rise >= R["ce_rise"]) & (fall <= -R["ce_fall"]) & window
        known = np.isfinite(iv) & np.isfinite(first)
        iv_ok = iv < first * (1 - R["iv_below"])
        contracts = np.cumsum(V, 1) / lot
        liquid = (contracts >= R["contracts"]) & (F >= R["premium"]) & (pc >= R["prev_close"]) & ~np.isnan(C) & (V > 0)
    rows, day_id = [], day.replace("-", "")
    for i, o in enumerate(p.itertuples()):
        good = np.where(shape[i] & liquid[i] & known[i] & iv_ok[i])[0]
        no_iv = np.where(shape[i] & liquid[i] & ~known[i])[0]
        thin = np.where(shape[i] & ~liquid[i] & (iv_ok[i] | ~known[i]))[0]
        if len(good):
            k, why = int(good[0]), ""
        elif len(no_iv):
            k, why = int(no_iv[0]), "PE implied volatility not available"
        elif len(thin):
            k = int(thin[0])
            why = ("PE did not trade in the signal candle" if not V[i, k] > 0 else "yesterday's PE close missing or under ₹2" if not pc[i, 0] >= R["prev_close"]
                   else "PE premium under ₹5" if F[i, k] < R["premium"] else "under 100 PE contracts traded")
        else:
            continue
        num = lambda x, z=4: round(float(x), z) if np.isfinite(x) else None
        r = dict.fromkeys(COLS)
        r.update(signal_id=f"CF-{day_id}-{o.symbol}-{o.strike:g}PE", mode=mode, date=day, symbol=o.symbol, strike=o.strike, expiry=expiry, lot=int(o.lot),
                 pe_id=o.sid, ce_id=o.sid_ce, signal_time=SLOTS[k], signal_close=SLOTS[k + 1], rise_base="30 min earlier" if k - 1 - n >= 0 else "yesterday's close",
                 ce_before=num(base[i, k]), ce_spike=num(spike[i, k]), ce_rise_pct=num(rise[i, k] * 100, 2), ce_after=num(CF[i, k]), ce_fall_pct=num(fall[i, k] * 100, 2),
                 pe_signal_price=num(F[i, k]), pe_iv=num(iv[i, k] * 100, 2), pe_iv_first15=num(first[i, 0] * 100, 2),
                 iv_dev_pct=num((iv[i, k] / first[i, 0] - 1) * 100, 2), stock_price=num(S[i, k], 2), rule_id=RULE_ID,
                 pattern_a_conflict="No", pattern_b_overlap="Yes" if o.sid in B else "No", pattern_b_trade=B[o.sid]["trade_id"] if o.sid in B else "")
        if not why:
            why = _trade(r, H[i], L[i], C[i], V[i], F[i], k)
        t = A.get(o.sid)
        if t:
            r["pattern_a_trade"] = t["trade_id"]
            r["pattern_a_conflict"] = conflict(r["entry_time"] or SLOTS[k + 1], t)
        r["skip_reason"] = why
        r["standalone"] = "SKIPPED" if why else "TRADED"
        r["managed"] = "SKIPPED" if why or r["pattern_a_conflict"] == "Yes" else "TRADED"
        if not why and r["managed"] == "SKIPPED":
            r["skip_reason"] = "view B only: Pattern A already has this PE"
        rows.append(r)
    move = _market(stocks, prev_stocks if prev_stocks is not None else stock_closes(before[-1], folder))
    return rows, dict(date=day, options=len(p), signals=len(rows), market_pct=move, rule_id=RULE_ID)


def conflict(buy, a):
    """"Yes" when the buy candle falls inside Pattern A's own holding, both ends included. Buying in the
    same candle as Pattern A buys, or as it sells, counts: the order within a candle is not known."""
    return "Yes" if IX[a["entry_time"]] <= IX[buy] <= IX[a["exit_time"]] else "No"


def _trade(r, h, l, c, v, f, k):
    """Fills the trade into r, or returns why there was none."""
    R, avg = RULES, lambda j: (h[j] + l[j] + c[j]) / 3
    b = next((j for j in range(k + 1, k + 1 + R["wait"]) if v[j] > 0), None)
    if b is None:
        return "PE did not trade in the next 3 candles"
    end = min(b + R["hold"], LAST)
    s = next((j for j in range(end, min(end + R["wait"] + 1, N)) if v[j] > 0), None)
    e = avg(b)
    x, s = (avg(s), s) if s is not None else (f[end], end)   # nobody traded: last traded price
    seen = [j for j in range(b + 1, s + 1) if v[j] > 0]
    cost = e * R["cost_pct"] / 100
    # the PE's last price at each 5-minute close while the trade is open: only for the open-loss drawdown
    r.update(marks="|".join(f"{f[j]:g}" for j in range(b, s)))
    r.update(entry_time=SLOTS[b], entry=round(float(e), 4), exit_time=SLOTS[s], exit=round(float(x), 4),
             gross_pnl=round((x - e) * r["lot"], 2), costs=round(cost * r["lot"], 2), net_pnl=round((x - e - cost) * r["lot"], 2),
             gross_pct=round((x / e - 1) * 100, 3), net_pct=round((x / e - 1) * 100 - R["cost_pct"], 3),
             mfe_pct=round((max([h[j] for j in seen] + [e]) / e - 1) * 100, 2), mae_pct=round((min([l[j] for j in seen] + [e]) / e - 1) * 100, 2))
    return ""


def _market(now, last):
    """Average F&O stock's move at 3:15. Known only after the close: used to describe the day, never to trade."""
    if last is None:
        return None
    x = now[now.time <= "15:10"].sort_values("time").groupby("symbol").close.last() / last.sort_values("time").groupby("symbol").close.last() - 1
    return round(float(x.mean() * 100), 3) if x.notna().any() else None


# ---------------------------------------------------------------- saving: add only
def read(path, cols=COLS):
    if not os.path.exists(path):
        return pd.DataFrame(columns=cols)
    return pd.read_csv(path, dtype={"pe_id": str, "ce_id": str, "date": str}, keep_default_na=True).reindex(columns=cols)


def _write(df, path):
    df.to_csv(path + ".tmp", index=False)
    os.replace(path + ".tmp", path)


DAYS = ["date", "options", "signals", "market_pct", "rule_id", "saved_at"]


def clock():
    return pd.Timestamp.now(tz="Asia/Kolkata").strftime("%Y-%m-%d %H:%M")


def save(rows, facts, ledger=LEDGER, sessions=SESSIONS):
    """A saved signal or day is never changed. Returns (added, IDs that would differ now).
    Safe to repeat, also after a run that stopped half way."""
    old, new, known = read(ledger), pd.DataFrame(rows, columns=COLS), read(sessions, DAYS)
    if new.signal_id.duplicated().any():
        raise ValueError("Two signals have the same ID")
    was = old[old.date == facts["date"]].set_index("signal_id")
    differ = [r["signal_id"] for r in new.to_dict("records") if r["signal_id"] in was.index and any(
        _changed(was.at[r["signal_id"], c], r[c]) for c in cols_checked)]
    if facts["date"] in set(known.date):
        saved = known[known.date == facts["date"]].iloc[0]
        differ += sorted(set(was.index) ^ set(new.signal_id))
        differ += [f"day {facts['date']}: {c}" for c in ("options", "market_pct") if _changed(saved[c], facts[c])]
        return 0, differ
    add = new[~new.signal_id.isin(was.index)]
    if len(add) or not os.path.exists(ledger):
        _write(pd.concat([x for x in (old, add) if len(x)]) if len(old) or len(add) else old, ledger)
    _write(pd.concat([x for x in (known, pd.DataFrame([dict(facts, saved_at=clock())])) if len(x)]).sort_values("date"), sessions)
    return len(add), differ


cols_checked = [c for c in COLS if c not in ("signal_id", "mode")]


def _changed(a, b):
    """Has a saved value changed? Blank equals blank; prices may differ only by rounding."""
    blank = lambda v: v is None or v == "" or (not isinstance(v, str) and pd.isna(v))
    if blank(a) or blank(b):
        return not (blank(a) and blank(b))
    try:
        return abs(float(a) - float(b)) > .001
    except ValueError:
        return str(a) != str(b)


# ---------------------------------------------------------------- results
def traded(t, view):
    t = t[t[view] == "TRADED"].copy()
    for c in ("entry", "exit", "lot", "net_pnl", "net_pct", "gross_pct", "costs", "gross_pnl"):
        t[c] = pd.to_numeric(t[c])
    return t.sort_values(["date", "entry_time", "signal_id"])


def drawdown(t, money="net_pnl"):
    """Largest fall of realised profit from its highest point, starting at zero. Trades are booked when they
    are sold; all sales of one 5-minute candle are added together first, as their order is not known.
    Open losses are not included."""
    path = pd.concat([pd.Series([0.0]), t.groupby(["date", "exit_time"])[money].sum().sort_index().cumsum()])
    return float((path.cummax() - path).max())


def open_drawdown(t):
    """The same fall, but open trades are valued at every 5-minute close, with their cost already taken off.
    This is deeper than drawdown() whenever trades dip before they are sold."""
    top = done = worst = 0.0
    for _, g in t.groupby("date"):
        rows = [(IX[r.entry_time], IX[r.exit_time], [float(v) for v in str(r.marks).split("|")], r) for r in g.itertuples()]
        for k in range(N):
            done += sum(r.net_pnl for _, x, _, r in rows if x == k)
            now = done + sum((m[k - b] - r.entry) * r.lot - r.costs for b, x, m, r in rows if b <= k < x)
            top = max(top, now)
            worst = max(worst, top - now)
    return float(worst)


def progress(conf, days):
    """What the status panel shows."""
    n, rule_ok = len(days), RULE_ID == FROZEN_ID == conf["rule_id"]
    done = n >= conf["sessions"]
    active = conf["enabled"] is True and rule_ok and not done
    return dict(active=active, state="Active" if active else "Complete" if done else "Not Active", session=n, total=conf["sessions"], left=max(conf["sessions"] - n, 0),
                updated=None if not n or days.saved_at.isna().all() else str(days.saved_at.dropna().max()), rule_ok=rule_ok)


def stats(t):
    w, l = t[t.net_pct > 0], t[t.net_pct <= 0]
    loss = -l.net_pnl.sum()
    return dict(trades=len(t), wins=len(w), losses=len(l), win=100 * len(w) / len(t) if len(t) else None, avg_win=w.net_pct.mean() if len(w) else None,
                avg_loss=l.net_pct.mean() if len(l) else None, avg=t.net_pct.mean() if len(t) else None, net=float(t.net_pnl.sum()),
                pf=float(w.net_pnl.sum() / loss) if loss > 0 else None, max_dd=drawdown(t))


def account(t, capital):
    """One lot each on this view's own cash. Money comes back only when its trade is sold."""
    ev = sorted([(r.date, r.entry_time, 0, r.signal_id, r) for r in t.itertuples()] + [(r.date, r.exit_time, 1, r.signal_id, r) for r in t.itertuples()], key=lambda e: e[:4])
    cash, peak, used, short = capital, 0.0, 0.0, []
    for _, _, sale, sid, r in ev:
        money = r.entry * r.lot
        if not sale:
            if money + r.costs > cash:
                short.append(sid)
                continue
            cash, used = cash - money - r.costs, used + money
            peak = max(peak, used)
        elif sid not in short:
            cash, used = cash + money + r.net_pnl + r.costs, round(used - money, 4)
    return dict(capital=capital, cash=cash, used=used, peak=peak, short=short)


def day_range(t, draws=5000):
    """95% range of the average trade, resampling whole days: trades of one day move together."""
    g = t.groupby("date").net_pct.agg(["sum", "size"]).values
    if len(g) < 5:
        return None
    j = np.random.default_rng(1).integers(0, len(g), (draws, len(g)))
    return tuple(np.percentile(g[j, 0].sum(1) / g[j, 1].sum(1), [2.5, 97.5]))


def regime(x):
    return ("Not known" if pd.isna(x) else "Strong bullish" if x > .75 else "Mild bullish" if x > .25 else "Sideways" if x >= -.25
            else "Mild bearish" if x >= -.75 else "Strong bearish")


def table(groups):
    rows = []
    for name, t in groups:
        s = stats(t)
        rows.append({"Group": name, "Trades": s["trades"], "Win %": s["win"], "Average net %": s["avg"], "Net ₹ (1 lot)": s["net"], "Profit factor": s["pf"]})
    return pd.DataFrame(rows)


def held(t, view, capital):
    """The trades this view could really pay for, in order, from its own cash."""
    x = traded(t, view)
    return x[~x.signal_id.isin(account(x, capital)["short"])]


def daily(t, days, view, capital):
    """Signals, buys, sales, skips and refusals of each day."""
    x, short = held(t, view, capital), account(traded(t, view), capital)["short"]
    d = pd.DataFrame(index=sorted(days.date))
    count = lambda q: q.groupby("date").size().reindex(d.index).fillna(0).astype(int)
    d["Signals"], d["Bought"], d["Sold"] = count(t), count(x), count(x[x.exit_time.notna()])
    d["Skipped"], d["Rejected"] = count(t[t[view] == "SKIPPED"]), count(t[t.signal_id.isin(short)])
    d["Net ₹ (1 lot)"] = x.groupby("date").net_pnl.sum().reindex(d.index).fillna(0.0)
    return d


def evaluate(t, days, view, capital=750000):
    """Every check asked for at 40 sessions. `t` is the ledger."""
    x = held(t, view, capital)
    x["market"] = x.date.map(dict(zip(days.date, pd.to_numeric(days.market_pct)))).map(regime)
    out = dict(stats=stats(x), range=day_range(x), sessions=len(days), daily=x.groupby("date").agg(trades=("net_pct", "size"), avg_pct=("net_pct", "mean"), net=("net_pnl", "sum")).reindex(sorted(days.date)))
    out["daily"]["trades"] = out["daily"].trades.fillna(0).astype(int)
    out["daily"]["net"] = out["daily"].net.fillna(0.0)
    out["days_up"], out["days_traded"] = int((out["daily"].net > 0).sum()), int((out["daily"].trades > 0).sum())
    best = x.sort_values("net_pct").iloc[:-5] if len(x) > 5 else x.iloc[:0]
    top = x.groupby("date").net_pct.sum().idxmax() if len(x) else None
    out["checks"] = table([("All trades", x), ("Without the best 5 trades", best), (f"Without the best day ({top})", x[x.date != top])])
    out["overlap"] = table([("Pattern B also bought this PE that day", x[x.pattern_b_overlap == "Yes"]), ("New: Pattern B did not", x[x.pattern_b_overlap == "No"])])
    out["regime"] = table([(g, x[x.market == g]) for g in ("Strong bullish", "Mild bullish", "Sideways", "Mild bearish", "Strong bearish", "Not known") if (x.market == g).any()])
    out["base"] = table([(f"CE rise measured from {g}", x[x.rise_base == g]) for g in ("yesterday's close", "30 min earlier")])
    out["expiry"] = table([("Expiry day", x[x.date == x.expiry]), ("All other days", x[x.date != x.expiry])])
    out["open_dd"] = open_drawdown(x)
    out["cost"] = pd.DataFrame([{"Cost %": c, "Average net %": (x.gross_pct - c).mean() if len(x) else None,
                                 "Net ₹ (1 lot)": float((x.gross_pnl - x.entry * x.lot * c / 100).sum())} for c in (1, 2, 3, 4, 5)])
    a = held(t, "standalone", capital)
    out["conflict"] = table([("View A: every signal", a), ("View B: Pattern A conflicts skipped", held(t, "managed", capital)), ("The skipped conflicts alone", a[a.pattern_a_conflict == "Yes"])])
    return out


def _md(d):
    f = lambda v: "-" if v is None or pd.isna(v) else f"{v:,.2f}" if isinstance(v, (float, np.floating)) else str(v)
    return "\n".join(["| " + " | ".join(d.columns) + " |", "|" + "---|" * len(d.columns)] + ["| " + " | ".join(f(v) for v in r) + " |" for r in d.values])


def report(day, t, days, conf):
    """The end-of-session report as text."""
    day = str(day)
    now, n = t[t.date == str(day)], len(days)
    out = [f"# {NAME}: {day}", f"Session {n} of {conf['sessions']}. Paper only. Rule {RULE_ID}, unchanged.", ""]
    for v, name in VIEWS.items():
        cap = conf["virtual_capital"][v]
        e, d = evaluate(t, days, v, cap), stats(held(t, v, cap).query("date == @day"))
        s = e["stats"]
        out += [f"## View {name}", f"Today: {d['trades']} trades, ₹{d['net']:,.0f}. So far: {s['trades']} trades, ₹{s['net']:,.0f}, drawdown ₹{s['max_dd']:,.0f} on finished trades, ₹{e['open_dd']:,.0f} with open losses.", "", _md(e["checks"]), ""]
        if n >= conf["sessions"]:
            r = e["range"]
            out += [f"95% range of the average trade: {r[0]:+.1f}% to {r[1]:+.1f}%" if r else "Too few days for a range.", f"Days up: {e['days_up']} of {e['days_traded']} with trades.",
                    "", _md(e["regime"]), "", _md(e["cost"]), "", _md(e["overlap"]), "", _md(e["base"]), ""]
    out += ["## Today's signals", _md(now[["symbol", "strike", "signal_time", "ce_rise_pct", "ce_fall_pct", "iv_dev_pct", "entry", "exit", "net_pct", "standalone", "managed", "skip_reason"]]) if len(now) else "None.", ""]
    if n >= conf["sessions"]:
        out += ["The planned sessions are complete. This is evidence, not proof: one good stretch of 40 days can still be luck.",
                f"Research average for comparison: {conf['research']['managed']:+.1f}% (view B), {conf['research']['standalone']:+.1f}% (view A)."]
    return "\n".join(out)


# ---------------------------------------------------------------- running it
def update(day, conf=None, folder=LOGS):
    conf, day = conf or config(), str(day)
    if RULE_ID != FROZEN_ID or conf["rule_id"] != RULE_ID:
        return "NOT ADDED: the frozen rule has been changed. Restore ce_fade.py and ce_fade_config.json."
    if conf["enabled"] is not True:
        return "The paper test is switched OFF and waiting for approval. Nothing was added."
    if not conf["start_date"] or day < conf["start_date"]:
        return f"{day} is before the start ({conf['start_date']}). Nothing was added."
    done = read(SESSIONS, DAYS)
    if day not in set(done.date):
        if len(done) >= conf["sessions"]:
            return f"The {conf['sessions']} sessions are complete. Nothing more is added."
        if len(done) and day < done.date.max():
            print(f"  Note: {day} is added after later days. Its report counts all saved days.")
    rows, facts = day_signals(day, folder)
    n, differ = save(rows, facts)
    t, days = read(LEDGER), read(SESSIONS, DAYS)
    os.makedirs(REPORTS, exist_ok=True)
    path = os.path.join(REPORTS, f"{day}.md")
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as f:
            f.write(report(day, t, days, conf))
    now = t[t.date == day]
    return (f"{NAME} {day}: {len(now)} signals, view A traded {(now.standalone == 'TRADED').sum()}, view B {(now.managed == 'TRADED').sum()}. "
            f"{n} new. Session {len(days)} of {conf['sessions']}." + (f" {len(differ)} would differ now; the saved ones were kept." if differ else ""))


def replay():
    """The research days, rebuilt by this module. Kept apart from the paper test for ever."""
    rows, days, prev = [], [], None
    files = sorted(glob.glob(os.path.join(OLD, "????-??-??_atm.csv.gz")) + glob.glob(os.path.join(LOGS, "????-??-??_atm.csv.gz")), key=os.path.basename)
    seen = {}
    for f in files:
        day = os.path.basename(f)[:10]
        if day <= "2026-12-24":
            seen.setdefault(day, os.path.dirname(f))
    for day, folder in seen.items():
        r, f = day_signals(day, folder, "2026-12-29", "REPLAY", ("BOSCHLTD",))
        rows, days = rows + r, days + [f]
    _write(pd.DataFrame(rows, columns=COLS), REPLAY)
    _write(pd.DataFrame(days, columns=DAYS), REPLAY_DAYS)
    return len(rows), len(days)


if __name__ == "__main__":
    if "--replay" in sys.argv:
        print("Replay: %d signals over %d days" % replay())
    else:
        done = sorted(os.path.basename(f)[:10] for f in glob.glob(os.path.join(LOGS, "????-??-??_atm.csv.gz")))
        day = next((x for x in sys.argv[1:] if not x.startswith("-")), done[-1] if done else None)
        if not day:
            raise SystemExit("No saved day in logs. Run run_log.py first.")
        import engine as en
        now = en.now_ist()
        if day == str(now.date()) and now.time() < en.SESSION_DONE:
            raise SystemExit("The market is still open. Run it after 3:45 pm.")
        try:
            print(update(day))
        except (ValueError, FileNotFoundError) as e:
            raise SystemExit(f"NOT ADDED: {e}")
