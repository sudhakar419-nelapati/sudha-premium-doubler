"""CE and PE charts for the ATM screen. Read only: it shows saved or live candles and
has no trading rule. The drawing itself is the one used by Trade Review."""
import os
from types import SimpleNamespace

import pandas as pd
import streamlit as st

import ce_fade
import engine as en
import trade_review as tr

NONE = "Pick a stock"
KEYS = ["symbol", "side", "strike", "sid", "lot"]


@st.cache_data(max_entries=8, show_spinner=False)
def _saved(path, changed):
    return pd.read_csv(path, usecols=KEYS, dtype={"sid": str}).drop_duplicates(["symbol", "side"])


@st.cache_data(max_entries=8, show_spinner=False)
def _expiry(day, changed):
    return ce_fade.expiry_of(day, tr.LOGS)


def saved(day, path):
    """The CE and PE of every stock in one saved day. `expiry` is empty when it was not saved."""
    raw = os.path.join(tr.LOGS, f"{day}_raw.csv.gz")
    return _saved(path, os.path.getmtime(path)).assign(expiry=_expiry(day, os.path.getmtime(raw)) if os.path.exists(raw) else None)


def live(options):
    """The same table from the options of the running scan."""
    return options[KEYS + ["expiry"]].assign(sid=options.sid.astype(str))


def find(contracts, stock, side, strike):
    x = contracts[(contracts.symbol == stock) & (contracts.side == side) & (contracts.strike.astype(float) == float(strike))]
    return None if x.empty else x.iloc[0]


def add_links(df, contracts, today):
    """TradingView links beside each side. An expired option gets none."""
    x = contracts[contracts.expiry.notna()]
    links = {(o.symbol, o.side, float(o.strike)): en.tv_link(o.symbol, pd.Timestamp(o.expiry).date(), o.side, float(o.strike))
             for o in x.itertuples() if pd.Timestamp(o.expiry).date() >= today}
    if not links:
        return df
    df = df.copy()
    for side in ("CE", "PE"):
        df.insert(df.columns.get_loc(f"{side} LTP"), f"{side} Chart", [links.get((s, side, float(k))) for s, k in zip(df["Stock"], df["ATM Strike"])])
    return df


def view(df, contracts, day, ask=None):
    """The picker and, below it, both charts of the stock."""
    stock = st.selectbox("CE and PE charts for", [NONE, *df["Stock"]], key="atm_chart", help="Shows both 5-minute charts of the ATM strike. You can type a stock name.")
    if stock == NONE:
        return
    try:
        row = df[df["Stock"] == stock].iloc[0]
        for box, side in zip(st.columns(2), ("CE", "PE")):
            with box:
                one(contracts, stock, side, row, day, ask)
    except (OSError, ValueError, KeyError) as e:   # a problem here must not hide the table
        st.error(f"These charts could not be shown: {type(e).__name__} {e}")


def one(contracts, stock, side, row, day, ask):
    name = f"{stock} {row['ATM Strike']:g} {side}"
    st.markdown(f"**{name}**")
    o = find(contracts, stock, side, row["ATM Strike"])
    if o is None:
        st.info(f"No candles are saved for {name} on {day}.")
        return
    r = SimpleNamespace(date=day, lot=float(o.lot), record={})
    d, before, problem = tr.candles(str(o.sid), r, name, ask)
    if problem:
        st.warning(problem)
        return
    change = row.get(f"{side} Change %")
    st.caption(f"Last {d.close.iloc[-1]:,.2f}" + (f" · {change:+.1f}% from yesterday" if pd.notna(change) else "") + f" · high {d.high.max():,.2f} · low {d.low.min():,.2f}")
    times = sorted(set(tr.SLOTS) | set(d.time))
    tr.draw(tr.price_chart(d, times, [], height=340), f"atm_price_{side}")
    st.caption("Volume (lots)")
    tr.draw(tr.small_chart(d, times, "volume_lots", []), f"atm_vol_{side}")
    tr.gap_note(d, before, r, name)
