#!/usr/bin/env python
"""
scripts/decisions.py — read the bots' structured decision logs (team/decision_log.py).

    at       what was the bot thinking at a moment?
             python scripts/decisions.py at Phase4/results/sim_week08_decisions.jsonl --tick 1016
             python scripts/decisions.py at Phase4/logs/decisions/20261120 14:32 --window 20
    summary  reconstruct a session: P&L path, orders by venue, fills by role,
             what the gate blocked and why, risk transitions, events
             python scripts/decisions.py summary Phase4/results/sim_week08_decisions.jsonl
    watch    live health panel for a running session (every seat's file in a
             folder; refreshes every 2 s; --once prints one frame)
             python scripts/decisions.py watch                 # today's folder
             python scripts/decisions.py watch Phase4/logs/20261120_151210 --once

FILE_OR_DIR is one *.decisions.jsonl file or a folder of them (one per seat).
With no path, the newest folder under Phase4/logs/decisions/ (or $DECISION_LOG).
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
import time
from collections import Counter, defaultdict, deque
from collections.abc import Iterable

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_DIR = ROOT / "Phase4" / "logs" / "decisions"
STALE_SEC = 10.0          # no line for this long: the seat is probably down


# ── Loading ──────────────────────────────────────────────────────────────
def files_of(path: str | None) -> list[pathlib.Path]:
    """The decision files a path names (a file, or every *.decisions.jsonl /
    *decisions*.jsonl in a folder)."""
    if path is None:
        env = os.environ.get("DECISION_LOG")
        if env and pathlib.Path(env).is_dir():
            path = env
        else:
            dated = sorted(p for p in DEFAULT_DIR.glob("*") if p.is_dir()) if DEFAULT_DIR.exists() else []
            if not dated:
                sys.exit(f"No decision logs under {DEFAULT_DIR} — pass a file or folder")
            path = str(dated[-1])
    p = pathlib.Path(path)
    if p.is_file():
        return [p]
    found = sorted(set(p.glob("*.decisions.jsonl")) | set(p.glob("*decisions*.jsonl")))
    if not found:
        sys.exit(f"No decision logs in {p}")
    return found


def records(paths: Iterable[pathlib.Path]) -> list[dict]:
    """Every record of every file, in time order."""
    out = []
    for p in paths:
        with open(p) as fh:
            for line in fh:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    out.sort(key=lambda r: (r.get("ts") or 0, r.get("tick") or 0))
    return out


def _sec_of_day(clock: str) -> float:
    """'14:32' / '14:32:05' / '14:32:05.120' -> seconds since midnight."""
    parts = clock.split(":")
    h, m = int(parts[0]), int(parts[1])
    s = float(parts[2]) if len(parts) > 2 else 0.0
    return h * 3600 + m * 60 + s


def _fmt(r: dict) -> str:
    """One record as a readable line (without the boilerplate fields)."""
    skip = {"ts", "clock", "tick", "seat", "kind"}
    body = " ".join(f"{k}={json.dumps(v, separators=(',', ':')) if isinstance(v, (dict, list)) else v}"
                    for k, v in r.items() if k not in skip and v not in (None, [], {}, ""))
    tick = r.get("tick")
    return f"{r.get('clock', '?')} t{tick if tick is not None else '?':<10} {r.get('seat', ''):<16} {r['kind']:<7} {body}"


# ── at ───────────────────────────────────────────────────────────────────
def at(recs: list[dict], clock: str | None, tick: float | None, window: float) -> str:
    """The state each seat was in at the moment, and every decision around it."""
    if tick is not None:
        key = lambda r: r.get("tick") if r.get("tick") is not None else -1
        target = float(tick)
    else:
        key = lambda r: _sec_of_day(r["clock"]) if r.get("clock") else -1
        target = _sec_of_day(clock or "00:00")
    out = []
    last_state: dict[str, dict] = {}
    for r in recs:
        if r["kind"] == "tick" and key(r) <= target:
            last_state[r.get("seat", "?")] = r
    unit = "ticks" if tick is not None else "s"
    out.append(f"== state at {'tick ' + str(tick) if tick is not None else clock} (last tick line per seat)")
    for seat, r in sorted(last_state.items()):
        out.append(_fmt(r))
    out.append(f"== decisions within ±{window:g} {unit}")
    near = [r for r in recs if r["kind"] != "tick" and abs(key(r) - target) <= window]
    out += [_fmt(r) for r in near] or ["(none)"]
    return "\n".join(out)


# ── summary ──────────────────────────────────────────────────────────────
def summary(recs: list[dict]) -> str:
    """Reconstruct the session per seat from its lines alone."""
    by_seat: dict[str, list[dict]] = defaultdict(list)
    for r in recs:
        by_seat[r.get("seat", "?")].append(r)
    out = []
    for seat, rs in sorted(by_seat.items()):
        ticks = [r for r in rs if r["kind"] == "tick"]
        eq = [r["equity"] for r in ticks if r.get("equity") is not None]
        pnl = [r["session_pnl"] for r in ticks if r.get("session_pnl") is not None]
        kinds = Counter(r["kind"] for r in rs)
        out.append(f"### {seat}: {len(rs)} lines {rs[0].get('clock')}–{rs[-1].get('clock')}, "
                   f"ticks {rs[0].get('tick')}–{rs[-1].get('tick')}  ({dict(kinds)})")
        if eq:
            out.append(f"equity {eq[0]:,.2f} → {eq[-1]:,.2f} (min {min(eq):,.2f}, max {max(eq):,.2f}); "
                       f"session P&L last {pnl[-1] if pnl else 0:+,.2f}, worst {min(pnl) if pnl else 0:+,.2f}")
        states = Counter(r.get("state") for r in ticks)
        if states:
            out.append("tick states: " + ", ".join(f"{k} {v}" for k, v in states.most_common()))
        sig = Counter(r.get("source") for r in rs if r["kind"] == "signal")
        if sig:
            out.append("signals by role: " + ", ".join(f"{k} {v}" for k, v in sig.most_common()))
        orders = Counter((r.get("status"), r.get("venue")) for r in rs if r["kind"] == "order")
        if orders:
            out.append("orders: " + ", ".join(f"{s} on {v}: {n}" for (s, v), n in orders.most_common()))
        fills = defaultdict(lambda: [0, 0.0])
        for r in rs:
            if r["kind"] == "fill":
                f = fills[(r.get("role") or ("maker" if r.get("maker") else "taker"), r.get("venue"))]
                f[0] += r.get("qty") or 0
                f[1] += (r.get("qty") or 0) * (r.get("px") or 0) * (1 if r.get("side") == "sell" else -1)
        if fills:
            out.append("fills (shares, net cash): " + ", ".join(
                f"{role}@{venue} {q} sh {c:+,.0f}" for (role, venue), (q, c) in sorted(fills.items())))
        quotes = Counter(r.get("symbol") for r in rs if r["kind"] == "quote")
        if quotes:
            out.append(f"quotes: {sum(quotes.values())} requotes over {len(quotes)} symbols")
        gate = Counter((r.get("outcome"), (r.get("why") or "")[:60]) for r in rs if r["kind"] == "gate")
        if gate:
            out.append("gate: " + "; ".join(f"{o} ×{n} ({w})" for (o, w), n in gate.most_common(6)))
        rej = Counter(r.get("code") for r in rs if r["kind"] == "reject")
        if rej:
            out.append("rejects: " + ", ".join(f"{k} {v}" for k, v in rej.most_common()))
        for r in rs:
            if r["kind"] == "risk":
                flags = [k for k in ("soft_stop", "hard_stop", "risk_off", "flatten") if r.get(k)]
                out.append(f"  RISK {r.get('clock')} t{r.get('tick')}: kill={r.get('kill')} {flags} "
                           f"cooldown={r.get('cooldown')} session P&L {r.get('session_pnl')}")
            elif r["kind"] == "ipo":
                out.append(f"  IPO  {r.get('clock')} t{r.get('tick')}: bid {r.get('qty')} {r.get('symbol')} "
                           f"@ {r.get('px')} ({r.get('why')})")
            elif r["kind"] == "event" and r.get("event") not in ("CALENDAR",):
                out.append(f"  EVT  {r.get('clock')} t{r.get('tick')}: {r.get('event')} {r.get('message', '')[:90]}")
            elif r["kind"] == "conn":
                out.append(f"  CONN {r.get('clock')} t{r.get('tick')}: {r.get('status')} {r.get('venue', '')}")
        st = [r for r in rs if r["kind"] == "stats"]
        if st:
            last = {k: v for k, v in st[-1].items() if k not in ("ts", "clock", "seat", "kind")}
            out.append(f"last stats: {json.dumps(last)[:400]}")
        out.append("")
    return "\n".join(out)


# ── watch ────────────────────────────────────────────────────────────────
class Tail:
    """Incremental reader of one file: only the lines added since last time."""

    def __init__(self, path: pathlib.Path) -> None:
        self.path, self.offset = path, 0
        self.state: dict | None = None
        self.stats: dict | None = None
        self.last: dict | None = None
        self.recent: deque[dict] = deque(maxlen=5000)

    def poll(self) -> None:
        try:
            with open(self.path) as fh:
                fh.seek(self.offset)
                for line in fh:
                    if not line.endswith("\n"):
                        break                      # a line still being written
                    self.offset += len(line.encode())
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    self.last = r
                    if r["kind"] == "tick":
                        self.state = r
                    elif r["kind"] == "stats":
                        self.stats = r
                    else:
                        self.recent.append(r)
        except FileNotFoundError:
            pass


def panel(tails: list[Tail], now: float, window: float = 60.0) -> str:
    """One frame of the health view."""
    out = [(f"STT_11 decision-log monitor — {time.strftime('%H:%M:%S', time.localtime(now))}"
            f" — {len(tails)} seat file(s)"), ""]
    for t in tails:
        if t.last is None:
            out.append(f"{t.path.name}: no lines yet")
            continue
        age = now - (t.last.get("ts") or 0)
        seat = t.last.get("seat")
        health = "LIVE" if age < STALE_SEC else f"STALE {age:.0f}s"
        s = t.state or {}
        risk = s.get("risk") or {}
        flags = [k for k in ("soft_stop", "hard_stop", "risk_off", "flatten") if risk.get(k)]
        if risk.get("kill"):
            flags.insert(0, "KILL:" + ",".join(risk["kill"]))
        recent = [r for r in t.recent if now - (r.get("ts") or 0) <= window]
        c = Counter(r["kind"] for r in recent)
        rej = Counter(r.get("code") for r in recent if r["kind"] == "reject")
        blocked = sum(1 for r in recent if r["kind"] == "gate" and r.get("outcome") == "blocked")
        st = t.stats or {}
        hot = st.get("hot") or {}
        venues = st.get("venues") or []
        out += [
            f"■ {seat}  [{health}]  tick {s.get('tick')}  state={s.get('state')}",
            f"  equity {s.get('equity')}  session P&L {s.get('session_pnl')}  cash {s.get('cash')}",
            f"  positions {s.get('pos') or '{}'}",
            f"  risk {' '.join(flags) or 'ok'}  cooldown {risk.get('cooldown') or '-'}  halted {s.get('halted') or '-'}",
            f"  open {({k: v for k, v in (s.get('open') or {}).items() if v}) or '-'}"
            + (f"  quoting {len(s.get('quoting') or [])}  not quoting {s.get('not_quoting') or '-'}"
               if "quoting" in s else ""),
            (f"  last {window:.0f}s: signals {c['signal']} orders {c['order']} fills {c['fill']} "
             f"quotes {c['quote']} gate-blocked {blocked} rejects {dict(rej) or 0}"),
            f"  quota: rate-limited {st.get('rate_limited_pct', '-')}%  hot path p50≤{hot.get('p50_us', '-')}µs "
            f"p99≤{hot.get('p99_us', '-')}µs" + (f"  venues {[(v['name'], v['orders'], 'up' if v['up'] else 'DOWN') for v in venues]}"
                                                  if venues else ""),
            "  latest: " + (_fmt(t.recent[-1])[:150] if t.recent else "-"),
            "",
        ]
    return "\n".join(out)


def watch(paths: list[pathlib.Path], every: float, once: bool, now: float | None = None) -> str | None:
    tails = [Tail(p) for p in paths]
    while True:
        for t in tails:
            t.poll()
        frame = panel(tails, now if now is not None else time.time())
        if once:
            return frame
        sys.stdout.write("\x1b[2J\x1b[H" + frame)
        sys.stdout.flush()
        time.sleep(every)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("at", help="state and decisions around a moment")
    a.add_argument("path")
    a.add_argument("clock", nargs="?", help="HH:MM[:SS] local time")
    a.add_argument("--tick", type=float, help="an exchange tick instead of a clock time")
    a.add_argument("--window", type=float, default=30.0, help="± seconds (or ticks with --tick)")
    s = sub.add_parser("summary", help="reconstruct a session")
    s.add_argument("path", nargs="?")
    w = sub.add_parser("watch", help="live health panel")
    w.add_argument("path", nargs="?")
    w.add_argument("--every", type=float, default=2.0)
    w.add_argument("--once", action="store_true", help="print one frame and exit")
    w.add_argument("--now", type=float, help="pretend it is this unix time (for a replayed log)")
    args = ap.parse_args()
    if args.cmd == "at":
        if args.clock is None and args.tick is None:
            ap.error("give a clock time (HH:MM[:SS]) or --tick")
        print(at(records(files_of(args.path)), args.clock, args.tick, args.window))
    elif args.cmd == "summary":
        print(summary(records(files_of(args.path))))
    else:
        frame = watch(files_of(args.path), args.every, args.once, args.now)
        if frame:
            print(frame)


if __name__ == "__main__":
    main()
