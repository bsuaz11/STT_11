# Phase 5 Part A — the finale bot (Thu Dec 3, 13:00–16:00 CT)

Run: `scripts/run_finale.sh` before 13:00. It starts trader_1 and broker_1, restarts any seat that dies, and logs to `Phase5/logs/<start>/`.

| Requirement | What the bot does | Where |
|---|---|---|
| Connected ≥ 80%, no liquidation, limits | The week-8 supervisor (restart on exit, `caffeinate`) and the Phase 3 risk layer. Every new order still passes `gate()`. | `scripts/run_finale.sh`, `team/risk.py` |
| Futures | Deliberately flat. No trader role trades ARENA10 and the broker does not quote it, so no margin call is possible. | `SKIP_SYMBOLS` in `team/trader.py`, `team/broker.py` |
| Desk tells (≥ 50 moments, ≥ 65%) | `tells` role: on each called tell, an IOC in the predicted direction on the venue the tell printed on; out about 7 ticks later. | `team/tells.py`, `models/tells_v1.json` |
| News (≥ 65% on ≥ 20, < 40% of neutral traded) | `news` role: score the headline, trade a directional one on the venue that sent it, skip routine ones, exit after 120 ticks (after the graded window). | `team/news.py` |

## The tells: what was learned

Data: `week9/week09_history`, 200 sessions, 1.8 M prints.

- **Structure.** The desk's prints come in three sizes. A **1–8 lot** print is the tell. Exactly **3 ticks** later a burst of five equal **15–20 lot** children follows (the large order). Then **9–14 lot** prints work the desk back to flat. One desk order can fill against several resting orders, so fills are summed per tick and side before judging the size (13 + 4 is a 17-lot child, not a 4-lot tell).
- **The rule.** Direction = `m[size][agree] × tell side`, where `agree` says whether the tell is on the same side as the desk's **previous small print in that symbol**. Neither the tell's side nor momentum predicts the direction, as the brief says. Size together with the previous print's side does:

  | size | same side as previous | opposite side |
  |---|---|---|
  | 1, 8 | follow | fade |
  | 2, 7 | fade | follow |
  | 3 | (no call) | follow |
  | 4 | fade | (no call) |
  | 5 | (no call) | fade |
  | 6 | follow | (no call) |

  The four "no call" cells score 49.8–51%: those are the tells that mean nothing. The first tell in a name after a (re)start gets no call either.
- **Label.** The sign of the mark's move from the tell to 7 ticks later. That is the end of the burst, before the unwind that the starter warns about. Agreement with the burst itself is reported as a check.

### Out-of-sample evidence (`python Phase5/tells_train.py`)

Fitted on sessions 0–139; scored on sessions 140–199, which the table never saw. Ticks within 60 of a scheduled print are excluded.

| | accuracy |
|---|---|
| model vs the 7-tick move | **84.3%** on 29,247 calls (74% of tells get a call) |
| model vs the desk's burst at t+3 | 84.6% on 19,493 |
| worst / 5th pct / median test session | 81.4% / 82.4% / 84.2% |
| 5-fold, grouped by session | 84.5, 84.3, 83.9, 84.4, 84.8% |
| baseline: follow the tell's side | 50.1% |
| baseline: 10-tick momentum | 54.2% |

`python Phase5/tells_replay.py` runs the **live** code (`TellTracker`) over the test sessions fill by fill, as the socket delivers them: **83.9%** on 32,365 calls, worst session 81.0%.

### How it trades

- Called tell → IOC 10 bps through the touch, on the tell's venue, within 2 ticks (later calls are dropped: the burst is under way). Signed mark move after a call: +12 bps at t+3, **+34 bps at t+7**, +22 by t+10. Crossing both ways with an exit at t+7 nets about +14 bps before fees.
- Exit 6 ticks after the last entry (order out about t+7). A new opposite call flips the position in one order, so every order points the way of the latest call.
- Size: $1,500 a call where the venue's taker fee ≤ 15 bps; **1 share** above that. A fee budget ($1,500, accruing over the 3 hours, `TELL_FEE_BUDGET`) keeps the spend away from the session stops. At 200 bps it still buys about 120 graded round trips.
- Sells need stock or borrow: the locate cap is 600 shares market-wide in the finale. With no borrow left a sell call is skipped (counted in `STATS` as `no-borrow`).

## News

- `score(text) → [-1, +1]`, in three passes:
  1. Signed **twist patterns** run first, and the text they match is removed: "loss smaller than feared", "fails to miss", "short interest falls", "regulators close … probe with no action", "outlook revised from negative to stable", "growth stalls", "auditor flags doubts". Each is mirrored in the opposite direction.
  2. The **phrase lexicon** ("raises guidance", "opens probe", …).
  3. **Single words**, with a negation window: "denies fraud" counts half, reversed.

  Look-alike routine phrases ("record date", "careers site", "hearing postponed", "a beat and a miss in equal measure") are stripped before scoring. Routine-corporate markers damp weak scores. The threshold is 0.3 (`NEWS_THRESHOLD`). Scoring takes about 30 µs a headline.
- Trades `NEWS_NOTIONAL` ($6,000, scaled by |score|; $600 on a venue charging over 15 bps), 25 bps through the touch, and holds for 120 ticks. The grade counts the net order side between the headline and the move (about a minute), so the exit comes after that window. Reaction time is logged per headline. In the local smoke test the order went out 1 ms after the event.
- `NEWS_MODEL=finbert` puts FinBERT behind the same interface, in a worker thread. Its answer is used only if it arrives within 2 ticks; otherwise the lexicon's call stands. Needs `pip install transformers torch`.

### Practice set (`python Phase5/news_eval.py week9/finale_headlines_practice.csv`)

1,000 labelled headlines: 788 directional, 212 neutral.

| lexicon | right direction (directional) | neutral traded |
|---|---|---|
| before tuning: unseen wording, the honest estimate | 93.1% (83% traded) | 6.1% |
| after adding the patterns from its misses: in-sample | 100% | 0% |
| bar | ≥ 65% on ≥ 20 | < 40% |

The tuned number is in-sample, because the patterns were written from this set's misses. The untuned lexicon had never seen the set, so its score is the fair estimate for new wording, and it already clears both bars by a wide margin.

## Checks

- `pytest tests/test_finale_bots.py` (40 tests, including the practice set against the bars); full suite `pytest tests/` 420 passed.
- `python Phase5/finale_smoke.py`: the real trader seat against a local week-10 venue with a stand-in desk and two headlines. It checks call → order → exit, routine headline skipped, directional headline bought.
