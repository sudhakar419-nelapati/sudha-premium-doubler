"""Four independent virtual portfolios and their consolidated view. Paper only.

It only reads finished or live paper trades. It never changes a strategy, a
signal or paper_trades.csv, and it has no code that can place an order."""
import json
import os

import pandas as pd

import engine as en

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "portfolio_config.json")
LEDGER = os.path.join(HERE, "portfolio_trades.csv")      # A, B and C, added to each evening
SESSIONS = os.path.join(HERE, "portfolio_sessions.csv")  # days checked for A, B and C, even with no trade
RESEARCH = os.path.join(HERE, "portfolio_research.csv")  # 25 Nov - 24 Dec study, never counted
IDS = ("P1", "P2", "P3", "P4")
COLS = ["portfolio_id", "trade_id", "mode", "date", "symbol", "side", "strike", "expiry", "security_id", "lot",
        "signal_time", "entry_time", "entry", "exit_time", "exit", "reason", "status", "rule"]
METHODS = {"one_lot": "One lot", "fixed_rupees": "Fixed rupees per trade", "pct_capital": "% of the portfolio's own equity"}


def config(path=CONFIG):
    with open(path) as f:
        return json.load(f)


def allocation(conf, method=None):
    """{portfolio: rupees} and the reserve nobody may use."""
    method, total = method or conf["allocation"], conf["total_virtual_capital"]
    reserve = total * conf["reserve_pct"] / 100 if method == "equal_reserve" else 0
    w = conf["allocation_weights"][method]
    s = sum(w[p] for p in IDS)
    cap = {p: round((total - reserve) * w[p] / s, 2) for p in IDS}
    return cap, round(total - sum(cap.values()), 2)


def read(path):
    if not os.path.exists(path):
        return pd.DataFrame(columns=COLS)
    return pd.read_csv(path, dtype={"security_id": str, "date": str}).reindex(columns=COLS)


def add_trades(rows, path=LEDGER):
    """Append only. A saved trade is never changed or removed.
    Returns (added, trades that came out differently this time)."""
    old = read(path)
    new = pd.DataFrame(rows, columns=COLS)
    if new.trade_id.duplicated().any():
        raise ValueError("Two trades have the same ID")
    if len(new) and set(new["mode"]) != {"PAPER"}:
        raise ValueError("Only paper trades may be saved here")
    known = old.set_index("trade_id")
    same = new[new.trade_id.isin(known.index)]
    differ = [r.trade_id for r in same.itertuples()
              if abs(float(known.entry[r.trade_id]) - r.entry) > .001 or abs(float(known.exit[r.trade_id]) - r.exit) > .001]
    add = new[~new.trade_id.isin(known.index)]
    if len(add) or not os.path.exists(path):
        out = pd.concat([x for x in (old, add) if len(x)]) if len(old) or len(add) else old
        out.to_csv(path + ".tmp", index=False)
        os.replace(path + ".tmp", path)
    return len(add), differ


def mark_session(day, count, path=SESSIONS):
    s = pd.read_csv(path, dtype=str) if os.path.exists(path) else pd.DataFrame(columns=["date", "trades"])
    if str(day) not in set(s.date):
        s = pd.concat([s, pd.DataFrame([dict(date=str(day), trades=str(count))])]).sort_values("date")
        s.to_csv(path + ".tmp", index=False)
        os.replace(path + ".tmp", path)


def doubler_trades(log):
    """Portfolio 1 straight from paper_trades.csv, so its record exists only once."""
    t = en.trades(log)
    t = t[t.status.isin(["STOP", "DAY EXIT", "OPEN"])]
    out = pd.DataFrame(dict(portfolio_id="P1", mode="PAPER", date=t.date.astype(str), symbol=t.symbol, side=t.side,
                            strike=pd.to_numeric(t.strike), expiry=t.expiry, security_id=t.security_id.astype(str),
                            lot=t.lot, signal_time=t.cross_time, entry_time=t.cross_time,
                            entry=pd.to_numeric(t.entry), exit_time=t.exit_time, exit=pd.to_numeric(t.exit),
                            reason=t.status.str.lower(), status=t.status.where(t.status == "OPEN", "CLOSED"), rule=t.rule))
    out["pnl_lot"] = t.pnl  # the strategy's own result, after its own cost
    out["trade_id"] = [f"PD-{d.replace('-', '')}-{s}-{k:g}{x}" for d, s, k, x in
                       zip(out.date, out.symbol, out.strike, out.side)]
    return out


