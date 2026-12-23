import sys, os
from datetime import datetime, date, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import pandas as pd, pytest
import engine as en

Y, D = date(2026, 12, 21), date(2026, 12, 22)
def bars(day, start, closes, vol=5000, spike=None):
    t0 = datetime.combine(day, datetime.strptime(start, "%H:%M").time()); out=[]; p=closes[0]
    for i, c in enumerate(closes):
        out.append((t0+timedelta(minutes=5*i), p, max(p,c), min(p,c), c, vol)); p=c
    return out
def frame(*b): return pd.DataFrame(sum(b, []), columns=["t","open","high","low","close","volume"])
EOD = datetime(2026,12,22,16,0)
def day_path(first): return first + [first[-1]]*(75-len(first))

Y0 = lambda c=10: bars(Y,"15:25",[c])
def ev(first, base=10, **k):
    return en.evaluate(frame(Y0(base), bars(D,"09:15",day_path(first),**k)), D, Y, 50, EOD)
def test_signal():
    r = ev([116,108,93,120,158,236,280,320], base=89.75)
    assert r["base"]==89.75 and f"{r['cross_time']:%H:%M}"=="09:40" and r["tradable"]=="Yes"
HIST = bars(Y,"13:35",[90]*22)          # 22 earlier candles at 90, so EMA21 = 90
def m1(prices, start="09:35"):
    """1-minute candles from (open, close) pairs."""
    t0 = datetime.strptime("2026-12-22 "+start, "%Y-%m-%d %H:%M")
    return pd.DataFrame([(t0+timedelta(minutes=i),o,max(o,c),min(o,c),c,500) for i,(o,c) in enumerate(prices)],columns=["t","open","high","low","close","volume"])
def to5(m, hist=HIST):
    g = m.groupby(m.t.dt.floor("5min"))
    return pd.concat([frame(hist), pd.DataFrame(dict(open=g.open.first(),high=g.high.max(),low=g.low.min(),close=g.close.last(),volume=g.volume.sum())).reset_index()])
def tr(prices, now=EOD, base=100, hist=HIST):
    """A signal in the 9:35 candle, traded on the given 1-minute prices."""
    r = ev([120,250], base=base); r["cross_time"] = datetime(2026,12,22,9,35); m = m1(prices)
    m = m[m.t + timedelta(minutes=1) <= now]
    en.paper_trade(r, m, to5(m, hist), D, now); return r
flat = lambda p, n: [(p,p)]*n
UP = [(190,205)] + flat(205,4)          # bought at 200 in the first minute

def test_no_target_profit_runs():
    r = tr(UP + [(205,310)] + flat(310,9) + flat(500,325))          # +50% passed at once, still held
    assert (r["entry"], r["status"], r["exit"], r["pnl"]) == (200,"DAY EXIT",500,14800) and r["best"] == 150.0
def test_best_is_only_while_held():
    r = tr(UP + flat(300,5) + flat(60,5) + flat(900,325))           # stopped, then runs without us
    assert r["status"] == "STOP" and r["exit"] == 900 and r["best"] == 350.0    # sold at that minute's open
    r = tr(UP + flat(300,5) + flat(60,5) + [(70,70)] + flat(900,324)); assert (r["exit"], r["best"]) == (70, 50.0)
def test_no_ten_percent_stop():
    r = tr(UP + flat(150,340)); assert r["status"] == "DAY EXIT" and r["exit"] == 150   # -25% but above EMA21
def test_ema_stop_sells_at_next_open():
    r = tr(UP + [(205,60)] + flat(60,4) + [(55,58)] + flat(58,330))
    assert (r["status"], r["exit"], r["pnl"]) == ("STOP", 55, round(-145*50-200)) and f"{r['exit_time']:%H:%M}" == "09:45"
    assert r["ema_gap"] == -55.0
def test_dip_below_ema_inside_a_candle_is_ignored():
    r = tr(UP + [(205,60),(60,205)] + flat(205,335)); assert r["status"] == "DAY EXIT"
