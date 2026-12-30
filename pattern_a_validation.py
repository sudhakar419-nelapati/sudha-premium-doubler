"""Paper validation of Pattern A: the six pass marks, checked once after 40 sessions.

    python pattern_a_validation.py                              progress and data checks
    python pattern_a_validation.py --freeze-commit <hash>       the same, and names the freeze commit in the report
    python pattern_a_validation.py --reviewed "<your note>"     only after a review: accepts a changed recording file or an
                                                                unexplained weekday, and prints the note in the report.
                                                                It cannot excuse a changed Pattern A file, a missing
                                                                session or a data problem.

Before session 40 it shows progress only: no profit and no pass or fail.
It reads the saved records and never changes them. The only file it can write is
pattern_a_validation_report.md, once. It has no order code, and nothing else uses it.
PASS means the paper test was passed. It does not approve live trading."""
import csv
import glob
import hashlib
import json
import os
import sys
from datetime import date, timedelta
from fractions import Fraction

import numpy as np
import pandas as pd

import patterns
import portfolio as pf

HERE = os.path.dirname(os.path.abspath(__file__))
LOGS = os.path.join(HERE, "logs")
CRITERIA = os.path.join(HERE, "pattern_a_criteria.json")
REPORT = os.path.join(HERE, "pattern_a_validation_report.md")
PID = "P2"
MARKS = dict(first_session="2026-12-30", sessions=40, half=20, min_trades=200, average_above_pct=0, profit_factor_above=1.30,
             best_removed=5, cost_pct=2, high_cost_pct=4)
TINY = 1e-9   # a difference this small is computer rounding: it counts as exactly at the limit, which is not above it


def above(x, limit):
    return bool(x - limit > TINY)


def file_hash(path):
    """SHA-256 with Windows and Unix line endings treated alike."""
    with open(path, "rb") as f:
        return hashlib.sha256(f.read().replace(b"\r\n", b"\n")).hexdigest()


# ------------------------------------------------ frozen files
def integrity(criteria, folder=HERE):
    """(files that must not change but did, recording files that changed)."""
    def changed(names):
        return [n for n, h in names.items() if not os.path.exists(os.path.join(folder, n)) or file_hash(os.path.join(folder, n)) != h]
    bad = changed({**criteria["must_not_change"], **criteria["evaluation_method"]})
    if criteria["marks"] != MARKS:
        bad.append("the pass marks in pattern_a_criteria.json")
    return bad, changed(criteria["recording_files"])


# ------------------------------------------------ market days
def days_inside(path):
    return set(pd.read_csv(path, usecols=["t"], dtype=str).t.str[:10].unique())


def register(logs=LOGS, sessions=pf.SESSIONS, start=MARKS["first_session"], limit=MARKS["sessions"]):
    """The first `limit` market days from `start`, each RECORDED, CAN BE REBUILT or MISSING.
    Returns (table, weekdays that cannot be shown to be holidays)."""
    files = {os.path.basename(f)[:10]: f for f in sorted(glob.glob(os.path.join(logs, "????-??-??_atm.csv.gz")))}
    inside = {d: days_inside(f) for d, f in files.items() if d >= start}
    done = set(pd.read_csv(sessions, dtype=str).date) if os.path.exists(sessions) else set()
    market = sorted({d for x in inside.values() for d in x if d >= start} | {d for d in done if d >= start})
    rows = []
    for d in market[:limit]:
        state = "RECORDED" if d in done and d in files else "MISSING"
        if state == "MISSING" and d in files:
            try:
                patterns.day_trades(d, logs)
                state = "CAN BE REBUILT"
            except (ValueError, FileNotFoundError, KeyError):
                pass
        rows.append(dict(session=len(rows) + 1, date=d, state=state))
    unknown, last = [], rows[-1]["date"] if rows else ""
    d = date.fromisoformat(start)
    while str(d) <= last:
        # a file that holds candles from before and after a day, but none of that day, shows the market was shut
        shut = any(min(x) < str(d) < max(x) for x in inside.values())
        if d.weekday() < 5 and str(d) not in market and not shut:
            unknown.append(str(d))
        d += timedelta(days=1)
    return pd.DataFrame(rows, columns=["session", "date", "state"]), unknown


