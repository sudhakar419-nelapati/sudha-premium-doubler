"""Trade Review tab: shows the saved trades and candles as they are, and changes nothing."""
import functools
import hashlib
import json
import os
import subprocess
import sys

import numpy as np
import pandas as pd
import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [HERE, os.path.join(HERE, "tests")]
import ce_fade as cf
import engine as en
import portfolio as pf
from test_ce_fade_tab import Fake, app

TAB = "Trade Review"


@pytest.fixture(scope="module")
def tr():
    import importlib
    real = sys.modules.get("streamlit")
    sys.modules["streamlit"] = Fake()
    sys.modules.pop("trade_review", None)
    m = importlib.import_module("trade_review")
    m._atm, m._raw = functools.lru_cache(60)(m._atm), functools.lru_cache(9)(m._raw)
    m.trades = functools.lru_cache(9)(m.trades)
    yield m
    sys.modules.pop("trade_review", None)
    sys.modules.pop("streamlit") if real is None else sys.modules.update(streamlit=real)


def page(tr, monkeypatch, picks=None, live=None):
    st = Fake(picks)
    monkeypatch.setattr(tr, "st", st)
    seen = []
    monkeypatch.setattr(tr, "draw", lambda spec, key: seen.append((key, spec)))
    tr.view(live)
    st.charts = dict(seen)
    st.text = " ".join(str(a[0]) for _, k, a in st.drawn if k in ("markdown", "caption", "warning", "info", "error") and a)
    assert not [a for _, k, a in st.drawn if k == "error"]
    return st


def old(t):
    return t[t.date <= "2026-12-24"]


# ------------------------------------------------ the records
def test_records_are_shown_exactly(tr):
    log = en.read_log()
    log = log[(log.rule == en.RULE_VERSION) & (log.primary == "Yes")]
    v = tr.trades(tr.V5)
    assert len(v) == len(log) and not v.key.duplicated().any()
    for c, k in (("entry", "entry"), ("exit", "exit"), ("pnl", "net_pnl")):
        a, b = pd.to_numeric(log[c]).to_numpy(float), v[k].to_numpy(float)
        keep = (log.status != "OPEN").to_numpy()
        assert np.array_equal(a[keep], b[keep], equal_nan=True)
    p = tr.trades(tr.PA)
    saved = pd.concat([x[x.portfolio_id == "P2"] for x in (pf.read(pf.RESEARCH), pf.read(pf.LEDGER))])
    assert len(p) == len(saved) and list(p.entry) == list(saved.entry.astype(float)) and list(p.exit) == list(saved.exit.astype(float))
    c = tr.trades(tr.CF)
    saved = pd.concat([cf.read(cf.REPLAY), cf.read(cf.LEDGER)])
    assert len(c) == len(saved) and np.array_equal(c.net_pnl.to_numpy(float), saved.net_pnl.to_numpy(float), equal_nan=True)
    assert len(old(c)[old(c).traded]) == 73 and round(old(c).net_pnl[old(c).traded].sum()) == 32773


def test_pattern_a_net_uses_the_same_cost_as_portfolio(tr):
    r = tr.trades(tr.PA).iloc[0]
    assert r.net_pnl == pytest.approx((r.exit - r.entry * (1 + pf.config()["cost_pct"] / 100)) * r.lot)


# ------------------------------------------------ the markers
def test_markers_are_the_recorded_times_and_prices(tr):
    for name in tr.STRATEGIES:
        t = tr.trades(name)
        for r in t[t.traded & t.exit.notna()].itertuples():
            m = {x["label"].split()[0]: x for x in tr.option_marks(r)}
            assert list(m) == ["SIGNAL", "BUY", "SELL"]
            assert m["SIGNAL"]["time"] == tr.slot(r.signal_time)
            assert (m["BUY"]["time"], m["BUY"]["price"]) == (tr.slot(r.entry_time), r.entry)
            assert (m["SELL"]["time"], m["SELL"]["price"]) == (tr.slot(r.exit_time), r.exit)
            if name != tr.V5:
                assert m["SIGNAL"]["time"] < m["BUY"]["time"] < m["SELL"]["time"]


