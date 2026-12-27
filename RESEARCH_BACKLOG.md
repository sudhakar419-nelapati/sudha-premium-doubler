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

## Acceptance criteria (approved 27 December 2026, before the test starts)
A candidate can qualify as **potentially better** only if all four are true against the 45-minute exit:
1. Higher total net P&L.
2. Higher profit factor.
3. Higher total net P&L after removing the five best trades.
4. Higher profit factor after removing the five best trades.

How 3 and 4 are worked out: the candidate loses its own five best trades and the 45-minute exit loses its own five best trades, ranked by net P&L in rupees for 1 lot. Then the two are compared. P&L and profit factor use rupees for 1 lot, after cost.

## Also report, next to the 45-minute exit
- Win rate and maximum drawdown.
- Daily performance.
- Performance by stock.
- Trade counts and missing data.
- Whether the profit depends heavily on a few stocks or days.

## Passing does not change Pattern A
Passing these criteria does not authorise any change. The results are reported first, for Sudhakar's review and approval.

## Why they are here (past data, not proof)
Rupees for 1 lot, after cost, 227 trades each. PF = profit factor.

| Exit | Win rate | Average net | Total net P&L | PF | Total without 5 best | PF without 5 best |
|---|---|---|---|---|---|---|
| 45 minutes (official) | 60.4% | +7.40% | Rs 99,567 | 1.67 | Rs 62,340 | 1.42 |
| 120 minutes | 56.4% | +9.65% | Rs 1,14,440 | 1.51 | Rs 68,115 | 1.30 |
| EMA5 after first close above | 59.9% | +7.36% | Rs 1,10,396 | 1.94 | Rs 69,006 | 1.59 |

These two were picked from 18 exits compared on the same days, so part of their result can be luck.