# ------------------------------------------------ trades
def ledger(path=pf.LEDGER):
    t = pf.read(path)
    t = t[t.portfolio_id == PID].copy()
    for c in ("entry", "exit", "lot", "strike"):
        t[c] = pd.to_numeric(t[c], errors="coerce")
    return t


def rebuild(day, logs=LOGS):
    """(Pattern A trades worked out again by the frozen code, signals nobody filled)."""
    lost, real = [], patterns._follow

    def watch(h, l, c, v, f, k, hold, target):
        out = real(h, l, c, v, f, k, hold, target)
        if out is None:
            lost.append((np.array(h, float), int(k), hold, target))
        return out
    patterns._follow = watch        # only listens, and only inside this function
    try:
        rows = patterns.day_trades(day, logs)
    finally:
        patterns._follow = real
    rule = patterns.RULES[PID]
    unfilled, lost = [], [x for x in lost if x[2:] == (rule["hold"], rule["target"])]
    if lost:
        a = pd.read_csv(os.path.join(logs, f"{day}_atm.csv.gz"), dtype={"sid": str})
        a = a[a.t.str[:10] == day].sort_values(["sid", "t"])
        k = pd.to_datetime(a.t).dt.floor("5min").dt.strftime("%H:%M").map(patterns.IX)
        for h, at, _, _ in lost:
            for (stock, strike, side), g in a[k.notna()].groupby(["symbol", "strike", "side"]):
                x = np.full(patterns.N, np.nan)
                x[k[g.index].astype(int)] = g.high
                if side == "PE" and np.array_equal(x, h, equal_nan=True):
                    unfilled.append(dict(date=day, option=f"{stock} {strike:g} {side}", signal_time=patterns.SLOTS[at - 1]))
    return pd.DataFrame([r for r in rows if r["portfolio_id"] == PID], columns=pf.COLS), unfilled


def no_real_sale(t, logs=LOGS):
    """Trades whose sale candle had no buyer or seller, so the price is only the last known one."""
    out = []
    for day, g in t.groupby("date"):
        a = pd.read_csv(os.path.join(logs, f"{day}_atm.csv.gz"), usecols=["sid", "t", "volume"], dtype={"sid": str})
        a = a[a.sid.isin(g.security_id) & (a.t.str[:10] == day) & (a.volume > 0)]
        traded = set(zip(a.sid, pd.to_datetime(a.t).dt.floor("5min").dt.strftime("%H:%M")))
        out += [r.trade_id for r in g.itertuples() if (r.security_id, r.exit_time) not in traded]
    return out


