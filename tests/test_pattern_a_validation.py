"""The Pattern A pass marks: exact limits, clean data only, nothing shown early, nothing overwritten."""
import hashlib
import json
import os
import re
import shutil
import sys

import pandas as pd
import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import pattern_a_validation as v
import patterns
import portfolio as pf

DAYS = [str(d.date()) for d in pd.bdate_range("2026-12-30", periods=40)]


def make(exits, entry=100.0, lot=1, days=DAYS):
    """Trades bought at 100. With 2% cost, a sale at 102 is exactly nothing."""
    rows = [dict(portfolio_id="P2", trade_id=f"A-{i:04d}", mode="PAPER", date=days[i % len(days)], symbol=f"S{i % 7}", side="PE", strike=100.0,
                 expiry="", security_id=str(i), lot=lot, signal_time="09:30", entry_time="09:35", entry=entry, exit_time="10:20", exit=float(x),
                 reason="time", status="CLOSED", rule="v1") for i, x in enumerate(exits)]
    return pd.DataFrame(rows, columns=pf.COLS)


def result(t, sessions=40):
    f = v.measure(t, DAYS)
    again = v.measure_again(t.astype(str).to_dict("records"), DAYS)
    assert v.disagree(f, again) == []                      # the separate calculation must agree every time
    r, card = v.judge(f, sessions)
    return r, {c[0][0]: c[3] for c in card}, card


def good(n=200):
    return [112.0 if i % 3 else 97.0 for i in range(n)]


# ------------------------------------------------ limits
def test_199_is_not_enough_and_200_is():
    assert result(make(good(199)))[0] == "NOT ENOUGH DATA"
    assert result(make([50.0] * 199))[0] == "NOT ENOUGH DATA"        # bad results are not a FAIL either
    assert result(make(good(200)))[0] == "PASS"
    assert result(make([50.0] * 200))[0] == "FAIL"
    assert result(make(good(400)), sessions=39)[0] == "NOT ENOUGH DATA"


def test_average_exactly_zero_fails():
    r, ok, _ = result(make([102.0] * 200))
    assert r == "FAIL" and not ok["2"]
    r, ok, _ = result(make([112.0, 92.0] * 100))
    assert r == "FAIL" and not ok["2"]
    assert result(make([102.01] * 200))[1]["2"]


def test_profit_factor_exactly_1_30_fails():
    r, ok, card = result(make([232.0, 2.0] + [102.0] * 198))        # +130 and -100
    assert card[2][2] == "1.3000" and not ok["3"] and r == "FAIL"
    assert result(make([232.1, 2.0] + [102.0] * 198))[1]["3"]
    assert not result(make([231.9, 2.0] + [102.0] * 198))[1]["3"]


@pytest.mark.parametrize("flat", [0, 1])
def test_half_exactly_zero_fails(flat):
    t = make([112.0] * 200)
    half = t.date.isin(DAYS[:20] if flat == 0 else DAYS[20:])
    t.loc[half, "exit"] = 102.0
    r, ok, _ = result(t)
    assert r == "FAIL" and ok["2"] and not ok["5"]


def test_without_the_five_best_exactly_zero_fails():
    r, ok, _ = result(make([500.0] * 5 + [102.0] * 195))
    assert r == "FAIL" and ok["2"] and not ok["4"]
    assert result(make([500.0] * 5 + [102.01] * 195))[1]["4"]


def test_four_percent_total_exactly_zero_fails():
    r, ok, card = result(make([104.0] * 200))
    assert r == "FAIL" and ok["2"] and ok["3"] and not ok["6"] and card[2][2] == "NO LOSSES"
    assert result(make([104.01] * 200))[0] == "PASS"


@pytest.mark.parametrize("entry", [7.7, 7.8667, 18.1, 33.3333])
def test_rounding_at_the_limit_still_fails(entry):
    t = make([1.0] * 200, entry=entry, lot=625)
    t["exit"] = entry * 1.02
    assert not v.judge(v.measure(t, DAYS), 40)[1][1][3]
    t["exit"] = entry * 1.04
    assert not v.judge(v.measure(t, DAYS), 40)[1][5][3]


