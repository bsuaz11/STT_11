#!/usr/bin/env python
"""
Phase4/profile_hot_path.py — time the trader's decision path on a recorded tape.

The live seat does three things with every market message, in this order,
on one asyncio thread (team/trader.py: _WireTap → listen() → MarketData
hooks → the 0.5 s trading loop):

    parse     json.loads + shared.messages.parse_message (pydantic)
    book      MarketData.update_book + the hooks TakerBot adds to it:
              venue_primary.on_book, MyTrader.on_book, MyTrader.ml_on_book
    decide    MyTrader.on_tick (risk update + every role) and, when it
              returns an order, MyTrader.gate (the hard limits)

This script feeds a recorded session through the SAME objects (the real
MyTrader with every role a live seat runs, the engine's MarketData and
parse_message) and times each stage per call with time.perf_counter_ns.

Method
------
* The tape is replayed in order. The clock is the exchange tick from the tape
  (TickClock with a frozen `now`), so every timer behaves as live.
* on_tick runs twice per exchange tick (the live loop is 0.5 s; one tick is
  1 s), after that tick's book messages, so `decide` sees a full book.
* No order reaches a venue and nothing fills. Orders that pass gate() are
  counted in flight (note_sent), as live.
* Each run replays the whole tape; --runs N (default 5) repeats it in fresh
  processes' worth of state (a new MyTrader each time) and reports the
  median of the per-run statistics. Run 1 is a warm-up and is dropped.
* Wall time per call includes the Python call overhead of the timer itself
  (~0.1 µs); it is the same before and after.
* The structured decision log (team/decision_log.py) is ON, writing to a
  temporary file, so its cost is inside `decide` (code that predates it
  simply has no log to write).
* --cprofile writes the top functions by internal time for one run.

    PYTHONPATH=engine:. python Phase4/profile_hot_path.py                    # default tape
    PYTHONPATH=engine:. python Phase4/profile_hot_path.py TAPE.jsonl[.gz] --runs 7
    PYTHONPATH=engine:. python Phase4/profile_hot_path.py --cprofile --label before
    python Phase4/profile_hot_path.py --table          # the before/after table from results/

Writes Phase4/results/profile_<label>.json (and .txt with --cprofile).
"""

from __future__ import annotations

import argparse
import cProfile
import gzip
import io
import json
import logging
import os
import pathlib
import pstats
import statistics
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
for _p in (str(ROOT), str(ROOT / "engine")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
os.environ.setdefault("SEASON_DIR", str(ROOT / "season"))
os.environ.setdefault("TEAM_ID", "stt_11_trader_1")

from shared.messages import (
    BookSnapshot,
    SessionEvent,
    TradeExecution,
    parse_message,
)
from trader.trader import MarketData

import arena as _arena  # noqa: F401  (loads .env, puts engine/ on the path)
from team.common import TickClock
from team.trader import SEAT_ROLES, MyTrader

RESULTS = pathlib.Path(__file__).resolve().parent / "results"
DEFAULT_TAPE = ROOT / "Phase2" / "data" / "session_week06_20261106_214023_market.jsonl.gz"
SEAT = "stt_11_trader_1"
DECIDES_PER_TICK = 2            # the live trading loop runs every 0.5 s


class FakePortfolio:
    """What on_tick reads from the seat's portfolio. Nothing fills here."""

    def __init__(self, cash: float = 100_000.0) -> None:
        self.cash = cash
        self.positions: dict[str, int] = {}
        self.realized_pnl = 0.0
        self.total_fees_paid = 0.0

    def can_buy(self, symbol: str, qty: int, price: float) -> bool:
        return self.cash >= qty * price


def iter_raw(path: pathlib.Path) -> Iterator[tuple[int, str]]:
    """(tick, raw message JSON) for every broadcast in the tape, in order.
    Auxiliary records (other teams' acks, roll calls) never reach a trader."""
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt") as fh:
        for line in fh:
            rec = json.loads(line)
            if rec.get("aux") or "msg" not in rec:
                continue
            yield int(rec.get("tick") or 0), json.dumps(rec["msg"])


class Clock:
    """A frozen wall clock the replay moves: TickClock reads it."""

    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def _pct(xs: list[int], q: float) -> float:
    if not xs:
        return 0.0
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))] / 1000.0


def _stats(ns: list[int]) -> dict[str, float]:
    """µs statistics of a list of nanosecond timings."""
    if not ns:
        return {"n": 0}
    return {"n": len(ns), "mean_us": sum(ns) / len(ns) / 1000.0, "p50_us": _pct(ns, 0.50),
            "p90_us": _pct(ns, 0.90), "p99_us": _pct(ns, 0.99), "max_us": max(ns) / 1000.0}


