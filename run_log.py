"""Records the latest session without opening the dashboard.
Run any time after 3:45 pm and before the next market open."""
import daily_log
import engine as en
import pattern_test
import portfolio_update
import scorecard

if __name__ == "__main__":
    try:
        # no 200 limit here: every option that may have doubled is checked
        sc = en.Scanner(en.Dhan(*en.credentials()), limit=None)
        print("Checking every option that may have doubled. This can take 10 minutes...")
        res = sc.scan()
    except en.DhanError as e:
        raise SystemExit(f"FAILED, nothing logged: {e}")
    en.save_log(res["rows"])
    print(f"{res['session']}: scanned {res['scanned']} options, {len(res['rows'])} doubled, "
          f"skipped {res['dropped']}, failed {res['failed']}.")
    for r in res["rows"]:
        if r["primary"] == "Yes":
            print(f"  {r['symbol']} {r['strike']:g} {r['side']}  base {r['base']}  "
                  f"hit {r['cross_time']:%H:%M}  max +{r['max_gain']}%  "
                  f"{r['status']}  P&L Rs {r['pnl']}  candle SL {r['candle_status']} Rs {r['pnl_candle']}  tradable {r['tradable']}")
    t = en.trades(en.read_log())
    today, all_ = en.totals(t[t.date == str(res["session"])]), en.totals(t)
    print(f"Closed P&L today Rs {today['pnl']:,.0f} ({today['trades']} trades) | "
          f"overall Rs {all_['pnl']:,.0f} ({all_['trades']} trades, {all_['win']:.0f}% wins)")
    print(en.compare(t).to_string(index=False))
    if len(en.by_verdict(t)):
        print(en.by_verdict(t).to_string(index=False))
    if res["saved_only"]:
        print("INCOMPLETE: Dhan's previous-close data was gone, so only options already in "
              f"paper_trades.csv were rechecked. Run: python recover.py {res['session']}")
    if not res["final"]:
        print("Session still open: run again after 3:45 pm for final results and the daily log.")
    else:
        n, problems = daily_log.save_day(sc, res)
        print(f"Daily log saved: logs/{res['session']}_signals.csv ({n} signals), plus 5-minute detail")
        for p in problems:
            print(f"  Missing data, left blank: {p}")
        if not res["saved_only"]:
            daily_log.save_market(sc.market, res["session"])
        print("Saving OI and volume of all F&O stocks. This takes about 5 minutes...")
        try:
            n, problems = daily_log.save_raw(sc.dhan, sc.master, daily_log.scanned_options(sc),
                                             res["session"])
            print(f"Saved {n} instruments in logs/{res['session']}_raw.csv.gz")
            if problems:
                print(f"  {len(problems)} could not be fetched, for example {problems[0]}")
            print("Baseline: opening-price ATM options bought at 10:00...")
            day = res["session"]
            data = pattern_test.load(lambda: (sc.dhan, sc.master), day)
            base = pattern_test.run(day, data)["Any ATM at 10:00 (no signal)"]
            if len(base):
                scorecard.save_baseline(day, base)
        except en.DhanError as e:
            print(f"  Raw data not saved, run this again: {e}")
        else:
            try:  # kept apart: a problem here cannot touch the main rule's record
                print(portfolio_update.update(day, expiry_of=portfolio_update.expiries(sc.master)))
            except Exception as e:
                print(f"  Portfolios A, B and C not updated: {e}\n  Run: python portfolio_update.py {day}")
    verdict, line, checks = scorecard.score(en.read_log(), scorecard.read_baseline(), en.now_ist())
    print(f"\nRule {scorecard.RULE}: {verdict}. {line}")
    print(checks.to_string(index=False))
