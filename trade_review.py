"""Dashboard tab "Trade Review": one trade, candle by candle. READ ONLY.

Trades come from the records each strategy already saved; nothing is worked out
again. Candles come from the files the evening run saved. This module writes
nothing, and has no code that can reach Dhan: only for today's trades, before
the evening run, may app.py hand it a function that brings today's candles."""
import inspect
import os
from datetime import timedelta

import numpy as np
import pandas as pd
import streamlit as st

import ce_fade as cf
import engine as en
import portfolio as pf
import screen

HERE = os.path.dirname(os.path.abspath(__file__))
LOGS = os.path.join(HERE, "logs")
V5, PA, CF = "Premium Doubler v5", "Pattern A", "CE Spike Fades - BUY PE"
STRATEGIES = [V5, PA, CF]
SLOTS = [f"{t:%H:%M}" for t in pd.date_range("2026-01-01 09:15", "2026-01-01 15:25", freq="5min")]
BACK = 6            # saved sessions looked at before the day, so the EMAs are warm
WARM = 40           # candles before the day after which EMA21 no longer depends on its start
GREEN, RED, BLUE, ORANGE, PURPLE, AMBER = "#1a9850", "#d73027", "#2f8fe0", "#f08c00", "#a05cd6", "#d9a400"
COLS = ["key", "date", "symbol", "side", "strike", "expiry", "sid", "ce_sid", "lot", "signal_time", "entry_time", "entry",
        "exit_time", "exit", "net_pnl", "net_pct", "status", "traded", "record", "note", "source"]


# ---------------------------------------------------------------- the saved records, unchanged
def hhmm(v):
    return None if v is None or pd.isna(v) or str(v).strip() == "" else str(v).strip()[-8:][:5]


def _frame(rows):
    d = pd.DataFrame(rows, columns=COLS)
    for c in ("strike", "lot", "entry", "exit", "net_pnl", "net_pct"):
        d[c] = pd.to_numeric(d[c], errors="coerce")
    return d


def v5_trades():
    log = en.read_log()
    log = log[(log.rule == en.RULE_VERSION) & (log.primary == "Yes")]
    rows = []
    for r in log.itertuples():
        bought = pd.notna(r.entry) and r.status in ("STOP", "DAY EXIT", "OPEN") and r.tradable == "Yes"
        why = "" if pd.isna(r.why_not) else str(r.why_not)
        ended = {"STOP": "SOLD: 5-minute close below EMA21", "DAY EXIT": "SOLD: end of day", "OPEN": "OPEN"}.get(r.status, str(r.status))
        money = float(r.entry) * float(r.lot) if pd.notna(r.entry) else np.nan
        rows.append(dict(key=f"v5-{r.date}-{r.security_id}", date=str(r.date), symbol=r.symbol, side=r.side, strike=r.strike, expiry=str(r.expiry), sid=str(r.security_id),
                         lot=r.lot, signal_time=hhmm(r.cross_time), entry_time=hhmm(r.cross_time) if pd.notna(r.entry) else None, entry=r.entry,
                         exit_time=None if r.status == "OPEN" else hhmm(r.exit_time), exit=None if r.status == "OPEN" else r.exit,
                         net_pnl=r.pnl, net_pct=float(r.pnl) / money * 100 if pd.notna(r.pnl) and money else None,
                         status=ended if bought else f"NOT COUNTED: {why or str(r.status).lower()}", traded=bought, record=r._asdict(),
                         note="", source="paper_trades.csv"))
    return _frame(rows)


def pattern_a_trades():
    rows, cost = [], pf.config()["cost_pct"]
    for path, note in ((pf.RESEARCH, "Past research, does not count"), (pf.LEDGER, "Paper test")):
        t = pf.read(path)
        for r in t[t.portfolio_id == "P2"].itertuples():
            rows.append(dict(key=r.trade_id, date=str(r.date), symbol=r.symbol, side=r.side, strike=r.strike, expiry=str(r.expiry), sid=str(r.security_id), lot=r.lot,
                             signal_time=hhmm(r.signal_time), entry_time=hhmm(r.entry_time), entry=r.entry, exit_time=hhmm(r.exit_time), exit=r.exit,
                             net_pnl=(float(r.exit) - float(r.entry) * (1 + cost / 100)) * float(r.lot), net_pct=(float(r.exit) / float(r.entry) - 1) * 100 - cost,
                             status="SOLD: 45 minutes over" if r.reason == "time" else f"SOLD: {r.reason}", traded=True, record=r._asdict(), note=note, source=os.path.basename(path)))
    return _frame(rows)