def gather(conf, period="official", log=None):
    """(trades, {portfolio: checked days}). Official and research are never mixed."""
    log = en.read_log() if log is None else log
    main = doubler_trades(log)
    main_days = set(log[log.rule == en.RULE_VERSION].date.astype(str))
    if period == "official":
        abc, start = read(LEDGER), conf["start_date"]
        days = set(pd.read_csv(SESSIONS, dtype=str).date) if os.path.exists(SESSIONS) else set()
        main, abc = main[main.date >= start], abc[abc.date >= start]
        main_days, days = {d for d in main_days if d >= start}, {d for d in days if d >= start}
    else:
        abc, start = read(RESEARCH), conf["start_date"]
        main, main_days = main[main.date < start], {d for d in main_days if d < start}
        days = set(abc.date)
    abc = abc.copy()
    for c in ("entry", "exit", "lot"):
        abc[c] = pd.to_numeric(abc[c])
    abc["pnl_lot"] = (abc.exit - abc.entry * (1 + conf["cost_pct"] / 100)) * abc.lot
    t = pd.concat([x for x in (main, abc) if len(x)]) if len(main) or len(abc) else main
    if t.trade_id.duplicated().any():
        raise ValueError("A trade is recorded twice")
    return t, {"P1": sorted(main_days), **{p: sorted(days) for p in IDS[1:]}}