def test_every_finished_trade_has_its_candles(tr):
    for name in tr.STRATEGIES:
        t = old(tr.trades(name))
        for r in t[t.traded].itertuples():
            for sid in [r.sid] + ([r.ce_sid] if name == tr.CF else []):
                now, _, saved = tr.load(sid, r.date)
                assert saved and len(now), (name, r.key)
                assert set(now.t.dt.strftime("%Y-%m-%d")) == {r.date}


# ------------------------------------------------ indicators
def test_ema_and_vwap_against_a_plain_loop(tr):
    t = old(tr.trades(tr.PA))
    for r in t.iloc[::40].itertuples():
        now, before, _ = tr.load(r.sid, r.date)
        d = tr.indicators(now, before, r.lot)
        e5 = e21 = None
        for c in before.close:
            e5 = c if e5 is None else e5 + (c - e5) * 2 / 6
            e21 = c if e21 is None else e21 + (c - e21) * 2 / 22
        pv = vol = 0
        for x in d.itertuples():
            e5 = x.close if e5 is None else e5 + (x.close - e5) * 2 / 6
            e21 = x.close if e21 is None else e21 + (x.close - e21) * 2 / 22
            pv, vol = pv + (x.high + x.low + x.close) / 3 * x.volume, vol + x.volume
            assert x.ema5 == pytest.approx(e5) and x.ema21 == pytest.approx(e21)
            assert x.vwap == pytest.approx(pv / vol) if vol else np.isnan(x.vwap)
            assert x.volume_lots == pytest.approx(x.volume / r.lot)


def test_chart_ema21_agrees_with_the_log(tr):
    """The log holds the EMA21 v5 used when it sold. With the earlier days saved, the chart must show the same."""
    t, n = old(tr.trades(tr.V5)), 0
    for r in t[t.traded & t.status.str.contains("EMA21")].itertuples():
        now, before, _ = tr.load(r.sid, r.date)
        if len(before) < tr.WARM:
            continue
        d = tr.indicators(now, before, r.lot, r.record["base"])
        last = d[d.time < tr.slot(r.exit_time)].iloc[-1]
        assert last.ema21 == pytest.approx(r.record["stop"], rel=.0011) and last.close < last.ema21
        n += 1
    assert n >= 70


def test_day_starts_new_vwap_and_oi_change_crosses_days(tr):
    f = lambda day, c, oi: pd.DataFrame(dict(sid="1", t=[f"{day} 09:15:00", f"{day} 09:20:00"], open=c, high=c, low=c, close=c, volume=100., oi=oi))
    now, before = tr.split(pd.concat([f("2026-12-22", 5., [500., 600.]), f("2026-12-23", 10., [800., 700.])]), "2026-12-23")
    d = tr.indicators(now, before, 100)
    assert list(d.vwap) == [10, 10] and list(d.oi_change) == [2, -1] and d.ema5.iloc[0] < 10
    d = tr.indicators(now, before.iloc[:0], 100, 5.0)          # no earlier candles: start at yesterday's close
    assert d.ema21.iloc[0] == pytest.approx(5 + 5 * 2 / 22) and np.isnan(d.oi_change.iloc[0])


# ------------------------------------------------ CE and PE
def test_ce_and_pe_belong_together(tr):
    t = old(tr.trades(tr.CF))
    for r in t.itertuples():
        x = r.record
        assert (r.sid, r.ce_sid) == (str(x["pe_id"]), str(x["ce_id"])) and r.sid != r.ce_sid
        peak, fall = tr.ce_marks(r)
        now, _, _ = tr.load(r.ce_sid, r.date)
        close = now.set_index(now.t.dt.strftime("%H:%M")).close
        assert fall["time"] == r.signal_time and peak["time"] < fall["time"]
        assert close[peak["time"]] == pytest.approx(x["ce_spike"], abs=.006) and close[fall["time"]] == pytest.approx(x["ce_after"], abs=.006)


