"""CE and PE charts on the ATM screen: the right two options, saved candles, nothing written."""
import json
import os
import sys
from datetime import date

import pandas as pd
import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [HERE, os.path.join(HERE, "tests")]
import engine as en
import screen
from test_ce_fade_tab import Fake, app
from test_trade_review import prints

DAY = "2026-12-28"


@pytest.fixture
def ac(monkeypatch):
    import importlib
    st = Fake({"atm_chart": "TRENT"})
    monkeypatch.setitem(sys.modules, "streamlit", st)
    for m in ("trade_review", "atm_charts"):
        monkeypatch.delitem(sys.modules, m, raising=False)
    m = importlib.import_module("atm_charts")
    m.fake, m.specs = st, {}
    monkeypatch.setattr(m.tr, "draw", lambda spec, key: m.specs.update({key: spec}))
    yield m
    for x in ("trade_review", "atm_charts"):
        sys.modules.pop(x, None)


def day_table():
    path = screen.saved_days()[DAY]
    return path, screen.load_day(path)


def test_both_charts_show_the_saved_candles(ac):
    path, df = day_table()
    ac.view(df, ac.saved(DAY, path), DAY)
    assert set(ac.specs) == {"atm_price_CE", "atm_vol_CE", "atm_price_PE", "atm_vol_PE"}
    raw = pd.read_csv(path)
    raw = raw[(raw.symbol == "TRENT") & raw.t.str.startswith(DAY)].drop_duplicates(["side", "t"], keep="last").sort_values("t")
    for side in ("CE", "PE"):
        shown = ac.specs[f"atm_price_{side}"]["data"]["values"]
        assert [x["close"] for x in shown] == pytest.approx(list(raw[raw.side == side].close))
    json.dumps(ac.specs, allow_nan=False)
    assert not [a for _, k, a in ac.fake.drawn if k in ("error", "warning")]


def test_every_stock_of_the_last_day_can_be_drawn(ac):
    path, df = day_table()
    contracts = ac.saved(DAY, path)
    for stock in list(df["Stock"])[::12]:
        ac.fake.picks["atm_chart"] = stock
        ac.view(df, contracts, DAY)
        json.dumps(ac.specs, allow_nan=False)
    assert not [a for _, k, a in ac.fake.drawn if k == "error"]


def test_both_sides_and_earlier_days_are_found_on_every_recent_day(ac):
    """TVSMOTOR 4250 PE of 29 Dec was saved, but the online app said it was missing."""
    for day in [d for d in screen.saved_days() if d >= DAY]:
        path = screen.saved_days()[day]
        c = ac.saved(day, path)
        for side in ("CE", "PE"):
            o = c[(c.symbol == "TVSMOTOR") & (c.side == side)].iloc[0]
            now, before, _ = ac.tr.load(o.sid, day)
            assert len(now) >= 75 and len(before) >= 40
    assert str(ac.tr.read_atm(path).sid.dtype) == "int64"


def test_nothing_is_loaded_until_a_stock_is_picked(ac, monkeypatch):
    path, df = day_table()
    ac.fake.picks.clear()
    monkeypatch.setattr(ac.tr, "candles", lambda *a: 1 / 0)
    ac.view(df, ac.saved(DAY, path), DAY)
    assert not ac.specs


def test_links_only_until_expiry(ac):
    path, df = day_table()
    c = ac.saved(DAY, path)
    assert set(c.expiry) == {"2026-12-29"}
    x = ac.add_links(df, c, date(2026, 12, 29))
    cols = list(x.columns)
    assert cols[cols.index("CE LTP") - 1] == "CE Chart" and cols[cols.index("PE LTP") - 1] == "PE Chart"
    r = x[x.Stock == "TRENT"].iloc[0]
    assert r["CE Chart"] == en.tv_link("TRENT", date(2026, 12, 29), "CE", r["ATM Strike"]) and "261229P" in r["PE Chart"]
    assert ac.add_links(df, c, date(2026, 12, 30)) is df and "CE Chart" not in df
    assert ac.saved("2026-12-10", screen.saved_days()["2026-12-10"]).expiry.isna().all()     # expiry not saved: no guess