def data_checks(t, reg, every=None, logs=LOGS, sessions=pf.SESSIONS, research=pf.RESEARCH):
    """(problems that stop a result, unfilled signals). `t` = trades of the 40 sessions, `every` = the whole ledger."""
    bad, unfilled = [], []
    if t.trade_id.duplicated().any() or t.duplicated(["date", "security_id"]).any():
        bad.append("A trade is recorded twice: " + ", ".join(t.trade_id[t.trade_id.duplicated(keep=False)].unique()[:5]))
    if (t.date < MARKS["first_session"]).any():
        bad.append("A trade from before the official start is in the test.")
    past = set(pf.read(research).trade_id) & set(t.trade_id)
    if past:
        bad.append(f"{len(past)} past research trades are in the test.")
    if len(t) and set(t["mode"]) != {"PAPER"}:
        bad.append("A trade is not marked PAPER.")
    if set(t.side) - {"PE"}:
        bad.append("A trade is not a PE.")
    if (t.status != "CLOSED").any():
        bad.append(f"{(t.status != 'CLOSED').sum()} trades are not closed.")
    wrong = t[t[["entry", "exit", "lot"]].isna().any(axis=1) | (t.entry <= 0) | (t.exit < 0) | (t.lot <= 0)
              | ~(t.signal_time.astype(str) < t.entry_time.astype(str)) | ~(t.entry_time.astype(str) < t.exit_time.astype(str))]
    if len(wrong):
        bad.append(f"Wrong price, lot or time in: {', '.join(wrong.trade_id[:5])}")
    whole = pf.read(pf.LEDGER) if every is None else every
    noted = pd.read_csv(sessions, dtype=str).set_index("date").trades.astype(int) if os.path.exists(sessions) else pd.Series(dtype=int)
    for d in reg.date[reg.state == "RECORDED"]:
        try:
            again, lost = rebuild(d, logs)
        except (ValueError, FileNotFoundError, KeyError) as e:
            bad.append(f"{d} could not be rebuilt from its candles: {e}")
            continue
        unfilled += lost
        a, b = again.set_index("trade_id"), t[t.date == d].drop_duplicates("trade_id").set_index("trade_id")
        if set(a.index) != set(b.index):
            bad.append(f"{d}: saved trades differ from the rebuilt ones ({', '.join(sorted(set(a.index) ^ set(b.index))[:5])})")
        both = a.index.intersection(b.index)
        for c in ("entry", "exit", "lot"):
            off = both[(a.loc[both, c].astype(float) - b.loc[both, c].astype(float)).abs() > .001]
            if len(off):
                bad.append(f"{d}: {c} differs in {', '.join(off[:5])}")
        for c in ("signal_time", "entry_time", "exit_time"):
            off = both[a.loc[both, c].astype(str) != b.loc[both, c].astype(str)]
            if len(off):
                bad.append(f"{d}: {c} differs in {', '.join(off[:5])}")
        if int(noted.get(d, -1)) != int((whole.date == d).sum()):
            bad.append(f"{d}: the session list says {noted.get(d, 'nothing')} trades, the records hold {int((whole.date == d).sum())}.")
    stale = no_real_sale(t[t.date.isin(reg.date[reg.state == "RECORDED"])], logs) if len(t) else []
    if stale:
        bad.append(f"Nobody traded at the sale, so the price is not reliable: {', '.join(stale[:5])}. You must decide how to treat them.")
    return bad, unfilled


def cash_refused(all_trades, conf=None):
    """Trades the virtual portfolio could not afford. They still count here."""
    conf = conf or pf.config()
    t = all_trades[all_trades.date >= conf["start_date"]]
    if t.empty:
        return []
    t = t.assign(pnl_lot=(t.exit - t.entry * (1 + conf["cost_pct"] / 100)) * t.lot)
    book = pf.simulate(t, pf.allocation(conf)[0][PID], conf["official_sizing"], sorted(t.date.unique()))["book"]
    return list(book.trade_id[book.skipped != ""])


# ------------------------------------------------ the six marks
def measure(t, days):
    """The figures behind the six marks. `days` = the 40 session dates in order."""
    m = MARKS
    pct = (t.exit / t.entry - 1) * 100 - m["cost_pct"]
    net = (t.exit - t.entry * (1 + m["cost_pct"] / 100)) * t.lot
    high = (t.exit - t.entry * (1 + m["high_cost_pct"] / 100)) * t.lot
    best = t.assign(net=net).sort_values(["net", "trade_id"], ascending=[False, True]).index[:m["best_removed"]]
    one, two = t.date.isin(days[:m["half"]]), t.date.isin(days[m["half"]:m["sessions"]])
    mean = lambda x: float(x.mean()) if len(x) else float("nan")
    return dict(trades=len(t), average=mean(pct), gross_profit=float(net[net > 0].sum()), gross_loss=float(-net[net < 0].sum()),
                without_best=mean(pct.drop(best)), first=mean(pct[one]), last=mean(pct[two]), high_cost=float(high.sum()),
                net=float(net.sum()), median=float(pct.median()) if len(t) else float("nan"), win=mean(net > 0) * 100, best=list(t.trade_id[best]))


