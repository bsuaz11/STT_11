# Phase 4 — Operations (STT_11)

**Team:** Megan Maloney, Brett Suazo, Hannah Kong · **Seats:** `stt_11_trader_1`, `stt_11_broker_1` · **Evidence:** `Phase4/results/`

## 1. What we optimised
We profiled the trader's decision path by replaying recorded tapes through the real `MyTrader` (all five roles), the engine's `MarketData` and `parse_message`. The script is `profile_hot_path.py`. Method: `perf_counter_ns` around each stage, 7 runs after one warm-up run, median of each statistic. The "before" numbers are commit `d322b36` in a separate worktree. The cProfile dumps are in `results/profile_*_cprofile.txt`.

| `decide` = `on_tick` + `gate` (µs: mean / p50 / p99 / max) | Before | After, log off | After, log on |
|---|---|---|---|
| Session 8 tape (Nov 20, 3,828 calls) | 40.6 / 31.0 / 223 / 448 | **18.4 / 17.9 / 62 / 80** | 28.1 / 32.2 / 85 / 166 |
| Session 6 tape (Nov 6, 4,302 calls) | 26.2 / 29.5 / 72 / 553 | **16.5 / 16.8 / 49 / 108** | 25.4 / 31.2 / 72 / 144 |

The full table, including parse, book and per-tick stages, is in `results/profile_table.md`. Three changes, each found with cProfile:
1. **ML inference.** sklearn's `predict_proba` cost 144 µs per call on 10 rows. A numpy forward pass (scaler, then `X·Wᵀ+b`, then softmax) takes 6 µs. It is enabled only if it reproduces the pipeline on the artifact's 500 recorded sample rows (|Δp| ≤ 1e-12, same argmax); otherwise the bot keeps calling sklearn. The measured difference was 0.0. This is most of the p99 gain.
2. **Kill-file poll.** Two `open()` calls that raised `FileNotFoundError` every tick, about 40 µs, about 30% of `decide`. It is now one `stat()` of the kill folder: creating or deleting a file changes the folder's mtime. The files are still read while that mtime is under 2 s old, because Linux stamps mtimes with a coarse clock (CI caught this).
3. **`_marks()`**, called twice per decision, no longer builds a set on every call.

The rolling statistics were already incremental (O(1) running sums, EMAs, ring buffers), so we left them alone. One change was measured but not applied: a scalar RSI in `team/ml_features.py`. It is bit-identical on 100k inputs and cuts book handling 8.5 → 4.9 µs, but that file's hash is pinned in the HW8 model artifact, so changing it would mean retraining the submitted model. The decision log costs about 10 µs per decision on average, about 20 µs per one-second tick. We keep it on. "Passed gate" fell from 97 to 92 on the session 8 tape because of the LUNA fix below.