def test_ema_stop_trails_up():
    up = [p for i in range(20) for p in flat(205+4*i,5)]            # climbs to 281, target is 300
    r = tr(up + flat(190,340)); assert r["status"] == "STOP" and r["exit"] == 190 and r["stop"] > 190 > 90
def test_stop_not_known_before_candle_closes():
    r = tr(UP + [(205,60)] + flat(60,2), now=datetime(2026,12,22,9,43)); assert r["status"] == "OPEN" and r["exit"] == 60
def test_gap_open_entry():
    r = tr(flat(230,340)); assert r["entry"] == 230
def test_day_exit_time_and_after_1510_ignored():
    r = tr(UP + flat(205,335) + [(205,900)]*5); assert r["status"] == "DAY EXIT" and f"{r['exit_time']:%H:%M}" == "15:14"
def test_too_little_history_is_not_traded():
    r = tr(UP + flat(205,20), hist=bars(Y,"15:00",[90]*5))
    assert r["status"] == "NO EMA" and r["pnl"] is None and r["tradable"] == "No" and "EMA21" in r["why_not"]
def test_ema_matches_textbook_formula():
    c = [90.0]*22 + [210,220,150]; e = c[0]
    for x in c[1:]: e += (x-e)*2/22
    assert abs(pd.Series(c).ewm(span=21, adjust=False).mean().iloc[-1]-e) < 1e-9
def test_delayed_buys_at_minute_five():
    r = tr(UP + flat(240,335)); assert r["pnl_delayed"] == -round(240*50*.02)
def test_candle_low_stop():
    low = [(190,205),(205,180)] + flat(180,3)                       # signal candle low 180
    r = tr(low + [(185,179)] + flat(179,334)); assert (r["candle_stop"], r["candle_status"], r["candle_exit"]) == (180,"STOP",180)
    assert r["status"] == "DAY EXIT"                                # EMA21 is far lower, so still held
    r = tr(low + [(175,175)] + flat(175,334)); assert r["candle_exit"] == 175   # gapped through
def test_no_1m_cross(): assert tr(flat(120,20))["status"] == "NO DATA"
def test_rejects():
    assert ev([12,30],base=1) is None and ev([12,30],base=20) is None
    assert en.evaluate(frame(bars(D,"09:15",[12,30])), D, Y, 50, EOD) is None
    assert "thin" in ev([21,22],vol=100)["why_not"]
    r = en.evaluate(frame(Y0(), bars(D,"14:35",[21,22])), D, Y, 50, EOD)
    assert r["status"]=="TOO LATE" and r["pnl"] is None and r["tradable"]=="No"

NONE = lambda session: pd.DataFrame(columns=["sid","symbol","expiry","strike","side","lot"])
MASTER = """EXCH_ID,SEGMENT,SECURITY_ID,INSTRUMENT,UNDERLYING_SYMBOL,SERIES,LOT_SIZE,SM_EXPIRY_DATE,STRIKE_PRICE,OPTION_TYPE
NSE,E,1,EQUITY,APARINDS,EQ,1,,,
NSE,D,101,OPTSTK,APARINDS,,50,2026-12-29,15000,PE
NSE,D,102,OPTSTK,APARINDS,,50,2026-12-29,14900,PE
NSE,D,103,OPTSTK,APARINDS,,50,2027-01-25,15000,PE
NSE,D,104,OPTSTK,APARINDS,,50,2026-12-29,25000,PE
NSE,D,201,FUTSTK,APARINDS,,50,2026-12-29,,
NSE,D,202,FUTSTK,APARINDS,,50,2027-01-25,,
BSE,D,105,OPTSTK,APARINDS,,50,2026-12-29,15000,PE
"""
class Fake:
    def __init__(s, flipped): s.flipped, s.asked = flipped, []
    def quotes(s, seg, ids):
        s.asked.append((seg, list(ids)))
        if seg=="NSE_EQ": return {"1":{"last_price":15000,"ohlc":{"close":15500}}}
        c = 320 if s.flipped else 89.75
        return {str(i):{"last_price":320,"volume":90000,"net_change":320-c,"ohlc":{"open":89.75,"high":320,"low":89.75,"close":c},
            "depth":{"buy":[{"price":318}],"sell":[{"price":320}]}} for i in ids}
    def candles(s, sid, seg, ins, a, b, interval="5"):
        if interval=="1":
            assert sid=="102"      # only the traded contract is fetched
            t0=datetime(2026,12,22,9,20); p=[170,182,190,230,280]+[300]*300
            return pd.DataFrame([(t0+timedelta(minutes=i),q,p[i+1],q,p[i+1],900) for i,q in enumerate(p[:-1])],columns=["t","open","high","low","close","volume"])
        if ins=="FUTSTK":
            f = frame(bars(Y,"15:25",[15500]), bars(D,"09:15",day_path([15200,14900,14000])))
            # near month sheds 200, next month gains 500: total OI is UP
            f["oi"] = [1000]+[800]*(len(f)-1) if sid=="201" else [100]+[600]*(len(f)-1)
            return f
        d = [158,236,320] if sid=="102" else [100,120,158,236,320]
        return frame(bars(Y,"13:35",[89.75]*23), bars(D,"09:15",day_path(d)))
