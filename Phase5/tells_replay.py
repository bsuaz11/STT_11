"""
Phase5/tells_replay.py — run the LIVE tell code over the history, fill by fill.

    python Phase5/tells_replay.py [week9/week09_history] [--sessions 140-199]

Feeds every print of the chosen sessions to team.tells.TellTracker exactly as
the socket would deliver them (one message per fill, the fills of one tick a
millisecond apart, one second per tick) and scores each call against the
mark's move over the next 7 ticks. This checks the grouping of split fills and
the artifact together, on sessions the table was not fitted on.
"""

from __future__ import annotations

import argparse
import pathlib
import sys
from collections import defaultdict

import duckdb
import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from team.tells import TellTracker

HORIZON = 7


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("history", nargs="?", default=str(ROOT / "week9" / "week09_history"))
    ap.add_argument("--sessions", default="140-199")
    a = ap.parse_args()
    lo, hi = (int(x) for x in a.sessions.split("-"))
    con = duckdb.connect()
    trades = con.execute(f"""SELECT session, tick, symbol, quantity, buyer_id, seller_id
        FROM read_parquet('{a.history}/trades/*.parquet') WHERE session BETWEEN ? AND ?
        ORDER BY session, tick""", [lo, hi]).fetchall()
    marks = {}
    for s, t, sym, m in con.execute(f"""SELECT CAST(session AS INT), tick, symbol, mark
            FROM read_parquet('{a.history}/books/*/*.parquet', hive_partitioning = 1)
            WHERE CAST(session AS INT) BETWEEN ? AND ?""", [lo, hi]).fetchall():
        marks[(s, sym, t)] = m

    hits = defaultdict(int)
    total = defaultdict(int)
    per_session: dict[int, list] = defaultdict(lambda: [0, 0])
    tracker, cur = None, None
    seen = called = 0

    def judge(tells, session):
        nonlocal seen, called
        for tl in tells:
            seen += 1
            if not tl.direction:
                continue
            called += 1
            m0, m1 = marks.get((session, tl.symbol, int(tl.tick))), marks.get((session, tl.symbol, int(tl.tick) + HORIZON))
            if m0 is None or m1 is None or m1 == m0:
                continue
            ok = int(np.sign(m1 - m0) == tl.direction)
            hits[tl.qty] += ok
            total[tl.qty] += 1
            per_session[session][0] += ok
            per_session[session][1] += 1

    last_tick = None
    for s, t, sym, q, buyer, seller in trades:
        if s != cur:
            if tracker is not None:
                judge(tracker.flush(1e12, force=True), cur)
            tracker, cur, last_tick, k = TellTracker(), s, None, 0
        if t != last_tick:                      # a new second: everything older is judged
            judge(tracker.flush(float(t)), s)
            last_tick, k = t, 0
        k += 1
        tracker.on_trade("primary", sym, q, buyer, seller, tick=float(t), wall=t + k * 0.001)
    judge(tracker.flush(1e12, force=True), cur)

    n = sum(total.values())
    acc = sum(hits.values()) / max(1, n)
    ps = [h / c for h, c in per_session.values() if c]
    print(f"sessions {lo}-{hi}: {seen:,} tells seen, {called:,} called ({called / max(1, seen):.0%})")
    print(f"live-code accuracy vs the {HORIZON}-tick move: {acc:.1%} on {n:,} "
          f"(per session min {min(ps):.1%}, median {np.median(ps):.1%})")
    print("by size: " + "  ".join(f"{q}: {hits[q] / total[q]:.1%}" for q in sorted(total)))


if __name__ == "__main__":
    main()
