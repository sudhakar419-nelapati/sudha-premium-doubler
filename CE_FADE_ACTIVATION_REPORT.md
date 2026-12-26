# CE SPIKE FADES - BUY PE: activation and dashboard report
26 Dec 2026. Approved by the user for paper research only.

- GitHub commit before: 92bfe00c82fc454f859f121606d9475ecf49b1de
- GitHub commit after: created when the user uploads these files
- Rule ID a577ee88b630, unchanged. Start 2026-12-28. 40 sessions. Rs 7,50,000 for each view, one lot, 2% cost.

## Files
Modified: app.py. New: ce_fade.py, ce_fade_view.py, ce_fade_config.json, ce_fade_replay.csv, ce_fade_replay_sessions.csv, tests/test_ce_fade.py, tests/test_ce_fade_tab.py, this report.
The other 72 of 73 existing project files have the same SHA-256 as before.

## Dashboard
Removed from view: CE 100%+, PE 100%+, and the two controls only they used (Signal filter, Show every strike). Their code and data remain.
Added: CE SPIKE FADES - BUY PE.

## Checks
| Check | Result |
|---|---|
| Original 162 tests before activation | 162 passed |
| Full suite after the changes | 170 passed, 0 failed, 0 skipped |
| Original tests still in the suite | 160. Two were replaced: one required the test to be off, one covered the earlier separate page |
| Same three real days run twice | 0 new, 0 duplicate IDs, files identical |
| Cash accounting | Ending cash equals starting cash plus net P&L in both views |
| Stop after 40 sessions | Sessions 41 and 42 refused |
| Replay | 73 and 43 trades, every earlier value identical |
| Orders | No order address or order call in the project. The only Dhan requests are quotes and candles |

## Drawdown shown
Finished trades: view A Rs 10,470, view B Rs 3,481. With open losses at 5-minute closes: view A Rs 11,768, view B Rs 6,216 (replay).

## Not tested
Real Streamlit, on desktop or mobile. It is not installed on the test machine; app.py was run with a stand-in. Windows was not tested.