@pytest.mark.parametrize("now,flipped",[(datetime(2026,12,22,15,26),False),(EOD,False)])
def test_scan_and_log(tmp_path, now, flipped):
    f = Fake(flipped)
    s = en.Scanner(f, lambda: en.parse_master(MASTER), lambda: now, NONE)
    res = s.scan()
    assert f.asked[1][1] == ["101","102"] and res["session"]==D and res["prev"]==Y
    assert len(res["rows"])==2
    prim=[r for r in res["rows"] if r["primary"]=="Yes"]
    assert [r["security_id"] for r in prim]==["102"]
    assert "NSE:APARINDS261229P15000&" in "".join(r["chart"] for r in res["rows"])
    assert prim[0]["status"]=="DAY EXIT"
    p = str(tmp_path/"l.csv"); en.save_log(res["rows"],p); en.save_log(res["rows"],p)
    log = en.read_log(p); assert len(log)==2
    t = en.trades(log); one = prim[0]["pnl"]
    assert en.totals(t)=={"trades":1,"pnl":one,"win":100.0}
    g = en.by_group(t,["symbol"]); assert list(g["P&L"])==[one] and list(g["Stop hit"])==[0] and list(g["P&L candle SL"])==[prim[0]["pnl_candle"]]
def test_timestamp_ist():
    ts = int(datetime(2026,12,22,9,15,tzinfo=en.IST).timestamp())
    df = en.to_frame(dict(timestamp=[ts],open=[1],high=[1],low=[1],close=[1],volume=[1]))
    assert df.t[0]==pd.Timestamp("2026-12-22 09:15")

def test_token_info():
    import base64, json
    p=lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")
    exp=int(datetime(2026,12,23,23,0,tzinfo=en.IST).timestamp())
    assert en.token_info("h."+p({"dhanClientId":"123","exp":exp})+".s")==("123",datetime(2026,12,23,23,0))
    for bad in ("", "abc", "a.b.c", "a.!!.c", "a."+p([1])+".c", "a."+p({})+".c"): assert en.token_info(bad)==(None,None)

NIGHT = datetime(2026,12,23,0,4)
def test_overnight_rollover(tmp_path, monkeypatch):
    p = str(tmp_path/"l.csv"); monkeypatch.setattr(en.read_log, "__defaults__", (p,))
    mk = lambda flip, now: en.Scanner(Fake(flip), lambda: en.parse_master(MASTER), lambda: now)
    with pytest.raises(en.DhanError, match="none were saved"): mk(True, NIGHT).scan()
    day = mk(False, EOD).scan(); en.save_log(day["rows"], p)
    night = mk(True, NIGHT).scan()
    assert night["saved_only"] and not day["saved_only"] and night["dropped"] == 0
    key = lambda res: sorted((r["security_id"], r["primary"], r["status"], r["pnl"], r["gain"]) for r in res["rows"])
    assert key(night) == key(day) and len(key(day)) == 2

