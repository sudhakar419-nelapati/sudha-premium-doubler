import hashlib
import hmac
import os
from datetime import time

import pandas as pd
import streamlit as st

import daily_log
import engine as en
import pattern_live
import portfolio as pf
import portfolio_view
import scorecard
import screen

st.set_page_config(page_title="Premium Doubler", layout="wide")
st.title("Premium Doubler")
st.caption("F&O stock options up 100% or more from yesterday's last 5-minute candle. "
           "Paper only: buy 1 lot at +100%, no target, stop loss = "
           f"5-minute close below the option's EMA{en.EMA_LEN}, else exit at 3:10.")


@st.cache_resource(max_entries=2)
def _scanner(cid, token, code):
    return en.Scanner(en.Dhan(cid, token))


def scanner(cid, token):
    """Kept between refreshes, but rebuilt whenever engine.py changes, so an
    update can never leave the old rules running."""
    with open(en.__file__, "rb") as f:
        return _scanner(cid, token, hashlib.sha256(f.read()).hexdigest())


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


@st.cache_resource
def token_memory():
    """Server memory only: never written to disk, cleared when the app reboots."""
    return {}


# With a PIN set, the token is remembered for your next visit. Without one, a
# visitor could use it, so it then stays in this browser session only.
saved = token_memory() if pin else st.session_state
auto = st.sidebar.checkbox("Auto-refresh", True)
every = st.sidebar.number_input("Refresh every (sec)", min_value=60, max_value=900, value=120, step=30,
                                help="Below 120 uses more of the Dhan limit your other apps share.")
if st.sidebar.button("Refresh now"):
    st.session_state["force"] = "refresh"
if st.sidebar.button("Rebuild today's picks (slow)", help="Fetches today's candles again."):
    st.session_state["force"] = "rebuild"
st.sidebar.divider()
status = st.sidebar.empty()
with st.sidebar.form("dhan_login", clear_on_submit=True):
    typed_token = st.text_input("New Dhan access token", type="password")
    if st.form_submit_button("Save token") and typed_token.strip():
        saved["dhan_token"] = "".join(typed_token.split())


def login():
    """Pasted token first, then Streamlit secrets or config/.env."""
    given = secrets()
    token = saved.get("dhan_token")
    if token:
        given["DHAN_ACCESS_TOKEN"] = token
        cid = en.token_info(token)[0] or saved.get("dhan_id")
        if cid:
            given["DHAN_CLIENT_ID"] = cid
    try:
        cid, token = en.credentials(given)
    except en.DhanError:
        if token:
            raise en.DhanError("Could not read the client ID from this token. "
                               "Enter it in the left sidebar.")
        raise en.DhanError("Paste your Dhan access token in the left sidebar and press "
                           "Save token. On a phone, tap >> at the top left.")
    expiry = en.token_info(token)[1]
    if expiry and expiry <= en.now_ist():
        raise en.DhanError(f"This Dhan token expired on {expiry:%d %b, %H:%M}. "
                           "Paste a new one in the left sidebar.")
    return cid, token, expiry


try:
    _, _, until = login()
    status.success(f"Token saved, valid until {until:%d %b, %H:%M}" if until else "Token saved")
except en.DhanError as problem:
    if "client ID" in str(problem):  # rare: the ID could not be read from the token
        typed_id = status.text_input("Dhan client ID")
        if typed_id.strip():
            saved["dhan_id"] = typed_id.strip()
            st.rerun()
    else:
        status.warning("Token expired" if "expired" in str(problem) else "No token yet")
st.sidebar.divider()
tradable_only = st.sidebar.checkbox("Tradable only", False)
all_strikes = st.sidebar.checkbox("Show every strike", False)
st.sidebar.caption("These filters change the display only, never the paper log.")

