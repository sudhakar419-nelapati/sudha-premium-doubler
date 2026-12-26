import json, os, sys
from datetime import datetime, timedelta
from unittest.mock import MagicMock
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np, pandas as pd, pytest
import ce_fade as cf
DAY, PRE = "2026-12-28", "2026-12-24"


def make(folder, ce=(40, 41, 42, 55, 50), pe=(30, 30, 30, 24, 22), vol=20000, stock=(1000, 1000, 1000, 1012, 1010), after=None, drop=()):
    """One stock, strike 1000. Candle 9:30 is the CE peak, 9:35 the fall."""
    rows, st = [], []
    slots = [datetime(2026, 12, 28, 9, 15) + timedelta(minutes=5 * i) for i in range(75)]
    for sid, side, px, pc in (("1", "CE", ce, 40), ("2", "PE", pe, 30)):
        rows.append(dict(t=datetime(2026, 12, 24, 15, 25), open=pc, high=pc, low=pc, close=pc, volume=1000, oi=1, sid=sid, symbol="AAA", side=side, strike=1000.0, lot=100.0))
        px = list(px) + [after if after and side == "PE" else px[-1]] * (75 - len(px))
        rows += [dict(t=t, open=p, high=p + .3, low=p - .3, close=p, volume=0 if side == "PE" and i in drop else vol, oi=1, sid=sid, symbol="AAA", side=side, strike=1000.0, lot=100.0)
                 for i, (t, p) in enumerate(zip(slots, px))]
    pd.DataFrame(rows).to_csv(folder / f"{DAY}_atm.csv.gz", index=False)
    sp = list(stock) + [stock[-1]] * (75 - len(stock))
    pd.DataFrame([dict(kind="stock", symbol="AAA", time=t.strftime("%H:%M"), open=p, close=p) for t, p in zip(slots, sp)] +
                 [dict(kind="future", symbol="AAA", expiry=e, time="09:15", open=1, close=1) for e in ("2027-01-25", "2026-12-29")]).to_csv(folder / f"{DAY}_raw.csv.gz", index=False)
    return pd.DataFrame(dict(symbol=["AAA"], time=["15:25"], close=[1000.0]))


def go(folder, rivals=(), **k):
    prev = make(folder, **k)
    return cf.day_signals(DAY, str(folder), prev_stocks=prev, rivals=list(rivals))


def test_rule_is_frozen():
    assert cf.RULE_ID == cf.FROZEN_ID == cf.config()["rule_id"] == "a577ee88b630"
    assert cf.RULES["ce_rise"] == .25 and cf.RULES["ce_fall"] == .05 and cf.RULES["iv_below"] == .03 and cf.RULES["hold"] == 6


def test_approved_settings():
    c = cf.config()
    assert c["enabled"] is True and c["start_date"] == "2026-12-28" and c["sessions"] == 40
    assert c["virtual_capital"] == {"standalone": 750000, "managed": 750000} and c["sizing"] == "one lot" and cf.RULES["cost_pct"] == 2


def test_switch_off_works(on):
    assert "OFF" in cf.update(DAY, dict(on[0], enabled=False)) and not os.path.exists(cf.LEDGER) and not os.path.exists(cf.SESSIONS)


def test_trade_numbers(tmp_path):
    (r,), f = go(tmp_path, after=26)
    assert (r["signal_time"], r["entry_time"], r["exit_time"], r["expiry"]) == ("09:35", "09:40", "10:10", "2026-12-29")
    assert r["entry"] == 26 and r["exit"] == 26 and r["net_pct"] == -2 and r["costs"] == 52 and r["net_pnl"] == -52
    assert r["ce_before"] == 40 and r["ce_spike"] == 55 and r["ce_rise_pct"] == 37.5 and r["ce_after"] == 50 and r["ce_fall_pct"] == pytest.approx(-9.09)
    assert r["rise_base"] == "yesterday's close" and r["iv_dev_pct"] < -3 and r["standalone"] == r["managed"] == "TRADED"


def test_limits(tmp_path):
    assert go(tmp_path, ce=(40, 41, 42, 49.9, 45))[0] == []       # up under 25%
    assert go(tmp_path, ce=(40, 41, 42, 55, 52.5))[0] == []       # fell under 5%
    assert go(tmp_path, pe=(30, 30, 30, 30, 30), stock=(1000,) * 5)[0] == []   # volatility not lower
    assert go(tmp_path, ce=(40, 55, 50, 50, 50))[0] == []         # fell before 9:30


def test_missing_data_is_skipped_with_a_reason(tmp_path):
    (r,), _ = go(tmp_path, pe=(.5, .5, .5, 24, 22), stock=(900, 900, 900, 900, 900))
    assert r["standalone"] == "SKIPPED" and "volatility" in r["skip_reason"] and r["pe_iv"] is None and r["entry"] is None
    (r,), _ = go(tmp_path, drop=(5, 6, 7))
    assert r["skip_reason"] == "PE did not trade in the next 3 candles" and r["net_pnl"] is None
    (r,), _ = go(tmp_path, vol=100)
    assert r["skip_reason"] == "under 100 PE contracts traded" and r["managed"] == "SKIPPED"