def test_after_hours_noise_does_not_crowd_out(monkeypatch):
    """300 busy options with wide ranges but no doubling must not hide the real one."""
    rows = "".join(f"NSE,D,{1000+i},OPTSTK,APARINDS,,50,2026-12-29,{14000+i},CE\n" for i in range(300))
    class Noisy(Fake):
        def quotes(s, seg, ids):
            q = super().quotes(seg, ids)
            for k in q:
                if int(k) >= 1000: q[k] = {"last_price":50,"volume":10**8,"net_change":-50,"ohlc":{"high":100,"low":45,"close":100}}
            return q
    res = en.Scanner(Noisy(False), lambda: en.parse_master(MASTER+rows), lambda: EOD, NONE).scan()
    assert res["dropped"] == 0 and {r["security_id"] for r in res["rows"]} == {"101","102"}

def test_new_doubler_appears_within_same_candle():
    class Live(Fake):
        high, calls = 160, 0
        def quotes(s, seg, ids):
            q = super().quotes(seg, ids)
            for k in q: q[k]["ohlc"]["high"] = s.high
            return q
        def candles(s, sid, seg, ins, a, b, interval="5"):
            if interval == "1":
                return frame(bars(D,"10:01",[170,185]))
            if ins == "FUTSTK": return super().candles(sid, seg, ins, a, b)
            if ins == "OPTSTK": s.calls += 1
            return frame(bars(Y,"15:25",[89.75]), bars(D,"09:55",[120, s.high]))
    f = Live(False); clock = [datetime(2026,12,22,10,1)]
    s = en.Scanner(f, lambda: en.parse_master(MASTER), lambda: clock[0], NONE)
    assert s.scan()["rows"] == [] and f.calls == 2
    clock[0] = datetime(2026,12,22,10,2,50); assert s.scan()["rows"] == [] and f.calls == 2   # nothing new: no extra calls
    f.high = 185; clock[0] = datetime(2026,12,22,10,4,40)
    rows = s.scan()["rows"]; assert len(rows) == 2 and f"{rows[0]['cross_time']:%H:%M}" == "10:00"

def test_rolled_official_close_is_not_trusted():
    """After rollover the close is an average, a few % away from the last price."""
    q = {str(i): {"last_price":100,"volume":9,"net_change":3,"ohlc":{"close":97}} for i in range(9)}
    assert en.usable_refs(q) == set()
    q = {str(i): {"last_price":100,"volume":9,"net_change":-25,"ohlc":{"close":125}} for i in range(9)}
    assert en.usable_refs(q) == {"close","net"}

def test_overnight_never_uses_quotes():
    with pytest.raises(en.DhanError, match="none were saved"):
        en.Scanner(Fake(False), lambda: en.parse_master(MASTER), lambda: NIGHT, NONE).scan()

def test_saved_session(tmp_path):
    p = str(tmp_path/"l.csv"); assert en.saved_session(p) is None
    day = en.Scanner(Fake(False), lambda: en.parse_master(MASTER), lambda: EOD, NONE).scan(); en.save_log(day["rows"], p)
    r = en.saved_session(p); assert r["session"] == "2026-12-22" and len(r["rows"]) == 2
    t = [x for x in r["rows"] if x["primary"]=="Yes"][0]
    assert t["pnl"] == 5846 and f"{t['cross_time']:%H:%M}" == "09:20" and "261229P14900" in t["chart"]
    assert en.market_not_open(NIGHT) and not en.market_not_open(datetime(2026,12,23,9,15)) and en.market_not_open(datetime(2026,12,26,11,0))

# like APARINDS: spike to 210 then 158 at the 9:35 close; 9:40 candle closes 236; then runs
APAR = [(125,150),(150,210),(210,170),(170,160),(160,158)] + [(170,163),(163,180),(180,200),(200,220),(220,236)] + [(236,240),(240,300),(300,360)] + [(360,360)]*340