def ce_fade_trades():
    rows = []
    for path, note in ((cf.REPLAY, "Historical replay, does not count"), (cf.LEDGER, "Paper test")):
        for r in cf.read(path).itertuples():
            traded = r.standalone == "TRADED"
            views = "View A and View B" if r.managed == "TRADED" else "View A only: View B skipped it, Pattern A held this PE"
            rows.append(dict(key=r.signal_id, date=str(r.date), symbol=r.symbol, side="PE", strike=r.strike, expiry=str(r.expiry), sid=str(r.pe_id), ce_sid=str(r.ce_id), lot=r.lot,
                             signal_time=hhmm(r.signal_time), entry_time=hhmm(r.entry_time), entry=r.entry, exit_time=hhmm(r.exit_time), exit=r.exit, net_pnl=r.net_pnl, net_pct=r.net_pct,
                             status="SOLD: 30 minutes over" if traded else f"NOT TRADED: {r.skip_reason}", traded=traded, record=r._asdict(),
                             note=f"{note}. {views}" if traded else note, source=os.path.basename(path)))
    return _frame(rows)


READ = {V5: v5_trades, PA: pattern_a_trades, CF: ce_fade_trades}
FILES = {V5: lambda: [en.LOG_FILE], PA: lambda: [pf.RESEARCH, pf.LEDGER, pf.CONFIG], CF: lambda: [cf.REPLAY, cf.LEDGER]}


def newest_first(t):
    """Latest trade first. A trade counts from its buy, a signal that was not traded from its signal."""
    return t.assign(at=t.entry_time.fillna(t.signal_time).fillna("")).sort_values(["date", "at", "symbol"], ascending=[False, False, True], kind="stable").drop(columns="at")


# ---------------------------------------------------------------- the saved candles
KEEP = ["sid", "t", "open", "high", "low", "close", "volume", "oi"]


def number(c):
    """Security IDs as plain numbers. Text or category IDs can be read differently on another computer."""
    return c.assign(sid=pd.to_numeric(c.sid, errors="coerce").fillna(-1).astype("int64"))


def read_atm(path):
    return number(pd.read_csv(path, usecols=KEEP)[KEEP])


def read_raw(path, day):
    r = pd.read_csv(path, dtype={"security_id": str}, low_memory=False)
    r = r[r.kind == "option"]
    return number(pd.DataFrame(dict(sid=r.security_id, t=day + " " + r.time.str[:5] + ":00", **{c: r[c] for c in KEEP[2:]})))


@st.cache_data(max_entries=16, show_spinner=False)
def _atm(path, changed):
    return read_atm(path)


@st.cache_data(max_entries=8, show_spinner=False)
def _raw(path, day, changed):
    return read_raw(path, day)


def saved_files():
    """{day: [files with option candles]}, oldest first."""
    days = {d: [p] for d, p in screen.saved_days().items()}
    if os.path.isdir(LOGS):
        for f in os.listdir(LOGS):
            if f.endswith("_raw.csv.gz"):
                days.setdefault(f[:10], []).append(os.path.join(LOGS, f))
    return dict(sorted(days.items()))


def load(sid, day):
    """(candles of the day, candles of the sessions just before it, is the day itself saved). Nothing is filled in."""
    days, sid, parts = saved_files(), str(sid), []
    near = [d for d in days if d <= day][-(BACK + 1):]
    for d in near:
        for p in days[d]:
            x = _raw(p, d, os.path.getmtime(p)) if p.endswith("_raw.csv.gz") else _atm(p, os.path.getmtime(p))
            parts.append(x[x.sid == int(sid)])
    c = pd.concat([p.astype({"sid": str}) for p in parts]) if parts else pd.DataFrame(columns=KEEP)
    return (*split(c, day, near), day in days)