COLS = {"symbol": "Symbol", "option": "ATM option", "cross": "100% candle", "signal": "Signal",
        "buildup": "Build-up", "chart": "Option chart", "premium": "Premium", "gain": "Gain %",
        "entry": "Entry", "pnl_5m": "5M P&L", "pnl_10m": "10M P&L", "pnl_15m": "15M P&L",
        "pnl_30m": "30M P&L", "pnl_45m": "45M P&L", "exit": "Exit", "stop": "Stop loss (EMA21)",
        "status": "Status", "pnl": "P&L Rs", "checks": "Signal checks",
        "fut_price_chg": "Future %", "fut_oi_chg": "Future OI %", "fut_oi_x": "Future OI Δx",
        "opt_buildup": "Option OI", "opt_oi_chg": "Option OI %", "opt_oi_x": "Option OI Δx",
        "spread": "Spread %", "why_not": "Why not"}
WORDS = ["option", "cross", "signal", "buildup", "status", "checks", "opt_buildup", "why_not"]
RUPEES = ["5M P&L", "10M P&L", "15M P&L", "30M P&L", "45M P&L", "P&L Rs"]
SIGNALS = ["STRONG BUY", "WATCH", "AVOID", "WAIT", "OTHER"]
LINK = {"Option chart": st.column_config.LinkColumn(display_text="Open chart")}


def colour(v):
    if str(v).startswith("STRONG BUY"):
        return "color: #1a9850; font-weight: bold"
    return {"AVOID": "color: #d73027", "WATCH": "color: #b8860b",
            "Long build-up": "color: #1a9850", "Short covering": "color: #66bd63",
            "Short build-up": "color: #d73027", "Long unwinding": "color: #f46d43",
            "OPEN": "color: #4a90d9", "STOP": "color: #d73027", "EMA5 EXIT": "color: #f46d43"}.get(
                str(v).rsplit(" ", 1)[0] if ":" in str(v) else v, "")


def money_colour(v):
    return "" if pd.isna(v) or v == 0 else "color: #1a9850" if v > 0 else "color: #d73027"


def group(r):
    v = r.get("verdict")
    return v if v in SIGNALS else "OTHER"


def table(rows, side, wanted):
    rows = [r for r in rows if r["side"] == side
            and (all_strikes or r["primary"] == "Yes")
            and (not tradable_only or r["tradable"] == "Yes")]
    if not rows:
        st.info(f"No {side} option has doubled in this session so far.")
        return
    shown = [r for r in rows if not wanted or group(r) in wanted]
    hidden = pd.Series([group(r) for r in rows if r not in shown]).value_counts()
    if len(hidden):
        st.caption("Hidden by the Signal filter: " + ", ".join(f"{n} {k}" for k, n in hidden.items()))
    if not shown:
        st.info(f"No {side} stock matches the Signal filter now.")
        return
    out = []
    for r in shown:
        # a label is decided 15 minutes after its 100% candle starts
        at = f" {r['cross_time'] + pd.Timedelta(minutes=15):%H:%M}"
        known = group(r) in ("STRONG BUY", "WATCH", "AVOID")
        out.append({**r, "option": en.option_name(r), "cross": f"{r['cross_time']:%H:%M}",
                    "exit": None if r["status"] == "OPEN" else r.get("exit"),
                    "signal": (r.get("verdict") or "-") + (at if known else "")})
    df = pd.DataFrame(out).reindex(columns=list(COLS))
    df[WORDS] = df[WORDS].astype(object).where(df[WORDS].notna(), "-").replace("", "-")
    df = df.rename(columns=COLS)
    words = [COLS[c] for c in WORDS] + ["Symbol", "Option chart"]
    nums = [c for c in df.columns if c not in words]
    df[nums] = df[nums].apply(pd.to_numeric, errors="coerce")
    st.dataframe(df.style.map(colour, subset=["Signal", "Build-up", "Status", "Option OI"])
                 .map(money_colour, subset=RUPEES)
                 .format(precision=1, na_rep="-", subset=[c for c in nums if c not in RUPEES])
                 .format("{:,.0f}", na_rep="-", subset=RUPEES),
                 hide_index=True, column_config=LINK)