# ------------------------------------------------ approved rules
def test_no_losses():
    _, ok, card = result(make([110.0] * 200))
    assert ok["3"] and card[2][2] == "NO LOSSES"
    _, ok, card = result(make([102.0] * 200))
    assert not ok["3"] and card[2][2] == "NO PROFITS AND NO LOSSES"


def test_ties_at_fifth_place_go_by_trade_id():
    t = make([102.0] * 10 + [300.0] * 8 + [102.0] * 182)
    assert v.measure(t.sample(frac=1, random_state=3).reset_index(drop=True), DAYS)["best"] == [f"A-{i:04d}" for i in range(10, 15)]
    # best by rupees, not by per cent
    t.loc[0, ["entry", "exit", "lot"]] = [1000.0, 1500.0, 10]
    assert v.measure(t, DAYS)["best"][0] == "A-0000"


def test_cost_and_return_as_approved():
    f = v.measure(make([110.0], entry=100.0, lot=50), DAYS)
    assert f["average"] == pytest.approx(8) and f["net"] == pytest.approx(400) and f["high_cost"] == pytest.approx(300)


def test_past_baseline_is_reproduced():
    t = pf.read(pf.RESEARCH)
    t = t[t.portfolio_id == "P2"].reset_index(drop=True)
    for c in ("entry", "exit", "lot"):
        t[c] = pd.to_numeric(t[c])
    f = v.measure(t, DAYS)
    assert (f["trades"], round(f["average"], 1), round(f["gross_profit"] / f["gross_loss"], 2), round(f["high_cost"])) == (227, 7.4, 1.67, 55726)


def test_low_cash_trades_still_count():
    t = make([110.0] * 3, entry=1000.0, lot=600, days=["2026-12-30"])         # Rs 6 lakh each, Rs 7.5 lakh in the portfolio
    assert v.cash_refused(t) == ["A-0001", "A-0002"] and v.measure(t, DAYS)["trades"] == 3


# ------------------------------------------------ market days
def write_day(folder, day, inside):
    pd.DataFrame(dict(sid="1", t=[f"{d} 09:15:00" for d in inside])).to_csv(folder / f"{day}_atm.csv.gz", index=False)


def test_missed_day_keeps_its_place(tmp_path):
    a, b, c, d = DAYS[:4]
    write_day(tmp_path, a, ["2026-12-29", a])
    write_day(tmp_path, c, [a, b, c])                      # b was a market day, but its evening run was missed
    write_day(tmp_path, d, [a, b, c, d])
    s = tmp_path / "s.csv"
    pd.DataFrame(dict(date=["2026-12-28", "2026-12-29", a, c, d], trades=1)).to_csv(s, index=False)
    reg, unknown = v.register(str(tmp_path), str(s))
    assert list(reg.date) == [a, b, c, d] and list(reg.state) == ["RECORDED", "MISSING", "RECORDED", "RECORDED"] and not unknown
    reg, _ = v.register(str(tmp_path), str(s), limit=3)
    assert list(reg.date) == [a, b, c]                     # not replaced by the later day


def test_day_with_candles_but_no_record_can_be_rebuilt(tmp_path, monkeypatch):
    write_day(tmp_path, DAYS[0], ["2026-12-29", DAYS[0]])
    monkeypatch.setattr(patterns, "day_trades", lambda *a: [])
    assert list(v.register(str(tmp_path), str(tmp_path / "none.csv"))[0].state) == ["CAN BE REBUILT"]


def test_holiday_is_told_from_an_unexplained_day(tmp_path):
    a, b, c = DAYS[:3]
    s = tmp_path / "s.csv"
    pd.DataFrame(dict(date=[a, c], trades=1)).to_csv(s, index=False)
    write_day(tmp_path, a, [a])
    write_day(tmp_path, c, [a, c])                         # its candles go back past b and have none for b
    assert v.register(str(tmp_path), str(s))[1] == []
    write_day(tmp_path, c, [c])
    assert v.register(str(tmp_path), str(s))[1] == [b]


def test_preliminary_days_are_never_sessions():
    reg, _ = v.register()
    assert not {"2026-12-28", "2026-12-29"} & set(reg.date)


