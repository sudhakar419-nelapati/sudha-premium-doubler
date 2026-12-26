"""Dashboard tab "CE SPIKE FADES - BUY PE". Reads the strategy's own files only."""
from datetime import date

import pandas as pd
import streamlit as st

import ce_fade as cf
import engine as en

TITLE = "CE SPIKE FADES - BUY PE"
rs = lambda v: "-" if v is None or pd.isna(v) else f"{'-' if v < -.5 else ''}₹{abs(v):,.0f}"
pc = lambda v: "-" if v is None or pd.isna(v) else f"{v:+.1f}%"
GREEN, RED = "color: #1a9850", "color: #d73027"


def cards(items, per_row=4):
    for i in range(0, len(items), per_row):
        for box, (label, value) in zip(st.columns(per_row), items[i:i + per_row]):
            box.metric(label, value)


def show(d):
    num = st.column_config.NumberColumn
    cfg = {c: num(format="%.1f%%" if "%" in c else "%.0f" if "(1 lot)" in c else "%.2f") for c in d.columns if pd.api.types.is_float_dtype(d[c])}
    cfg.update({c: st.column_config.LinkColumn(display_text="Open") for c in ("PE chart", "CE chart") if c in d.columns})
    money = [c for c in d.columns if c in ("Net P&L ₹ (1 lot)", "Net ₹ (1 lot)", "Net %") and pd.api.types.is_float_dtype(d[c])]
    st.dataframe(d.style.map(lambda v: "" if pd.isna(v) or v == 0 else GREEN if v > 0 else RED, subset=money) if money else d, hide_index=True, column_config=cfg)


HISTORY = {"date": "Date", "symbol": "Stock", "option": "Option", "pe_chart": "PE chart", "ce_chart": "CE chart", "net_pnl": "Net P&L ₹ (1 lot)", "net_pct": "Net %", "signal_time": "Signal candle", "entry_time": "Buy candle",
           "entry": "Buy ₹", "exit_time": "Sell candle", "exit": "Sell ₹", "gross_pnl": "Gross P&L ₹ (1 lot)", "costs": "Costs ₹ (1 lot)", "view": "View", "state": "Status",
           "rise_base": "CE rise measured from", "ce_rise_pct": "CE rise %", "ce_fall_pct": "CE fall %", "iv_dev_pct": "PE IV vs first 15 min %", "mfe_pct": "Best move %",
           "mae_pct": "Worst move %", "pattern_b_overlap": "Pattern B overlap", "lot": "Lot", "signal_id": "Signal ID"}


def history(t, view, short):
    """Every signal of one view with what happened to it."""
    d = t.copy()
    d["view"], d["option"] = "View A" if view == "standalone" else "View B", [f"{s:g} PE" for s in d.strike]
    for side in ("PE", "CE"):
        d[f"{side.lower()}_chart"] = [en.tv_link(r.symbol, date.fromisoformat(str(r.expiry)), side, r.strike) for r in d.itertuples()]
    d["state"] = ["REJECTED: not enough cash" if r.signal_id in short else "CLOSED" if r[view] == "TRADED" else f"SKIPPED: {str(r.skip_reason).replace('view B only: ', '')}" for _, r in d.iterrows()]
    out = d.state != "CLOSED"
    d.loc[out, ["entry_time", "exit_time"]] = None
    for c in ("entry", "exit", "gross_pnl", "costs", "net_pnl", "net_pct", "mfe_pct", "mae_pct"):
        d[c] = pd.to_numeric(d[c]).astype(float).mask(out)
    return d.sort_values(["date", "signal_time", "symbol"], ascending=[False, True, True]).reindex(columns=list(HISTORY)).rename(columns=HISTORY)


def status(conf, days):
    p = cf.progress(conf, days)
    if not p["rule_ok"]:
        st.error("The frozen rule has been changed. The test is stopped until the original files are back.")
    elif p["active"]:
        st.success(f"Paper test: Active. {'Starts' if not p['session'] else 'Started'} {conf['start_date']}.")
    else:
        st.warning(f"Paper test: {p['state']}.")
    cards([("Paper test", p["state"]), ("Session", f"{p['session']} of {p['total']}"), ("Sessions left", p["left"]), ("Start date", conf["start_date"] or "-"),
           ("Rule ID", cf.RULE_ID), ("View A capital", rs(conf["virtual_capital"]["standalone"])), ("View B capital", rs(conf["virtual_capital"]["managed"])),
           ("Last update", p["updated"] or "None yet")])