def measure_again(rows, days):
    """The same figures worked out separately with exact fractions, no pandas. `rows` = dicts of text."""
    F = lambda x: Fraction(str(x))
    x = [dict(id=r["trade_id"], d=r["date"], pct=(F(r["exit"]) / F(r["entry"]) - 1) * 100 - 2,
              net=(F(r["exit"]) - F(r["entry"]) * Fraction(102, 100)) * F(r["lot"]),
              high=(F(r["exit"]) - F(r["entry"]) * Fraction(104, 100)) * F(r["lot"])) for r in rows]
    mean = lambda v: sum(v) / len(v) if v else None
    ranked = sorted(x, key=lambda r: (-r["net"], r["id"]))
    return dict(trades=len(x), average=mean([r["pct"] for r in x]), gross_profit=sum(r["net"] for r in x if r["net"] > 0),
                gross_loss=sum(-r["net"] for r in x if r["net"] < 0), without_best=mean([r["pct"] for r in ranked[5:]]),
                first=mean([r["pct"] for r in x if r["d"] in set(days[:20])]), last=mean([r["pct"] for r in x if r["d"] in set(days[20:40])]),
                high_cost=sum(r["high"] for r in x), best=[r["id"] for r in ranked[:5]])


def disagree(a, b):
    """The names of the figures on which the two calculations differ."""
    out = [] if a["best"] == b["best"] and a["trades"] == b["trades"] else ["best five or number of trades"]
    for k in ("average", "gross_profit", "gross_loss", "without_best", "first", "last", "high_cost"):
        x, y = a[k], b[k]
        if y is None or x != x:
            if not (y is None and x != x):
                out.append(k)
        elif abs(x - float(y)) > 1e-6 * max(1, abs(float(y))):
            out.append(k)
    return out


def judge(f, sessions):
    """(PASS, FAIL or NOT ENOUGH DATA, the scorecard)."""
    m = MARKS
    ok = lambda x: x == x and above(x, m["average_above_pct"])
    pct = lambda x: "no trades" if x != x else f"{x:+.2f}%"
    enough = sessions >= m["sessions"] and f["trades"] >= m["min_trades"]
    if f["gross_loss"] > 0:
        factor = f["gross_profit"] / f["gross_loss"]
        pf_ok, pf_text = above(factor, m["profit_factor_above"]), f"{factor:.4f}"
    else:
        pf_ok, pf_text = f["gross_profit"] > 0, "NO LOSSES" if f["gross_profit"] > 0 else "NO PROFITS AND NO LOSSES"
    card = [
        ("1. Sample size", "40 sessions and at least 200 trades", f"{sessions} sessions, {f['trades']} trades", enough, "Closed Pattern A trades of the 40 sessions"),
        ("2. Average return", "above 0%", pct(f["average"]), ok(f["average"]), "Mean of (exit / entry - 1) x 100 - 2, every trade equal"),
        ("3. Profit factor", "above 1.30", pf_text, pf_ok, "Net profits / net losses in rupees, 1 lot, 2% cost"),
        ("4. Without the 5 best trades", "above 0%", pct(f["without_best"]), ok(f["without_best"]), "Same mean without the five highest net rupee trades"),
        ("5. Both halves", "both above 0%", f"{pct(f['first'])} / {pct(f['last'])}", ok(f["first"]) and ok(f["last"]), "Mean of sessions 1-20 / sessions 21-40"),
        ("6. 4% cost", "above Rs 0", f"Rs {f['high_cost']:,.2f}", above(f["high_cost"], 0), "Sum of (exit - entry x 1.04) x lot")]
    result = "NOT ENOUGH DATA" if not enough else "PASS" if all(c[3] for c in card) else "FAIL"
    return result, card


# ------------------------------------------------ report
def table(head, rows):
    return "\n".join(["| " + " | ".join(head) + " |", "|" + "---|" * len(head)] + ["| " + " | ".join(str(c) for c in r) + " |" for r in rows])


