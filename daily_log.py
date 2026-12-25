"""End-of-day research log. Records only: nothing here changes a paper trade.

logs/YYYY-MM-DD_signals.csv  one row per paper signal
logs/YYYY-MM-DD_candles.csv  1-minute option candles of those signals, so any
                             other stop, target or entry can be replayed later
logs/YYYY-MM-DD_raw.csv.gz   whole-day 5-minute candles with volume and OI: every
                             F&O stock, its two nearest futures, and every option
                             that doubled or came close
logs/YYYY-MM-DD_market.csv.gz  end-of-day volume, OI and prices of all scanned options
logs/YYYY-MM-DD_profile.csv  5-minute volume and OI from the 100% candle onwards
Column prefixes say when a value was known:
  before_  before the signal candle began   -> usable as an entry filter
  sig_     when the signal candle closed    -> usable only for a later entry
  buildup_before is a before_ value; the other build-up columns are sig_ values
  after_   what happened afterwards         -> results, never a filter"""
import os
from datetime import timedelta

import pandas as pd

import engine as en

LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
TRADE = ["rule", "date", "symbol", "side", "strike", "expiry", "security_id", "tradable",
         "why_not", "base", "cross_time", "lot", "status", "entry", "exit", "exit_time",
         "ret", "pnl", "pnl_delayed", "candle_stop", "candle_status", "pnl_candle", "close_time",
         "close_entry", "close_status", "pnl_close", "unclear",
         "buildup_before", "buildup", "fut_price_chg", "fut_oi_chg", "opt_buildup", "opt_oi_chg",
         "fut_oi_x", "opt_oi_x", "ema_gap", "best", "verdict", "checks",
         "after3_entry", "after3_status", "pnl_after3",
         "sig_stop", "sig_status", "sig_exit", "sig_exit_time", "sig_pnl",
         "sig_15m", "sig_30m", "sig_45m", "sig_60m", "fut_at_signal",
         "pnl_15m", "pnl_30m", "pnl_45m", "pnl_60m", "pct_delayed",
         "pnl_5m", "pnl_10m", "next_entry", "next_5m", "next_10m",
         "next_15m", "next_30m", "next_45m",
         "pull_time", "pull_entry", "pull_stop", "pull_status", "pull_exit",
         "pull_exit_time", "pull_pnl", "pull_5m", "pull_10m", "pull_15m", "pull_30m", "pull_45m"]
BEFORE = ["days_to_expiry", "other_signals", "stock_price", "otm_pct", "option_gap_pct",
          "option_lots", "option_lots_per_candle", "option_vol_vs_yday", "option_turnover_rs",
          "oi", "oi_change_pct", "stock_gap_pct", "stock_move_pct", "stock_vol_ratio",
          "nifty_move_pct"]
SIG = ["lots", "vol_vs_before", "range_pct", "close_position", "low_below_entry_pct"]
AFTER = ["max_5m", "max_15m", "max_30m", "max_60m", "max_1510", "min_15m", "min_30m",
         "min_1510", "at_1510", "mins_to_peak", "worst_before_peak"]
COLUMNS = TRADE + ["before_" + c for c in BEFORE] + ["sig_" + c for c in SIG] + ["after_" + c for c in AFTER]


def pct(a, b):
    return round((a / b - 1) * 100, 2) if b and pd.notna(a) and pd.notna(b) else None


def ratio(a, b):
    return round(a / b, 2) if b and pd.notna(a) and pd.notna(b) else None


def underlying(df, session, prev, t):
    """Gap, move and price of a stock or index, using candles before time t."""
    y, d = df[df.t.dt.date == prev], df[df.t.dt.date == session]
    if y.empty or d.empty:
        return {}
    b, base = d[d.t < t], y.close.iloc[-1]
    price = b.close.iloc[-1] if len(b) else d.open.iloc[0]  # 9:15 signal: only the open is known
    out = dict(price=price, gap=pct(d.open.iloc[0], base), move=pct(price, base))
    old = df[(df.t.dt.date < session) & (df.t.dt.time < t.time())]
    if len(b) and len(old):
        # volume so far today against the average by this time on earlier days
        out["vol"] = ratio(b.volume.sum(), old.groupby(old.t.dt.date).volume.sum().mean())
    return out