def test_apar_shape():
    r = tr(APAR, base=97)                                            # EMA21 near 90: the 158 close does not stop it
    assert (r["entry"], r["status"], r["exit"]) == (194, "DAY EXIT", 360) and r["ema_gap"] == round((90/194-1)*100,1)
    assert (r["candle_stop"], r["candle_status"]) == (125, "DAY EXIT")
    assert f"{r['close_time']:%H:%M}" == "09:40" and r["close_entry"] == 236 and (r["close_status"], r["close_exit"]) == ("DAY EXIT", 360)
def test_close_entry_waits_and_expires():
    at = lambda h, m: datetime(2026,12,22,h,m)
    def f(p, now, **k): m = m1(p, **k); return en.close_entry_trade(m, to5(m), 194, 50, D, now)["close_status"]
    assert f(APAR[:9], at(9,44)) == "WAITING" and f(APAR[:10], at(9,45)) == "WAITING" and f(APAR[:12], at(9,47)) == "OPEN"
    assert f([(150,195),(195,150)]+[(150,150)]*300, EOD) == "NO ENTRY" and f([(150,200)]*20, EOD, start="14:35") == "NO ENTRY"

def test_buildup_names():
    n = en.buildup_name
    assert (n(1,5), n(1,-5), n(-1,5), n(-1,-5)) == ("Long build-up","Short covering","Short build-up","Long unwinding")
    assert n(1,.2) == "Neutral" and n(None,5) is None
def test_buildup_in_scan_counts_rollover():
    res = en.Scanner(Fake(False), lambda: en.parse_master(MASTER), lambda: EOD, NONE).scan()
    r = [x for x in res["rows"] if x["primary"]=="Yes"][0]
    assert r["buildup"] == "Short build-up" and r["fut_oi_chg"] == round((1400/1100-1)*100, 2)  # not Long unwinding
    assert r["buildup_before"] == "Short build-up" and r["fut_price_chg"] == round((14900/15500-1)*100, 2)  # 09:20 close, not 14000
    assert [x["buildup"] for x in res["rows"] if x["primary"]=="No"] == [None]
def test_buildup_first_candle_and_missing_oi():
    f = Fake(False).candles("201","NSE_FNO","FUTSTK",Y,D); t = datetime(2026,12,22,9,15)
    assert en.change_at([f], D, Y, t, False) == (None, None) and en.change_at([f], D, Y, t, True)[1] == -20.0
    f["oi"] = float("nan"); assert en.change_at([f], D, Y, t, True) == (None, None)
def test_buildup_failure_never_breaks_scan():
    class Down(Fake):
        def candles(s, sid, seg, ins, a, b, interval="5"):
            if ins == "FUTSTK": raise en.DhanError("busy")
            return super().candles(sid, seg, ins, a, b, interval)
    r = [x for x in en.Scanner(Down(False), lambda: en.parse_master(MASTER), lambda: EOD, NONE).scan()["rows"] if x["primary"]=="Yes"][0]
    assert r["buildup"] is None and r["pnl"] == 5846
def test_buildup_backfill_and_grouping(tmp_path):
    import backfill as bf
    p = str(tmp_path/"l.csv"); en.save_log(en.Scanner(Fake(False), lambda: en.parse_master(MASTER), lambda: EOD, NONE).scan()["rows"], p)
    full = pd.read_csv(p); full.drop(columns=list(en.NO_BUILDUP)).to_csv(p, index=False)
    assert bf.backfill_buildup(Fake(False), en.parse_master(MASTER)[2], date(2026,12,23), p) == (1, [])
    pd.testing.assert_frame_equal(pd.read_csv(p)[full.columns], full, check_dtype=False)
    assert list(en.by_setup(en.trades(en.read_log(p))).Setup) == ["PE · Short build-up"]

