#!/usr/bin/env python
"""
Phase5/replay_evidence_dec3.py — how trader_1 actually behaved through the
Dec 3 finale's scenario events, from the official recording.

Reads the primary venue's recording of the block (13:10-14:26 CT) with
scripts/replay_session.py's own loader, so it sees exactly the messages the
replay server and the dashboard's REPLAY tab put on the wire, and joins it to
trader_1's decision log on time (same machine clock):

    tape   scenario events, book snapshots (mid prices), and every trade with
           buyer and seller ids, so our seat's fills on the primary are
           authoritative
    log    what the seat decided: news scores, tell calls, signals by role,
           and orders that never filled or went to other venues

    PYTHONPATH=engine:. python Phase5/replay_evidence_dec3.py

Writes Phase5/results/replay_dec3.txt and .json. The recording is the primary
venue only, so moves on the four student venues are not in it.
"""

from __future__ import annotations

import bisect
import collections
import datetime as dt
import gzip
import json
import pathlib
import shutil
import sys
import tempfile
from typing import Any
from zoneinfo import ZoneInfo

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(ROOT / "scripts"), str(HERE)]
from finale_report import (
    load as load_log,  # reads a seat log, or the .gz copy the repo keeps
)
from replay_session import load  # the replay server's own reader

TAPE = HERE / "session_week10_20261203_191018_market.jsonl.gz"
LOG = HERE / "logs" / "20261203_125605" / "stt_11_trader_1.decisions.jsonl"
OUT = HERE / "results"
SEAT = "stt_11_trader_1"
MOVE_SEC = 120.0        # the graded news window: the move lands within about a minute

Row = dict[str, Any]


CT = ZoneInfo("America/Chicago")


def hms(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts, CT).strftime("%H:%M:%S")


def read_tape(path: pathlib.Path) -> list[tuple[float, Row]]:
    """The recording, through replay_session.load (which needs a plain file)."""
    with tempfile.NamedTemporaryFile("wb", suffix=".jsonl", delete=False) as tmp, gzip.open(path) as src:
        shutil.copyfileobj(src, tmp)
    try:
        return [(ts, json.loads(raw)) for ts, raw in load(tmp.name)]
    finally:
        pathlib.Path(tmp.name).unlink()


class Mids:
    """The primary's mid price per symbol over time, from book snapshots."""

    def __init__(self, tape: list[tuple[float, Row]]) -> None:
        self.t: dict[str, list[float]] = collections.defaultdict(list)
        self.p: dict[str, list[float]] = collections.defaultdict(list)
        for ts, m in tape:
            if m.get("type") == "book_snapshot" and m.get("mid_price"):
                self.t[m["symbol"]].append(ts)
                self.p[m["symbol"]].append(float(m["mid_price"]))

    def at(self, sym: str, ts: float) -> float | None:
        i = bisect.bisect_right(self.t[sym], ts) - 1
        return self.p[sym][i] if i >= 0 else None