def split(c, day, sessions=()):
    c = c.drop_duplicates("t", keep="last").copy()
    c["t"] = pd.to_datetime(c.t)
    c = c[c.close.notna()].sort_values("t").reset_index(drop=True)
    d = c.t.dt.strftime("%Y-%m-%d")
    now, before = c[d == day], c[d < day]
    had, keep = set(d[d < day]), []
    for x in sorted((s for s in sessions if s < day), reverse=True) or sorted(had, reverse=True):   # stop at the first session without candles
        if x not in had:
            break
        keep.append(x)
    return now.reset_index(drop=True), before[d[d < day].isin(keep)].reset_index(drop=True)


def indicators(now, before, lot, yesterday=None):
    """EMA5 and EMA21 run over the earlier sessions too. Without those candles they start from
    yesterday's last close, when the record has it. VWAP starts again each day."""
    d = now.copy()
    first = before.close if len(before) else pd.Series([float(yesterday)] if yesterday is not None and pd.notna(yesterday) else [], dtype=float)
    both = pd.concat([x for x in (first, now.close) if len(x)], ignore_index=True)
    for n in (5, 21):
        d[f"ema{n}"] = both.ewm(span=n, adjust=False).mean().iloc[len(first):].values
    typical = (d.high + d.low + d.close) / 3
    volume = d.volume.fillna(0)
    total = volume.cumsum()
    d["vwap"] = (typical * volume).cumsum() / total.where(total > 0)
    d["volume_lots"] = d.volume / lot
    oi = d.oi.where(d.oi > 0)
    last = before.oi.where(before.oi > 0).dropna()
    d["oi_lots"] = oi / lot
    d["oi_change"] = oi.diff() / lot
    if len(d) and len(last):
        d.loc[0, "oi_change"] = (oi.iloc[0] - last.iloc[-1]) / lot
    # Dhan stamps the day's first candle with the minute of the first trade: 09:16 is still the 9:15 candle.
    own, five = d.t.dt.strftime("%H:%M"), d.t.dt.floor("5min").dt.strftime("%H:%M")
    d["time"] = five.where((five == own) | ~five.duplicated(keep=False), own)
    d["stamp"] = own
    return d


def missing(d, until=None):
    """The 5-minute candles that were not saved."""
    have = set(d.time)
    return [t for t in SLOTS if t not in have and (until is None or t < until)]


def slot(t):
    """The 5-minute candle a minute belongs to."""
    return None if not t else f"{t[:3]}{int(t[3:5]) // 5 * 5:02d}"


def facts(d, r):
    """What the option did around the trade, read from the saved candles."""
    b, s = slot(r.entry_time), slot(r.exit_time)
    row = lambda t: d[d.time == t].iloc[0] if t is not None and (d.time == t).any() else None
    out, e, sig = [], row(b), row(slot(r.signal_time))
    pct = lambda x: f"{(x / r.entry - 1) * 100:+.1f}%"
    held = d[(d.time > b) & (d.time <= s)] if b and s else d.iloc[:0]
    if len(held):
        hi, lo = held.loc[held.high.idxmax()], held.loc[held.low.idxmin()]
        out += [("Best price while held", f"{hi.high:.2f} at {hi.time} ({pct(hi.high)})"), ("Worst price while held", f"{lo.low:.2f} at {lo.time} ({pct(lo.low)})")]
    if sig is not None:
        before = d[d.time < sig.time].volume_lots
        usual = f", {sig.volume_lots / before.mean():.1f}x the average earlier that day" if len(before) >= 3 and before.mean() > 0 else ""
        out.append(("Volume in the signal candle", f"{sig.volume_lots:,.0f} lots{usual}"))
        if pd.notna(sig.oi_change):
            out.append(("OI change in the signal candle", f"{sig.oi_change:+,.0f} lots"))
    if e is not None:
        for name, c in (("EMA21", "ema21"), ("VWAP", "vwap")):
            if pd.notna(e[c]):
                out.append((f"{name} at the buy candle", f"{e[c]:.2f}: bought {'above' if r.entry > e[c] else 'below'} it"))
    after = d[(d.time > s) & (d.time <= "15:10")] if s else d.iloc[:0]
    if len(after):
        out.append(("Highest after the sale, to 3:15", f"{after.high.max():.2f} ({pct(after.high.max())} from the buy)"))
        out.append(("Price at 3:15", f"{after.close.iloc[-1]:.2f} ({pct(after.close.iloc[-1])} from the buy)"))
    return out