def side_colour(row):
    return ["background-color: #e6ffe6; color: black" if str(c).startswith("CE")
            else "background-color: #ffe6e6; color: black" if str(c).startswith("PE") else ""
            for c in row.index]


@st.cache_data(max_entries=5, show_spinner=False)
def saved_screen(path, changed):
    return screen.load_day(path)


def atm_view(rows, at):
    """Live during the session. Afterwards the last session stays, and any saved
    day can be picked."""
    choices = {}
    if rows:
        choices["Live"] = lambda: pd.DataFrame(rows)
    kept, days = screen.last(), screen.saved_days()
    if kept and not rows and kept[0] not in days:
        choices[f"{kept[0]} (last live screen, {kept[1]})"] = lambda: kept[2]
    for day, path in days.items():
        choices[f"{day} close"] = lambda path=path: saved_screen(path, os.path.getmtime(path))
    if not rows:  # newest session first
        choices = dict(sorted(choices.items(), reverse=True))
    if not choices:
        st.info("Nothing saved yet. It fills from 9:15 and then stays until the next session.")
        return
    name = st.selectbox("Day", list(choices), key="atm_live" if rows else "atm_saved") if len(choices) > 1 \
        else list(choices)[0]
    df = choices[name]()
    if name == "Live":
        name = f"{at:%H:%M:%S}"
    st.caption("One row per stock. ATM strike is fixed from the opening price. Tap a column header to "
               "sort. Max % = highest gain that day, so options that doubled and fell back still show.")
    df = df.rename(columns={"Stock": f"Stock ({name})"})
    number = st.column_config.NumberColumn
    config = {c: number(format="%d") if c.endswith(("Volume", "Contracts")) else
              number(format="%.1f%%") if c.endswith("%") else number(format="%g")
              for c in df.columns[1:]}
    st.dataframe(df.style.apply(side_colour, axis=1), column_config=config, hide_index=True,
                 height=(len(df) + 1) * 35 + 3)


DETAIL = {"time": "Candle", "price": "Premium", "price_chg": "Chg %", "volume": "Volume lots",
          "volume_x": "Vol x", "oi": "OI lots", "oi_chg": "OI change", "oi_x": "OI Δx",
          "label": "Option", "fut_price": "Future", "fut_chg": "Future %",
          "fut_oi_chg": "Fut OI change", "fut_oi_x": "Fut OI Δx", "fut_label": "Future build-up"}


def detail_view():
    log = en.read_log()
    log = log[(log.rule == en.RULE_VERSION) & (log.primary == "Yes")]
    if log.empty:
        st.info("No signals saved yet.")
        return
    day = st.selectbox("Day", sorted(log.date.astype(str).unique(), reverse=True))
    today = log[log.date.astype(str) == day].sort_values("cross_time", ascending=False)
    names = {f"{r.symbol} {r.strike:g} {r.side} ({r.cross_time})": r for r in today.itertuples()}
    r = names[st.selectbox("Stock", list(names), key=f"stock_{day}")]
    p = daily_log.read_profile(day, r.security_id)
    if p is None:
        try:
            with st.spinner("Loading candles from Dhan..."):
                cid, token, _ = login()
                p = scanner(cid, token).detail(dict(
                    symbol=r.symbol, security_id=str(r.security_id), lot=r.lot,
                    date=day, cross_time=r.cross_time))
        except en.DhanError as e:
            st.warning(f"This day is not saved in the app, so it must come from Dhan. {e}")
            return
    if p.empty:
        st.info("The 100% candle has not closed yet.")
        return
    st.caption(f"Entry {r.entry} · {r.status} · exit {r.exit} at {r.exit_time}. Vol x and OI Δx = "
               "times the average of the 20 candles before. Labels compare with the previous candle.")
    view = p.rename(columns=DETAIL)
    st.markdown("**Volume (lots)**")
    st.bar_chart(view, x="Candle", y="Volume lots", height=200)
    st.markdown("**Option OI change (lots)**: above zero = added, below = closed")
    st.bar_chart(view, x="Candle", y="OI change", height=200)
    labels = ["Option", "Future build-up"]
    nums = [c for c in view.columns if c not in labels + ["Candle"]]
    view[nums] = view[nums].apply(pd.to_numeric, errors="coerce")
    view[labels] = view[labels].astype(object).where(view[labels].notna(), "-")
    st.dataframe(view.style.map(colour, subset=labels).format(precision=1, na_rep="-", subset=nums),
                 hide_index=True)


