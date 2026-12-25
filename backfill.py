"""Brings earlier days up to the current rule and fills newer columns.
Needs the Dhan token in config/.env and the candles saved in logs/."""
import os
import shutil
from datetime import date, datetime, time, timedelta

import pandas as pd

import engine as en
from daily_log import LOG_DIR, save_profiles, save_raw

def save(log, path):
    shutil.copy(path, path + ".bak")
    log.to_csv(path + ".tmp", index=False)
    os.replace(path + ".tmp", path)


def convert(dhan, today, path=None, folder=LOG_DIR):
    """Replays days logged under an older rule version with the current rule.
    Old rows stay in the file under their old version name."""
    path = path or en.LOG_FILE
    log = en.read_log(path).astype(object)
    have = set(log[log.rule == en.RULE_VERSION].date.astype(str))
    old = log[(log.rule != en.RULE_VERSION) & ~log.date.astype(str).isin(have)
              & (log.date.astype(str) < str(today)) & (log.expiry.astype(str) >= str(today))]
    new, notes = [], []
    for day_text, g in old.groupby("date"):
        g = g[g.rule == g.rule.max()]
        name = os.path.join(folder, f"{day_text}_candles.csv")
        if not os.path.exists(name):
            notes.append(f"{day_text}: no saved 1-minute candles")
            continue
        ones, day = pd.read_csv(name, parse_dates=["t"]), date.fromisoformat(str(day_text))
        rows, bad, failed = [], [], False
        for r in g.where(g.notna(), None).to_dict("records"):
            was = f"{r['status']} Rs {float(r['pnl']):,.0f}" if r["pnl"] is not None else r["status"]
            r["rule"] = en.RULE_VERSION
            r["why_not"] = r["why_not"] or ""
            if r["primary"] == "Yes" and r["status"] != "TOO LATE":
                try:
                    five = dhan.candles(r["security_id"], "NSE_FNO", "OPTSTK",
                                        day - timedelta(days=8), day)
                except en.DhanError as e:
                    if "login" in str(e):
                        raise
                    bad.append(f"{day_text} not saved, run this again: {r['symbol']}: {e}")
                    failed = True
                    break
                r.update(en.NO_TRADE, target=None)
                r.update(base=float(r["base"]), lot=float(r["lot"]),
                         cross_time=pd.Timestamp(f"{day_text} {r['cross_time']}"))
                m = ones[ones.security_id.astype(str) == str(r["security_id"])].sort_values("t")
                if len(m):
                    en.paper_trade(r, m, five, day, datetime.combine(day, time(16)))
                if not len(m) or r["status"] == "NO DATA":
                    bad.append(f"{day_text} {r['symbol']}: no saved 1-minute candles")
                    continue
                now = f"{r['status']} Rs {r['pnl']:,.0f}" if r["pnl"] is not None else r["status"]
                print(f"  {day_text} {r['symbol']} {r['side']}: before {was} | now {now}, best +{r['best']}% "
                      f"(risk at entry {r['ema_gap']}%)")
                for k in ("cross_time", "exit_time", "close_time", "sig_exit_time",
                          "pull_time", "pull_exit_time"):
                    r[k] = f"{r[k]:%H:%M}" if r[k] is not None else None
            rows.append(r)
        notes += bad
        new += [] if failed else rows
    if new:
        save(pd.concat([log, pd.DataFrame(new, columns=en.LOG_COLS).astype(object)]), path)
    return sum(r["primary"] == "Yes" for r in new), notes


def backfill_verdict(dhan, today, path=None, folder=LOG_DIR):
    """Fills the Signal label for trades logged before it existed."""
    path = path or en.LOG_FILE
    log = en.read_log(path).astype(object)
    todo = log[(log.rule == en.RULE_VERSION) & (log.primary == "Yes") & log.entry.notna()
               & log.sig_status.isna() & (log.expiry.astype(str) >= str(today))
               & (log.date.astype(str) < str(today))]
    done, notes = 0, []
    for i, r in todo.iterrows():
        name = os.path.join(folder, f"{r.date}_candles.csv")
        if not os.path.exists(name):
            notes.append(f"{r.date} {r.symbol}: no saved 1-minute candles")
            continue
        day = date.fromisoformat(str(r.date))
        m = pd.read_csv(name, parse_dates=["t"])
        m = m[m.security_id.astype(str) == str(r.security_id)].sort_values("t")
        try:
            five = dhan.candles(r.security_id, "NSE_FNO", "OPTSTK", day - timedelta(days=8), day)
        except en.DhanError as e:
            if "login" in str(e):
                raise
            notes.append(f"{r.date} {r.symbol}: {e}")
            continue
        v = en.three_candle_verdict(m, five, pd.Timestamp(f"{r.date} {r.cross_time}"), float(r.entry),
                                    float(r.lot), day, datetime.combine(day, time(16)))
        if v["sig_exit_time"] is not None:
            v["sig_exit_time"] = f"{v['sig_exit_time']:%H:%M}"
        for k, x in v.items():
            log.at[i, k] = x
        done += 1
        money = lambda x: f"Rs {x:,.0f}" if x is not None else "-"
        print(f"  {r.symbol} {r.side} {r.cross_time}: {v['verdict']} ({v['checks']}) | bought at "
              f"{v['after3_entry']}, stop {v['sig_stop']}: {v['sig_status']} {money(v['sig_pnl'])} | 15M "
              f"{money(v['sig_15m'])}, 1H {money(v['sig_60m'])}")
    if done:
        save(log, path)
    return done, notes


