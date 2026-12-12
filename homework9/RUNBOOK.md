# Run-book: the finale trader (`stt_11_trader_1`)

For whoever is watching the bot during a live block. Two failures, each as **symptom → diagnosis → action**. Each is reproduced by a regression test in [tests/test_hw_runbook.py](../tests/test_hw_runbook.py).

**Before anything else:** `python scripts/decisions.py watch` shows the live health panel: equity, session P&L, positions, risk state, halts. If in doubt, stop new orders with `python scripts/kill_switch.py on`; add `--flatten` to also close everything. Release it with `python scripts/kill_switch.py off`.

---

## 1. "My bot disconnected"

**Symptom.** One of these lines appears in the seat log (`Phase5/logs/<run>/stt_11_trader_1.log`):

```
Exchange connection closed: … — reconnecting in 3s          (abnormal close)
Exchange closed the connection — reconnecting in 3s         (venue restarted: clean close)
Could not reach exchange: … — retrying in 3s                (host down / wrong address)
```

On the panel, the `tick` records stop or the equity stops moving. If it keeps happening: `KILL SWITCH ON [reconnects] … until tick N`.

**Diagnosis.**

| What you see | What it means |
|---|---|
| One line, then trading resumes | A blip. The bot redialled by itself (every 3 s), rebuilt its book view and re-read cash and positions from the venue. **Nothing to do.** |
| `KILL SWITCH ON [reconnects]` | Three reconnects within 300 ticks. The link is flaky, so the bot is trading on a stale picture. It stops new orders for 120 ticks, then releases itself. |
| `KILL SWITCH ON [stale_feed]` with no disconnect line | The socket is up but no market data has arrived for 15 ticks. Orders stop until data returns, then it releases itself. |
| Only `Could not reach exchange`, over and over | The venue is down, or the address is wrong. The first log line after start says which venue it dialled and where the address came from (shell, `.env`, default). A stale `EXCHANGE_HOST` in `.env` is the usual culprit. |
| `STANDING DOWN: … Another process has this seat's connection` | Two processes are running the same seat. This one has stopped trading on purpose. |
| `Restored after a restart: plans […], listings […]` | The process was restarted mid-session and picked its open exit plans back up from `Phase2/state/stt_11_trader_1.json`. **Expected.** |

**Action.**

1. **Blip, `reconnects`, `stale_feed`:** wait. All three recover by themselves; watch for `KILL SWITCH released`.
2. **Venue unreachable for more than a minute:** check the address (`grep EXCHANGE_HOST .env`) and the connection (`make test-remote CODE=…`). Tell the instructor if the venue itself is down. Positions are held at the venue while we are away, so if the session P&L was already near the −3% soft stop, consider `kill_switch.py on --flatten` as soon as the bot is back.
3. **Standing down:** find the extra process (`ps aux | grep team.trader`) and stop it. Then restart the seat (`TEAM_ID=stt_11_trader_1 python -m team.trader`). It reloads its state file.
4. **Crashed process:** restart it the same way. Exit plans less than one block old (3,600 ticks) are restored; older ones are ignored as another session's.

**Regression tests**, in [tests/test_hw_runbook.py](../tests/test_hw_runbook.py):

- `test_1a_the_reconnect_loop_survives_every_kind_of_drop`: the real `TraderBot.run` loop against a fake socket that closes cleanly, closes abnormally, is unreachable, and throws an unexpected error. It redials every time, rebuilds the book, re-reads the portfolio, and trips `reconnects` on the third reconnect.
- `test_1b_a_reconnect_storm_trips_the_kill_switch_then_cools_off`
- `test_1c_a_silent_feed_stops_orders_until_data_returns`
- `test_1d_a_restart_mid_session_restores_open_exit_plans` and `test_1d_a_state_file_from_another_session_is_ignored`

---

## 2. "The book disappeared / the price went stale"

**Symptom.** The bot stops trading one symbol while the others carry on, and the log shows one of:

```
Route: primary AAPL quote is 12 s old (> 5 s) — not sending
Gate blocked sell 100 AAPL: bad price nan
Route: no venue can take buy 5 AAPL @ … — dropped
```

On the panel, a position stop is pending (`risk.flatten`) but no `order` follows it.

**Diagnosis.**

| What you see | What it means |
|---|---|
| `quote is N s old` | That symbol's book has frozen at the venue while the socket stays up. An order priced off it would cross a market that has moved, so the bot holds it. |
| `bad price nan` / no order on an empty or one-sided book | The book is gone or corrupt (NaN, zero). A stop that wants out waits for a real bid instead of sending `sell @ nan`. |
| Every symbol frozen at once | Not this failure. It is failure 1 (`stale_feed`). |
| The symbol is halted (`TRADING_HALT` in the log) | Expected. Nothing is sent into a halt. After `TRADING_RESUMED`, new exposure waits 3 ticks and for a two-sided book under 100 bps. |

**Action.**

1. **Do nothing at first.** The bot retries every tick, and the order goes out on the first fresh, sane quote (within 5 s). Exits are never abandoned, only delayed.
2. **If a losing position is stuck behind a frozen book for more than a minute:** the risk is that it gaps against us when the book returns. Check the venue's own screen. If other teams are trading the symbol, our feed is the problem, so restart the seat (failure 1, step 3). If the venue's book is genuinely empty, `kill_switch.py on` stops new exposure everywhere while you wait.
3. **Afterwards:** `python scripts/decisions.py at <log> --tick N` shows what the bot saw and blocked at that moment.

**Regression tests**, in [tests/test_hw_runbook.py](../tests/test_hw_runbook.py) and [tests/test_hw_finale_suite.py](../tests/test_hw_finale_suite.py):

- `test_2a_a_frozen_quote_is_never_routed`: quote ages 0 s, 4 s, 6 s and 120 s; only the first two reach the wire.
- `test_2a_the_order_goes_as_soon_as_a_fresh_quote_arrives`
- `test_a_stop_that_fires_into_a_dead_book_waits_instead_of_raising` (finale suite): the book vanishes or goes NaN while a position stop wants out.

**Both of these were real gaps, found while writing these tests, and both are fixed** in [team/trader.py](../team/trader.py):

- Before: with a single venue, an order priced off a **2-minute-old** quote went straight to the wire. Now the primary gets the same 5 s rule (`STALE_SEC`) that `route()` already applied to the other venues.
- Before: a NaN bid passed `if bid:`, so a stop sent `sell @ nan`. Now `_good_px()` refuses NaN, zero and negative prices.
