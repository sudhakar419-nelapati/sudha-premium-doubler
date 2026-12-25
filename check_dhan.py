"""Which days does Dhan give candles for right now? Takes a few seconds."""
from datetime import timedelta

import engine as en

TESTS = [("Nifty index", 13, "IDX_I", "INDEX"), ("BHARTIARTL stock", 10604, "NSE_EQ", "EQUITY")]

if __name__ == "__main__":
    now = en.now_ist()
    dhan = en.Dhan(*en.credentials())
    log = en.read_log()
    log = log[log.expiry.astype(str) >= str(now.date())].tail(3)
    tests = TESTS + [(f"{r.symbol} {r.strike:g} {r.side}", r.security_id, "NSE_FNO", "OPTSTK") for r in log.itertuples()]
    for name, sid, seg, ins in tests:
        for start in (now.date() - timedelta(days=8), now.date() - timedelta(days=2)):
            try:
                f = dhan.candles(sid, seg, ins, start, now.date())
                days = {f"{d:%d %b}": n for d, n in f.groupby(f.t.dt.date).size().items()}
                print(f"{name}, from {start:%d %b}: {days or 'EMPTY'}")
            except en.DhanError as e:
                print(f"{name}, from {start:%d %b}: ERROR {e}")