# ---------------------------------------------------------------- charts (Vega-Lite, part of Streamlit)
def _axis(times):
    return dict(field="time", type="ordinal", scale=dict(domain=times), axis=dict(title=None, labelAngle=0, labelOverlap=True, ticks=False, grid=False, values=[t for t in times if t[3:] in ("00", "30")]))


def _y(field, fmt=None, **k):
    return dict(field=field, type="quantitative", title=None, axis=dict(title=None, minExtent=46, maxExtent=46, tickCount=5, gridOpacity=.35, **({"format": fmt} if fmt else {})), **k)


def _rows(d, cols):
    return [{k: (None if isinstance(v, float) and not np.isfinite(v) else v) for k, v in r.items()} for r in d[cols].round(4).to_dict("records")]


def price_chart(d, times, marks, hold=None, height=400):
    """`marks`: dicts with time, label, colour, and price when the record has one."""
    x = _axis(times)
    tip = [dict(field="time", type="ordinal", title="Candle")] + [dict(field=f, type="quantitative", title=t, format=",.2f") for f, t in (
        ("open", "Open"), ("high", "High"), ("low", "Low"), ("close", "Close"), ("ema5", "EMA5"), ("ema21", "EMA21"), ("vwap", "VWAP"))] + [
        dict(field=f, type="quantitative", title=t, format=",.0f") for f, t in (("volume_lots", "Volume, lots"), ("oi_lots", "OI, lots"), ("oi_change", "OI change"))]
    colour = dict(condition=dict(test="datum.close >= datum.open", value=GREEN), value=RED)
    low, high = np.nanmin(d[["low", "ema5", "ema21", "vwap"]].to_numpy(float)), np.nanmax(d[["high", "ema5", "ema21", "vwap"]].to_numpy(float))
    prices = [m["price"] for m in marks if m.get("price") is not None]
    low, high = min([low, *prices]), max([high, *prices])
    room = (high - low) or high * .02 or 1
    top = high + room * .30                                 # space for the marker names above the candles
    y = dict(scale=dict(domain=[max(0, low - room * .05), top], nice=False, zero=False))
    layers = []
    if hold:
        layers.append(dict(data=dict(values=[dict(a=hold[0], b=hold[1])]), mark=dict(type="rect", color=BLUE, opacity=.12),
                           encoding=dict(x=dict(x, field="a"), x2=dict(field="b", title=None))))
    names = [dict(m, y=top - room * (.02 + .085 * i)) for i, m in enumerate(marks)]
    for m in names:
        right = times.index(m["time"]) > len(times) * .7
        own = dict(values=[dict(time=m["time"], y=m["y"], name=m["label"])])
        layers.append(dict(data=own, mark=dict(type="rule", color=m["colour"], strokeDash=[4, 3], strokeWidth=1.5), encoding=dict(x=x)))
        layers.append(dict(data=own, mark=dict(type="text", color=m["colour"], align="right" if right else "left", dx=-5 if right else 5, baseline="top", fontSize=12, fontWeight="bold"),
                           encoding=dict(x=x, y=dict(field="y", type="quantitative", title=None), text=dict(field="name"))))
    layers.append(dict(mark=dict(type="rule", strokeWidth=1.2), encoding=dict(x=x, y=_y("low", **y), y2=dict(field="high", title=None), color=colour)))
    layers.append(dict(mark=dict(type="bar", width=dict(band=.68), minBandSize=1.5), encoding=dict(x=x, y=_y("open", **y), y2=dict(field="close", title=None), color=colour)))
    # a candle whose open equals its close would have no body at all
    layers.append(dict(transform=[dict(filter="datum.open == datum.close")], mark=dict(type="tick", thickness=1.5, width=dict(band=.68), color=GREEN), encoding=dict(x=x, y=_y("close", **y))))
    lines = [("ema5", "EMA5", BLUE), ("ema21", "EMA21", ORANGE), ("vwap", "VWAP", PURPLE)]
    layers.append(dict(transform=[dict(fold=[f for f, *_ in lines], **{"as": ["line", "value"]}), dict(filter="isValid(datum.value)")], mark=dict(type="line", strokeWidth=1.8),
                       encoding=dict(x=x, y=_y("value", **y), color=dict(field="line", type="nominal", scale=dict(domain=[f for f, *_ in lines], range=[c for *_, c in lines]),
                                     legend=dict(title=None, orient="top", labelExpr="datum.label == 'vwap' ? 'VWAP' : upper(datum.label)")))))
    for m in marks:
        if m.get("price") is not None:
            layers.append(dict(data=dict(values=[dict(time=m["time"], price=m["price"], name=m["label"])]),
                               mark=dict(type="point", shape=m.get("shape", "circle"), filled=True, size=170, color=m["colour"], stroke="white", strokeWidth=1.2, opacity=1),
                               encoding=dict(x=x, y=dict(field="price", type="quantitative", title=None), tooltip=[dict(field="name", type="nominal", title="Mark"), dict(field="price", type="quantitative", title="Price", format=",.2f")])))
    # an invisible column over each candle: easy to tap on a phone
    layers.append(dict(mark=dict(type="rule", strokeWidth=9, opacity=.001), encoding=dict(x=x, tooltip=tip)))
    cols = ["time", "open", "high", "low", "close", "ema5", "ema21", "vwap", "volume_lots", "oi_lots", "oi_change"]
    return dict(height=height, data=dict(values=_rows(d, cols)), layer=layers, resolve=dict(scale=dict(color="independent")))


