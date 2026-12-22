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
def tr(ohlc, now=EOD, base=10):
    """ohlc: 1-minute candles from 09:15; the signal is in the 09:15 5m candle."""
    t0=datetime(2026,12,22,9,15)
    m=pd.DataFrame([(t0+timedelta(minutes=i),*c,500) for i,c in enumerate(ohlc)],columns=["t","open","high","low","close","volume"])
    r=ev([12,25],base=base); r["cross_time"]=t0; en.paper_trade(r,m,D,now); return r
UP=(18.5,20.5,18.5,20.4)          # touches 20, low 18.5 stays above the 18 stop

def test_signal():
    r = ev([116,108,93,120,158,236,280,320], base=89.75)
    assert r["base"]==89.75 and f"{r['cross_time']:%H:%M}"=="09:40" and r["tradable"]=="Yes"
def test_target():
    r=tr([UP,(20.4,25,20,25),(25,31,24,30)]); assert (r["status"],r["entry"],r["exit"],r["unclear"])==("TARGET",20,30,"No")
    assert r["pnl"]==480 and f"{r['exit_time']:%H:%M}"=="09:17"
def test_stop():
    r=tr([UP,(20,21,17.5,19),(19,40,19,40)]); assert (r["status"],r["exit"],r["pnl"])==("STOP",18,-120)
def test_stop_gaps_through():
    r=tr([UP,(15,16,14,16)]); assert (r["status"],r["exit"])==("STOP",15)
def test_both_in_one_minute_is_stop():
    r=tr([UP,(20,31,17,30)]); assert (r["status"],r["unclear"])==("STOP","Yes")
def test_opens_over_target():
    r=tr([UP,(33,34,17,20)]); assert (r["status"],r["exit"])==("TARGET",33)
def test_entry_minute_low_before_entry():
    r=tr([(15,21,14.5,20.5),(20.5,30,20,30)]); assert (r["status"],r["unclear"])==("TARGET","Yes")
    r=tr([(15,21,14.5,17)]); assert r["status"]=="STOP"
def test_gap_open_entry():
    r=tr([(25,26,22,23)]); assert (r["entry"],r["status"],r["exit"])==(25,"STOP",22.5)
def test_open_then_day_exit():
    r=tr([UP,(20,21,20,21)],now=datetime(2026,12,22,9,18)); assert (r["status"],r["exit"])==("OPEN",21)
    r=tr([UP]+[(21,21,21,21)]*359+[(21,40,5,40)]*5); assert r["status"]=="DAY EXIT" and r["exit"]==21 and f"{r['exit_time']:%H:%M}"=="15:14"
def test_delayed():
    r=tr([UP]+[(21,21,21,21)]*4+[(24,24,24,24),(24,25,20,20)]); assert r["status"]=="DAY EXIT" and r["pnl_delayed"]==round(-2.4*50-24)
def test_candle_stop():
    # candle low 18.5; dips to 17 in minute 3 (10% stop out), candle low becomes 17
    r=tr([UP,(20,20,19,19),(19,19,17,19),(19,19,19,19),(19,19,19,19),(19,19,17.5,19),(19,31,19,31)])
    assert (r["status"],r["candle_stop"],r["candle_status"],r["candle_exit"])==("STOP",17,"TARGET",30)
    r=tr([UP]+[(20,20,19,19)]*4+[(19,19,18.4,19)])
    assert (r["status"],r["candle_status"],r["candle_exit"])==("DAY EXIT","STOP",18.5)
def test_candle_stop_target_first():
    r=tr([UP,(21,31,21,31)]); assert r["candle_status"]=="TARGET" and r["pnl_candle"]==r["pnl"]
def test_no_1m_cross(): assert tr([(12,13,12,13)])["status"]=="NO DATA"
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
        d = [158,236,320] if sid=="102" else [100,120,158,236,320]
        return frame(bars(Y,"15:25",[89.75]), bars(D,"09:15",day_path(d)))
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
    assert prim[0]["status"]=="TARGET"
    p = str(tmp_path/"l.csv"); en.save_log(res["rows"],p); en.save_log(res["rows"],p)
    log = en.read_log(p); assert len(log)==2
    t = en.trades(log); one = prim[0]["pnl"]
    assert en.totals(t)=={"trades":1,"pnl":one,"win":100.0}
    g = en.by_group(t,["symbol"]); assert list(g["P&L"])==[one] and list(g["Target hit"])==[1] and list(g["P&L candle SL"])==[prim[0]["pnl_candle"]]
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
    assert t["pnl"] == 4308 and f"{t['cross_time']:%H:%M}" == "09:20" and "261229P14900" in t["chart"]
    assert en.market_not_open(NIGHT) and not en.market_not_open(datetime(2026,12,23,9,15)) and en.market_not_open(datetime(2026,12,26,11,0))