def one(t, days, view, conf):
    capital = conf["virtual_capital"][view]
    e, acc = cf.evaluate(t, days, view, capital), cf.account(cf.traded(t, view), capital)
    s = e["stats"]
    st.markdown("#### Performance")
    cards([("Total trades", s["trades"]), ("Winning trades", s["wins"]), ("Losing trades", s["losses"]), ("Win rate", "-" if s["win"] is None else f"{s['win']:.0f}%"),
           ("Average net return", pc(s["avg"])), ("Profit factor", "-" if s["pf"] is None else f"{s['pf']:.2f}"), ("Total net P&L", rs(s["net"])), ("Cash now", rs(acc["cash"]))])
    if e["range"]:
        st.caption(f"95% range of the average trade: {pc(e['range'][0])} to {pc(e['range'][1])}. A range that includes zero is not proof of an edge.")
    st.markdown("#### Risk")
    cards([("Drawdown, finished trades", rs(s["max_dd"])), ("Drawdown with open losses", rs(e["open_dd"])), ("Most capital used", rs(acc["peak"])), ("Open positions", 0)])
    st.caption("One lot in each trade, after 2% cost. Trades are added after the market closes, already finished, so nothing shows as open. "
               "Open losses are read at each 5-minute close.")
    if s["trades"]:
        st.markdown("**Running total ₹**")
        st.line_chart(e["daily"].net.cumsum().rename("Net ₹").to_frame(), height=230)
    st.markdown("**Each day**")
    show(cf.daily(t, days, view, capital).rename_axis("Date").reset_index().iloc[::-1])
    st.markdown("#### Trade history")
    h = history(t, view, acc["short"])
    pick = st.selectbox("Show", ["Trades only", "Skipped and rejected", "Everything"], key=f"cf_show_{view}")
    closed = h.Status == "CLOSED"
    show(h[closed] if pick == "Trades only" else h[~closed] if pick != "Everything" else h)
    st.download_button("Download this view", h.to_csv(index=False), f"ce_spike_fades_{view}.csv", key=f"cf_dl_{view}")
    st.markdown("#### Research breakdown")
    names = {"CE rise measured from yesterday's close": "Early session: CE rise from yesterday's close (9:30-9:45 candles)", "CE rise measured from 30 min earlier": "True 30-minute rise (9:50-9:55 candles)"}
    show(pd.concat([e["base"].replace({"Group": names}), e["expiry"]], ignore_index=True))
    if view == "standalone":
        st.markdown("**Pattern A conflicts**")
        show(e["conflict"])
    else:
        n = int(((t.standalone == "TRADED") & (t.managed == "SKIPPED")).sum())
        st.markdown(f"**Skipped because Pattern A held the same PE: {n}**. View A shows how those trades did.")
    with st.expander("More checks"):
        for title, k in (("Without the best trades or day", "checks"), ("Pattern B overlap", "overlap"), ("Type of market day, known only after the close", "regime"), ("If costs were different", "cost")):
            st.markdown(f"**{title}**")
            show(e[k])


def view():
    st.subheader(TITLE)
    try:
        conf, days = cf.config(), cf.read(cf.SESSIONS, cf.DAYS)
        t = cf.read(cf.LEDGER)
        status(conf, days)
        pick = st.radio("Results", ["Paper test", "Historical replay (does not count)"], horizontal=True, key="cf_period")
        if pick != "Paper test":
            t, days = cf.read(cf.REPLAY), cf.read(cf.REPLAY_DAYS, cf.DAYS)
            st.caption("25 Nov to 24 Dec 2026. The rule was chosen from these days, so the results look better than they should.")
        if not len(days):
            st.info(f"No finished session yet. The first is {conf['start_date']}. It appears after the evening run is uploaded.")
            return
        for box, (key, name) in zip(st.tabs(["View A: every signal", "View B: skips Pattern A conflicts"]), cf.VIEWS.items()):
            with box:
                one(t, days, key, conf)
    except (OSError, ValueError, KeyError) as e:  # a problem here must not stop the other tabs
        st.error(f"This tab could not be built: {e}")
        return
    st.caption("Paper research only. This tab never changes another strategy and cannot place an order.")