PULL = {"symbol": "Symbol", "option": "Option", "cross": "100% candle", "touch": "Touched EMA5 at",
        "pull_status": "Status", "pull_entry": "Entry", "pull_stop": "Stop (candle low)",
        "pull_exit": "Exit", "pull_pnl": "P&L Rs", "pull_5m": "5M P&L", "pull_10m": "10M P&L",
        "pull_15m": "15M P&L", "pull_30m": "30M P&L", "pull_45m": "45M P&L", "chart": "Option chart"}


def clock(v):
    return "-" if v is None or pd.isna(v) else v if isinstance(v, str) else f"{v:%H:%M}"


def pull_view(rows):
    st.caption("Side test, paper only. After an option reaches 100%, it is bought the moment the price "
               "comes back and touches EMA5. Exit when a 5-minute candle closes below EMA5, or when the "
               "low of the buying candle breaks, else at 3:10. The 5M to 45M figures ignore the exit "
               "rule. WAITING = EMA5 not touched yet.")
    rows = [r for r in rows if r["primary"] == "Yes" and r.get("pull_status")
            and (not tradable_only or r["tradable"] == "Yes")]
    if not rows:
        st.info("No stock to follow yet.")
    else:
        order = {"OPEN": 0, "WAITING": 1, "STOP": 2, "EMA5 EXIT": 2, "DAY EXIT": 2}
        rows = sorted(rows, key=lambda r: order.get(r["pull_status"], 3))
        df = pd.DataFrame([{**r, "option": en.option_name(r), "cross": f"{r['cross_time']:%H:%M}",
                            "touch": clock(r.get("pull_time"))} for r in rows]).reindex(columns=list(PULL))
        df = df.rename(columns=PULL)
        money = ["P&L Rs", "5M P&L", "10M P&L", "15M P&L", "30M P&L", "45M P&L"]
        price = ["Entry", "Stop (candle low)", "Exit"]
        df[money + price] = df[money + price].apply(pd.to_numeric, errors="coerce")
        st.dataframe(df.style.map(colour, subset=["Status"]).map(money_colour, subset=money)
                     .format(precision=1, na_rep="-", subset=price)
                     .format("{:,.0f}", na_rep="-", subset=money), hide_index=True, column_config=LINK)
    t = en.trades(en.read_log())
    total = en.pull_table(t[t.date.astype(str) >= scorecard.START])
    if len(total):
        st.markdown(f"**All days from {scorecard.START}**, same money in every trade, after costs")
        st.dataframe(total, hide_index=True)


def verdict_view():
    verdict, line, checks = scorecard.score(en.read_log(), scorecard.read_baseline(), en.now_ist())
    box = {"PASSED": st.success, "FAILED": st.error}.get(verdict, st.warning)
    box(f"**Rule {scorecard.RULE}: {verdict}.** {line}")
    st.dataframe(checks, hide_index=True)
    st.caption(f"Marks fixed on 24 Dec, counted from {scorecard.START}. Same money in every trade, after "
               "costs. Updated by each evening run. Early results mean little.")