# ------------------------------------------------ data checks, on the two real preliminary days
@pytest.fixture
def two_days(monkeypatch):
    monkeypatch.setitem(v.MARKS, "first_session", "2026-12-28")
    t = v.ledger()
    t = t[t.date.isin(["2026-12-28", "2026-12-29"])].reset_index(drop=True)
    return t, pd.DataFrame(dict(session=[1, 2], date=["2026-12-28", "2026-12-29"], state="RECORDED"))


def test_real_days_are_rebuilt_exactly(two_days):
    t, reg = two_days
    assert len(t) == 93 and v.data_checks(t, reg) == ([], [])


@pytest.mark.parametrize("change,said", [
    (lambda t: t.assign(exit=t.exit.where(t.index != 5, t.exit + .01)), "exit differs"),
    (lambda t: t.assign(exit_time=t.exit_time.where(t.index != 5, "11:00")), "exit_time differs"),
    (lambda t: t.assign(lot=t.lot.where(t.index != 5, 1)), "lot differs"),
    (lambda t: t.drop(index=5), "differ from the rebuilt"),
    (lambda t: pd.concat([t, t.iloc[[5]]], ignore_index=True), "recorded twice"),
    (lambda t: t.assign(status=t.status.where(t.index != 5, "OPEN")), "not closed"),
    (lambda t: t.assign(date=t.date.where(t.index != 5, "2026-12-24")), "before the official start"),
    (lambda t: t.assign(trade_id=t.trade_id.where(t.index != 5, pf.read(pf.RESEARCH).query("portfolio_id == 'P2'").trade_id.iloc[0])), "past research"),
])
def test_every_kind_of_bad_record_is_caught(two_days, change, said):
    t, reg = two_days
    assert any(said in p for p in v.data_checks(change(t), reg)[0])


def test_unfilled_signal_is_listed_not_counted(monkeypatch):
    real = patterns._follow
    calls = []

    def follow(h, l, c, vol, f, k, hold, target):
        if (hold, target) == (9, None):
            calls.append(1)
            if len(calls) == 1:
                return None
        return real(h, l, c, vol, f, k, hold, target)
    monkeypatch.setattr(patterns, "_follow", follow)
    t, lost = v.rebuild("2026-12-28")
    assert len(t) == 43 and len(lost) == 1 and lost[0]["option"].endswith("PE")
    assert f"A-20261228-{lost[0]['option'].replace(' PE', 'PE').replace(' ', '-')}" not in set(t.trade_id)
    assert patterns._follow is follow                      # put back as it was


def test_sale_without_a_trade_is_reported(two_days):
    t, reg = two_days
    assert v.no_real_sale(t) == []
    t.loc[0, "security_id"] = "no such option"
    assert v.no_real_sale(t) == [t.trade_id[0]]


# ------------------------------------------------ frozen files
def criteria():
    with open(v.CRITERIA, encoding="utf-8") as f:
        return json.load(f)


def test_frozen_files_match_now():
    assert v.integrity(criteria()) == ([], [])