def backfill_buildup(dhan, futs, today, path=None):
    """Needs Dhan: fills build-up for logged signals whose option has not expired."""
    path = path or en.LOG_FILE
    log = en.read_log(path).astype(object)
    todo = log[(log.rule == en.RULE_VERSION) & (log.primary == "Yes") & log.buildup.isna()
               & log.opt_buildup.isna() & (log.expiry.astype(str) >= str(today))]
    done, notes = 0, []
    for i, r in todo.iterrows():
        day = date.fromisoformat(str(r.date))
        try:
            opt = dhan.candles(r.security_id, "NSE_FNO", "OPTSTK", day - timedelta(days=8), day)
            before = sorted(x for x in set(opt.t.dt.date) if x < day)
            if not before:
                raise en.DhanError("no earlier option candles")
            v = en.buildup(dhan, futs.get(r.symbol, []), opt, day, before[-1],
                           pd.Timestamp(f"{r.date} {r.cross_time}"))
        except en.DhanError as e:
            if "login" in str(e):
                raise
            notes.append(f"{r.date} {r.symbol}: {e}")
            continue
        for k, x in v.items():
            log.at[i, k] = x
        done += 1
        print(f"  {r.date} {r.symbol} {r.side} {r.cross_time}: {v['buildup']} (future "
              f"{v['fut_price_chg']}%, OI {v['fut_oi_chg']}%, {v['fut_oi_x']}x) | option {v['opt_buildup']} "
              f"{v['opt_oi_chg']}%, {v['opt_oi_x']}x "
              f"| {r.status} Rs {r.pnl}")
    if done:
        save(log, path)
    return done, notes


if __name__ == "__main__":
    try:
        dhan = en.Dhan(*en.credentials())
        print("Replaying earlier days with the current rule:")
        k, bad = convert(dhan, en.now_ist().date())
        print(f"Replayed {k} signals.")
        for x in bad:
            print("  Skipped", x)
        print("Signal label:")
        k, bad = backfill_verdict(dhan, en.now_ist().date())
        for x in bad:
            print("  Skipped", x)
        if len(en.by_verdict(en.trades(en.read_log()))):
            print(en.by_verdict(en.trades(en.read_log())).to_string(index=False))
        print("Build-up:")
        master = en.load_master()
        futs = master[2]
        k, bad = backfill_buildup(dhan, futs, en.now_ist().date())
        print(f"Filled {k} signals.")
        for x in bad:
            print("  Skipped", x)
        log = en.read_log()
        log = log[(log.rule == en.RULE_VERSION) & (log.primary == "Yes")
                  & (log.expiry.astype(str) >= str(en.now_ist().date()))
                  & (log.date.astype(str) < str(en.now_ist().date()))]
        for day, g in log.groupby("date"):
            if not os.path.exists(os.path.join(LOG_DIR, f"{day}_profile.csv")):
                k, bad = save_profiles(dhan, futs, g.to_dict("records"), day)
                print(f"5-minute detail for {day}: {k} signals saved")
                for x in bad:
                    print("  Skipped", x)
            if not os.path.exists(os.path.join(LOG_DIR, f"{day}_raw.csv.gz")):
                if en.time(9, 0) <= en.now_ist().time() < en.time(15, 45) and en.now_ist().weekday() < 5:
                    print(f"OI and volume for {day}: skipped during market hours, run again after 3:45")
                    continue
                print(f"Saving OI and volume of all F&O stocks for {day}, about 5 minutes...")
                every = en.read_log()
                every = every[(every.rule == en.RULE_VERSION) & (every.date.astype(str) == str(day))]
                k, bad = save_raw(dhan, master, every.to_dict("records"), date.fromisoformat(str(day)))
                print(f"Saved {k} instruments, {len(bad)} could not be fetched")
    except en.DhanError as e:
        print(f"  Not filled: {e}")
    t = en.trades(en.read_log())
    setup = en.by_setup(t)
    if len(setup):
        print(setup.to_string(index=False))
    print(en.compare(t).to_string(index=False))