def test_live_uses_the_running_scan(ac, monkeypatch):
    today = en.now_ist().date()
    opts = pd.DataFrame([dict(symbol="TRENT", side=s, strike=3200.0, sid=i, lot=100, expiry=today, other=1) for i, s in ((11, "CE"), (12, "PE"), )]
                        + [dict(symbol="TRENT", side="CE", strike=3300.0, sid=13, lot=100, expiry=today, other=1)])
    df = pd.DataFrame([{"Stock": "TRENT", "ATM Strike": 3200.0, "CE LTP": 5, "CE Change %": 10.0, "PE LTP": 6, "PE Change %": None}])
    asked = []
    monkeypatch.setattr(ac.tr, "load", lambda sid, day: (*ac.tr.split(pd.DataFrame(columns=ac.tr.KEEP), day), False))
    def ask(sid):
        asked.append(sid)
        return pd.DataFrame(dict(t=pd.to_datetime([f"{today} 09:15"]), open=1., high=2., low=1., close=2., volume=100., oi=1.))
    ac.view(df, ac.live(opts), str(today), ask)
    assert asked == ["11", "12"] and len(ac.specs) == 4


def test_missing_candles_are_said(ac):
    path, df = day_table()
    c = ac.saved(DAY, path)
    ac.view(df, c[~((c.symbol == "TRENT") & (c.side == "PE"))], DAY)
    said = [a[0] for _, k, a in ac.fake.drawn if k == "info"]
    assert "atm_price_CE" in ac.specs and "atm_price_PE" not in ac.specs and "TRENT" in said[0] and "PE" in said[0]


def test_in_the_app_without_token_and_nothing_written(monkeypatch):
    def no(*a, **k):
        raise AssertionError("Dhan was asked")
    monkeypatch.setattr(en.Dhan, "_post", no)
    before = prints()
    st = app(monkeypatch, {"atm_chart": "TRENT", "atm_saved": f"{DAY} close"})
    assert len(st.of("ATM screen", "vega_lite_chart")) == 4 and len(st.of("ATM screen", "dataframe")) == 1
    assert not st.of("ATM screen", "error") and prints() == before


def test_live_in_the_app(monkeypatch):
    """The whole path during market hours, with a made-up scan instead of Dhan."""
    import runpy
    import types
    now = en.now_ist().replace(hour=11, minute=0)
    today = now.date()
    opts = pd.DataFrame([dict(symbol="TRENT", side=s, strike=3200.0, sid=i, lot=100, expiry=today) for i, s in ((11, "CE"), (12, "PE"))])
    row = {"Stock": "TRENT", "Stock Open": 3210.0, "ATM Strike": 3200.0}
    for s in ("CE", "PE"):
        row.update({f"{s} LTP": 5.0, f"{s} Change %": 10.0, f"{s} Max %": 20.0, f"{s} Volume": 100, f"{s} Contracts": 1})
    res = dict(session=today, prev=today, at=now, rows=[], near=[], atm=[row], scanned=1, stocks=1, saved_only=False, dropped=0, failed=0)
    class Scan:
        def __init__(self, *a, **k):
            import threading
            self.lock, self.market, self.cache = threading.Lock(), (opts, {}), {}
            self.dhan = types.SimpleNamespace(candles=lambda sid, *a: pd.DataFrame(dict(t=pd.to_datetime([f"{today} 09:15", f"{today} 09:20"]), open=1., high=2., low=1., close=2., volume=100., oi=1.)))
        def scan(self, max_age=0):
            return res
        def sessions(self, now):
            return today, today
    st = Fake({"atm_chart": "TRENT", "atm_live": "Live"})
    st.secrets = {"DHAN_CLIENT_ID": "1", "DHAN_ACCESS_TOKEN": "x"}
    monkeypatch.setitem(sys.modules, "streamlit", st)
    monkeypatch.setattr(en, "Scanner", Scan)
    monkeypatch.setattr(en, "now_ist", lambda: now)
    monkeypatch.setattr(en, "market_not_open", lambda now: False)
    monkeypatch.setattr(en, "save_log", lambda rows: None)
    monkeypatch.setattr(screen, "keep", lambda *a, **k: None)
    monkeypatch.setattr(en, "read_token", lambda t: (None, None), raising=False)
    for m in ("ce_fade_view", "portfolio_view", "trade_review", "atm_charts"):
        monkeypatch.delitem(sys.modules, m, raising=False)
    try:
        runpy.run_path(os.path.join(HERE, "app.py"))
    except Exception as e:
        assert st.of("ATM screen", "vega_lite_chart"), repr(e)       # tabs after this one may need more than the made-up scan
    for m in ("ce_fade_view", "portfolio_view", "trade_review", "atm_charts"):
        sys.modules.pop(m, None)
    table = st.of("ATM screen", "dataframe")
    assert len(st.of("ATM screen", "vega_lite_chart")) == 4 and len(table) == 1
    assert {"CE Chart", "PE Chart"} <= set(table[0][0].data.columns)


def test_module_cannot_write_or_trade():
    src = open(os.path.join(HERE, "atm_charts.py"), encoding="utf-8").read()
    for word in ("to_csv", "write(", "makedirs", "os.replace", "os.remove", "requests", "Dhan(", "/orders", "place_order"):
        assert word not in src, word
