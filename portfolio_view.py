"""The five portfolio screens. Reads only; changes nothing."""
import pandas as pd
import streamlit as st

import portfolio as pf

rs = lambda v: "-" if v is None or pd.isna(v) else f"{'-' if v < -.5 else ''}₹{abs(v):,.0f}"
pc = lambda v: "-" if v is None or pd.isna(v) else f"{v:+.2f}%"


def cards(items, per_row=4):
    for i in range(0, len(items), per_row):
        for box, (label, value) in zip(st.columns(per_row), items[i:i + per_row]):
            box.metric(label, value)


def sizing_choice(conf):
    """Official = one lot. Anything else is a what-if that is never saved."""
    pick = st.radio("Position size", ["Official: one lot", "What-if"], horizontal=True, key="pf_size")
    if pick != "What-if":
        return None, None
    st.warning("What-if only. It does not change the official paper test and is not saved.")
    names = {"Equal, with reserve": "equal_reserve", "Equal": "equal", "By past profit": "profit", "By risk": "risk"}
    a, b, c = st.columns(3)
    method = names[a.selectbox("Capital split", list(names), key="pf_split")]
    label = b.selectbox("Size of each trade", list(pf.METHODS.values()), key="pf_method")
    how = {v: k for k, v in pf.METHODS.items()}[label]
    s = dict(method=how)
    if how == "fixed_rupees":
        s["rupees"] = c.number_input("Rupees per trade", 1000, 1000000, 20000, 1000, key="pf_rs")
    elif how == "pct_capital":
        s["pct"] = c.number_input("% of equity per trade", 0.5, 50.0, 3.0, 0.5, key="pf_pct")
    d, e = st.columns(2)
    s["max_exposure_pct"] = d.number_input("Most capital in use at once, %", 5, 100, 100, 5, key="pf_exp")
    s["max_open"] = e.number_input("Most positions open (0 = no limit)", 0, 200, 0, 1, key="pf_open")
    return s, method


JOURNAL = {"portfolio_id": "Portfolio ID", "trade_id": "Trade ID", "date": "Date", "symbol": "Stock", "side": "Side",
           "strike": "Strike", "entry_time": "Buy time", "entry": "Buy", "exit_time": "Sell time", "exit": "Sell",
           "reason": "Reason", "lots": "Lots", "lot": "Lot size", "money_used": "Money used ₹", "pnl": "Net P&L ₹",
           "status": "Status", "skipped": "Skipped because"}


def journal(book):
    return book.reindex(columns=list(JOURNAL)).rename(columns=JOURNAL).iloc[::-1]


def one(p, x, conf):
    info = conf["portfolios"][p]
    st.subheader(info["name"])
    st.caption(f"Portfolio {p}. {info['note']}")
    net = x["realised"] + x["unrealised"]
    cards([("Virtual capital", rs(x["capital"])), ("Cash available", rs(x["cash"])), ("Money in open trades", rs(x["used"])),
           ("Open positions", x["open"]), ("Realised P&L", rs(x["realised"])), ("Unrealised P&L", rs(x["unrealised"])),
           ("Return", pc(net / x["capital"] * 100 if x["capital"] else None)), ("Max drawdown", rs(x["max_dd"])),
           ("Closed trades", x["trades"]), ("Win rate", "-" if x["win"] is None else f"{x['win']:.0f}%"),
           ("Profit factor", "-" if x["profit_factor"] is None else f"{x['profit_factor']:.2f}"), ("Skipped trades", x["skipped"])])
    if x["skipped"]:
        st.warning(f"{x['skipped']} trades did not fit this portfolio's own cash or limits. The journal gives the reason.")
    if p != "P1":
        st.caption("Trades appear after run_log.py runs in the evening. This portfolio is not tracked live.")
    if x["daily"].empty:
        st.info("No finished session yet.")
        return
    st.markdown("**Equity**")
    st.line_chart(x["daily"][["equity"]].rename(columns={"equity": "Equity ₹"}), height=240)
    live = x["book"][(x["book"].status == "OPEN") & (x["book"].skipped == "")]
    if len(live):
        st.markdown("**Open positions**")
        st.dataframe(journal(live), hide_index=True)
    st.markdown("**Trade journal**")
    j = journal(x["book"])
    st.dataframe(j, hide_index=True)
    st.download_button("Download journal", j.to_csv(index=False), f"{p}_journal.csv", key=f"dl_{p}")