# ------------------------------------------------ the page
def test_opens_on_the_latest_actual_trade(tr, monkeypatch):
    best = max((r.date, r.entry_time) for n in tr.STRATEGIES for r in tr.trades(n)[tr.trades(n).traded].itertuples())
    t = tr.newest_first(tr.trades(tr.latest_strategy()))
    t = t[t.traded]
    assert (t.iloc[0].date, t.iloc[0].entry_time) == best
    st = page(tr, monkeypatch)
    assert "TOO LATE" not in st.text and "NOT COUNTED" not in st.text and "tr_price" in st.charts


@pytest.mark.parametrize("i", range(3))
def test_each_strategy_can_be_opened(tr, monkeypatch, i):
    name = tr.STRATEGIES[i]
    st = page(tr, monkeypatch, {"tr_strategy": name})
    assert f"**{name}**" in st.text and [a[0] for _, k, a in st.drawn if k == "metric"] == ["Net P&L (1 lot)", "Net return", "Buy", "Sell"]
    assert {"tr_price", "tr_vol_opt", "tr_oi_opt", "tr_oic_opt"} <= set(st.charts) and ("tr_price_ce" in st.charts) == (name == tr.CF)
    assert ("Why the PE was bought" in st.text) == (name == tr.CF)
    assert "expander" in {w[0] for w, k, _ in st.drawn if w and k == "dataframe"}      # the candle table is folded away
    json.dumps(st.charts, allow_nan=False)                                             # nothing a browser cannot read


def test_every_trade_can_be_drawn(tr, monkeypatch):
    for name in tr.STRATEGIES:
        t = old(tr.trades(name))
        for r in t.iloc[::9].itertuples():
            monkeypatch.setattr(tr, "newest_first", lambda x, k=r.key: x[x.key == k])
            for zoom in ("Full day", "Around the trade"):
                st = page(tr, monkeypatch, {"tr_strategy": name, "tr_zoom": zoom, "tr_side": "CE"} if r.traded else {"tr_strategy": name})
                json.dumps(st.charts, allow_nan=False)


def test_not_traded_only_when_asked(tr, monkeypatch):
    t = tr.trades(tr.V5)
    late = t[t.status.str.contains("too late", case=False)]
    assert len(late) and not late.traded.any() and not t[t.record.map(lambda x: x["tradable"] != "Yes")].traded.any()
    monkeypatch.setattr(tr, "trades", lambda n: late)
    monkeypatch.setattr(tr, "latest_strategy", lambda: tr.V5)
    assert "No trades saved" in page(tr, monkeypatch).text


# ------------------------------------------------ missing candles
def test_missing_option_is_named_and_dhan_is_not_asked(tr, monkeypatch):
    """KPITTECH 550 PE of 24 Dec: the case that used to say "This day is not saved in the app"."""
    called = []
    r = tr.trades(tr.V5)[tr.trades(tr.V5).traded].iloc[0].copy()
    r["sid"] = "1"
    d, _, why = tr.candles("1", r, "ABC 100 PE", lambda sid: called.append(sid))
    assert d is None and not called and f"No saved candles for ABC 100 PE on {r.date}" in why and "The rest of that day is saved" in why
    r["date"] = "2026-12-25"
    assert "No option candles are saved for that day" in tr.candles("1", r, "ABC 100 PE", lambda sid: called.append(sid))[2] and not called


def test_gaps_are_named_and_not_filled(tr, monkeypatch):
    r = tr.trades(tr.PA).iloc[0]
    now, before, _ = tr.load(r.sid, r.date)
    cut = now[~now.t.dt.strftime("%H:%M").isin(["11:00", "11:05"])].reset_index(drop=True)
    d = tr.indicators(cut, before, r.lot)
    assert {"11:00", "11:05"} <= set(tr.missing(d)) and len(d) == len(cut)
    st = Fake()
    monkeypatch.setattr(tr, "st", st)
    tr.gap_note(d, before, r, "ABC 100 PE")
    said = [a[0] for _, k, a in st.drawn if k == "warning"][0]
    assert "ABC 100 PE" in said and r.date in said and "11:00, 11:05" in said
    spec = tr.price_chart(d, tr.SLOTS, tr.option_marks(r))
    assert not {"11:00", "11:05"} & {x["time"] for x in spec["data"]["values"]}