def write_report(result, card, f, t, reg, notes, criteria, commit):
    t = t.assign(pct=(t.exit / t.entry - 1) * 100 - 2, net=(t.exit - t.entry * 1.02) * t.lot).sort_values(["date", "exit_time", "trade_id"])
    run = pd.Series([0.0, *t.net.cumsum()])
    drawdown = float((run.cummax() - run).max())
    streak = most = 0
    for x in t.net:
        streak = streak + 1 if x < 0 else 0
        most = max(most, streak)
    rs = lambda x: f"Rs {x:,.0f}"
    line = lambda r: (r.date, r.symbol, f"{r.strike:g} {r.side}", f"{r.entry:.2f}", f"{r.exit:.2f}", f"{r.pct:+.1f}%", rs(r.net))
    by = lambda c: [(k, len(g), rs(g.net.sum()), f"{g.pct.mean():+.1f}%") for k, g in t.groupby(c)]
    stocks = sorted(((k, len(g), g.net.sum()) for k, g in t.groupby("symbol")), key=lambda x: x[2])
    before = criteria["preliminary_observation"]
    text = f"""# Pattern A: paper validation report

**Final decision: {result}**

This is a paper test only. It does not approve live trading and does not change Pattern A.

## A. Test overview
- Sessions: {reg.date.iloc[0]} to {reg.date.iloc[-1]}, {len(reg)} completed market sessions.
- Eligible completed trades: {len(t)}.
- Pattern A files match the frozen version: yes.
- Pass marks frozen: {criteria['frozen_at']}. Code commit then: `{criteria['code_commit']}`. Freeze commit: `{commit or 'not given when this report was made'}`.
- Not counted: {before['dates'][0]} and {before['dates'][1]} were preliminary observation. They had {before['trades']} trades and a net result of {rs(before['net_rupees'])}, known before the marks were frozen.

## B. Scorecard
{table(["Condition", "Needed", "Result", "Pass?", "How it is worked out"], [(a, b, c, "PASS" if d else result if result == "NOT ENOUGH DATA" and a[0] == "1" else "FAIL", e) for a, b, c, d, e in card])}

## C. Performance (1 lot, after 2% cost)
{table(["Measure", "Value"], [("Average return per trade", f"{f['average']:+.2f}%"), ("Median return", f"{f['median']:+.2f}%"), ("Profit factor", card[2][2]),
    ("Gross profits", rs(f['gross_profit'])), ("Gross losses", rs(f['gross_loss'])), ("Total net P&L", rs(f['net'])), ("Win rate", f"{f['win']:.1f}%"),
    ("Maximum drawdown, trade by trade in order of sale", rs(drawdown)), ("Sessions 1-20 average", f"{f['first']:+.2f}%"), ("Sessions 21-40 average", f"{f['last']:+.2f}%"),
    ("Average without the 5 best trades", f"{f['without_best']:+.2f}%"), ("Total P&L at 4% cost", rs(f['high_cost'])), ("Longest losing streak", f"{most} trades")])}

Past research, for comparison only and not included: 227 trades, 27 Nov to 24 Dec 2026, average +7.4%, profit factor 1.67, Rs 55,726 at 4% cost.

## D. More detail
### Five best trades
{table(["Date", "Stock", "Option", "Buy", "Sell", "Return", "Net"], [line(r) for r in t.sort_values(["net", "trade_id"], ascending=[False, True]).head(5).itertuples()])}

### Five worst trades
{table(["Date", "Stock", "Option", "Buy", "Sell", "Return", "Net"], [line(r) for r in t.sort_values(["net", "trade_id"]).head(5).itertuples()])}

### CE and PE
{table(["Side", "Trades", "Net", "Average"], by("side"))}

Pattern A buys only PEs.

### By day
{table(["Date", "Trades", "Net", "Average"], [(d, *next(((n, r, a) for k, n, r, a in by("date") if k == d), (0, rs(0), "-"))) for d in reg.date])}

### By stock
{table(["Stock", "Trades", "Net"], [(a, b, rs(c)) for a, b, c in stocks])}

### Data notes
{chr(10).join('- ' + n for n in notes)}

## E. Final decision
**{result}**

{'Conditions passed: ' + (', '.join(c[0] for c in card if c[3]) or 'none') + '.'}
{'Conditions not passed: ' + (', '.join(c[0] for c in card if not c[3]) or 'none') + '.'}
{dict(PASS='The defined paper test was passed. This does not authorise live trading or any change to Pattern A.', FAIL='Do not trade Pattern A on the strength of this test.')
   .get(result, 'The test is inconclusive. It is neither a pass nor a fail, and the minimum number of trades is not lowered.')}
"""
    with open(REPORT, "x", encoding="utf-8") as out:     # "x": never replaces an earlier report
        out.write(text)