def test_pattern_a_and_b(tmp_path):
    A = dict(portfolio_id="P2", security_id="2", trade_id="A-1", signal_time="09:30", entry_time="09:35", exit_time="10:20")
    B = dict(portfolio_id="P3", security_id="2", trade_id="B-1", signal_time="09:50", exit_time="15:10")
    (r,), _ = go(tmp_path, [A, B])
    assert (r["standalone"], r["managed"], r["pattern_a_conflict"], r["pattern_b_overlap"]) == ("TRADED", "SKIPPED", "Yes", "Yes")
    (r,), _ = go(tmp_path, [dict(A, signal_time="09:40", entry_time="09:45")])   # Pattern A comes later: no conflict
    assert r["managed"] == "TRADED" and r["pattern_a_conflict"] == "No" and r["pattern_a_trade"] == "A-1"


def test_future_candles_change_nothing(tmp_path):
    (a,), _ = go(tmp_path, after=26)
    (b,), _ = go(tmp_path, after=60)
    same = [c for c in cf.COLS if c.startswith(("signal", "ce_", "pe_", "iv", "rise", "stock_"))]
    assert {c: a[c] for c in same} == {c: b[c] for c in same}


def test_volatility_is_real():
    from math import erf, exp, log, sqrt
    n = lambda x: .5 * (1 + erf(x / sqrt(2)))
    s, k, t, v = 1000, 1010, 5 / 365, .37
    d = (log(s / k) + (.065 + v * v / 2) * t) / (v * sqrt(t))
    p = k * exp(-.065 * t) * n(v * sqrt(t) - d) - s * n(-d)
    assert float(cf.put_iv(p, s, k, t)) == pytest.approx(v, abs=1e-4)
    assert np.isnan(cf.put_iv(5, 900, 1000, t))                   # below its exercise value: no volatility exists


@pytest.fixture
def on(tmp_path, monkeypatch):
    for x in ("LEDGER", "SESSIONS", "REPORTS"):
        monkeypatch.setattr(cf, x, str(tmp_path / x))
    monkeypatch.setattr(cf.save, "__defaults__", (cf.LEDGER, cf.SESSIONS))
    monkeypatch.setattr(cf, "day_signals", lambda d, f: ([dict.fromkeys(cf.COLS) | dict(signal_id="CF-" + d, date=d, standalone="TRADED", managed="TRADED", lot=1, entry=10., exit=price[0],
                        entry_time="09:40", exit_time="10:10", net_pct=1., gross_pct=3., net_pnl=.1, gross_pnl=.3, costs=.2, pattern_a_conflict="No", pattern_b_overlap="No", rise_base="30 min earlier")],
                        dict(date=d, options=1, signals=1, market_pct=.1, rule_id=cf.RULE_ID)))
    monkeypatch.setattr(cf, "open_drawdown", lambda t: 0.0)
    price = [10.3]
    return dict(cf.config(), enabled=True, start_date=DAY, sessions=2), price


def test_saved_days_never_change_and_stop_at_the_end(on):
    conf, price = on
    assert "before the start" in cf.update("2026-12-24", conf)
    assert "Session 1 of 2" in cf.update(DAY, conf)
    before = open(cf.LEDGER).read(), open(cf.SESSIONS).read(), open(os.path.join(cf.REPORTS, DAY + ".md")).read()
    price[0] = 99
    assert "0 new" in cf.update(DAY, conf) and "1 would differ" in cf.update(DAY, conf)
    assert before == (open(cf.LEDGER).read(), open(cf.SESSIONS).read(), open(os.path.join(cf.REPORTS, DAY + ".md")).read())
    assert "Session 2 of 2" in cf.update("2026-12-29", conf)
    assert "evidence, not proof" in open(os.path.join(cf.REPORTS, "2026-12-29.md")).read()
    assert "complete" in cf.update("2026-12-30", conf)


def test_changed_rule_is_refused(on, monkeypatch):
    monkeypatch.setattr(cf, "RULE_ID", "other")
    assert "NOT ADDED" in cf.update(DAY, on[0]) and not os.path.exists(cf.LEDGER)


def test_replay_matches_research():
    t = cf.read(cf.REPLAY)
    for view, n, avg in (("standalone", 73, 3.50), ("managed", 43, 7.80)):
        s = cf.stats(cf.traded(t, view))
        assert s["trades"] == n and s["avg"] == pytest.approx(avg, abs=.005)
        assert abs(cf.account(cf.traded(t, view), 750000)["cash"] - 750000 - s["net"]) < .01
    x = cf.traded(t, "standalone")
    assert ((x.gross_pnl - x.costs - x.net_pnl).abs() < .02).all() and set(t["mode"]) == {"REPLAY"}


def test_no_orders_or_requests():
    for f in ("ce_fade.py", "ce_fade_view.py", "patterns.py"):
        s = open(os.path.join(cf.HERE, f), encoding="utf-8").read()
        assert not any(w in s for w in ("requests", "/orders", "credentials", "urlopen", "Dhan("))