def test_first_candle_stamped_late_is_not_called_missing(tr, monkeypatch):
    """SYRMA 1700 PE of 24 Dec: its 9:15 candle is stamped 09:16, the minute of the first trade."""
    t = tr.trades(tr.PA)
    r = t[(t.symbol == "SYRMA") & (t.date == "2026-12-24")].iloc[0]
    now, before, _ = tr.load(r.sid, r.date)
    d = tr.indicators(now, before, r.lot)
    assert (d.stamp.iloc[0], d.time.iloc[0]) == ("09:16", "09:15") and not tr.missing(d)
    assert list(d.close) == list(now.close)                    # only the label changes
    for name in tr.STRATEGIES:                                 # the same for every finished trade: no candle inside the day is missing
        x = old(tr.trades(name))
        for r in x[x.traded].itertuples():
            now, before, _ = tr.load(r.sid, r.date)
            d = tr.indicators(now, before, r.lot)
            assert not d.time.duplicated().any() and all(m < d.time.iloc[0] for m in tr.missing(d))
    late = d.iloc[4:].reset_index(drop=True)
    st = Fake()
    monkeypatch.setattr(tr, "st", st)
    tr.gap_note(late, before, r, "ABC")
    assert not [1 for _, k, _ in st.drawn if k == "warning"] and any("the first trade of the day" in a[0] for _, k, a in st.drawn if k == "caption")


def test_only_today_may_use_dhan(tr, monkeypatch):
    r = tr.trades(tr.V5)[tr.trades(tr.V5).traded].iloc[0].copy()
    today, asked = str(en.now_ist().date()), []
    r["date"], r["sid"] = today, "1"
    monkeypatch.setattr(tr, "load", lambda sid, day: (*tr.split(pd.DataFrame(columns=tr.KEEP), day), False))
    def live(sid):
        asked.append(sid)
        return pd.DataFrame(dict(t=pd.to_datetime([f"{today} 09:15"]), open=1., high=1., low=1., close=1., volume=1., oi=1.))
    assert len(tr.candles("1", r, "X", live)[0]) == 1 and asked == ["1"]
    def broken(sid):
        raise en.DhanError("Token expired")
    assert "today's candles are not saved yet" in tr.candles("1", r, "X", broken)[2]


# ------------------------------------------------ in the real app, read only
def prints():
    names = subprocess.run(["git", "ls-files"], cwd=HERE, capture_output=True, text=True).stdout.split("\n")
    names = [n for n in names if n] or [os.path.relpath(os.path.join(d, f), HERE) for d, _, fs in os.walk(HERE) for f in fs if ".git" + os.sep not in d and "__pycache__" not in d]
    return {n: hashlib.sha256(open(os.path.join(HERE, n), "rb").read()).hexdigest() for n in names if os.path.isfile(os.path.join(HERE, n))}


@pytest.mark.parametrize("i", range(3))
def test_in_the_app_without_token_and_nothing_written(monkeypatch, i):
    def no(*a, **k):
        raise AssertionError("Dhan was asked")
    monkeypatch.setattr(en.Dhan, "_post", no)
    before = prints()
    name = ["Premium Doubler v5", "Pattern A", "CE Spike Fades - BUY PE"][i]
    st = app(monkeypatch, {"tr_strategy": name})
    assert "5-min detail" not in st.tab_sets[0][1] and TAB in st.tab_sets[0][1]
    said = " ".join(str(a[0]) for k in ("markdown", "warning", "caption", "info", "error") for a in st.of(TAB, k) if a).lower()
    assert f"**{name}**".lower() in said and len(st.of(TAB, "metric")) == 4 and st.of(TAB, "vega_lite_chart") is not None
    assert "token" not in said and "could not be shown" not in said
    assert prints() == before


def test_module_cannot_write_or_trade():
    src = open(os.path.join(HERE, "trade_review.py"), encoding="utf-8").read()
    for word in ("to_csv", "write(", "makedirs", "os.replace", "os.remove", "requests", "Dhan(", "/orders", ".save(", "place_order"):
        assert word not in src, word