def test_oi_delta_x():
    f = frame(bars(Y,"13:50",[10]*20), bars(D,"09:15",[10,10,10])); t = datetime(2026,12,22,9,20)
    f["oi"] = [1000+10*i for i in range(21)] + [1230, 9999]        # +10 each candle, then +30
    assert en.oi_delta_x([f], t) == 3.0                             # the later jump is not used
    f["oi"] = [1000+10*i for i in range(21)] + [1160, 9999]; assert en.oi_delta_x([f], t) == -4.0
    g = f.copy(); g["oi"] = [500+10*i for i in range(21)] + [740, 1]
    assert en.oi_delta_x([f, g], t) == 0.0                          # rolled to next month: no net change
    assert en.oi_delta_x([f.tail(5)], t) is None
    g["oi"] = 500; assert en.oi_delta_x([g], t) is None
    f["oi"] = float("nan"); assert en.oi_delta_x([f], t) is None and en.oi_delta_x([], t) is None

def prof_data():
    o = frame(bars(Y,"13:50",[10]*20), bars(D,"09:15",[10,20,30,24,24]))
    o["volume"] = [500]*20 + [500,2500,5000,500,500]
    o["oi"] = [5000+50*i for i in range(20)] + [6000,6500,6250,6350,6350]
    f = frame(bars(Y,"13:50",[100]*20), bars(D,"09:15",[100,99,98,99,99])); f["oi"] = [1000+50*i for i in range(20)] + [2000,2500,3000,2900,2900]
    return o, f
def test_profile():
    o, f = prof_data(); t = datetime(2026,12,22,9,20)
    p = en.profile(o, [f], t, 50, EOD)
    assert list(p.time) == ["09:20","09:25","09:30","09:35"] and list(p.volume) == [50,100,10,10]
    assert p.volume_x[0] == 5.0 and list(p.oi_chg) == [10,-5,2,0] and p.oi_x[0] == 10.0
    assert list(p.label) == ["Long build-up","Short covering","Short build-up","Neutral"]
    assert list(p.fut_label) == ["Short build-up","Short build-up","Short covering","Neutral"]
    assert p.oi_x[0] == en.oi_delta_x([o], t)                       # same meaning as the main table
    q = en.profile(o, [f], t, 50, datetime(2026,12,22,9,33))         # unfinished 09:30 candle is hidden
    assert list(q.time) == ["09:20","09:25"]; pd.testing.assert_frame_equal(q, p.head(2))
    n = en.profile(o, [], t, 50, EOD); assert n.fut_label.isna().all() and list(n.volume) == list(p.volume)
def test_profile_saved_and_read(tmp_path):
    import daily_log as dl
    o, f = prof_data()
    class P:
        down = False
        def candles(s, sid, seg, ins, a, b, interval="5"):
            if s.down: raise en.DhanError("busy")
            return (o if ins == "OPTSTK" else f).copy()
    futs = {"X": [(date(2026,12,29),"9")]}; k = P()
    sig = [dict(symbol="X", side="CE", strike=1.0, security_id="77", lot=50, date="2026-12-22", cross_time="09:20")]
    assert dl.save_profiles(k, futs, sig, "2026-12-22", str(tmp_path)) == (1, [])
    a = dl.read_profile("2026-12-22", 77, str(tmp_path)); assert list(a.oi_chg) == [10,-5,2,0]
    k.down = True; n, bad = dl.save_profiles(k, futs, sig, "2026-12-22", str(tmp_path))
    assert bad and len(dl.read_profile("2026-12-22", 77, str(tmp_path))) == 4   # a failed run keeps the old rows
    assert dl.read_profile("2026-12-21", 77, str(tmp_path)) is None and dl.read_profile("2026-12-22", 1, str(tmp_path)) is None
def test_detail_fetches_once_per_candle():
    clock = [datetime(2026,12,22,10,1)]; n = [0]
    class C(Fake):
        def candles(s, *a, **k): n[0] += 1; return super().candles(*a, **k)
    s = en.Scanner(C(False), lambda: en.parse_master(MASTER), lambda: clock[0], NONE)
    r = dict(symbol="APARINDS", security_id="102", lot=50, date="2026-12-22", cross_time="09:20")
    s.detail(r); s.detail(r); assert n[0] == 3
    clock[0] = datetime(2026,12,22,10,5); s.detail(r); assert n[0] == 6