def small_chart(d, times, field, marks, kind="bar", height=130, colour=None):
    x = _axis(times)
    test = "datum.close >= datum.open" if field == "volume_lots" else f"datum.{field} >= 0"
    enc = dict(x=x, y=_y(field, fmt="~s", scale=dict(zero=kind == "bar")), tooltip=[dict(field="time", type="ordinal", title="Candle"), dict(field=field, type="quantitative", title="Lots", format=",.0f")])
    if kind == "bar":
        enc["color"] = dict(condition=dict(test=test, value=GREEN), value=RED)
    mark = dict(type="bar", width=dict(band=.68), minBandSize=1.5) if kind == "bar" else dict(type="line", color=colour or BLUE, strokeWidth=2, point=dict(size=14, color=colour or BLUE))
    rules = [dict(data=dict(values=[dict(time=m["time"])]), mark=dict(type="rule", color=m["colour"], strokeDash=[4, 3], strokeWidth=1.2), encoding=dict(x=x)) for m in marks]
    keep = d if kind == "bar" else d[d[field].notna()]
    return dict(height=height, data=dict(values=_rows(keep, ["time", "open", "close", field] if field != "open" else ["time", "open", "close"])), layer=rules + [dict(mark=mark, encoding=enc)])


def draw(spec, key):
    """Full width, on older and newer Streamlit alike."""
    wide = dict(width="stretch") if "width" in inspect.signature(st.vega_lite_chart).parameters else dict(use_container_width=True)
    st.vega_lite_chart(spec=spec, key=key, **wide) if "key" in inspect.signature(st.vega_lite_chart).parameters else st.vega_lite_chart(spec=spec, **wide)


def option_marks(r):
    """Markers of the option that was bought, exactly as recorded."""
    marks = [dict(time=slot(r.signal_time), label=f"SIGNAL {r.signal_time}", colour=AMBER)] if r.signal_time else []
    if pd.notna(r.entry) and r.entry_time:
        marks.append(dict(time=slot(r.entry_time), label=f"BUY {r.entry:.2f}", colour=GREEN, price=float(r.entry), shape="triangle-up"))
    if pd.notna(r.exit) and r.exit_time:
        marks.append(dict(time=slot(r.exit_time), label=f"SELL {r.exit:.2f} at {r.exit_time}", colour=RED, price=float(r.exit), shape="triangle-down"))
    return marks


