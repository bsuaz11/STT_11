# Changelog

## v1.1.1 (2026-12-12)
CI: move to Node 24 actions (checkout v5, setup-python v6). Remove the duplicated notional-cap lines in team/trader.py (no behaviour change).

## v1.1.0 (2026-12-12)
HW9: pytest suite (failure injection, async, sim integration, determinism), kill switch first in on_tick with tests, CI with a 70% coverage floor and sim smoke, offline risk-adjusted run, run-book; fixes for NaN-priced and stale-quote orders; optional per-order notional cap (STT_MAX_ORDER_NOTIONAL, off by default).