def pnl_view(session):
    verdict_view()
    t = en.trades(en.read_log())
    done = en.totals(t)
    live = t[(t.status == "OPEN") & (t.date == session)]
    stale = t[(t.status == "OPEN") & (t.date != session)]
    a, b = st.columns(2)
    a.metric("Closed P&L, main rule", f"Rs {done['pnl']:,.0f}",
             f"{done['trades']} trades, {done['win']:.0f}% wins", delta_color="off")
    b.metric("Open P&L now", f"Rs {live.pnl.sum():,.0f}", f"{len(live)} open", delta_color="off")
    st.markdown("**All rules compared**")
    st.dataframe(en.compare(t), hide_index=True)
    hold = en.hold_table(t)
    if len(hold):
        st.markdown("**How long to hold after 100%**")
        st.caption("Same money in every trade, after costs, no stop. '1 min later' = bought at the next "
                   "minute's open instead of exactly at 100%. For information; rule v5 is unchanged.")
        st.dataframe(hold, hide_index=True)
    st.markdown("**Only for comparison: bought after the Signal**")
    strong = en.totals(t[t.verdict == "STRONG BUY"], "sig_pnl")
    st.metric("STRONG BUY only", f"Rs {strong['pnl']:,.0f}",
              f"{strong['trades']} closed trades, {strong['win']:.0f}% wins", delta_color="off")
    verdict = en.by_verdict(t)
    if len(verdict):
        st.caption("Bought just after the signal, stop at the low of the signal candle, else sold at "
                   "3:10. 15M to 1H = simply holding that long. The label failed its first "
                   "test on 23 Dec: do not trade from it.")
        st.dataframe(verdict, hide_index=True)
        days = en.strong_by_day(t)
        if len(days):
            st.markdown("**STRONG BUY by day**")
            st.dataframe(days, hide_index=True)
    st.caption(f"1 lot per trade, after {en.COST_PCT:g}% assumed cost. One trade per stock and side "
               "per day, Tradable = Yes only. Candle-low stop = low of the 5-minute candle that reached +100%. "
               "Buy after close = wait for a 5-minute candle to close above +100%. "
               "EMA21 stop = sell after a 5-minute candle closes below the option's EMA21; it moves up "
               "with the price. Risk at entry = how far EMA21 was below the buying price. "
               "Best = highest gain while the trade was open, to help choose a target later.")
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
        setup = en.by_setup(t)
        if len(setup):
            st.markdown("**P&L by build-up**")
            st.caption("Stock futures price and OI against yesterday, when the 100% candle closed. "
                       "Do not judge a group with fewer than about 30 trades.")
            st.dataframe(setup, hide_index=True)
        st.markdown("**P&L by day**")
        st.dataframe(en.by_group(t, ["date"]).rename(columns={"date": "Date"}).iloc[::-1], hide_index=True)
    if len(live):
        st.markdown("**Open trades**")
        st.dataframe(live[["symbol", "side", "strike", "entry", "stop", "best", "exit", "ret", "pnl"]].rename(
            columns={"exit": "now", "ret": "trade %", "best": "best %", "pnl": "P&L Rs"}), hide_index=True)


@st.cache_resource
def signal_store():
    return {}


@st.cache_data(max_entries=5, show_spinner=False)
def saved_signals(path, day, changed):
    expiry = {**dict(zip(*(pf.read(pf.RESEARCH)[c] for c in ("security_id", "expiry")))),
              **dict(zip(*(pf.read(pf.LEDGER)[c] for c in ("security_id", "expiry"))))}
    return pattern_live.saved(path, day, {k: v for k, v in expiry.items() if isinstance(v, str) and v})


SIGNALS = {"symbol": "Stock", "strike": "ATM Strike", "side": "Side", "pnl": "P&L ₹ (1 lot)", "pct": "P&L %", "chart": "Chart", "status": "Status", "signal": "Signal candle",
           "day_high": "Day high", "below": "Below high %", "fall": "Candle fall %", "buy_time": "Buy candle", "buy": "Buy",
           "sell_time": "Sell candle", "sell": "Sell", "last": "Price now", "lot": "Lot"}