def ce_marks(r):
    """The candle where the CE peaked is the one just before the falling candle."""
    rec, fall = r.record, slot(r.signal_time)
    peak = f"{pd.Timestamp('2026-01-01 ' + fall) - timedelta(minutes=5):%H:%M}"
    up = lambda k: float(rec[k]) if pd.notna(rec.get(k)) else None
    return [dict(time=peak, label=f"SPIKE {rec['ce_rise_pct']:+.0f}%", colour=AMBER, price=up("ce_spike"), shape="circle"),
            dict(time=fall, label=f"FALL {rec['ce_fall_pct']:.0f}%", colour=RED, price=up("ce_after"), shape="triangle-down")]


# ---------------------------------------------------------------- the screen
rs = lambda v: "-" if v is None or pd.isna(v) else f"{'-' if v < -.5 else ''}₹{abs(v):,.0f}"
pc = lambda v: "-" if v is None or pd.isna(v) else f"{v:+.1f}%"
pr = lambda v: "-" if v is None or pd.isna(v) else f"{v:,.2f}"


def cards(items, per_row=4):
    for i in range(0, len(items), per_row):
        for box, (label, value) in zip(st.columns(per_row), items[i:i + per_row]):
            box.metric(label, value)


@st.cache_data(max_entries=6, show_spinner=False)
def _trades(name, changed):
    return READ[name]()


def trades(name):
    return _trades(name, tuple(os.path.getmtime(p) if os.path.exists(p) else 0 for p in FILES[name]()))


def latest_strategy():
    """The strategy of the latest actual trade. On a tie, the first in the list."""
    best = {n: t[["date", "entry_time"]].fillna("").agg(tuple, axis=1).max() for n in STRATEGIES for t in [trades(n)] for t in [t[t.traded]] if len(t)}
    return max(best, key=lambda n: (best[n], -STRATEGIES.index(n))) if best else V5


def candles(sid, r, name, live):
    """(candles with indicators, earlier candles, problem). Dhan is asked only for a trade of today that is not saved yet."""
    now, before, day_saved = load(sid, r.date)
    if now.empty and live and r.date == str(en.now_ist().date()):
        try:
            now, before = split(live(sid), r.date)
        except en.DhanError as e:
            return None, None, f"{name}: today's candles are not saved yet, and Dhan did not give them. {e}"
    if now.empty:
        why = ("The rest of that day is saved. Only this option is missing." if day_saved else
               "No option candles are saved for that day. Today's are saved by the evening run." if r.date == str(en.now_ist().date()) else "No option candles are saved for that day.")
        return None, None, f"No saved candles for {name} on {r.date}: all candles from 9:15 to 3:25 are missing. {why}"
    return indicators(now, before, float(r.lot), r.record.get("base")), before, None


def gap_note(d, before, r, name):
    end = None
    if r.date == str(en.now_ist().date()):
        end = f"{en.now_ist() - timedelta(minutes=5):%H:%M}"
    gone = missing(d, end)
    early = [t for t in gone if t < d.time.iloc[0]]
    gone = gone[len(early):]
    if early:
        st.caption(f"{name}: Dhan's candles for {r.date} start at {d.stamp.iloc[0]}, the first trade of the day. Nothing before that is missing.")
    if gone:
        st.warning(f"{name}, {r.date}: {len(gone)} of {len(SLOTS)} candles not saved: {', '.join(gone[:12])}{' ...' if len(gone) > 12 else ''}. Left empty, not guessed.")
    if len(before) < WARM:
        start = "yesterday's last close" if not len(before) and pd.notna(r.record.get("base")) else f"{len(before)} earlier candles"
        st.caption(f"{name}: the days before are not fully saved. EMA21 starts from {start}, so it is approximate early in the day."
                   + (" The exact EMA21 at the sale is in Trade details." if pd.notna(r.record.get("stop")) else ""))


