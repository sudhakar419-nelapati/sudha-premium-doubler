"""The dashboard itself, run with a stand-in for Streamlit."""
import contextlib, os, runpy, sys, types
from unittest.mock import MagicMock
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import pandas as pd, pytest
import ce_fade as cf


class Stop(Exception):
    pass


class Fake(types.ModuleType):
    """Records what each tab draws."""
    def __init__(self, picks=None):
        super().__init__("streamlit")
        self.where, self.tab_sets, self.drawn, self.picks = [], [], [], picks or {}
        self.session_state, self.secrets, self.column_config, self.sidebar = {}, {}, MagicMock(), self
        self.stop = lambda: (_ for _ in ()).throw(Stop())
        self.cache_data = self.cache_resource = lambda *a, **k: a[0] if a and callable(a[0]) else (lambda f: f)
        self.fragment = lambda *a, **k: (lambda f: f)

    @contextlib.contextmanager
    def box(self, name):
        self.where.append(name)
        yield self
        self.where.pop()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def put(self, kind, *a):
        self.drawn.append((tuple(self.where), kind, a))

    def tabs(self, names):
        self.tab_sets.append((tuple(self.where), list(names)))
        return [self.box(n) for n in names]

    def columns(self, n):
        return [self for _ in range(n if isinstance(n, int) else len(n))]

    def __getattr__(self, k):
        if k.startswith("__"):
            raise AttributeError(k)
        if k in ("expander", "form", "spinner"):
            return lambda *a, **kw: self.box(k)
        if k in ("selectbox", "radio"):
            return lambda label, options, index=0, **kw: self.put(k, label) or self.picks.get(kw.get("key"), list(options)[index])
        if k in ("checkbox", "number_input"):
            return lambda label, *a, **kw: self.put(k, label) or (kw.get("value") if "value" in kw else a[0] if a else False)
        if k in ("button", "form_submit_button", "download_button"):
            return lambda label, *a, **kw: self.put(k, label) and False
        if k == "text_input":
            return lambda *a, **kw: ""
        if k == "empty":
            return lambda: self
        return lambda *a, **kw: self.put(k, *a)

    def of(self, tab, kind):
        return [a for w, k, a in self.drawn if tab in w and k == kind]


@pytest.fixture
def paper(tmp_path, monkeypatch):
    """Three replay days saved as if they were paper-test days."""
    for x in ("LEDGER", "SESSIONS"):
        monkeypatch.setattr(cf, x, str(tmp_path / x))
    t = cf.read(cf.REPLAY)
    for d in ("2026-12-22", "2026-12-23", "2026-12-24"):
        cf.save(t[t.date == d].to_dict("records"), dict(date=d, options=1, signals=1, market_pct=0, rule_id=cf.RULE_ID), cf.LEDGER, cf.SESSIONS)


def app(monkeypatch, picks=None):
    import engine as en
    st = Fake(picks)
    monkeypatch.setitem(sys.modules, "streamlit", st)
    for m in ("ce_fade_view", "portfolio_view", "trade_review", "atm_charts"):
        sys.modules.pop(m, None)
    monkeypatch.setattr(en, "market_not_open", lambda now: True)
    try:
        runpy.run_path(os.path.join(HERE, "app.py"))
    except Stop:
        pass
    for m in ("ce_fade_view", "portfolio_view", "trade_review", "atm_charts"):
        sys.modules.pop(m, None)
    return st


TAB = "CE SPIKE FADES - BUY PE"


def test_tabs(monkeypatch):
    st = app(monkeypatch)
    names = st.tab_sets[0][1]
    assert names == ["ATM screen", "Pattern A signals", TAB, "Trade Review", "P&L", "Portfolios", "Approaching", "Paper log"]
    assert not any("100%+" in n or "pullback" in n.lower() for _, x in st.tab_sets for n in x)
    for n in names:                                    # every tab still draws something
        assert any(n in w for w, *_ in st.drawn), n


def test_old_data_still_there(monkeypatch):
    import engine as en
    log = pd.read_csv(os.path.join(HERE, "paper_trades.csv"))
    assert {"CE", "PE"} <= set(log.side) and len(app(monkeypatch).of("Paper log", "dataframe")[0][0]) > 100
    assert "def table(rows, side, wanted)" in open(os.path.join(HERE, "app.py"), encoding="utf-8").read()