## 2. What we instrumented
`team/decision_log.py` writes one JSON line per decision for each seat (`<seat>.decisions.jsonl`, next to the text log):
- `tick`: once per exchange tick (equity, session P&L, cash, positions, risk state, halts, each role's open trades).
- `signal`: which role proposed what.
- `gate`: shrunk or blocked, with the reason.
- `order`: venue, route reason, or held for quota.
- `fill`: venue and the role it belongs to.
- `reject`, `risk` (state transitions), `event`, `board`, `quote` (broker), `stats` and `conn`.

`scripts/decisions.py` reads the logs:
- `at <log> 14:32` (or `--tick N`): the state and every decision around that moment.
- `summary`: reconstructs a session.
- `watch`: a live health panel; `run_week8.sh` prints the command.

Sample session log (a simulated week-8 session with the same roles): `results/sim_week08_decisions.jsonl`, with `sim_week08_summary.txt`, `sim_week08_at_t717.txt` (an NFLX stop), `monitor_frame.txt` and a screenshot of the panel, `monitor.png`. On the real Nov 20 market tape: `results/session8_replay_decisions.jsonl`.

## 3. CI
`.github/workflows/checks.yml` runs `pytest tests/ -q` and the import check, now including `team.trader` and `team.broker`. Locally the suite passes on Python 3.11.16 with `requirements.txt`, as in CI: 380 passed, 1 skipped (no API key). `tests/test_phase4_ops.py` covers this phase. CI run, green on `1489c39`: https://github.com/bsuaz11/STT_11/actions/runs/46558829263. The first push failed: a new test assumed the `.env` venue name, which CI doesn't have. Screenshot: `results/ci_green.png`.

## 4. Upgrades: did they pay?
- **Multi-venue (built).** Session 8: every opening IOC went to the 7–15 bps student venues, never to the 400-bps primary. Closes went where the position was held, which meant the primary for the kill-switch flatten. The broker stood aside on the primary (makers paid 100 bps there) and quoted four student venues.
- **ML (built, not live).** The walk-forward evaluation and fallbacks are in `homework_8/HW8.md`. The `ml` role was not running on Nov 20 (the seat's roles were `ipo, leadlag, probe, signal`), so there is no live evidence for it.
- **Shop, purchase window 2 (Nov 13): $175k locate desk + $150k message-quota doubling. It did not pay.** There were zero borrow rejects in sessions 7 and 8, so the locate was never needed. The broker kept its own 5 messages/s budget after the venue doubled our quota to 16 per tick, and we had 0% rate-limited messages before and after. Lesson: adapt the budget to the venue's quota, and buy only against a measured constraint.

## 5. Replay evidence (official tapes through `scripts/replay_session.load`, joined with our live logs: `replay_evidence.py`)
- **Session 7 (`results/replay_session7.txt`).**
  - 9/9 flashes got an order on the flashed symbol within 5 s, with a 0 ms in-process reaction.
  - None filled: the required edge was 415 bps, two 200-bps fees plus a buffer.
  - Quota rejections: 0%. Connected: trader 100%, broker 99.9% (one 3 s reconnect).
  - Cancel fees about $94.50. The broker sent 1,923 cancels, 33 of them `ORDER_NOT_FOUND` and unbilled, so about 1,890 × $0.05. Each requote cancels a 3-level ladder, and requotes happen only when the centre moves at least half the half-width, at 5 messages/s.
- **Session 8 (`results/replay_session8.txt`).**
  - Opening orders went to the student venues and the probe kept the primary in use.
  - The LUNA bid was placed. Connected 100%.
  - **Lead-lag: 6 follower orders, 6/6 in the predicted direction, below the 10 needed.** At 15:46:10 the session hard stop fired (−$5,094, beyond 5% of $100k capital). The cause was inventory carried into the block (NFLX, META, a short in AAPL), not new trades. The kill switch then latched for the rest of the block. The stop did its job, but it was sized on $100k while the seat held $227k of equity. That is the threshold to revisit.

## 6. LUNA IPO decision (Nov 20)
- **What we did.** Following the rule from our first listing (Phase 1: bid the top of the range, a size whose full allocation is a small share of cash, never inflated to beat the scale-down) and from VLTA in week 6 (2.4× oversubscribed, about 169 of a 400 bid, broke issue $34 → $31, the 4% stop took us out, −$1,028), we bid **348 at $52** (8% of cash).
- **What happened.**
  - LUNA was 1.77× oversubscribed and we got 207 shares. That is above the 197 that 3,000 ÷ 5,302 would give, so the venue's allocation rule isn't plain pro-rata.
  - LUNA listed at $52 and ran to $63.28 within the first minute.
  - The latched kill switch sold the allocation at an average $62.51: **+$2,180 gross, about +$1,550 after the primary's 400 bps**.
- **What we learned.**
  - Pricing at the top of a 1.8× book left upside on the table. This time the size limit cost us upside rather than protecting us.
  - The replay exposed a bug. With 1–2 s venue latency, the flatten re-sent sells before earlier fills arrived and sold 23 shares past flat, about $110 to buy back. Fixed: a close is now capped at position minus shares in flight, which stay counted for 3 ticks. Regression test: `test_a_close_never_sells_past_flat_while_an_earlier_close_is_in_flight`.