def story(r):
    x = r.record
    base = "yesterday's close" if x["rise_base"] == "yesterday's close" else "the price 30 minutes earlier"
    peak = ce_marks(r)[0]["time"]
    st.markdown("**Why the PE was bought**")
    lines = [f"1. **CE spiked.** It rose from {pr(x['ce_before'])} ({base}) to {pr(x['ce_spike'])} at the close of the {peak} candle: **{x['ce_rise_pct']:+.1f}%** (rule: 25% or more).",
             f"2. **CE faded.** The {r.signal_time} candle closed at {pr(x['ce_after'])}: **{x['ce_fall_pct']:.1f}%** (rule: a fall of 5% or more)."]
    if pd.notna(x["pe_iv"]) and pd.notna(x["pe_iv_first15"]):
        lines.append(f"3. **PE was cheaper than at the open.** Its volatility was {x['pe_iv']:.1f}% against {x['pe_iv_first15']:.1f}% in the first 15 minutes: **{x['iv_dev_pct']:+.1f}%** (rule: 3% or more below).")
    if r.traded:
        lines.append(f"4. **PE bought** at {pr(r.entry)} in the {r.entry_time} candle and **sold** at {pr(r.exit)} in the {r.exit_time} candle, 30 minutes later.")
    else:
        lines.append(f"{len(lines) + 1}. **Not traded:** {x['skip_reason']}.")
    st.markdown("\n".join(lines))


def below(d, times, marks, tag):
    st.markdown("**Volume (lots)**")
    draw(small_chart(d, times, "volume_lots", marks), f"tr_vol_{tag}")
    if d.oi_lots.notna().any():
        st.markdown("**Open interest (lots)**")
        draw(small_chart(d, times, "oi_lots", marks, "line"), f"tr_oi_{tag}")
        st.markdown("**OI change (lots)**: above zero = added, below = closed")
        draw(small_chart(d, times, "oi_change", marks), f"tr_oic_{tag}")
    else:
        st.info("Open interest was not saved for this option.")


TABLE = {"time": "Candle", "mark": "Mark", "open": "Open", "high": "High", "low": "Low", "close": "Close", "ema5": "EMA5", "ema21": "EMA21", "vwap": "VWAP",
         "volume_lots": "Volume lots", "oi_lots": "OI lots", "oi_change": "OI change"}


def candle_table(d, marks):
    names = {}
    for m in marks:
        names.setdefault(m["time"], []).append(m["label"].split()[0])
    t = d.assign(mark=[" + ".join(names.get(x, [])) for x in d.time]).reindex(columns=list(TABLE)).rename(columns=TABLE)
    num = st.column_config.NumberColumn
    st.dataframe(t, hide_index=True, column_config={c: num(format="%.0f" if "lots" in c or c == "OI change" else "%.2f") for c in t.columns[2:]})


def view(live=None):
    st.subheader("Trade Review")
    try:
        _view(live)
    except (OSError, ValueError, KeyError) as e:   # a problem here must not stop the other tabs
        st.error(f"This trade could not be shown: {type(e).__name__} {e}")