def test_changed_file_or_mark_is_caught(tmp_path):
    c = criteria()
    for n in [*c["must_not_change"], *c["evaluation_method"], *c["recording_files"]]:
        shutil.copy(os.path.join(HERE, n), tmp_path / n)
    p = tmp_path / "patterns.py"
    p.write_bytes(p.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    assert v.integrity(c, str(tmp_path)) == ([], [])       # Windows line endings are not a change
    p.write_bytes(p.read_bytes().replace(b"hold=9,", b"hold=10,"))
    (tmp_path / "engine.py").write_text("#")
    assert v.integrity(c, str(tmp_path)) == (["patterns.py"], ["engine.py"])
    c["marks"]["min_trades"] = 100
    assert any("pass marks" in x for x in v.integrity(c, str(tmp_path))[0])


def test_marks_are_the_approved_ones():
    assert criteria()["marks"] == dict(first_session="2026-12-30", sessions=40, half=20, min_trades=200, average_above_pct=0,
                                       profit_factor_above=1.3, best_removed=5, cost_pct=2, high_cost_pct=4)


# ------------------------------------------------ the whole run
def prints():
    out = {}
    for d, _, fs in os.walk(HERE):
        if ".git" not in d and "__pycache__" not in d and ".pytest_cache" not in d:
            for f in fs:
                with open(os.path.join(d, f), "rb") as x:
                    out[os.path.join(d, f)] = hashlib.sha256(x.read()).hexdigest()
    return out


def staged(monkeypatch, tmp_path, exits, states=None, problems=()):
    t = make(exits, days=DAYS[:len(states)] if states else DAYS)
    path = tmp_path / "ledger.csv"
    t.to_csv(path, index=False)
    monkeypatch.setattr(pf, "LEDGER", str(path))
    monkeypatch.setattr(v, "ledger", lambda: t.copy())
    n = len(states) if states else 40
    monkeypatch.setattr(v, "register", lambda: (pd.DataFrame(dict(session=range(1, n + 1), date=DAYS[:n], state=states or "RECORDED")), []))
    monkeypatch.setattr(v, "data_checks", lambda t, reg: (list(problems), []))
    monkeypatch.setattr(v, "REPORT", str(tmp_path / "report.md"))
    return tmp_path / "report.md"


def test_nothing_but_progress_before_session_40(monkeypatch, tmp_path, capsys):
    report = staged(monkeypatch, tmp_path, good(195), ["RECORDED"] * 39)
    assert v.main() is None and not report.exists()
    said = capsys.readouterr().out
    assert "39 of 40" in said and "195" in said
    assert not re.search(r"pass|fail|not enough|\brs\b|%|profit|average|win rate|-\d+\.\d", said, re.I)


def test_real_folder_now(capsys):
    before = prints()
    v.main()
    assert prints() == before and not os.path.exists(v.REPORT)
    said = capsys.readouterr().out
    assert "left out (28 and 29 Dec) : 93" in said and "PROBLEM" not in said


@pytest.mark.parametrize("exits,word", [(good(), "PASS"), ([90.0] * 200, "FAIL"), (good(199), "NOT ENOUGH DATA")])
def test_final_report_is_written_once(monkeypatch, tmp_path, exits, word):
    report = staged(monkeypatch, tmp_path, exits)
    assert v.main(["--freeze-commit", "abc123"]) == word
    text = report.read_text(encoding="utf-8")
    assert f"**Final decision: {word}**" in text and "abc123" in text and "preliminary observation" in text and "93 trades" in text
    assert text.count("| PASS |") + text.count("| FAIL |") + text.count("| NOT ENOUGH DATA |") == 6 and "does not approve live trading" in text
    report.write_text("kept")
    v.main()
    assert report.read_text() == "kept"


@pytest.mark.parametrize("states,problems", [(["RECORDED"] * 39 + ["MISSING"], ()), (["RECORDED"] * 39 + ["CAN BE REBUILT"], ()), (None, ("x",))])
def test_no_result_when_something_is_wrong(monkeypatch, tmp_path, capsys, states, problems):
    report = staged(monkeypatch, tmp_path, good(), states, problems)
    assert v.main(["--reviewed", "please"]) is None and not report.exists() and "NO RESULT" in capsys.readouterr().out


def test_changed_code_gives_no_result(monkeypatch, tmp_path):
    report = staged(monkeypatch, tmp_path, good())
    monkeypatch.setattr(v, "integrity", lambda c: (["patterns.py"], []))
    assert v.main(["--reviewed", "please"]) is None and not report.exists()
    monkeypatch.setattr(v, "integrity", lambda c: ([], ["engine.py"]))
    assert v.main() is None and not report.exists()
    assert v.main(["--reviewed", "engine.py: display fix, checked"]) == "PASS" and "display fix" in report.read_text(encoding="utf-8")


def test_nothing_uses_it_and_it_cannot_trade():
    for name in os.listdir(HERE):
        if name.endswith(".py") and name != "pattern_a_validation.py":
            with open(os.path.join(HERE, name), encoding="utf-8") as f:
                assert "pattern_a_validation" not in f.read(), name
    with open(os.path.join(HERE, "pattern_a_validation.py"), encoding="utf-8") as f:
        src = f.read()
    for word in ("to_csv", "add_trades", "mark_session", "os.replace", "os.remove", "requests", "Dhan(", "/orders", "place_order", "import engine"):
        assert word not in src, word
    assert src.count("open(REPORT, \"x\"") == 1 and "\"w\"" not in src