def signal_view(res):
    """Pattern A as it triggers, and every saved day. Screen only: the official
    record is made in the evening."""
    st.caption("Pattern A: before 10:00, an ATM PE is over 30% below its day high and one 5-minute candle falls 10% or more. "
               "Buy in the next candle, sell 45 minutes later. Paper only and not proven.")
    days, now = screen.saved_days(), en.now_ist()
    is_live = bool(res.get("atm")) and res.get("session") == now.date() and now.time() < time(15, 40)
    choices = (["Live"] if is_live else []) + list(days)
    if not choices:
        st.info("Nothing saved yet.")
        return
    # live and saved screens keep their own choice, so 9:15 always opens on Live
    pick = st.selectbox("Day", choices, key="sig_live" if is_live else "sig_saved")
    try:
        if pick == "Live":
            cid, token, _ = login()
            sc = scanner(cid, token)
            with st.spinner("Checking Pattern A..."), sc.lock:
                rows, waiting = pattern_live.live(sc.dhan, sc.market, res["atm"], now, signal_store())
            if waiting:
                st.warning(f"{waiting} options not checked yet. They are checked at the next refresh.")
        else:
            rows = saved_signals(days[pick], pick, os.path.getmtime(days[pick]))
    except (en.DhanError, OSError, KeyError, ValueError) as e:
        st.warning(f"Pattern A could not be checked: {e}")
        return
    if not rows:
        st.info("No Pattern A signal so far." if pick == "Live" else "No Pattern A signal that day.")
        return
    df = pd.DataFrame(rows)
    new = df[df.status == "BUY NOW"]
    if len(new):
        st.success("New signal: " + ", ".join(f"{r.symbol} {r.strike:g} PE" for r in new.itertuples()))
    done = df[df.pct.notna()]
    if len(done):
        st.markdown(f"**{len(df)} signals** · {int((done.pct > 0).sum())} up, {int((done.pct <= 0).sum())} down · "
                    f"average {done.pct.mean():+.1f}% · ₹{done.pnl.sum():,.0f} with 1 lot each, after 2% cost")
    df = df.reindex(columns=list(SIGNALS)).rename(columns=SIGNALS)
    if df["Price now"].isna().all():
        df = df.drop(columns="Price now")  # every trade is finished
    num = st.column_config.NumberColumn
    cfg = {c: num(format="%.2f") for c in ("Day high", "Buy", "Sell", "Price now")}
    cfg.update({c: num(format="%.1f%%") for c in ("Below high %", "Candle fall %", "P&L %")})
    cfg.update({"ATM Strike": num(format="%g"), "Lot": num(format="%d"), "P&L ₹ (1 lot)": num(format="%.0f"),
                "Chart": st.column_config.LinkColumn(display_text="Open")})
    colour = {"BUY NOW": "color: #1a9850; font-weight: bold", "HOLDING": "color: #4a90d9"}
    style = df.style.map(lambda v: colour.get(v, ""), subset=["Status"]).map(
        lambda v: "" if pd.isna(v) else "color: #1a9850" if v > 0 else "color: #d73027", subset=["P&L %", "P&L ₹ (1 lot)"])
    st.dataframe(style, column_config=cfg, hide_index=True)


def show_saved(note):
    """The last session, kept on screen until the next one opens."""
    res = en.saved_session()
    if res is None:
        st.warning("The market is closed and this app has no saved trades yet. Add paper_trades.csv "
                   "from your laptop to the GitHub repo to see the last session.")
        res = dict(session="", rows=[], near=[])
    else:
        st.markdown(f"**Saved session:** {res['session']}")
    st.info(note)
    show(res)