def replay(raw: list[tuple[int, str]], kill_dir: pathlib.Path,
           keep_log: pathlib.Path | None = None, log: bool = True) -> dict[str, Any]:
    """One pass over the tape. Returns per-stage timings (ns lists) and counts.
    keep_log: copy the decision log there (the sample log in results/)."""
    log_dir = kill_dir.parent / f"{kill_dir.name}_log"
    log_dir.mkdir(exist_ok=True)
    wall = Clock()
    clock = TickClock(now=wall)
    roles = set(SEAT_ROLES[SEAT])
    bot = MyTrader(clock=clock, roles=roles, team_id=SEAT, kill_dir=kill_dir)
    try:                                       # the decision log, where the code has one
        from team.decision_log import DecisionLog
        # Live, the decision log is in the run's log folder, not the kill folder.
        bot.dlog = DecisionLog(log_dir / "decisions.jsonl" if log else None, SEAT, clock.now)
    except ImportError:
        pass
    bot.portfolio = portfolio = FakePortfolio()
    market = MarketData()
    pc = time.perf_counter_ns
    t_parse: list[int] = []
    t_book: list[int] = []
    t_decide: list[int] = []
    t_tick: list[int] = []          # everything the seat did for one exchange tick
    orders = gated = 0
    cur_tick: int | None = None
    tick_ns = 0

    def decide_now() -> int:
        nonlocal orders, gated
        t0 = pc()
        sig = bot.on_tick(market, portfolio)
        if sig is not None:
            orders += 1
            out = bot.gate(sig, market, portfolio)
            if out is not None:
                gated += 1
                bot.note_sent(out)
        dt = pc() - t0
        t_decide.append(dt)
        return dt

    for tick, text in raw:
        if tick != cur_tick:
            if cur_tick is not None and bot._event_t0 is not None:
                for i in range(DECIDES_PER_TICK):
                    wall.t = cur_tick + (i + 1) / (DECIDES_PER_TICK + 1)
                    tick_ns += decide_now()
                t_tick.append(tick_ns)
            cur_tick, tick_ns = tick, 0
            wall.t = float(tick)
            clock.note(tick)
        t0 = pc()
        msg = parse_message(json.loads(text))
        dt = pc() - t0
        t_parse.append(dt)
        tick_ns += dt
        if isinstance(msg, BookSnapshot):
            t0 = pc()
            market.update_book(msg)
            bot.venue_primary.on_book(msg.symbol, msg.bids, msg.asks, msg.ref_price)
            bot.on_book(msg.symbol, msg.ref_price)
            bot.ml_on_book(msg.symbol, msg.bids, msg.asks, msg.ref_price)
            dt = pc() - t0
            t_book.append(dt)
            tick_ns += dt
        elif isinstance(msg, TradeExecution):
            market.update_trade(msg)
        elif isinstance(msg, SessionEvent):
            data = dict(msg.data or {})
            data.setdefault("tick", tick)
            bot.on_event(msg.event, msg.message, data)
            if msg.event == "SESSION_OPEN":
                bot.on_open(data)
    log_lines = getattr(getattr(bot, "dlog", None), "lines", 0)
    if hasattr(bot, "dlog"):
        bot.dlog.close()
        if keep_log is not None and log:
            (log_dir / "decisions.jsonl").replace(keep_log)
        (log_dir / "decisions.jsonl").unlink(missing_ok=True)
    return {"parse": t_parse, "book": t_book, "decide": t_decide, "tick": t_tick,
            "orders": orders, "gated": gated, "log_lines": log_lines}


