# Homework 9: the finale bot as unattended software

**Team STT_11:** Megan Maloney, Brett Suazo, Hannah Kong
**Bot:** the finale seat `stt_11_trader_1`, i.e. `team.trader.MyTrader` with every role on (signal, probe, ipo, leadlag, ml, tells, news).

| Task | Status | Where |
|---|---|---|
| 1. pytest suite | done | [tests/test_hw_finale_suite.py](../tests/test_hw_finale_suite.py) |
| 2. Kill switch | done | [team/trader.py](../team/trader.py) `_decide()`, [team/risk.py](../team/risk.py), [tests/test_hw_kill_switch.py](../tests/test_hw_kill_switch.py) |
| 3. CI | done | [.github/workflows/checks.yml](../.github/workflows/checks.yml), [green run](https://github.com/bsuaz11/STT_11/actions/runs/49013356085) |
| 4. Integrated offline run | done | [run_finale_session.py](run_finale_session.py), [artifacts/](../artifacts/) |
| 5. Run-book | done | [RUNBOOK.md](RUNBOOK.md), [tests/test_hw_runbook.py](../tests/test_hw_runbook.py) |
| 6. Git flow | done | [TASK6_HANDOFF.md](TASK6_HANDOFF.md) |

Run everything (no network): `make test`, or with coverage
`PYTHONPATH=engine:. python -m pytest tests/ -q --cov=team --cov-fail-under=70`
Result (after Task 5): **477 passed, 6 skipped; coverage on `team/` 82.26%**.

---

## 1. Test suite

[tests/test_hw_finale_suite.py](../tests/test_hw_finale_suite.py): 36 cases from 12 test functions. Shared setup is in fixtures (`clock`, `bot`, `long_aapl`, `wired`), and repeated cases use `@pytest.mark.parametrize`.

| Requirement | Test(s) |
|---|---|
| Signal math on hand-built inputs | `test_headline_score_has_the_right_sign` (5 headlines); `test_a_negator_flips_and_weakens_the_word_after_it` |
| Position / P&L accounting | `test_position_book_entry_price` (add, trim, flip, flat); `test_session_pnl_is_equity_against_the_opening_baseline`; `test_equity_marks_positions_at_the_venue_mark` |
| Empty / one-sided / zero / NaN book | `test_a_broken_book_never_raises_and_never_sends_a_bad_price`: 5 books × flat or long |
| Insufficient cash | `test_gate_never_spends_cash_the_seat_does_not_have` (4 cash levels) |
| `None` from `on_tick` | `test_a_strategy_returning_none_leaves_the_sim_account_untouched` |
| Failure injection | `test_a_stop_that_fires_into_a_dead_book_waits_instead_of_raising`: the book vanishes or goes NaN while a stop wants out |
| Async (`@pytest.mark.asyncio`) | `test_only_a_sane_price_reaches_the_socket`: through `TakerBot._place_order` |
| Simulator integration | `test_the_finale_bot_runs_a_whole_sim_session_and_stays_flat` |
| Determinism | `test_session_is_deterministic_under_a_seed` |

**A bug the suite found.** A NaN is truthy in Python. When a position stop fired while the book showed a NaN bid, the bot built `sell 100 AAPL @ nan`, and `gate()` let it through. A NaN mark could also make equity NaN, which silently disables the daily-loss stop, because every `pnl <= -limit` comparison is then False. The fix is `_good_px()` in `team/trader.py`, used by `gate()`, `_close()` and `_mark()`. With the fix removed, 4 of these tests fail.

**Running the finale bot offline.** [team/sim_adapter.py](../team/sim_adapter.py) (`SimFinaleBot`) runs the real `MyTrader` inside `sim.session`. It takes its clock from the sim's tick count (so runs are deterministic), opens the session, feeds the venue marks and the touch, and sends every order through `gate()`. **Offline, the bot stays flat.** Every edge it has needs data the simulator does not produce: desk tells and the NEWS tape (finale only), the hidden lead-lag links, a probe on MSFT (not a sim symbol), and an ML model trained on arena books, which called "flat" on all 396 of its sim decisions. The integration test asserts exactly that, rather than hiding it.

**Note on seeds.** The engine makes every price a pure function of symbol and tick (`engine/plugins/securities/defaults.py`), so `SimSession`'s `seed` does not change the market. The determinism test checks that the same seed gives the same net worths and the same price path.

---

## 2. Kill switch

**Where:** at the top of `MyTrader._decide()`, which is the first thing `on_tick` calls. Only halt bookkeeping runs before it, because the flatten needs to know what is halted. The guard is followed by tells, signal and every other role. Limits are in `TRADER_LIMITS` in [team/risk.py](../team/risk.py), and the reasoning behind each number is in [Phase3/RISK.md](../Phase3/RISK.md).

| Limit | Value (trader seat, $100k) | Enforced in | Action |
|---|---|---|---|
| Max position per symbol | 830 shares a seat (team ≤ 980 under the venue's 1,000) | `gate()` → `_seat_caps()` | shrink or drop the order |
| Max gross notional | 2.0 × equity (net 1.6×) | `gate()` → `risk.check()` → `notional_room()` | shrink or drop the order |
| Daily-loss stop | −5% of capital = −$5,000 session P&L | `risk.update()` → `SessionStop` → `kill.trip("session_loss", flatten=True)` | one closing IOC a tick, largest position first; then `None` for the rest of the session |

The trip latches. Recovering P&L does not release it; only the next `SESSION_OPEN` does.

**Tests:** [tests/test_hw_kill_switch.py](../tests/test_hw_kill_switch.py), 16 cases.

- **The threshold is exact.** −$4,900 does not trip; −$5,000, −$7,000 and −$50,000 do.
- **It fires and stays fired.** Both a one-tick gap (AMD −16%) and a slow bleed (−$400 a tick) lead to the same sequence: both positions are sold in full, never past flat, and then 300 ticks of `None`. That holds even after the market rips back and P&L turns positive. The signal role is replaced by a greedy one that always wants to buy, and its call count stops growing at the trip, which shows the guard returns before any signal logic.
- **Only a new session re-arms it.**
- **Caps.** Position cap: 4 cases, from inside the cap to at it. Gross notional: 4 cases, from empty to exactly 2.0×.
- **End to end in the simulator.** The finale bot runs with a −$100 limit and a role that round-trips AAPL every tick. The stop trips at tick 78 at −$101.78. At tick 79 the bot sells the 5 shares it still holds, then sends nothing for the last 321 ticks.

**Proof the tests constrain behaviour.** With the guard's two early returns disabled, 4 tests fail: flatten-then-silent (gap and bleed), only-next-session-rearms, and the simulator run.

---

## 3. CI

[.github/workflows/checks.yml](../.github/workflows/checks.yml) runs on every push and pull request (GitHub Actions, Ubuntu, Python 3.11):

```yaml
- run: pip install -r requirements.txt pytest-cov
- run: PYTHONPATH=engine:. python -m pytest tests/ -q --cov=team --cov-fail-under=70   # make test + coverage floor
- run: PYTHONPATH=engine:. python -m sim.session                                       # make sim: offline end-to-end smoke
```

It also checks that every bot module imports, including `team.sim_adapter`. `make sim` and `python -m sim.session` run the same entry point (`sim.session.main`). The finale bot itself runs in the simulator inside the pytest step: the integration, determinism and kill-switch simulator tests.

**Green run:** <https://github.com/bsuaz11/STT_11/actions/runs/49013356085> (commit `f281949`, 59 s)

| | |
|---|---|
| Tests | 466 passed, 7 skipped |
| **Coverage, `team/`** | **81.69%** (floor 70%) |
| Smoke | `sim.session` ran 3,600 ticks offline and printed its leaderboard |

CI shows one more skip than a laptop does: the week-0 smoke check needs a team token from `.env`, which is never committed.

![Green CI run](ci_green.png)

---

## 4. Integrated offline run

**Unlock level.** The finale bot claims **Level 6** (full markets). It routes every order to the best venue after fees, across the primary and secondary exchanges: multi-venue smart order routing, OPTION F, in [`route()` in team/venues.py](../team/venues.py#L148), called from [`TakerBot._route()` in team/trader.py](../team/trader.py#L2134). It also trades an offline-trained ML signal (OPTION E, [`MLSignal` in team/ml_signal.py](../team/ml_signal.py#L101)) and the week-8 lead-lag links ([team/leadlag.py](../team/leadlag.py#L129)).

**The run.** [run_finale_session.py](run_finale_session.py) runs the assignment's session exactly, with `MyBot` = [`SimFinaleBot`](../team/sim_adapter.py) (the finale seat, every role on):

```python
result = SimSession().run(n_ticks=2000, seed=7, symbols=["AAPL", "NVDA", "TSLA"],
                          strategies=[("my_finale_bot", as_signal_fn(SimFinaleBot()))])
result.print_summary(); result.to_csv("artifacts/finale_session.csv"); result.plot_pnl()
```

Reproduce it with `PYTHONPATH=engine:. python homework9/run_finale_session.py` (about 8 s, no network, deterministic).

**Committed artifacts:** [finale_session.csv](../artifacts/finale_session.csv) (trade log), [finale_session_summary.txt](../artifacts/finale_session_summary.txt) (`print_summary()` and `plot_pnl()` output), [finale_pnl.png](../artifacts/finale_pnl.png), [finale_metrics.json](../artifacts/finale_metrics.json).

| Metric | Value |
|---|---|
| Total return | +0.0000%  ($100,000.00 → $100,000.00) |
| Volatility of returns (per tick) | 0.000000 |
| Sharpe-like (mean/vol × √n, per session) | n/a (no variance: flat all session) |
| Max drawdown | 0.0000% |
| Season score (`score_equity`, risk_adjusted) | -1.0000 on the per-tick path; -1.0000 sampled every 60 ticks (the season cadence) |
| Turnover (traded notional / start equity) | 0.0000×  ($0.00, 0 fills) |
| Fees: taker cost | $0.00 |
| Fees: maker rebate earned | $0.00  (the sim pays no rebates; maker fees paid $0.00) |

Orders: 0 sent, 0 blocked by gate(), over 6000 on_tick calls. ML model: 0 calls in 396 decisions. Kill switch: never tripped.

![Finale bot net worth, offline](../artifacts/finale_pnl.png)

**Reading the table honestly.**

- **The bot stays flat offline, by design of its edges, not by accident.** Everything it trades needs data the simulator does not produce: desk tells and the NEWS tape (finale only), the hidden lead-lag links, a probe on MSFT (not a sim symbol), and the ML model, which was trained on arena books and called "flat" on every one of its 396 sim decisions. Nothing was blocked by the risk layer (0 orders blocked by `gate()`), and the kill switch never tripped, so the zeros are the bot choosing not to trade. They are not a guard misfiring. The trade log CSV is therefore empty apart from its header. The simulator's own broker did not trade either.
- **Why the season score is −1, not 0.** `score_equity` scores return *above* the risk-free rate idle cash earns in the arena (0.012% per 60-tick snapshot), over a volatility floor equal to that same rate. The simulator pays no interest on cash, so a flat book trails the risk-free drift by exactly one floor unit: (0 − 0.012%) / 0.012% = −1. In the arena, idle cash earns the rate and scores about 0. The formula is built so that doing nothing cannot win the season.
- **Fees.** The simulator charges a flat 0.1% per trade, half to each side, and pays **no maker rebate**. Every bot order goes in as an IOC/market order, so any fee would be taker cost. With no trades, both are $0.
- **Sharpe-like** is undefined, because volatility is exactly 0.
- **Where the risk layer is shown working under loss:** Task 2's simulator test, where the stop trips at −$101.78 and then stays silent.

**`make test` / `make sim`:** both pass. Full output: [make_test_output.txt](make_test_output.txt) (**467 passed, 6 skipped**) and [make_sim_output.txt](make_sim_output.txt) (3,600-tick offline session, exit 0).

---

## 5. Run-book

**[RUNBOOK.md](RUNBOOK.md)**: one page, two failures, each as symptom → diagnosis → action, with the exact log lines and operator commands.

| Failure | Regression tests ([tests/test_hw_runbook.py](../tests/test_hw_runbook.py)) |
|---|---|
| "My bot disconnected" | `test_1a`: the real `TraderBot.run` reconnect loop against a fake socket that closes cleanly, closes abnormally, is unreachable and throws. It redials every time, rebuilds the book, re-reads the portfolio. `test_1b`: a reconnect storm trips the kill switch and it cools off by itself. `test_1c`: a silent feed stops orders until data returns. `test_1d` (×2): a restart restores open exit plans and ignores a stale state file. |
| "The book disappeared / the price went stale" | `test_2a` (×5): a quote older than 5 s is never routed, and the order goes as soon as a fresh one arrives. Plus the finale suite's dead-book failure-injection test. |

**A second bug found and fixed.** With a single venue, `TakerBot._route()` sent orders straight to the primary without checking the quote's age. An order priced off a **2-minute-old** quote reached the wire. The primary now gets the same 5 s rule (`STALE_SEC`) that `route()` applies to the other venues. With the fix removed, 3 of the `test_2a` cases fail.


## 6. Git flow

- **Protection:** `main` and `develop` require a pull request, 1 approval and the `test` check, with no bypass for admins: [protect_main_and_develop.png](protect_main_and_develop.png).
- **Feature PR** (what / why / how tested / rollback): https://github.com/bsuaz11/STT_11/pull/39. CI went red on the tests-only commit ([pr_red.png](pr_red.png)) and green after the implementation ([pr_green.png](pr_green.png)), and a teammate who is not the author approved it ([pr_approval.png](pr_approval.png)). The flag `STT_MAX_ORDER_NOTIONAL` is off by default; [tests/test_hw_feature_flag.py](../tests/test_hw_feature_flag.py) proves the OFF path is unchanged.
- **Release and hotfix:** `release/v1.1.0` merged into `main`, tagged `v1.1.0` with its [CHANGELOG.md](../CHANGELOG.md) line, and merged back into `develop`. `hotfix/v1.1.1` branched off `main` (CI actions on Node 24, plus removing notional-cap lines duplicated during the feature work), tagged `v1.1.1` (PATCH), and merged into `develop`.
- **Tags** (`git tag -n1`):

- **Graph:** [git_graph.txt](git_graph.txt) (`git log --graph --oneline --decorate --all`).