@st.fragment(run_every=f"{int(every)}s" if auto else None)
def body():
    now = en.now_ist()
    if en.market_not_open(now):
        show_saved("Market closed: showing the last saved session until the next one opens at 9:15.")
        return
    try:
        with st.spinner("Scanning options..."):
            cid, token, expiry = login()
            sc = scanner(cid, token)
            force = st.session_state.pop("force", None)
            # Ask once a day whether today is a session. On a holiday, Dhan often
            # refuses live prices, so do not ask for them at all.
            if now.time() >= time(9, 30) and st.session_state.get("checked_day") != str(now.date()):
                st.session_state["holiday"] = sc.sessions(now)[0] < now.date()
                st.session_state["checked_day"] = str(now.date())
            if st.session_state.get("holiday") and st.session_state.get("checked_day") == str(now.date()):
                raise en.DhanError("The market is closed today.")
            if force == "rebuild":
                with sc.lock:
                    sc.cache.clear()
                    sc.scanned = None
            # two quick presses must not scan twice
            res = sc.scan(max_age=15 if force else max(15, int(every) - 20))
        en.save_log(res["rows"])
        screen.keep(res.get("atm"), res["session"], res["at"])
    except en.DhanError as e:
        if "market is closed" in str(e):
            show_saved("No session today: showing the last saved one.")
        else:
            st.error(f"No live update: {e} It will try again at the next refresh.")
            show_saved("Not live. Showing the last saved results below.")
        return
    if res["session"] < now.date():  # a weekday holiday
        show_saved("No session today: showing the last saved one.")
        return
    if not auto:
        st.caption("Auto-refresh is off. Use Refresh now in the sidebar.")
    st.markdown(f"**Session:** {res['session']} · **Compared with:** last candle of {res['prev']} "
                f"· **Updated:** {res['at']:%H:%M:%S}")
    if expiry:
        st.caption(f"Dhan token valid until {expiry:%d %b, %H:%M}")
    st.markdown(f"**Scanned:** {res['scanned']} options in {res['stocks']} stocks")
    if res["saved_only"]:
        st.info("Market closed. Showing the options already saved for this session.")
    if res["dropped"] or res["failed"]:
        st.warning(f"Incomplete list: {res['dropped']} less-traded options not checked, "
                   f"{res['failed']} failed to load.")
    show(res)


def show(res):
    latest = [r for r in res["rows"] if r["primary"] == "Yes"][:3]
    if latest:
        st.success("Latest to reach 100%: " + ", ".join(
            f"{r['symbol']} {r['strike']:g} {r['side']} ({r['cross_time']:%H:%M} candle)" for r in latest))
    wanted = st.multiselect("Signal", SIGNALS, default=[], key="signal_filter",
                            placeholder="All stocks that reached 100%",
                            help="Every stock is bought on paper at 100%, whatever its signal. "
                                 "WAIT = 3rd candle not closed yet.")
    atm, sig, ce, pe, pull, det, pnl_tab, port, near, log_tab = st.tabs(
        ["ATM screen", "Pattern A signals", "CE · 100%+", "PE · 100%+", "EMA5 pullback", "5-min detail", "P&L", "Portfolios", "Approaching", "Paper log"])
    with atm:
        atm_view(res.get("atm"), res.get("at"))
    with ce:
        table(res["rows"], "CE", wanted)
    with pe:
        table(res["rows"], "PE", wanted)
    with pull:
        pull_view(res["rows"])
    with pnl_tab:
        pnl_view(str(res["session"]))
    with port:
        portfolio_view.view()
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
        every = st.checkbox("Include strikes that were not traded", False)
        view = log if every else log[(log.primary == "Yes") & (log.status != "TOO LATE")]
        view = view.iloc[::-1].astype(object)
        st.dataframe(view.where(view.notna(), "-").astype(str), hide_index=True)
        st.download_button("Download paper_trades.csv", log.to_csv(index=False), "paper_trades.csv")

    with det:  # last, so a slow or failed fetch cannot hold up the other tabs
        detail_view()
    with sig:  # also after the main tabs: it may need a few candles from Dhan
        signal_view(res)


body()