def test_conflict_edges():
    a = dict(entry_time="09:40", exit_time="10:25")
    assert [cf.conflict(b, a) for b in ("09:35", "09:40", "09:45", "10:20", "10:25", "10:30")] == ["No", "Yes", "Yes", "Yes", "Yes", "No"]


def test_conflict_uses_the_real_buy_candle(tmp_path):
    A = dict(portfolio_id="P2", security_id="2", trade_id="A-1", signal_time="09:20", entry_time="09:25", exit_time="09:40")
    (r,), _ = go(tmp_path, [A], drop=(5,))        # nobody trades at 9:40, so the buy is at 9:45, after Pattern A sold
    assert r["entry_time"] == "09:45" and r["pattern_a_conflict"] == "No" and r["managed"] == "TRADED"
    (r,), _ = go(tmp_path, [A])                   # bought in the candle Pattern A sells in
    assert r["entry_time"] == "09:40" and r["managed"] == "SKIPPED"


def facts(d): return dict(date=d, options=1, signals=1, market_pct=.1, rule_id=cf.RULE_ID)


def test_rerun_after_a_half_finished_run(tmp_path):
    t = cf.read(cf.REPLAY)
    rows = t[t.date == "2026-12-23"].to_dict("records")
    L, S = str(tmp_path / "l.csv"), str(tmp_path / "s.csv")
    assert cf.save(rows, facts("2026-12-23"), L, S) == (len(rows), [])
    os.remove(S)                                  # stopped after the signals, before the day was marked
    assert cf.save(rows, facts("2026-12-23"), L, S)[0] == 0 and not cf.read(L).signal_id.duplicated().any()
    before = open(L).read()
    for col, val in (("pe_iv", 99), ("skip_reason", "x"), ("entry", 1.0), ("stock_price", None)):
        new = [dict(r) for r in rows]
        new[0][col] = val
        assert cf.save(new, facts("2026-12-23"), L, S) == (0, [rows[0]["signal_id"]]), col
    assert cf.save(rows[1:], facts("2026-12-23"), L, S) == (0, [rows[0]["signal_id"]])
    assert open(L).read() == before


def book(*rows):
    return pd.DataFrame([dict(signal_id=str(i), date=d, standalone="TRADED", managed=m, entry_time=b, exit_time=x, entry=e, exit=q, lot=100, costs=e * 2, gross_pnl=(q - e) * 100,
                              net_pnl=(q - e) * 100 - e * 2, net_pct=(q / e - 1) * 100 - 2, gross_pct=(q / e - 1) * 100) for i, (d, b, x, e, q, m) in enumerate(rows)])


def test_cash_overlap_and_not_enough_money():
    t = book(("d1", "09:40", "10:10", 10, 12, "TRADED"), ("d1", "09:45", "10:15", 10, 9, "SKIPPED"), ("d1", "10:10", "10:40", 10, 10, "TRADED"))
    a = cf.account(cf.traded(t, "standalone"), 2100)       # each needs 1,020: two fit, the third is asked for before the first is sold
    assert a["short"] == ["2"] and a["peak"] == 2000 and a["used"] == 0 and a["cash"] == 2100 + 180 - 120
    assert len(cf.held(t, "standalone", 2100)) == 2 and len(cf.held(t, "standalone", 5000)) == 3
    b = cf.account(cf.traded(t, "managed"), 2100)          # the other view's trades and cash play no part
    assert b["short"] == [] and b["cash"] == 2100 + 180 - 20


def test_drawdown():
    t = book(("d1", "09:40", "10:10", 10, 12, "TRADED"), ("d1", "09:40", "10:15", 10, 7, "TRADED"), ("d1", "09:45", "10:15", 10, 11, "TRADED"), ("d2", "09:40", "10:10", 10, 9, "TRADED"))
    assert cf.drawdown(t) == 240 + 120                      # +180, then -320 and +80 together, then -120
    assert cf.drawdown(t.iloc[::-1]) == 360 and cf.drawdown(t.iloc[:1]) == 0 and cf.drawdown(t.iloc[1:2]) == 320


def test_stops_after_40_sessions(on):
    conf = dict(on[0], sessions=40)
    days = [str(d.date()) for d in pd.bdate_range(DAY, periods=42)]
    out = [cf.update(d, conf) for d in days]
    assert "Session 40 of 40" in out[39] and "complete" in out[40] and "complete" in out[41]
    s = cf.read(cf.SESSIONS, cf.DAYS)
    p = cf.progress(conf, s)
    assert len(s) == 40 and len(cf.read(cf.LEDGER)) == 40 and (p["active"], p["state"], p["left"]) == (False, "Complete", 0) and p["updated"]
    assert "0 new" in cf.update(days[0], conf) and len(cf.read(cf.LEDGER)) == 40


def test_open_losses():
    t = cf.read(cf.REPLAY)
    for v, done, live in (("standalone", 10470, 11768), ("managed", 3481, 6216)):   # both checked by separate code in the audit
        x = cf.held(t, v, 750000)
        assert round(cf.drawdown(x)) == done and round(cf.open_drawdown(x)) == live