def test_convert_old_days(tmp_path):
    import backfill as bf
    m = m1(APAR); r = tr(APAR, base=97)
    r.update(rule="v3", date="2026-12-22", symbol="X", side="PE", strike=1.0, expiry="2026-12-29", security_id="7", primary="Yes", status="STOP", exit=174.6, pnl=-1164, buildup="Short build-up")
    other = dict(r, security_id="8", primary="No", status="NOT TRADED", **{k: None for k in en.NO_TRADE})
    p = str(tmp_path/"l.csv"); en.save_log([r, other], p); start = open(p).read()
    old = pd.read_csv(p); old["pnl_ema"] = 5; old.to_csv(p, index=False)      # a file from the previous update
    m.assign(security_id="7").to_csv(tmp_path/"2026-12-22_candles.csv", index=False)
    class K:
        down = True
        def candles(s, *a, **k):
            if s.down: raise en.DhanError("busy")
            return to5(m)
    k = K(); n, bad = bf.convert(k, date(2026,12,23), p, str(tmp_path)); assert n == 0 and "run this again" in bad[0]
    k.down = False; assert bf.convert(k, date(2026,12,23), p, str(tmp_path)) == (1, [])
    log = en.read_log(p); assert log.rule.value_counts().to_dict() == {"v3": 2, "v5": 2}
    v3, v4 = [log[(log.rule == x) & (log.primary == "Yes")].iloc[0] for x in ("v3","v5")]
    assert (v3.status, v3.pnl) == ("STOP", -1164) and (v4.status, v4.exit) == ("DAY EXIT", 360) and pd.isna(v4.target) and v4.buildup == "Short build-up" and v4.cross_time == "09:35"
    assert bf.convert(k, date(2026,12,23), p, str(tmp_path)) == (0, [])       # safe to run twice
    assert en.totals(en.trades(log))["trades"] == 1 and en.saved_session(p)["session"] == "2026-12-22" and len(en.saved_session(p)["rows"]) == 2
    t = en.compare(en.trades(log)); assert list(t.Rule)[0] == "EMA21 stop (main rule)" and len(t) == 4 and not t.Rule.str.contains("10%").any()
    en.save_log([dict(r, rule="v5", cross_time=datetime(2026,12,22,9,35), exit_time=None, close_time=None)], p)   # later saves accept the file

def verdict(vol, close, oi, entry, now=EOD, t=datetime(2026,12,22,9,35)):
    f = frame(HIST, bars(D,"09:35",close+[close[-1]]*60)); n=len(HIST)
    f["volume"] = [10]*n+vol+[5]*60; f["oi"] = [100]*n+oi+[oi[-1]]*60
    m = m1([(c,c) for c in close+[close[-1]]*60 for _ in range(5)])
    return en.three_candle_verdict(m, f, t, entry, 50, D, now)
def test_verdict_on_the_three_real_trades():
    a = verdict([42,91,287], [157.8,236.2,280.1], [236,246,325], 194)
    assert a["verdict"] == "STRONG BUY" and a["checks"] == "Volume yes / Price yes / OI yes" and a["after3_entry"] == 280.1
    v = verdict([736,498,468], [20.0,15.7,18.7], [1238,1277,1313], 20); assert v["verdict"] == "AVOID" and v["checks"] == "Volume no / Price no / OI no"
    f = verdict([514,465,318], [365,443.7,352.4], [1043,1087,1163], 418.4); assert f["verdict"] == "AVOID" and f["pnl_after3"] is not None
def test_verdict_rules_and_timing():
    assert verdict([42,91,287], [157.8,236.2,280.1], [236,246,325], 194, now=datetime(2026,12,22,9,49))["verdict"] == "WAIT"
    assert verdict([42,20,20], [157.8,236.2,280.1], [236,246,325], 194)["verdict"] == "WATCH"
    assert verdict([42,91,287], [250,236,280], [236,230,225], 194)["verdict"] == "STRONG BUY"      # dip with OI falling is fine
    assert verdict([42,91,287], [250,236,280], [236,240,245], 194)["verdict"] == "WATCH"           # dip with OI rising is not
    assert verdict([42,91,287], [157.8,236.2,280.1], [0,0,0], 194)["verdict"] in ("STRONG BUY","NO OI")
    x = verdict([42,91,287], [157.8,236.2,280.1], [236,246,325], 194, now=datetime(2026,12,22,9,50)); assert x["verdict"] == "STRONG BUY"