def name(conf):
    return {**{p: conf["portfolios"][p]["short"] for p in pf.IDS}, "Combined": "Combined P&L"}


def consolidated(P, reserve, conf):
    c, n = pf.combine(P, reserve), name(conf)
    st.subheader("Consolidated portfolio")
    st.caption("For comparison and research only. Each strategy keeps its own cash, and the reserve is never used.")
    cards([("Total virtual capital", rs(c["capital"])), ("Total cash available", rs(c["cash"])), ("of which reserve", rs(c["reserve"])),
           ("Total in open trades", rs(c["used"])), ("Realised P&L", rs(c["realised"])), ("Unrealised P&L", rs(c["unrealised"])),
           ("Net P&L", rs(c["net"])), ("Return", pc(c["return_pct"])), ("Max drawdown", rs(c["max_dd"])),
           ("Max drawdown %", pc(-c["max_dd_pct"])), ("Open positions", c["open"]), ("Skipped trades", c["skipped"])])
    if c["pnl_by_day"].empty:
        st.info("No finished session yet. The four portfolios start on " + conf["start_date"] + ".")
        return
    st.markdown("**Daily comparison (net ₹)**")
    day = c["pnl_by_day"].rename(columns=n)
    st.dataframe(day.round(0).iloc[::-1].reset_index(names="Date"), hide_index=True)
    st.caption("Blank means that day was not recorded for that strategy. Zero means it had no trades.")
    eq = pd.DataFrame({n[p]: x["daily"].equity for p, x in P.items()}).sort_index()
    st.markdown("**Equity of each portfolio ₹**")
    st.line_chart(eq, height=260)
    st.markdown("**Combined equity ₹**")
    st.line_chart(c["equity"].rename("Combined equity ₹").to_frame(), height=220)
    st.markdown("**Drawdown at each day's close, %**")
    dd = pd.DataFrame({**{n[p]: x["daily"].drawdown_pct for p, x in P.items()}, "Combined": c["drawdown_pct"]}).sort_index()
    st.line_chart(dd, height=240)
    st.markdown("**Most capital in use each day, % of each portfolio**")
    st.line_chart(pd.DataFrame({n[p]: x["daily"].used_pct for p, x in P.items()}).sort_index(), height=240)
    st.markdown("**Who makes and who loses money**")
    st.dataframe(pf.contribution(P).replace({"Portfolio": n}).round(1), hide_index=True)
    st.markdown("**Does combining them help?**")
    st.dataframe(pf.risk_table(P, c).replace({"Portfolio": n}).round(3), hide_index=True)
    st.caption(f"Uses only days that all four share. Return per unit of risk needs {pf.NEED} shared days. Combining helps only if "
               "the combined figure is above the best single strategy.")
    corr, shared = pf.correlation(P)
    st.markdown("**Correlation of daily returns**")
    st.dataframe(corr.rename(index=n, columns=n).round(2))
    st.caption(f"1 = they win and lose together, 0 = unrelated, -1 = opposite. A pair needs {pf.NEED} shared days. "
               f"Fewest shared so far: {int(shared.values.min())}.")
    st.markdown("**Overlap**")
    st.dataframe(pf.overlap(P).assign(Pair=lambda d: d.Pair.replace(n, regex=True)).round(1), hide_index=True)


def view():
    try:
        conf = pf.config()
        period = st.radio("Period", [f"Official test from {conf['start_date']}", "Past research (does not count)"],
                          horizontal=True, key="pf_period")
        research = period.startswith("Past")
        if research:
            st.info("25 Nov to 24 Dec. The three patterns were chosen from these days, so the results look better than they "
                    "should. Premium Doubler has only 22, 23 and 24 December here.")
        sizing, method = sizing_choice(conf)
        P, reserve = pf.run_all(conf, "research" if research else "official", sizing, method)
    except (ValueError, KeyError, OSError) as e:
        st.error(f"The portfolios could not be built: {e}")
        return
    st.caption("Virtual money only. Premium Doubler uses its original frozen prices, which may flatter it slightly. "
               "Patterns A, B and C use realistic fills.")
    tabs = st.tabs([conf["portfolios"][p]["short"] for p in pf.IDS] + ["Consolidated"])
    for t, p in zip(tabs, pf.IDS):
        with t:
            one(p, P[p], conf)
    with tabs[4]:
        consolidated(P, reserve, conf)
