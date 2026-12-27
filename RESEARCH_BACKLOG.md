# Research backlog

Ideas only. Nothing here is active, and nothing here changes any strategy, record or dashboard.

## Frozen baseline: Pattern A
- Exit: **45 minutes** after the buy candle (`patterns.py`: hold=9, target=None). This is the official result.
- The 40-session paper test starts on 28 December 2026. Pattern A stays frozen for all of it.
- `patterns.py` fingerprint (SHA-256, Unix line endings): `e2075e4dbb5f581c1a3ac959fdff299e6e47d6e097db47e7d6c99d6f5e31d712`

## Rules shared by both candidates
- Recorded and approved for recording: 27 December 2026, before the test starts.
- Status: **waiting**. Start only after the 40 sessions are complete.
- Data: only the new trades from the 40 sessions. The 227 past trades (27 Nov to 24 Dec 2026) were used to find these ideas, so they cannot prove them.
- Entries: exactly the Pattern A entries, with the same buy candle and buy price.
- Fill: the average of high, low and close of the first candle that trades after the exit decision.
- Cost: 2% of the buy value, the same for both candidates and the baseline.
- Each candidate is compared separately with the 45-minute exit. Results stay out of the official Pattern A results.
- No live orders, no paper orders, no dashboard change.

## Candidate 1: Pattern A, 120-minute exit
- Hold 24 five-minute candles, counting the buy candle. Sell in the next candle that trades.
- Example: bought in the 09:55 candle, sold in the 11:55 candle.

## Candidate 2: Pattern A, EMA5 exit after the first close above EMA5
1. EMA5 uses 5-minute closes and carries on from the earlier sessions' candles.
2. Wait until a candle closes above EMA5. The buy candle's own close counts.
3. After that, the first candle that closes below EMA5 is the exit decision. Sell in the next candle that trades.
4. Before step 2 happens, a close below EMA5 does nothing.
5. If the exit never comes, sell at the close of the 15:10 candle. There is no 45-minute limit.

## To report for each candidate, next to the 45-minute exit
- Net P&L after cost, win rate, profit factor, drawdown.
- Results by date and by stock.
- Result without the few largest winners.

## Why they are here (past data, not proof)
| Exit | Trades | Average net | Win rate | Total, 1 lot | Profit factor | Average without the 5 best trades |
|---|---|---|---|---|---|---|
| 45 minutes (official) | 227 | +7.40% | 60.4% | Rs 99,567 | 2.16 | +5.16% |
| 120 minutes | 227 | +9.65% | 56.4% | Rs 1,14,440 | 2.03 | +6.51% |
| EMA5 after first close above | 227 | +7.36% | 59.9% | Rs 1,10,396 | 2.43 | +5.09% |

These two were picked from 18 exits compared on the same days, so part of their result can be luck.

## Still open
- What counts as "better" is not decided. Set it before looking at any new result.