def lots_for(sizing, price_per_lot, equity):
    m = sizing["method"]
    if m == "one_lot":
        return 1
    money = sizing.get("rupees", 0) if m == "fixed_rupees" else equity * sizing.get("pct", 0) / 100
    return int(money // price_per_lot)


def simulate(trades, capital, sizing, days):
    """One portfolio on its own cash. Nothing from another portfolio comes in here.
    A buy happens before a sale of the same minute, so cash is never reused early."""
    ev = []
    trades = trades.reset_index(drop=True)
    for i, r in enumerate(trades.itertuples()):
        ev.append((r.date, str(r.entry_time), 0, r.trade_id, i))
        ev.append((r.date, "99" if r.status == "OPEN" else str(r.exit_time), 1, r.trade_id, i))
    realised, used, held, book, curve = 0.0, 0.0, {}, [], []
    start_equity, today, peak = capital, None, {}
    for d, tm, kind, tid, i in sorted(ev):
        r = trades.iloc[i]
        if d != today:
            today, start_equity = d, capital + realised
        if kind == 0:
            one = float(r.entry * r.lot)
            n, cash = lots_for(sizing, one, start_equity), capital + realised - used
            limit = capital * sizing.get("max_exposure_pct", 100) / 100
            why = ("under one lot" if n < 1 else "maximum positions open" if sizing.get("max_open") and
                   len(held) >= sizing["max_open"] else "exposure limit" if used + n * one > limit and limit < capital else
                   "not enough cash" if n * one > cash else "")
            rec = dict(r, lots=0 if why else n, money_used=0 if why else n * one, skipped=why, pnl=0.0)
            if not why:
                held[tid] = rec
                used += n * one
                peak[d] = max(peak.get(d, 0), used)
            book.append(rec)
        elif tid in held:
            rec = held[tid]
            rec["pnl"] = float(r.pnl_lot) * rec["lots"]
            if r.status != "OPEN":
                realised += rec["pnl"]
                used = round(used - rec["money_used"], 6)
                del held[tid]
                curve.append((d, tm, tid, realised))
    b = pd.DataFrame(book) if book else trades.assign(lots=0, money_used=0.0, skipped="", pnl=0.0)
    done = b[(b.skipped == "") & (b.status == "CLOSED")]
    live = b[(b.skipped == "") & (b.status == "OPEN")]
    daily = pd.DataFrame({"pnl": done.groupby("date").pnl.sum(), "trades": done.groupby("date").size()}).reindex(
        sorted(set(days) | set(done.date))).fillna(0)
    daily["equity"] = capital + daily.pnl.cumsum()
    daily["drawdown_pct"] = (daily.equity / daily.equity.cummax().clip(lower=capital) - 1) * 100 if capital else 0.0
    daily["peak_used"] = pd.Series(peak, dtype=float).reindex(daily.index).fillna(0)
    daily["used_pct"] = daily.peak_used / capital * 100 if capital else 0.0
    unreal = float(live.pnl.sum())
    c = pd.DataFrame(curve, columns=["date", "time", "trade_id", "realised"])
    return dict(book=b, daily=daily, curve=c, capital=capital, cash=capital + realised - used, used=used,
                realised=realised, unrealised=unreal, open=len(live), skipped=int((b.skipped != "").sum()),
                **stats(done.pnl, c.realised, capital))


def stats(pnl, realised, capital):
    e = pd.Series([0.0] + list(realised))
    dd = float((e.cummax() - e).max())
    loss = -pnl[pnl < 0].sum()
    return dict(trades=len(pnl), win=float((pnl > 0).mean() * 100) if len(pnl) else None,
                profit_factor=float(pnl[pnl > 0].sum() / loss) if loss > 0 else None,
                max_dd=dd, max_dd_pct=dd / capital * 100 if capital else None)


def run_all(conf, period="official", sizing=None, method=None, log=None):
    trades, days = gather(conf, period, log)
    cap, reserve = allocation(conf, method)
    sizing = sizing or conf["official_sizing"]
    return {p: simulate(trades[trades.portfolio_id == p], cap[p], sizing, days[p]) for p in IDS}, reserve


def combine(P, reserve):
    """Sums the four. The reserve counts as cash that no strategy can use."""
    capital = sum(x["capital"] for x in P.values()) + reserve
    moves = pd.concat([x["curve"].assign(p=p, step=x["curve"].realised.diff().fillna(x["curve"].realised))
                       for p, x in P.items()]).sort_values(["date", "time", "trade_id"], kind="stable")
    path = moves.step.cumsum()
    pnl = pd.DataFrame({p: x["daily"].pnl for p, x in P.items()})
    pnl["Combined"] = pnl.fillna(0).sum(axis=1)
    out = dict(capital=capital, cash=sum(x["cash"] for x in P.values()) + reserve, used=sum(x["used"] for x in P.values()),
               realised=sum(x["realised"] for x in P.values()), unrealised=sum(x["unrealised"] for x in P.values()),
               open=sum(x["open"] for x in P.values()), skipped=sum(x["skipped"] for x in P.values()), reserve=reserve,
               pnl_by_day=pnl.sort_index())
    every = pd.concat([x["book"][(x["book"].skipped == "") & (x["book"].status == "CLOSED")] for x in P.values()])
    out.update(stats(every.pnl if len(every) else pd.Series(dtype=float), path, capital))
    out["net"] = out["realised"] + out["unrealised"]
    out["return_pct"] = out["net"] / capital * 100
    eq = capital + out["pnl_by_day"].Combined.cumsum()
    out["equity"] = eq
    out["drawdown_pct"] = (eq / eq.cummax().clip(lower=capital) - 1) * 100
    return out


def contribution(P):
    """Each strategy's share of all winning and all losing rupees."""
    w = {p: x["book"][(x["book"].status == "CLOSED")].pnl for p, x in P.items()}
    win, loss = {p: s[s > 0].sum() for p, s in w.items()}, {p: -s[s < 0].sum() for p, s in w.items()}
    tw, tl = sum(win.values()), sum(loss.values())
    return pd.DataFrame([dict(Portfolio=p, **{"Winning trades ₹": win[p], "Share of profits %": win[p] / tw * 100 if tw else None,
                                              "Losing trades ₹": -loss[p], "Share of losses %": loss[p] / tl * 100 if tl else None,
                                              "Net ₹": win[p] - loss[p]}) for p in P])


NEED = 10  # shared days before a correlation is shown


def correlation(P):
    """Correlation of daily returns, and how many days each pair shares."""
    r = pd.DataFrame({p: x["daily"].pnl / x["capital"] if x["capital"] else float("nan") for p, x in P.items()})
    n = r.notna().astype(int).T @ r.notna().astype(int)
    return r.corr(min_periods=2).where(n >= NEED), n


def risk_table(P, c):
    """Average day divided by the size of a normal day's swing, on days all four share."""
    r = pd.DataFrame({p: x["daily"].pnl / x["capital"] * 100 if x["capital"] else float("nan") for p, x in P.items()})
    common = r.dropna()
    rows = []
    total = sum(x["capital"] for x in P.values())
    comb = sum(common[p] * P[p]["capital"] / total for p in P) if total else common.sum(axis=1)
    for name, s in [*((p, common[p]) for p in P), ("Combined", comb)]:
        sd = s.std()
        rows.append(dict(Portfolio=name, **{"Shared days": len(s), "Average day %": s.mean() if len(s) else None,
                         "Usual daily swing %": sd if len(s) > 1 else None, "Return per unit of risk": s.mean() / sd if len(s) >= NEED and sd > 0 else None}))
    return pd.DataFrame(rows)


def overlap(P):
    """How often two portfolios hold the same option, or the same stock and side, at the same time."""
    b = {p: x["book"][x["book"].skipped == ""] for p, x in P.items()}
    rows = []
    for i, p in enumerate(IDS):
        for q in IDS[i + 1:]:
            m = b[p].merge(b[q], on=["date", "symbol", "side"], suffixes=("", "_2")) if len(b[p]) and len(b[q]) else pd.DataFrame()
            if len(m):
                end, end2 = (m[c].fillna("99").astype(str) for c in ("exit_time", "exit_time_2"))
                m = m[(m.entry_time.astype(str) < end2) & (m.entry_time_2.astype(str) < end)]
            days = len(set(b[p].date) & set(b[q].date))
            same = int((m.strike == m.strike_2).sum()) if len(m) else 0
            rows.append(dict(Pair=f"{p} and {q}", **{"Shared days": days, "Same option held together": same,
                             "Same stock and side held together": len(m),
                             "Share of smaller portfolio %": m.trade_id.nunique() / min(len(b[p]), len(b[q])) * 100 if len(m) else 0.0}))
    return pd.DataFrame(rows)