def main(args=()):
    with open(CRITERIA, encoding="utf-8") as f:
        criteria = json.load(f)
    given = lambda name: args[args.index(name) + 1] if name in args[:-1] else None
    commit, reviewed = given("--freeze-commit"), given("--reviewed")
    bad, moved = integrity(criteria)
    reg, unknown = register()
    whole = ledger()
    t = whole[whole.date.isin(reg.date)].reset_index(drop=True)
    done, need = int((reg.state == "RECORDED").sum()), MARKS["sessions"]
    early = int((whole.date < MARKS["first_session"]).sum())
    orphans = [d for d in whole.date.unique() if d >= MARKS["first_session"] and d not in set(reg.date) and (len(reg) < need or d < reg.date.iloc[-1])]
    problems, unfilled = data_checks(t, reg)
    problems += [f"Trades saved on {d}, which is not a known market day." for d in orphans]
    refused = [x for x in cash_refused(whole) if x in set(t.trade_id)]
    print(f"PATTERN A PAPER VALIDATION   official start {MARKS['first_session']}")
    print(f"Completed sessions        : {done} of {need}")
    print(f"Eligible completed trades : {len(t)}")
    print(f"Preliminary trades left out (28 and 29 Dec) : {early}")
    print(f"Frozen files              : {'unchanged' if not bad else 'CHANGED: ' + ', '.join(bad)}")
    print(f"Recording files           : {'unchanged' if not moved else 'CHANGED, needs your review: ' + ', '.join(moved)}")
    print(f"Data checks               : {'all good' if not problems else ''}")
    for p in problems:
        print(f"  PROBLEM: {p}")
    rebuildable, missing = list(reg.date[reg.state == "CAN BE REBUILT"]), list(reg.date[reg.state == "MISSING"])
    print(f"Missing sessions          : {', '.join(missing) or 'none'}")
    for d in rebuildable:
        print(f"  {d} was not recorded, but its candles are saved. Run: python portfolio_update.py {d}")
    for d in unknown:
        print(f"  {d} is a weekday with no saved candles. Holiday or missed run? Please check.")
    print(f"Signals with no fill      : {len(unfilled)}" + (" (" + ", ".join(f"{u['date']} {u['option']}" for u in unfilled[:8]) + ")" if unfilled else ""))
    print(f"Counted, but too costly for the virtual portfolio : {len(refused)}")
    if len(reg) < need or done < need:
        if len(reg) >= need:
            print("NO RESULT: a session is missing or not recorded. It is not replaced by a later day. How to treat it needs approval.")
        else:
            print("No result is shown before 40 completed sessions.")
        return None
    if bad or problems or ((moved or unknown) and not reviewed):
        print("NO RESULT: the points above must be reviewed first.")
        return None
    with open(pf.LEDGER, encoding="utf-8-sig", newline="") as f:
        rows = [r for r in csv.DictReader(f) if r["portfolio_id"] == PID and r["date"] in set(reg.date)]
    days = list(reg.date)
    f = measure(t, days)
    differ = disagree(f, measure_again(rows, days))
    if differ:
        print(f"NO RESULT: the two calculations do not agree on {', '.join(differ)}.")
        return None
    result, card = judge(f, done)
    if os.path.exists(REPORT):
        print("The report was already written. It is made only once: pattern_a_validation_report.md")
        return result
    notes = ["All 40 sessions were recorded and rebuilt from the saved candles with the same trades, times and prices.",
             "Two separate calculations agree on every figure.",
             f"Signals with no fill, not counted: {len(unfilled)}" + (": " + ", ".join(f"{u['date']} {u['option']} ({u['signal_time']})" for u in unfilled) if unfilled else "") + ".",
             f"Trades the virtual portfolio could not afford, counted here: {len(refused)}" + (": " + ", ".join(refused) if refused else "") + "."]
    if moved or unknown:
        notes.append(f"Reviewed and accepted: {', '.join([*moved, *unknown])}. Note: {reviewed}")
    write_report(result, card, f, t, reg, notes, criteria, commit)
    print("40 sessions are complete. The result is in pattern_a_validation_report.md")
    return result


if __name__ == "__main__":
    main(sys.argv[1:])
