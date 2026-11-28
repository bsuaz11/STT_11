#!/usr/bin/env python
"""
homework_8/sim_smoke.py — the ml role end to end in the course simulator.

    PYTHONPATH=engine:. python homework_8/sim_smoke.py [--seed 1] [--ticks 1400]
    STARTING_SHARES=0 PYTHONPATH=engine:. python homework_8/sim_smoke.py   # no share grants

With the default 20-share grant per name, a print that moves a granted name
past the 4% position stop puts it on a 60-tick cool-down (team/risk.py), and
that blocks the ml role in exactly the names it wants to trade. STARTING_SHARES=0
removes the grant so the whole entry -> fill -> exit cycle is visible.

Runs the real team/trader.py seat (roles={"ml"} only) against the real
matching engine and house bots on a virtual clock (Phase2/sim_harness.py),
week-8 rules, 10 bps taker fee. It checks the PLUMBING, not the edge: the
artifact loads once at construction, features update per snapshot, calls
become IOCs that pass gate(), fill, and are closed k ticks later; the
per-tick timing and the drift monitor are reported. The simulator's house
bots are not the market the model was trained on, so its P&L here is not
an out-of-sample result (that is homework_8/backtest_oos.py).
"""

from __future__ import annotations

import argparse
import collections
import json
import logging
import os
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "engine")]

import Phase2.sim_harness as sh
from Phase2.sim_harness import run_session

SEATS: list = []
_init = sh.SeatBot.__init__


def _keep(self, *a, **k):            # keep a handle on the seat to read its ML state after the run
    _init(self, *a, **k)
    SEATS.append(self)


sh.SeatBot.__init__ = _keep


class Tap(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        msg = record.getMessage()
        if msg.startswith(("ML", "STATS", "Gate", "Risk", "POSITION", "LEADLAG")):
            self.lines.append(msg)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--ticks", type=int, default=1400)
    args = ap.parse_args()
    logging.basicConfig(level=logging.WARNING)
    tap = Tap()
    for name in ("team.trader", "team.ml_signal"):
        lg = logging.getLogger(name)
        lg.setLevel(logging.INFO)
        lg.addHandler(tap)
    s = run_session(args.seed, week=8, ticks=args.ticks, roles={"ml"}, taker=0.0010, rebate=0.0)
    kinds = collections.Counter(re.match(r"(ML \w+)", ln).group(1) for ln in tap.lines
                                if re.match(r"ML \w+", ln))
    out = {"seed": args.seed, "ticks": args.ticks,
           "starting_shares": os.environ.get("STARTING_SHARES", "20 (engine default)"), "pnl": round(s.pnl, 2), "fees": round(s.fees, 2),
           "orders": s.orders, "max_position": s.max_position, "rejects": s.rejects,
           "log_counts": dict(kinds),
           "ml_summary": SEATS[0].trader.ml.summary() if SEATS and SEATS[0].trader.ml else None,
           "ml_status": SEATS[0].trader.ml.status if SEATS and SEATS[0].trader.ml else None,
           "first_lines": tap.lines[:12]}
    print(json.dumps(out, indent=2))
    res = ROOT / "homework_8" / "results"
    res.mkdir(parents=True, exist_ok=True)
    (res / "sim_smoke.json").write_text(json.dumps(out, indent=2))
    (res / "sim_smoke_log.txt").write_text("\n".join(tap.lines))


if __name__ == "__main__":
    main()