def summarise(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Median across runs of each stage's statistics."""
    out: dict[str, Any] = {}
    for stage in ("parse", "book", "decide", "tick"):
        per = [_stats(r[stage]) for r in runs]
        out[stage] = {k: (statistics.median(p[k] for p in per) if k != "n" else per[0]["n"])
                      for k in per[0]}
    out["orders_proposed"] = runs[0]["orders"]
    out["orders_gated"] = runs[0]["gated"]
    out["decision_log_lines"] = runs[0]["log_lines"]
    return out


def git_sha() -> str:
    try:
        sha = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True).strip()
        dirty = subprocess.call(["git", "diff", "--quiet", "--", "team"], cwd=ROOT)
        return sha + ("+dirty" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def table(s: dict[str, Any]) -> str:
    rows = [f"{'stage':<8} {'n':>7} {'mean µs':>9} {'p50 µs':>8} {'p90 µs':>8} {'p99 µs':>8} {'max µs':>9}"]
    for stage in ("parse", "book", "decide", "tick"):
        st = s[stage]
        rows.append(f"{stage:<8} {st['n']:>7} {st['mean_us']:>9.2f} {st['p50_us']:>8.2f} "
                    f"{st['p90_us']:>8.2f} {st['p99_us']:>8.2f} {st['max_us']:>9.1f}")
    return "\n".join(rows)


TABLE_ROWS = [   # (tape label, before, after with the log off, after with the log on)
    ("Session 8 tape (Fri Nov 20, 30,132 msgs)", "before_s8", "after_nolog_s8", "after_s8"),
    ("Session 6 tape (Fri Nov 6, 47,861 msgs)", "before", "after_nolog", "after"),
]


def build_table() -> str:
    """The before/after table (markdown) from the saved results."""
    def load_json(label: str) -> dict | None:
        p = RESULTS / f"profile_{label}.json"
        return json.loads(p.read_text()) if p.exists() else None
    out = ["| Tape | Stage | Before mean / p50 / p99 / max µs | After, log off | After, log on |",
           "|---|---|---|---|---|"]
    for name, *labels in TABLE_ROWS:
        runs = [load_json(lb) for lb in labels]
        if any(r is None for r in runs):
            continue
        for stage in ("decide", "book", "parse", "tick"):
            cells = [f"{r[stage]['mean_us']:.1f} / {r[stage]['p50_us']:.1f} / {r[stage]['p99_us']:.1f} / "
                     f"{r[stage]['max_us']:.0f}" for r in runs]
            out.append(f"| {name} | {stage} (n={runs[0][stage]['n']}) | " + " | ".join(cells) + " |")
        out.append(f"| {name} | orders proposed / passed gate | {runs[0]['orders_proposed']} / "
                   f"{runs[0]['orders_gated']} | {runs[1]['orders_proposed']} / {runs[1]['orders_gated']} | "
                   f"{runs[2]['orders_proposed']} / {runs[2]['orders_gated']} |")
    meta = [load_json(lb)["meta"] for _, *lbs in TABLE_ROWS for lb in lbs if load_json(lb)]
    if meta:
        out.append("")
        out.append(f"Method: {meta[0]['method']}; Python {meta[0]['python']}; seat roles {', '.join(meta[0]['roles'])}. "
                   f"Before = git {meta[0]['git']}, after = the working tree on top of it.")
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tape", nargs="?", default=str(DEFAULT_TAPE))
    ap.add_argument("--runs", type=int, default=5, help="timed runs after one warm-up")
    ap.add_argument("--label", default="current", help="results/profile_<label>.json")
    ap.add_argument("--cprofile", action="store_true", help="also write the top functions")
    ap.add_argument("--no-log", action="store_true", help="decision log off (isolates its cost)")
    ap.add_argument("--keep-log", help="save one run's decision log here (a sample session log)")
    ap.add_argument("--table", action="store_true", help="print the before/after table and exit")
    args = ap.parse_args()
    if args.table:
        table_md = build_table()
        (RESULTS / "profile_table.md").write_text(table_md + "\n")
        print(table_md)
        return
    logging.disable(logging.CRITICAL)    # the bot's INFO lines are not the hot path being measured
    tape = pathlib.Path(args.tape)
    raw = list(iter_raw(tape))
    with tempfile.TemporaryDirectory() as tmp:
        kill_dir = pathlib.Path(tmp) / "kill"      # the decision log goes beside it, in tmp
        kill_dir.mkdir()
        log = not args.no_log
        keep = pathlib.Path(args.keep_log) if args.keep_log else None
        replay(raw, kill_dir, keep_log=keep, log=log)           # warm-up
        runs = [replay(raw, kill_dir, log=log) for _ in range(args.runs)]
        summary = summarise(runs)
        prof_text = ""
        if args.cprofile:
            prof = cProfile.Profile()
            prof.enable()
            replay(raw, kill_dir, log=log)
            prof.disable()
            buf = io.StringIO()
            pstats.Stats(prof, stream=buf).sort_stats("tottime").print_stats(25)
            prof_text = buf.getvalue()
    meta = {"label": args.label, "decision_log": not args.no_log, "tape": tape.name, "messages": len(raw), "runs": args.runs,
            "git": git_sha(), "python": sys.version.split()[0], "roles": sorted(SEAT_ROLES[SEAT]),
            "method": "perf_counter_ns per call; median over runs of each statistic; 1 warm-up run dropped"}
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = {"meta": meta, **summary}
    (RESULTS / f"profile_{args.label}.json").write_text(json.dumps(out, indent=2))
    text = (f"{args.label}: {tape.name}, {len(raw)} messages, {args.runs} runs, git {meta['git']}\n"
            f"{table(summary)}\n"
            f"orders proposed {summary['orders_proposed']}, passed gate {summary['orders_gated']}, "
            f"decision-log lines {summary['decision_log_lines']}\n")
    print(text)
    if prof_text:
        (RESULTS / f"profile_{args.label}_cprofile.txt").write_text(text + "\n" + prof_text)
        print(prof_text)


if __name__ == "__main__":
    main()