def features(r, five, one, stock, nifty, res):
    session, prev, t, lot = res["session"], res["prev"], r["cross_time"], r["lot"]
    y, d = five[five.t.dt.date == prev], five[five.t.dt.date == session]
    b, c = d[d.t < t], d[d.t == t].iloc[0]
    s, n = underlying(stock, session, prev, t), underlying(nifty, session, prev, t)
    f = {"before_days_to_expiry": (pd.Timestamp(r["expiry"]).date() - session).days,
         "before_other_signals": sum(1 for x in res["rows"] if x["primary"] == "Yes"
                                     and x["side"] == r["side"] and x["cross_time"] < t),
         "before_option_gap_pct": pct(d.open.iloc[0], r["base"]),
         "before_stock_price": s.get("price"), "before_stock_gap_pct": s.get("gap"),
         "before_stock_move_pct": s.get("move"), "before_stock_vol_ratio": s.get("vol"),
         "before_nifty_move_pct": n.get("move")}
    if s.get("price"):
        away = pct(r["strike"], s["price"])
        f["before_otm_pct"] = away if r["side"] == "CE" else -away  # negative = in the money
    if len(b):
        f.update({"before_option_lots": round(b.volume.sum() / lot, 1),
                  "before_option_lots_per_candle": round(b.volume.mean() / lot, 1),
                  "before_option_vol_vs_yday": ratio(b.volume.mean(), y.volume.mean()),
                  "before_option_turnover_rs": round((b.volume * b.close).sum())})
        if "oi" in five and pd.notna(b.oi.iloc[-1]):
            f["before_oi"] = b.oi.iloc[-1]
            f["before_oi_change_pct"] = pct(b.oi.iloc[-1], y.oi.iloc[-1])
    f.update({"sig_lots": round(c.volume / lot, 1),
              "sig_vol_vs_before": ratio(c.volume, b.volume.mean()) if len(b) else None,
              "sig_range_pct": pct(c.high, c.low),
              "sig_close_position": ratio(c.close - c.low, c.high - c.low)})
    if r["entry"] is None or one is None or one.empty:
        return f
    e = r["entry"]
    f["sig_low_below_entry_pct"] = pct(c.low, e)
    m = one[one.t >= t]
    m = m[m.high >= r["base"] * (1 + en.THRESHOLD / 100)].iloc[0].t
    end = pd.Timestamp.combine(session, en.DAY_EXIT) + timedelta(minutes=5)
    held = one[(one.t >= m) & (one.t < end)]
    lows = held[held.t > m]  # the entry minute's low may be from before the entry
    for k in (5, 15, 30, 60):
        f[f"after_max_{k}m"] = pct(held[held.t < m + timedelta(minutes=k)].high.max(), e)
    for k in (15, 30):
        f[f"after_min_{k}m"] = pct(lows[lows.t < m + timedelta(minutes=k)].low.min(), e)
    peak = held.loc[held.high.idxmax()].t
    f.update({"after_max_1510": pct(held.high.max(), e), "after_min_1510": pct(lows.low.min(), e),
              "after_at_1510": pct(held.close.iloc[-1], e),
              "after_mins_to_peak": int((peak - m).total_seconds() // 60),
              "after_worst_before_peak": min(0, pct(lows[lows.t < peak].low.min(), e) or 0)})
    return f


def save_profiles(dhan, futs, signals, day, folder=None):
    """logs/<day>_profile.csv: 5-minute volume and OI of each signal. Signals
    that could not be fetched keep any rows saved earlier."""
    folder = folder or LOG_DIR
    os.makedirs(folder, exist_ok=True)
    path, problems, parts = os.path.join(folder, f"{day}_profile.csv"), [], []
    old = pd.read_csv(path, dtype={"security_id": str}) if os.path.exists(path) else None
    for r in signals:
        sid = str(r["security_id"])
        try:
            p = en.fetch_profile(dhan, futs.get(r["symbol"], []), r, en.now_ist())
            if p.empty:
                raise en.DhanError("no candles")
        except en.DhanError as e:
            if "login" in str(e):
                raise
            problems.append(f"{r['symbol']} {r['side']} 5-minute detail: {e}")
            if old is not None:
                parts.append(old[old.security_id == sid])
            continue
        for i, k in enumerate(("symbol", "side", "strike")):
            p.insert(i, k, r[k])
        p.insert(0, "security_id", sid)
        parts.append(p)
    parts = [p for p in parts if len(p)]
    if parts:
        write(pd.concat(parts), path)
    return len(parts), problems


RAW = ["kind", "symbol", "side", "strike", "expiry", "security_id", "time",
       "open", "high", "low", "close", "volume", "oi"]


def save_raw(dhan, master, options, day, folder=None, progress=print):
    """`options`: dicts with symbol, side, strike, expiry, security_id and, when
    already fetched, `df`. Saved even if some fail; returns (instruments, problems)."""
    folder = folder or LOG_DIR
    os.makedirs(folder, exist_ok=True)
    todo = [dict(o, kind="option", seg="NSE_FNO", ins="OPTSTK") for o in options]
    for symbol, futs in sorted(master[2].items()):
        live = [(x, sid) for x, sid in futs if x >= day][:2]
        todo += [dict(kind="future", symbol=symbol, expiry=str(x), security_id=sid,
                      seg="NSE_FNO", ins="FUTSTK") for x, sid in live]
        if live and symbol in master[1]:
            todo.append(dict(kind="stock", symbol=symbol, security_id=master[1][symbol],
                             seg="NSE_EQ", ins="EQUITY"))
    parts, problems = [], []
    for n, x in enumerate(todo, 1):
        if n % 100 == 0:
            progress(f"  {n} of {len(todo)} instruments...")
        df = x.get("df")
        if df is None:
            try:
                df = dhan.candles(x["security_id"], x["seg"], x["ins"], day, day)
            except en.DhanError as e:
                if "login" in str(e):
                    raise
                problems.append(f"{x['kind']} {x['symbol']}: {e}")
                continue
        d = df[df.t.dt.date == day]
        if d.empty:
            continue
        d = d.assign(time=d.t.dt.strftime("%H:%M"), **{k: x.get(k) for k in RAW[:6]})
        parts.append(d.reindex(columns=RAW))
    if parts:
        write(pd.concat(parts), os.path.join(folder, f"{day}_raw.csv.gz"))
    return len(parts), problems


def save_market(market, day, folder=None):
    """One row per scanned option at the end of the day, doubled or not."""
    folder = folder or LOG_DIR
    os.makedirs(folder, exist_ok=True)
    opts, quotes = market
    rows = []
    for o in opts.itertuples():
        x = quotes.get(str(o.sid)) or {}
        h = x.get("ohlc") or {}
        rows.append(dict(symbol=o.symbol, side=o.side, strike=o.strike, expiry=o.expiry,
                         security_id=o.sid, lot=o.lot, last=x.get("last_price"),
                         open=h.get("open"), high=h.get("high"), low=h.get("low"),
                         dhan_close=h.get("close"), net_change=x.get("net_change"),
                         volume=x.get("volume"), oi=x.get("oi")))
    write(pd.DataFrame(rows), os.path.join(folder, f"{day}_market.csv.gz"))
    return len(rows)


def scanned_options(scanner):
    """Options whose candles the scan already holds: no extra Dhan calls."""
    return [dict(symbol=o.symbol, side=o.side, strike=o.strike, expiry=str(o.expiry),
                 security_id=o.sid, df=scanner.cache[o.sid][1])
            for o in scanner.market[0].itertuples() if o.sid in scanner.cache]


def read_profile(day, sid, folder=None):
    path = os.path.join(folder or LOG_DIR, f"{day}_profile.csv")
    if not os.path.exists(path):
        return None
    p = pd.read_csv(path, dtype={"security_id": str})
    p = p[p.security_id == str(sid)].drop(columns=["security_id", "symbol", "side", "strike"])
    return p.reset_index(drop=True) if len(p) else None


def write(df, path):
    df.to_csv(path + ".tmp", index=False, compression="gzip" if path.endswith(".gz") else None)
    os.replace(path + ".tmp", path)


def save_day(scanner, res, folder=None):
    """Returns (number of signals logged, list of problems)."""
    folder = folder or LOG_DIR
    os.makedirs(folder, exist_ok=True)
    session, start = res["session"], res["session"] - timedelta(days=12)
    problems, empty = [], en.to_frame(None)

    def get(name, *args):
        try:
            df = scanner.dhan.candles(*args, start, session)
        except en.DhanError as e:
            df = empty
            problems.append(f"{name}: {e}")
        else:
            if df.empty:
                problems.append(f"{name}: no candles")
        return df

    nifty = get("NIFTY", 13, "IDX_I", "INDEX")
    out, raw, stocks = [], [], {}
    for r in res["rows"]:
        if r["primary"] != "Yes":
            continue
        s = r["symbol"]
        if s not in stocks:
            stocks[s] = get(s, scanner.master[1][s], "NSE_EQ", "EQUITY")
        five = scanner.cache[r["security_id"]][1]
        one = scanner.cache.get("1m" + str(r["security_id"]), (None, None))[1]
        if one is None and r["status"] == "NO DATA":
            problems.append(f"{s} {r['side']}: no 1-minute data")
        rec = {k: r.get(k) for k in TRADE}
        for k in ("cross_time", "exit_time", "close_time", "sig_exit_time", "pull_time", "pull_exit_time"):
            rec[k] = f"{rec[k]:%H:%M}" if rec[k] is not None else None
        rec.update(features(r, five, one, stocks[s], nifty, res))
        out.append(rec)
        if one is not None:
            o = one[["t", "open", "high", "low", "close", "volume"]].copy()
            for i, k in enumerate(("security_id", "symbol", "side", "strike")):
                o.insert(i, k, r[k])
            raw.append(o)
    write(pd.DataFrame(out, columns=COLUMNS).sort_values("cross_time"),
          os.path.join(folder, f"{session}_signals.csv"))
    if raw:
        write(pd.concat(raw), os.path.join(folder, f"{session}_candles.csv"))
    sig = [dict(r, date=str(session), cross_time=f"{r['cross_time']:%H:%M}")
           for r in res["rows"] if r["primary"] == "Yes"]
    problems += save_profiles(scanner.dhan, scanner.master[2], sig, session, folder)[1]
    return len(out), problems