def main() -> None:
    tape = read_tape(TAPE)
    t0, t1 = tape[0][0], tape[-1][0]
    log = [r for r in load_log(LOG) if t0 <= r["ts"] <= t1]
    mids = Mids(tape)
    ours = [(ts, m) for ts, m in tape if m.get("type") == "trade_execution" and SEAT in (m["buyer_id"], m["seller_id"])]
    events = [(ts, m) for ts, m in tape if m.get("type") == "session_event"]
    lines: list[str] = []
    res: dict[str, Any] = {}
    say = lines.append

    def tape_net(sym: str, a: float, b: float) -> int:
        return sum(m["quantity"] * (1 if m["buyer_id"] == SEAT else -1)
                   for ts, m in ours if m["symbol"] == sym and a <= ts <= b)

    def signals(sym: str | None, a: float, b: float, source: str | None = None) -> collections.Counter:
        return collections.Counter((r.get("source"), r["side"]) for r in log
                                   if r["kind"] == "signal" and a <= r["ts"] <= b
                                   and (sym is None or r["symbol"] == sym)
                                   and (source is None or r.get("source") == source))

    say(f"STT_11 trader_1 through the Dec 3 finale, primary venue recording {hms(t0)}-{hms(t1)} CT")
    say(f"read with scripts/replay_session.py's loader: {len(tape):,} messages, {len(events)} scenario events\n")

    # Tape vs log: are they the same day?
    log_fills = [r for r in log if r["kind"] == "fill" and r["venue"] == "primary"]
    say(f"Cross-check: the tape has {len(ours)} trades by {SEAT}; its log has {len(log_fills)} fills on the primary.")
    res["tape_trades"], res["log_fills_primary"] = len(ours), len(log_fills)

    # 1. News -------------------------------------------------------------
    say("\n1. NEWS on the primary: our score, what we sent, and the primary's mid 120 s later")
    say("   time      sym    score  news orders sent  our fills on tape  mid move  scored way?")
    scores = {r["id"]: r for r in log if r["kind"] == "news" and r["venue"] == "primary"}
    sent_orders = [o for o in log if o["kind"] == "order" and o.get("status") == "sent"]
    rows = []
    for ts, m in events:
        if m["event"] != "NEWS":
            continue
        d = m.get("data") or {}
        sym, nid = d.get("symbol"), d.get("id")
        sc = scores.get(nid, {}).get("score")
        sent = 0                                    # the news role's orders that went out
        for r in log:
            if (r["kind"] == "signal" and r.get("source") == "news" and r["symbol"] == sym
                    and ts <= r["ts"] <= ts + 60 and any(
                        o["symbol"] == sym and o["side"] == r["side"] and 0 <= o["ts"] - r["ts"] < 0.5
                        for o in sent_orders)):
                sent += r["qty"] * (1 if r["side"] == "buy" else -1)
        a, b = mids.at(sym, ts), mids.at(sym, ts + MOVE_SEC)
        move = (b / a - 1) if a and b else None
        way = None if sc is None or abs(sc) < 0.3 or move is None else (sc > 0) == (move > 0)
        rows.append({"time": hms(ts), "symbol": sym, "headline": m["message"], "score": sc, "sent": sent,
                     "tape": tape_net(sym, ts, ts + MOVE_SEC), "move": move, "scored_way": way})
        say(f"   {hms(ts)}  {sym:<5} {sc if sc is not None else float('nan'):+6.2f}  {sent:+8d}"
            f"          {tape_net(sym, ts, ts + MOVE_SEC):+6d}          "
            + (f"{move:+6.2%}" if move is not None else "   n/a") + "   "
            + ("-" if way is None else "yes" if way else "no") + f"   {m['message'][:46]}")
    dirn = [r for r in rows if r["scored_way"] is not None]
    say(f"   directional headlines {len(dirn)}: the primary moved the scored way {sum(r['scored_way'] for r in dirn)} times;"
        f" we sent an order {sum(1 for r in dirn if r['sent'])} times, on the scored side "
        f"{sum(1 for r in dirn if r['sent'] and (r['sent'] > 0) == (r['score'] > 0))} times")
    res["news"] = rows

    # 2. Scheduled prints ---------------------------------------------------
    say("\n2. SCHEDULED PRINTS on the primary")
    for ts, m in events:
        if m["event"] != "CALENDAR_EVENT":
            continue
        sym = (m.get("data") or {}).get("symbol")
        sym = sym if sym and sym != "MARKET" else None
        sig = signals(sym, ts - 30, ts + 120)
        sent = sum(1 for r in log if r["kind"] == "order" and r.get("status") == "sent" and ts - 30 <= r["ts"] <= ts + 120
                   and (sym is None or r["symbol"] == sym))
        say(f"   {hms(ts)}  {m['message']}")
        say(f"     our proposals from 30 s before to 120 s after, by role and side: {dict(sig.most_common(6))}")
        say(f"     orders sent: {sent}; our fills on the recorded primary: "
            f"{sum(1 for t, x in ours if ts - 30 <= t <= ts + 120 and (sym is None or x['symbol'] == sym))}")
    # 3. Flashes ----------------------------------------------------------
    say("\n3. FLASHES on the primary")
    for ts, m in events:
        if m["event"] != "FLASH":
            continue
        sym = (m.get("data") or {}).get("symbol") or m["message"].split()[1]
        later = [r for r in log if r["kind"] == "signal" and r.get("source") == "flash" and r["symbol"] == sym and r["ts"] >= ts]
        sent = [r for r in log if r["kind"] == "order" and r.get("status") == "sent" and r["symbol"] == sym and ts <= r["ts"] <= ts + 10]
        say(f"   {hms(ts)}  {m['message']}: flash proposals in {sym} after it: {len(later):,}"
            f" (last {hms(later[-1]['ts']) if later else '-'}); orders sent in {sym} within 10 s: {len(sent)}")
    # 4. Halts ------------------------------------------------------------
    say("\n4. HALTS on the primary: orders we sent into a halted symbol there")
    halted: dict[str, float] = {}
    into = 0
    for ts, m in events:
        sym = (m.get("data") or {}).get("symbol") or (m["message"].split(" on ")[-1].split(":")[0] if " on " in m["message"] else None)
        if m["event"] == "TRADING_HALT" and sym:
            halted[sym] = ts
        elif m["event"] == "TRADING_RESUMED" and sym in halted:
            a = halted.pop(sym)
            n = sum(1 for r in log if r["kind"] == "order" and r.get("status") == "sent" and r["symbol"] == sym
                    and r.get("venue") == "primary" and a < r["ts"] < ts)
            into += n
            say(f"   {sym} {hms(a)}-{hms(ts)}: {n}")
    rej = sum(1 for r in log if r["kind"] == "reject" and r.get("code") == "SYMBOL_HALTED")
    say(f"   total {into}; SYMBOL_HALTED rejects all block: {rej}")
    # 5. Desk tells ---------------------------------------------------------
    say("\n5. DESK TELLS on the primary")
    desk = sum(1 for _, m in tape if m.get("type") == "trade_execution" and "house_desk" in (m["buyer_id"], m["seller_id"]))
    tl = [r for r in log if r["kind"] == "tell" and r["venue"] == "primary"]
    tf = [r for r in log if r["kind"] == "fill" and r["venue"] == "primary" and r.get("role") == "tells"]
    say(f"   house_desk prints on the tape: {desk:,}; small prints our model judged: {len(tl):,}; "
        f"called: {sum(1 for r in tl if r.get('call'))}; tell fills on the primary: {len(tf)}")
    say("   (the primary charged takers 400 bps, so a tell entry there was one share; the tell trades ran on the student venues)")

    text = "\n".join(lines)
    OUT.mkdir(exist_ok=True)
    (OUT / "replay_dec3.txt").write_text(text + "\n")
    (OUT / "replay_dec3.json").write_text(json.dumps(res, indent=1, default=str))
    print(text)


if __name__ == "__main__":
    main()
