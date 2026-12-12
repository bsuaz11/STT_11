# Homework 9: the finale bot as unattended software

**Team STT_11:** Megan Maloney, Brett Suazo, Hannah Kong
**Bot:** the finale seat `stt_11_trader_1`, i.e. `team.trader.MyTrader` with every role on (signal, probe, ipo, leadlag, ml, tells, news).

| Task | Status | Where |
|---|---|---|
| 1. pytest suite | done | [tests/test_hw_finale_suite.py](../tests/test_hw_finale_suite.py) |
| 2. Kill switch | done | [team/trader.py](../team/trader.py) `_decide()`, [team/risk.py](../team/risk.py), [tests/test_hw_kill_switch.py](../tests/test_hw_kill_switch.py) |
| 3. CI | done | [.github/workflows/checks.yml](../.github/workflows/checks.yml), [green run](https://github.com/bsuaz11/STT_11/actions/runs/49013356085) |
| 4. Integrated offline run | to do | |
| 5. Run-book | to do | |
| 6. Git flow | to do | |

Run everything (no network): `make test`, or with coverage
`PYTHONPATH=engine:. python -m pytest tests/ -q --cov=team --cov-fail-under=70`
Result: **467 passed, 6 skipped; coverage on `team/` 81.7%**.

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
