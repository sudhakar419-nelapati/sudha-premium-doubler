import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pandas as pd
import engine as en, daily_log as dl
from test_engine import *
from test_engine import Fake

class F2(Fake):
    def candles(s, sid, seg, ins, a, b, interval="5"):
        if seg == "NSE_EQ" and getattr(s, "fail", False): raise en.DhanError("down")
        if seg == "NSE_EQ":
            return frame(bars(date(2026,12,18),"09:15",[15400]*75,vol=100), bars(Y,"09:15",[15500]*75,vol=300), bars(D,"09:15",day_path([15190,14900,14000]),vol=400))
        df = super().candles(sid, seg, ins, a, b, interval)
        if ins == "OPTSTK" and interval == "5": df["oi"] = [1000]*23+[1200]*(len(df)-23)
        return df

def run(tmp_path, fail=False):
    f = F2(False); f.fail = fail
    s = en.Scanner(f, lambda: en.parse_master(MASTER), lambda: EOD, NONE); res = s.scan()
    n, prob = dl.save_day(s, res, str(tmp_path))
    return n, prob, pd.read_csv(tmp_path/"2026-12-22_signals.csv")

def test_values(tmp_path):
    n, prob, t = run(tmp_path); r = t.iloc[0]
    assert n == 1 and not prob and r.cross_time == "09:20" and r.before_days_to_expiry == 7
    # only the 09:15 candle is known: not the 14900 or 14000 that follow
    assert r.before_stock_price == 15190 and r.before_stock_move_pct == -2.0
    assert r.before_stock_vol_ratio == 2.0                       # 400 vs avg(100,300)
    assert r.before_otm_pct == round(-(14900/15190-1)*100, 2)    # put below price = OTM, positive
    assert r.before_option_lots == 100 and r.before_oi_change_pct == 20.0
    assert r.sig_lots == 100 and r.after_max_1510 == round((300/179.5-1)*100, 2)
    assert r.after_mins_to_peak == 4 and r.after_worst_before_peak == 0
    c = pd.read_csv(tmp_path/"2026-12-22_candles.csv"); assert len(c) == 304 and set(c.symbol) == {"APARINDS"}

def test_missing_stock_data_is_blank(tmp_path):
    n, prob, t = run(tmp_path, True)
    assert n == 1 and prob and pd.isna(t.before_stock_price[0]) and t.pnl[0] > 0

def test_no_signals(tmp_path):
    s = en.Scanner(F2(False), lambda: en.parse_master(MASTER), lambda: EOD, NONE); res = s.scan(); res["rows"] = []
    assert dl.save_day(s, res, str(tmp_path))[0] == 0 and len(pd.read_csv(tmp_path/"2026-12-22_signals.csv")) == 0

def test_signal_in_first_candle():
    five = frame(bars(Y,"13:35",[10]*23), bars(D,"09:15",day_path([25,20])))
    r = en.evaluate(five, D, Y, 50, EOD); one = frame(bars(D,"09:15",[25]*70)); en.paper_trade(r, one, five, D, EOD)
    r.update(expiry="2026-12-29", strike=100.0, side="CE", primary="Yes")
    st = frame(bars(Y,"15:25",[100]), bars(D,"09:15",day_path([104])))
    f = dl.features(r, five, one, st, st, dict(session=D, prev=Y, rows=[r]))
    assert f["before_stock_gap_pct"] == 4.0 and "before_option_lots" not in f and f["before_other_signals"] == 0

def test_empty_dhan_reply_does_not_crash():
    e = en.to_frame({}); assert en.evaluate(e, D, Y, 50, EOD) is None and dl.underlying(e, D, Y, EOD) == {}

def test_raw_and_market(tmp_path):
    s = en.Scanner(F2(False), lambda: en.parse_master(MASTER), lambda: EOD, NONE); s.scan(); n0 = []
    real = s.dhan.candles; s.dhan.candles = lambda *a, **k: (n0.append(a[2]), real(*a, **k))[1]
    n, bad = dl.save_raw(s.dhan, s.master, dl.scanned_options(s), D, str(tmp_path), lambda m: None)
    assert (n, bad) == (5, []) and sorted(n0) == ["EQUITY","FUTSTK","FUTSTK"]        # options reuse the scan's candles
    r = pd.read_csv(tmp_path/"2026-12-22_raw.csv.gz"); assert list(r.columns) == dl.RAW
    assert r.kind.value_counts().to_dict() == {"option": 150, "future": 150, "stock": 75}
    o = r[(r.security_id == 102)]; assert o.time.iloc[0] == "09:15" and (o.oi == 1200).all() and (o.volume == 5000).all()  # from 9:15, before the signal
    assert dl.save_market(s.market, D, str(tmp_path)) == 2
    m = pd.read_csv(tmp_path/"2026-12-22_market.csv.gz"); assert set(m.security_id) == {101,102} and (m.volume == 90000).all()
def test_raw_survives_failures(tmp_path):
    f = F2(False); f.fail = True
    n, bad = dl.save_raw(f, en.parse_master(MASTER), [], D, str(tmp_path), lambda m: None); assert n == 2 and len(bad) == 1