def _view(live):
    a, b, c = st.columns([2, 1, 2])
    name = a.selectbox("Strategy", STRATEGIES, index=STRATEGIES.index(latest_strategy()), key="tr_strategy")
    everything = st.checkbox("Include signals that were not traded", False, key="tr_all", help="For example TOO LATE, too little volume, or skipped by the rule.")
    t = newest_first(trades(name))
    t = t if everything else t[t.traded]
    if t.empty:
        st.info("No trades saved for this strategy yet.")
        return
    day = b.selectbox("Date", list(dict.fromkeys(t.date)), key=f"tr_day_{STRATEGIES.index(name)}_{everything}")
    today = t[t.date == day]
    label = {r.key: f"{r.symbol} {r.strike:g} {r.side} · {r.entry_time or r.signal_time} · {rs(r.net_pnl) if r.traded else 'not traded'}" for r in today.itertuples()}
    key = c.selectbox("Stock and option", list(label), format_func=label.get, key=f"tr_opt_{STRATEGIES.index(name)}_{day}_{everything}")
    r = today[today.key == key].iloc[0]
    option = f"{r.symbol} {r.strike:g} {r.side}"

    st.markdown(f"### {option}")
    st.markdown(f"**{name}** · {day} · **{r.status}**" + (f" · {r.note}" if r.note else ""))
    if r.traded:
        cards([("Net P&L (1 lot)", rs(r.net_pnl)), ("Net return", pc(r.net_pct)), ("Buy", f"{pr(r.entry)} at {r.entry_time}"), ("Sell", f"{pr(r.exit)} at {r.exit_time}" if r.exit_time else "Still open")])
    if name == V5 and pd.notna(r.entry):
        st.caption("v5 buys inside the 100% candle, so the signal and the buy are the same candle. The log keeps the candle, not the exact minute.")
    if name == CF:
        story(r)

    zoom = st.radio("Show", ["Full day", "Around the trade"], horizontal=True, key="tr_zoom") if r.signal_time else "Full day"
    with st.spinner("Loading saved candles..."):
        d, before, problem = candles(r.sid, r, option, live)
        ce = ce_before = ce_problem = None
        ce_name = f"{r.symbol} {r.strike:g} CE"
        if name == CF:
            ce, ce_before, ce_problem = candles(r.ce_sid, r, ce_name, live)
    marks, cmarks = option_marks(r), ce_marks(r) if name == CF else []
    times = sorted(set(SLOTS) | set().union(*(set(x.time) for x in (d, ce) if x is not None)) | {m["time"] for m in marks + cmarks})
    if zoom != "Full day":
        at = [times.index(m["time"]) for m in marks + cmarks]
        times = times[max(0, min(at) - 9):max(at) + 10]
    cut = lambda x: x[x.time.isin(times)]

    if name == CF:
        st.markdown(f"#### 1. {ce_name}: the signal")
        if ce_problem:
            st.warning(ce_problem)
        else:
            gap_note(ce, ce_before, r, ce_name)
            draw(price_chart(cut(ce), times, cmarks, height=300), "tr_price_ce")
        st.markdown(f"#### 2. {option}: the trade")
    if problem:
        st.warning(problem)
    else:
        gap_note(d, before, r, option)
        hold = (slot(r.entry_time), slot(r.exit_time)) if r.entry_time and r.exit_time else None
        shown = marks + ([dict(m, label="CE fell", price=None) for m in cmarks[1:]] if name == CF and not marks else [])
        draw(price_chart(cut(d), times, shown, hold, 300 if name == CF else 400), "tr_price")
        st.caption("Blue area = while the trade was held. Tap a candle for its numbers.")

    pick = r.side
    if name == CF and ce is not None and d is not None:
        pick = st.radio("Volume and OI of", ["PE", "CE"], horizontal=True, key="tr_side")
    if pick == "CE" and ce is not None and name == CF:
        below(cut(ce), times, cmarks, "ce")
    elif d is not None:
        below(cut(d), times, marks, "opt")

    st.markdown("#### Trade details")
    rows = [("Strategy", name), ("Option", f"{option}, expiry {r.expiry}"), ("Lot size", f"{r.lot:,.0f}"), ("Signal candle", r.signal_time or "-"),
            ("Buy", f"{pr(r.entry)} at {r.entry_time}" if pd.notna(r.entry) else "Not bought"), ("Sell", f"{pr(r.exit)} at {r.exit_time}" if pd.notna(r.exit) else "-"),
            ("Net P&L, 1 lot, after cost", f"{rs(r.net_pnl)} ({pc(r.net_pct)})" if pd.notna(r.net_pnl) else "-"), ("Status", r.status), ("Saved record", r.source)]
    if name == V5 and pd.notna(r.record.get("stop")):
        rows.insert(6, ("EMA21 in the log when sold", pr(r.record["stop"])))
    if d is not None and pd.notna(r.entry):
        rows += facts(d, r)
    st.dataframe(pd.DataFrame(rows, columns=["Detail", "Value"]).astype(str), hide_index=True)
    with st.expander("Candle table"):
        if d is not None:
            st.markdown(f"**{option}**")
            candle_table(d, marks)
        if ce is not None:
            st.markdown(f"**{ce_name}**")
            candle_table(ce, cmarks)
        if d is None and ce is None:
            st.info("No candles to list.")
    st.caption("Read only: trades and prices are shown exactly as each strategy saved them. In Dhan's candles the open is usually the last close, "
               "so candles can look a little different from TradingView.")
