#!/usr/bin/env python
"""
Phase4/sim_session_log.py — a full week-8 session with the decision log on.

Runs the real trader seat (team/trader.py with stt_11_trader_1's roles:
signal, probe, ipo, leadlag, ml) inside the course simulator (the production
matching engine on a virtual clock, with house bots) on the week-8 calendar:
GOOGL earnings t300, the LUNA bookbuild t150–450 and listing t550, NFLX
earnings t700, the market-wide print t1000, and the hidden lead-lag links.
The seat writes its structured decision log (team/decision_log.py) exactly
as it does live; this script only adds the `order` line that TakerBot writes
live (the simulator sends orders through its own adapter).

    PYTHONPATH=engine:. python Phase4/sim_session_log.py [--seed 3] [--ticks 1400]

Writes Phase4/results/sim_week08_decisions.jsonl (the sample session log)
and prints the record counts. scripts/decisions.py reads it.
"""

from __future__ import annotations

import argparse
import collections
import json
import logging
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "engine")]
# The engine reads the season folder at import time: set it before any import.
os.environ.setdefault("SEASON_DIR", str(ROOT / "season"))
os.environ.setdefault("SEASON_PERSIST", "false")

import Phase2.sim_harness as sh  # noqa: I001  (must load before sim.arena)
from sim.arena import HeadlessArena
from team.decision_log import DecisionLog
from team.trader import SEAT_ROLES

RESULTS = pathlib.Path(__file__).resolve().parent / "results"
SEAT = "stt_11_trader_1"
OUT = RESULTS / "sim_week08_decisions.jsonl"

_init = sh.SeatBot.__init__
_order = HeadlessArena.order


LOGS: list[DecisionLog] = []


def _with_log(self, *a, **k) -> None:
    _init(self, *a, **k)
    t = self.trader
    t.dlog = DecisionLog(OUT, t.team_id, t.clock.now)
    LOGS.append(t.dlog)


async def _logged_order(self, bot, symbol, side, qty, price, order_type="ioc", *a, **k):
    dlog = getattr(getattr(bot, "trader", None), "dlog", None)
    if dlog is not None:
        dlog.write("order", status="sent", type=order_type, symbol=symbol, side=side,
                   qty=qty, px=price, venue="primary", route="simulator (one venue)")
    return await _order(self, bot, symbol, side, qty, price, order_type, *a, **k)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument("--seed", type=int, default=3)
    ap.add_argument("--ticks", type=int, default=1400)
    args = ap.parse_args()
    logging.basicConfig(level=logging.WARNING)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.unlink(missing_ok=True)
    sh.SeatBot.__init__ = _with_log
    HeadlessArena.order = _logged_order
    s = sh.run_session(args.seed, week=8, ticks=args.ticks, roles=set(SEAT_ROLES[SEAT]),
                       taker=0.0010, rebate=0.0)
    for log in LOGS:
        log.close()
    recs = [json.loads(line) for line in OUT.read_text().splitlines()]
    kinds = collections.Counter(r["kind"] for r in recs)
    print(json.dumps({"seed": args.seed, "ticks": args.ticks, "pnl": round(s.pnl, 2),
                      "orders": s.orders, "rejects": s.rejects, "ipo_bids": s.ipo_bids,
                      "lines": len(recs), "kinds": dict(kinds), "file": str(OUT.relative_to(ROOT))},
                     indent=2))


if __name__ == "__main__":
    main()