def test_verdict_backfill_matches_live(tmp_path):
    import backfill as bf
    m = m1(APAR); five = to5(m); five["oi"] = range(1, len(five)+1)
    r = ev([120,250], base=97); r["cross_time"] = datetime(2026,12,22,9,35); en.paper_trade(r, m, five, D, EOD)
    r.update(rule="v5", date="2026-12-22", symbol="X", side="PE", strike=1.0, expiry="2026-12-29", security_id="7", primary="Yes")
    p = str(tmp_path/"l.csv"); en.save_log([r], p); full = pd.read_csv(p); assert full.verdict[0] in ("STRONG BUY","WATCH","AVOID")
    full.drop(columns=["verdict","checks","after3_entry","after3_status","pnl_after3"]+[c for c in full.columns if c.startswith("sig_")]).to_csv(p, index=False)
    m.assign(security_id="7").to_csv(tmp_path/"2026-12-22_candles.csv", index=False)
    class K:
        def candles(s, *a, **k): return five
    assert bf.backfill_verdict(K(), date(2026,12,23), p, str(tmp_path)) == (1, [])
    pd.testing.assert_frame_equal(pd.read_csv(p)[full.columns], full, check_dtype=False)
    b = en.by_verdict(en.trades(en.read_log(p))); assert len(b) == 1 and b["P&L Rs"][0] == full.sig_pnl[0] and b["P&L with EMA21 stop"][0] == full.pnl_after3[0]
    assert en.by_verdict(en.trades(en.read_log("/nope"))).empty

def test_signal_trade():
    t0 = datetime(2026,12,22,9,50); f = lambda p, now=EOD, stop=250: en.signal_trade(m1(p, "09:50"), t0, 280.0, stop, 50, D, now)
    v = f([(280,300)]+flat(300,14)+flat(320,15)+flat(340,15)+flat(360,15)+flat(400,270))
    cost = 280
    assert [v[f"sig_{k}m"] for k in (15,30,45,60)] == [20*50-cost, 40*50-cost, 60*50-cost, 80*50-cost]
    assert (v["sig_status"], v["sig_exit"], v["sig_pnl"]) == ("DAY EXIT", 400, 120*50-cost)
    v = f([(280,270),(270,240)]+flat(300,320)); assert (v["sig_status"], v["sig_exit"], v["sig_pnl"]) == ("STOP", 250, -30*50-cost)
    assert f"{v['sig_exit_time']:%H:%M}" == "09:51" and v["sig_15m"] == 20*50-cost        # holding figures ignore the stop
    v = f(flat(290,20), now=datetime(2026,12,22,10,10)); assert v["sig_status"] == "OPEN" and v["sig_exit"] is None and "sig_30m" not in v and v["sig_pnl"] == 10*50-cost
def test_signal_stop_is_the_third_candle_low():
    a = verdict([42,91,287], [157.8,236.2,280.1], [236,246,325], 194); assert a["sig_stop"] == 236.2 and a["after3_entry"] == 280.1
def test_option_name():
    n = lambda k, s, f: en.option_name(dict(strike=k, side=s, fut_at_signal=f))
    assert (n(1300,"CE",1305), n(1300,"CE",1250), n(1300,"CE",1400), n(15000,"PE",15600), n(200.5,"PE",None)) == ("1300 CE ATM","1300 CE OTM 4%","1300 CE ITM 7%","15000 PE OTM 4%","200.5 PE")
def test_strong_by_day():
    d = pd.DataFrame(dict(date=["a","a","b","b"], verdict=["STRONG BUY"]*3+["AVOID"], sig_status=["STOP","DAY EXIT","OPEN","STOP"], sig_pnl=[-100,300,50,-9]))
    assert en.strong_by_day(d).values.tolist() == [["a",2,1,200]]