def test_pullback_is_only_hidden():
    import engine as en
    src = open(os.path.join(HERE, "app.py"), encoding="utf-8").read()
    assert "def pull_view(rows)" in src and callable(en.ema_pullback) and os.path.exists(os.path.join(HERE, "pullback_test.py"))
    t = en.trades(en.read_log())
    t = t[t.date.astype(str) <= "2026-12-24"]
    done = t[t.pull_status.isin(["STOP", "EMA5 EXIT", "DAY EXIT"])]
    assert len(done) == 195 and round(done.pull_pnl.sum()) == -69607


def test_before_the_first_session(monkeypatch, tmp_path):
    for x in ("LEDGER", "SESSIONS"):
        monkeypatch.setattr(cf, x, str(tmp_path / x))
    st = app(monkeypatch)
    m = dict(st.of(TAB, "metric"))
    assert m["Paper test"] == "Active" and m["Session"] == "0 of 40" and m["Sessions left"] == 40 and m["Rule ID"] == "a577ee88b630" and m["Last update"] == "None yet"
    assert m["View A capital"] == m["View B capital"] == "₹750,000" and "No finished session" in st.of(TAB, "info")[0][0] and not st.of(TAB, "error")


def test_views_are_kept_apart(monkeypatch, paper):
    st = app(monkeypatch, {"cf_show_standalone": "Everything", "cf_show_managed": "Everything"})
    t = cf.read(cf.LEDGER)
    assert dict(st.of(TAB, "metric"))["Session"] == "3 of 40" and not st.of(TAB, "error")
    for tab, key, letter, n in (("View A: every signal", "standalone", "View A", 33), ("View B: skips Pattern A conflicts", "managed", "View B", 12)):
        m, x = dict(st.of(tab, "metric")), cf.traded(t, key)
        assert m["Total trades"] == n == len(x) == m["Winning trades"] + m["Losing trades"]
        assert m["Total net P&L"] == f"{'-' if x.net_pnl.sum() < 0 else ''}₹{abs(x.net_pnl.sum()):,.0f}"
        assert {"Drawdown, finished trades", "Drawdown with open losses", "Most capital used", "Open positions", "Win rate", "Profit factor"} <= set(m)
        tables = [getattr(a[0], "data", a[0]) for a in st.of(tab, "dataframe")]
        h = next(d for d in tables if "Status" in d)
        assert set(h.View) == {letter} and (h.Status == "CLOSED").sum() == n and len(h) == len(t) and set(h["Signal ID"]) == set(t.signal_id)
        r = t[t.signal_id == h.iloc[0]["Signal ID"]].iloc[0]
        import engine as en
        assert h.iloc[0]["PE chart"] == en.tv_link(r.symbol, pd.Timestamp(r.expiry).date(), "PE", r.strike) and h.iloc[0]["CE chart"] != h.iloc[0]["PE chart"]
        assert h["PE chart"].str.startswith("https://").all()
        assert h[h.Status != "CLOSED"]["Net P&L ₹ (1 lot)"].isna().all()
        assert abs(h["Net P&L ₹ (1 lot)"].sum() - x.net_pnl.sum()) < .01
        groups = [g for d in tables if "Group" in d for g in d.Group]
        assert any(g.startswith("Early session") for g in groups) and any(g.startswith("True 30-minute") for g in groups) and "Expiry day" in groups
        day = next(d for d in tables if "Rejected" in d)
        assert day.Bought.sum() == n and day.Signals.sum() == len(t) and day.Skipped.sum() == len(t) - n and day.Rejected.sum() == 0


def test_rejected_trades_are_shown_and_not_counted(monkeypatch, paper):
    conf = dict(cf.config(), virtual_capital={"standalone": 60000, "managed": 750000})
    monkeypatch.setattr(cf, "config", lambda: conf)
    st = app(monkeypatch, {"cf_show_standalone": "Skipped and rejected"})
    day = next(d for d in (getattr(a[0], "data", a[0]) for a in st.of("View A: every signal", "dataframe")) if "Rejected" in d)
    assert day.Rejected.sum() > 0 and dict(st.of("View A: every signal", "metric"))["Total trades"] == 33 - day.Rejected.sum()
    assert dict(st.of("View B: skips Pattern A conflicts", "metric"))["Total trades"] == 12


def test_a_fault_stays_inside_the_tab(monkeypatch):
    monkeypatch.setattr(cf, "config", lambda: (_ for _ in ()).throw(ValueError("broken")))
    st = app(monkeypatch)
    assert "broken" in st.of(TAB, "error")[0][0] and st.of("Portfolios", "metric")
