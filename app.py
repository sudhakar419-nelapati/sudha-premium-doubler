import hmac

import pandas as pd
import streamlit as st

import engine as en

st.set_page_config(page_title="Premium Doubler", layout="wide")
st.title("Premium Doubler")
st.caption("F&O stock options up 100% or more from yesterday's last 5-minute candle. "
           "Paper only: buy 1 lot at +100%, sell at another "
           f"+{en.TARGET_PCT:g}% on the entry price, stop loss {en.STOP_PCT:g}%, else exit at 3:10.")


@st.cache_resource
def scanner(cid, token):
    return en.Scanner(en.Dhan(cid, token))


def secrets():
    try:
        return dict(st.secrets)
    except Exception:
        return {}


# Optional lock for a public Streamlit link: set APP_PIN in Secrets.
pin = str(secrets().get("APP_PIN") or "")
if pin and not st.session_state.get("unlocked"):
    typed = st.text_input("PIN", type="password")
    if not hmac.compare_digest(typed.encode(), pin.encode()):
        if typed:
            st.error("Wrong PIN")
        st.stop()
    st.session_state["unlocked"] = True

tradable_only = st.sidebar.checkbox("Tradable only", False)
all_strikes = st.sidebar.checkbox("Show every strike", False)
st.sidebar.caption("These filters change the display only, never the paper log.")

COLS = {"symbol": "Symbol", "tradable": "Tradable", "chart": "Option chart",
        "lots_candle": "Lots/candle", "strike": "Strike", "base": "Yday last",
        "premium": "Premium", "gain": "Gain %", "max_gain": "Max gain %",
        "cross": "Hit 100% at", "entry": "Entry", "stop": "Stop", "target": "Target",
        "exit": "Exit/now", "status": "Status", "ret": "Trade %", "pnl": "P&L Rs", "candle_stop": "Candle SL", "pnl_candle": "P&L candle SL",
        "spread": "Spread %", "why_not": "Why not"}
LINK = {"Option chart": st.column_config.LinkColumn(display_text="Open chart")}


def colour(v):
    return {"Yes": "color: #1a9850", "No": "color: #d73027"}.get(v, "")


def table(rows, side):
    rows = [r for r in rows if r["side"] == side
            and (all_strikes or r["primary"] == "Yes")
            and (not tradable_only or r["tradable"] == "Yes")]
    if not rows:
        st.info(f"No {side} option has doubled in this session so far.")
        return
    df = pd.DataFrame(rows)
    df["cross"] = [f"{t:%H:%M}" for t in df.cross_time]
    df = df[list(COLS)].rename(columns=COLS)
    nums = ["Lots/candle", "Strike", "Yday last", "Premium", "Gain %", "Max gain %",
            "Entry", "Stop", "Target", "Exit/now", "Trade %", "P&L Rs", "Candle SL", "P&L candle SL", "Spread %"]
    df[nums] = df[nums].apply(pd.to_numeric, errors="coerce")
    st.dataframe(df.style.map(colour, subset=["Tradable"]).format(precision=1, na_rep="-", subset=nums),
                 hide_index=True, column_config=LINK)


def pnl_view(session):
    t = en.trades(en.read_log())
    done, slow, cs = en.totals(t), en.totals(t, "pnl_delayed"), en.totals(t, "pnl_candle")
    live = t[(t.status == "OPEN") & (t.date == session)]
    stale = t[(t.status == "OPEN") & (t.date != session)]
    a, e, b, c, d = st.columns(5)
    a.metric(f"P&L, {en.STOP_PCT:g}% stop", f"Rs {done['pnl']:,.0f}")
    e.metric("P&L, candle-low stop", f"Rs {cs['pnl']:,.0f}",
             f"{cs['trades']} trades, {cs['win']:.0f}% wins", delta_color="off")
    b.metric("Open P&L now", f"Rs {live.pnl.sum():,.0f}", f"{len(live)} open", delta_color="off")
    c.metric("Closed trades", done["trades"], f"{done['win']:.0f}% wins", delta_color="off")
    d.metric("If bought 5 min later", f"Rs {slow['pnl']:,.0f}", f"{slow['trades']} trades", delta_color="off")
    st.caption(f"1 lot per trade, after {en.COST_PCT:g}% assumed cost. One trade per stock and side "
               "per day, Tradable = Yes only. If one minute touches both stop and target, "
               "it counts as a stop. Candle-low stop = low of the 5-minute candle that reached +100%.")
    if len(stale):
        st.warning(f"{len(stale)} older trades were never closed in the log, so they are left out. "
                   "Run run_log.py after 3:45 pm each day.")
    stock = en.by_group(t, ["symbol"])
    if stock.empty:
        st.info("No closed trades yet.")
    else:
        st.markdown("**P&L by stock**")
        st.dataframe(stock.rename(columns={"symbol": "Symbol"}).sort_values("P&L", ascending=False),
                     hide_index=True)
        st.markdown("**P&L by day**")
        st.dataframe(en.by_group(t, ["date"]).rename(columns={"date": "Date"}).iloc[::-1], hide_index=True)
    if len(live):
        st.markdown("**Open trades**")
        st.dataframe(live[["symbol", "side", "strike", "entry", "stop", "target", "exit", "ret", "pnl"]].rename(
            columns={"exit": "now", "ret": "trade %", "pnl": "P&L Rs"}), hide_index=True)


@st.fragment(run_every="120s")
def body():
    try:
        with st.spinner("Scanning options..."):
            res = scanner(*en.credentials(secrets())).scan()
        en.save_log(res["rows"])
    except en.DhanError as e:
        st.error(str(e))
        return
    st.markdown(f"**Session:** {res['session']} · **Compared with:** last candle of {res['prev']} "
                f"· **Updated:** {res['at']:%H:%M:%S}")
    st.markdown(f"**Scanned:** {res['scanned']} options in {res['stocks']} stocks")
    if res["dropped"] or res["failed"]:
        st.warning(f"Incomplete list: {res['dropped']} low-turnover options skipped, "
                   f"{res['failed']} failed to load.")
    ce, pe, pnl_tab, near, log_tab = st.tabs(["CE · 100%+", "PE · 100%+", "P&L", "Approaching", "Paper log"])
    with ce:
        table(res["rows"], "CE")
    with pe:
        table(res["rows"], "PE")
    with pnl_tab:
        pnl_view(str(res["session"]))
    with near:
        st.caption("Up 50-99% right now on Dhan's previous close. Watch only, not logged.")
        if res["near"]:
            st.dataframe(pd.DataFrame(res["near"]).rename(columns={
                "symbol": "Symbol", "side": "Side", "strike": "Strike", "chart": "Option chart",
                "yclose": "Yday close", "premium": "Premium", "gain": "Gain %",
                "lots": "Lots today"}), hide_index=True, column_config=LINK)
        else:
            st.info("Nothing here now. This tab is live only until 3:25 pm.")
    with log_tab:
        log = en.read_log()
        st.dataframe(log.iloc[::-1], hide_index=True)
        st.download_button("Download paper_trades.csv", log.to_csv(index=False), "paper_trades.csv")


body()
