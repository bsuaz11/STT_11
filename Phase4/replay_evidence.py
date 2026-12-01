#!/usr/bin/env python
"""
Phase4/replay_evidence.py — how the bots actually behaved in sessions 7 and 8.

Reads the official recording of a Friday session with scripts/replay_session.py's
own loader (the messages the replay server, and the dashboard's REPLAY tab,
put on the wire), and lines it up with the bots' own logs from that day:

    tape   every broadcast: scenario events, book snapshots, and every trade
           with buyer/seller ids — so our seats' fills are authoritative
    logs   what the seats decided, including orders that never filled and
           orders sent to venues other than the recorded (primary) one

The tape's timestamps and the logs' wall clock are the same machine clock
(checked: WEEK_CHANGED lands within a second in both), so the two are joined
on time.

    PYTHONPATH=engine:. python Phase4/replay_evidence.py 7     # Fri Nov 13
    PYTHONPATH=engine:. python Phase4/replay_evidence.py 8     # Fri Nov 20

Writes Phase4/results/replay_session{7,8}.{txt,json}.
"""

from __future__ import annotations

import argparse
import datetime as dt
import gzip
import json
import math
import pathlib
import re
import shutil
import statistics
import sys
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.replay_session import load

RESULTS = pathlib.Path(__file__).resolve().parent / "results"
SESSIONS = {
    7: {"tape": ROOT / "Phase4" / "session_week07_20261113_214028_market.jsonl.gz",
        "logs": ROOT / "Phase2" / "logs" / "20261113_123605", "date": "Fri Nov 13"},
    8: {"tape": ROOT / "Phase4" / "session_week08_20261120_214022_market.jsonl.gz",
        "logs": ROOT / "Phase4" / "logs" / "20261120_151210", "date": "Fri Nov 20"},
}
OURS = "stt_11_"
FLASH_WINDOW_SEC = 5.0
# The week-8 links (Phase4/results/leadlag_links.json): leader -> (follower, sign, lag ticks as seen)
LINKS = {"AMD": ("GOOGL", +1, 6), "NFLX": ("AMZN", -1, 8), "MSFT": ("TSLA", -1, 4)}
LINE = re.compile(r"^(\d\d:\d\d:\d\d)\s+(\w+)\s+(.*)$")


# ── Inputs ───────────────────────────────────────────────────────────────
@dataclass
class Tape:
    msgs: list[dict]                                      # {"ts", "msg"} in order
    events: list[tuple[float, dict]] = field(default_factory=list)
    trades: list[tuple[float, dict]] = field(default_factory=list)
    marks: dict[str, list[tuple[float, float]]] = field(default_factory=lambda: defaultdict(list))


def read_tape(path: pathlib.Path) -> Tape:
    """The recording, through scripts/replay_session.load (decompressed first)."""
    with tempfile.TemporaryDirectory() as tmp:
        plain = pathlib.Path(tmp) / path.name.removesuffix(".gz")
        with gzip.open(path, "rb") as src, open(plain, "wb") as dst:
            shutil.copyfileobj(src, dst)
        served = load(str(plain))
    tape = Tape([{"ts": ts, "msg": json.loads(raw)} for ts, raw in served])
    for rec in tape.msgs:
        m, ts = rec["msg"], rec["ts"]
        t = m.get("type")
        if t == "session_event":
            tape.events.append((ts, m))
        elif t == "trade_execution":
            tape.trades.append((ts, m))
        elif t == "book_snapshot" and m.get("ref_price"):
            tape.marks[m["symbol"]].append((ts, float(m["ref_price"])))
    return tape


@dataclass
class LogLine:
    ts: float
    level: str
    text: str


def read_log(path: pathlib.Path, day: dt.date) -> list[LogLine]:
    """Timestamped lines of a seat's text log (continuation lines dropped)."""
    out = []
    if not path.exists():
        return out
    for raw in path.read_text(errors="replace").splitlines():
        m = LINE.match(raw)
        if not m:
            continue
        h, mi, s = map(int, m.group(1).split(":"))
        ts = dt.datetime(day.year, day.month, day.day, h, mi, s).timestamp()  # noqa: DTZ001  (logs are local time)
        out.append(LogLine(ts, m.group(2), m.group(3)))
    return out


def hms(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts).strftime("%H:%M:%S")  # noqa: DTZ006  (local, like the logs)


def block_window(tape: Tape) -> tuple[float, float]:
    """The graded block: the session's first message to SESSION_PRECLOSE."""
    start = tape.msgs[0]["ts"]
    end = next((ts for ts, m in tape.events if m["event"] == "SESSION_PRECLOSE"), tape.msgs[-1]["ts"])
    return start, end


def connected_share(lines: list[LogLine], start: float, end: float) -> tuple[float, list[str]]:
    """Share of [start, end] the seat's primary connection was up, from its log:
    down from a 'connection closed' / supervisor restart to the next 'Connected to'."""
    up, down_at, gaps = True, None, []
    for ln in lines:
        if ln.ts > end:
            break
        lost = ("connection closed" in ln.text or "Connection closed" in ln.text
                or ln.level == "SUPERVISOR" and "restart" in ln.text)
        if lost and up:
            up, down_at = False, ln.ts
        elif "Connected to" in ln.text and not up:
            up = True
            if ln.ts >= start:
                gaps.append((max(start, down_at), ln.ts))
    if not up:
        gaps.append((max(start, down_at), end))
    down = sum(max(0.0, b - a) for a, b in gaps if b >= start)
    return 1 - down / (end - start), [f"{hms(a)}–{hms(b)} ({b - a:.0f}s)" for a, b in gaps if b >= start]


def last_stats(lines: list[LogLine], end: float) -> str | None:
    """The last STATS line inside the block (counters reset at WEEK_CHANGED)."""
    hits = [ln.text for ln in lines if ln.ts <= end + 25 and ln.text.startswith("STATS")]
    return hits[-1] if hits else None


def our_fills(tape: Tape, t0: float, t1: float, symbol: str | None = None) -> list[dict]:
    out = []
    for ts, m in tape.trades:
        if ts < t0 or ts > t1 or (symbol and m["symbol"] != symbol):
            continue
        for side, key in (("buy", "buyer_id"), ("sell", "seller_id")):
            if str(m.get(key, "")).startswith(OURS):
                out.append({"t": hms(ts), "seat": m[key], "side": side, "symbol": m["symbol"],
                            "qty": m["quantity"], "px": m["price"]})
    return out


def scenario_rows(tape: Tape, logs: dict[str, list[LogLine]], start: float, end: float) -> list[dict]:
    """Every scenario event, with what our seats did in the 30 s after it."""
    rows = []
    skip = ("CALENDAR", "SESSION_OPEN", "AUCTION_RESULT", "WEEK_CHANGED")
    for ts, m in tape.events:
        if m["event"] in skip or not start - 1 <= ts <= end + 1:
            continue
        sym = (m.get("data") or {}).get("symbol")
        fills = our_fills(tape, ts, ts + 30, sym)
        said = []
        for seat, lines in logs.items():
            for ln in lines:
                if (ts - 1 <= ln.ts <= ts + 30 and (sym is None or sym in ln.text)
                        and not ln.text.startswith(("Session event", "Event:", "STATS"))):
                    said.append(f"{seat}: {hms(ln.ts)} {ln.text[:140]}")
        rows.append({"t": hms(ts), "event": m["event"], "message": m.get("message", "")[:90],
                     "symbol": sym, "fills_30s": len(fills), "log": said[:4]})
    return rows


# ── Session 7 ────────────────────────────────────────────────────────────
def session7(tape: Tape, logs: dict[str, list[LogLine]]) -> dict[str, Any]:
    start, end = block_window(tape)
    trader, broker = logs["trader"], logs["broker"]
    flashes = []
    for ts, m in tape.events:
        if m["event"] != "FLASH":
            continue
        d = m.get("data") or {}
        sym = d.get("symbol")
        near = [ln for ln in trader if ts - 2 <= ln.ts <= ts + FLASH_WINDOW_SEC and sym in ln.text]
        fade = next((ln.text for ln in near if re.match(rf"FLASH {sym} [+-][\d.]+%: (fair|not)", ln.text)), None)
        react = next((ln for ln in near if "reaction: order sent" in ln.text), None)
        rms = float(re.search(r"sent (\d+) ms", react.text).group(1)) if react else None
        done = next((ln.text for ln in trader if ts - 2 <= ln.ts <= ts + 30
                     and ln.text.startswith(f"FLASH {sym} done")), None)
        freeze = next((ln.text for ln in broker if ts - 2 <= ln.ts <= ts + FLASH_WINDOW_SEC
                       and ln.text.startswith(f"FLASH {sym}")), None)
        flashes.append({"t": hms(ts), "symbol": sym, "pct": round(100 * d.get("pct", 0), 2),
                        "trader_order_within_5s": react is not None and react.ts - ts <= FLASH_WINDOW_SEC + 1,
                        "reaction_ms_in_process": rms, "fade": fade, "outcome": done,
                        "broker": freeze, "our_fills_5s": our_fills(tape, ts, ts + FLASH_WINDOW_SEC, sym)})
    acted = [f for f in flashes if f["trader_order_within_5s"]]
    t_stats, b_stats = last_stats(trader, end), last_stats(broker, end)
    conn = {seat: connected_share(lines, start, end) for seat, lines in logs.items()}
    upgrades = [{"t": hms(ts), "message": m["message"], "upgrade": (m.get("data") or {}).get("upgrade")}
                for ts, m in tape.events if m["event"] == "UPGRADE_PURCHASED"]
    broker_quota = re.search(r"(\d+) msgs sent \((\d+) cancels, (\d+) not found\), (\d+) RATE_LIMITED "
                             r"\(([\d.]+)%\), budget (\d+)/s \| cancel fees ≈ \$([\d.]+)", b_stats or "")
    trader_quota = re.search(r"(\d+) orders sent, (\d+) RATE_LIMITED \(([\d.]+)%\)", t_stats or "")
    rejects = Counter(m.group(1) for ln in broker + trader if start <= ln.ts <= end
                      for m in [re.search(r"\[([A-Z_]+)\]", ln.text)] if m and "REJECT" in ln.text.upper())
    fills = our_fills(tape, start, end)
    return {
        "session": 7, "block": f"{hms(start)}–{hms(end)}",
        "flashes": flashes,
        "flash_check": {"flashes": len(flashes), "acted_within_5s": len(acted),
                        "share": round(len(acted) / max(1, len(flashes)), 2),
                        "median_reaction_ms_in_process": statistics.median(
                            [f["reaction_ms_in_process"] for f in acted]) if acted else None,
                        "filled": sum(1 for f in flashes if f["our_fills_5s"])},
        "quota": {"trader": trader_quota.groups() if trader_quota else None,
                  "broker": broker_quota.groups() if broker_quota else None,
                  "trader_stats": t_stats, "broker_stats": b_stats},
        "connected": {s: {"share": round(c[0], 4), "gaps": c[1]} for s, c in conn.items()},
        "upgrades_bought": upgrades,
        "rejects_in_block": dict(rejects),
        "fills_by_seat": dict(Counter(f["seat"] for f in fills)),
        "scenario": scenario_rows(tape, logs, start, end),
    }


# ── Session 8 ────────────────────────────────────────────────────────────
def _mark_at(series: list[tuple[float, float]], ts: float) -> float | None:
    lo, hi, best = 0, len(series) - 1, None
    while lo <= hi:
        mid = (lo + hi) // 2
        if series[mid][0] <= ts:
            best, lo = series[mid][1], mid + 1
        else:
            hi = mid - 1
    return best


def session8(tape: Tape, logs: dict[str, list[LogLine]]) -> dict[str, Any]:
    start, end = block_window(tape)
    trader, broker = logs["trader"], logs["broker"]
    # Venues: every IOC the trader sent in the block, by venue.
    orders = [ln for ln in trader if start <= ln.ts <= end and ln.text.startswith("Order: IOC")]
    by_venue = Counter(re.search(r" on (.+?) \(", ln.text).group(1) for ln in orders)
    broker_fills = Counter()
    for ln in broker:
        if start <= ln.ts <= end and ("Fill" in ln.text or "fill" in ln.text):
            v = re.search(r"wss://([^ .]+)", ln.text)
            broker_fills[v.group(1) if v else "primary"] += 1
    # Lead-lag: each follower entry the bot sent, scored against the leader's
    # move on the recorded (primary) marks over the lag before it.
    ll = []
    ex = re.compile(r"LEADLAG (\w+) (\w+) ([+-][\d.]+) bps → (\w+) (buy|sell).*?: (buy|sell) (\d+) (\w+) @ ([\d.]+)")
    for ln in trader:
        m = ex.match(ln.text)
        if not m or not start <= ln.ts <= end:
            continue
        kind, leader, move_bps, follower, side = (m.group(1), m.group(2), float(m.group(3)),
                                                  m.group(4), m.group(6))
        _, sign, lag = LINKS.get(leader, (None, 0, 0))
        series = tape.marks.get(leader, [])
        now_px, before_px = _mark_at(series, ln.ts), _mark_at(series, ln.ts - lag)
        tape_bps = (math.log(now_px / before_px) * 1e4) if now_px and before_px else None
        predicted = "buy" if sign * (tape_bps if tape_bps is not None else move_bps) > 0 else "sell"
        ll.append({"t": hms(ln.ts), "kind": kind, "leader": leader, "follower": follower,
                   "bot_saw_bps": move_bps, "tape_leader_bps_over_lag": None if tape_bps is None
                   else round(tape_bps, 1), "side": side, "predicted": predicted,
                   "right_direction": side == predicted})
    right = sum(1 for x in ll if x["right_direction"])
    # LUNA.
    luna_lines = [f"{hms(ln.ts)} {ln.text[:160]}" for ln in trader
                  if "LUNA" in ln.text and not ln.text.startswith(("Session event", "Event:"))]
    priced = next((m for _, m in tape.events if m["event"] == "IPO_PRICED"), None)
    listed_ts = next((ts for ts, m in tape.events if m["event"] == "IPO_LISTED"), None)
    luna = tape.marks.get("LUNA", [])
    path = {}
    if luna and listed_ts:
        after = [p for ts, p in luna if ts >= listed_ts]
        path = {"first_mark": after[0], "high": max(after), "low": min(after), "last_mark": after[-1],
                "first_5min_high": max(p for ts, p in luna if listed_ts <= ts <= listed_ts + 300),
                "first_5min_low": min(p for ts, p in luna if listed_ts <= ts <= listed_ts + 300)}
    bid = next((ln.text for ln in trader if ln.text.startswith("IPO LUNA: bidding")), None)
    alloc = next((int(m.group(1)) for ln in trader if "LUNA" in ln.text
                  for m in [re.search(r"(?:sell|selling) (\d+) LUNA", ln.text)] if m), None)
    sub = re.search(r"([\d,]+) shares subscribed for ([\d,]+) offered", (priced or {}).get("message", ""))
    ratio = (int(sub.group(2).replace(",", "")) / int(sub.group(1).replace(",", ""))) if sub else None
    kill = [f"{hms(ln.ts)} {ln.text[:150]}" for ln in trader
            if start <= ln.ts <= end and re.match(r"(SESSION (SOFT|HARD) STOP|KILL SWITCH ON|Session baseline)", ln.text)]
    conn = {seat: connected_share(lines, start, end) for seat, lines in logs.items()}
    return {
        "session": 8, "block": f"{hms(start)}–{hms(end)}",
        "venues": {"trader_orders_by_venue": dict(by_venue), "trader_orders": len(orders),
                   "broker_fill_lines_by_venue": dict(broker_fills),
                   "trader_stats": last_stats(trader, end), "broker_stats": last_stats(broker, end)},
        "leadlag": {"orders": len(ll), "right_direction": right,
                    "share_right": round(right / max(1, len(ll)), 2), "rows": ll,
                    "entries": sum(1 for x in ll if x["kind"] in ("marker", "ramp", "entry")),
                    "last_order": ll[-1]["t"] if ll else None},
        "luna": {"bid": bid, "priced": (priced or {}).get("message"), "fill_ratio": None if ratio is None
                 else round(ratio, 3), "allocation_logged": alloc, "price_path": path,
                 "our_luna_fills": our_fills(tape, start, end, "LUNA"), "log": luna_lines[:12]},
        "risk": kill,
        "connected": {s: {"share": round(c[0], 4), "gaps": c[1]} for s, c in conn.items()},
        "fills_by_seat": dict(Counter(f["seat"] for f in our_fills(tape, start, end))),
        "scenario": scenario_rows(tape, logs, start, end),
    }


# ── Report ───────────────────────────────────────────────────────────────
def render(r: dict[str, Any], meta: dict[str, Any]) -> str:
    out = [f"Session {r['session']} ({meta['date']}) — block {r['block']}",
           f"tape: {meta['tape']} ({meta['messages']} messages via scripts/replay_session.load)",
           f"logs: {meta['logs']}", ""]
    out.append("Connected (from the seats' logs): " + ", ".join(
        f"{s} {100 * c['share']:.1f}%" + (f" (gaps {c['gaps']})" if c["gaps"] else "")
        for s, c in r["connected"].items()))
    out.append("Our fills on the recorded venue: " + ", ".join(f"{k} {v}" for k, v in r["fills_by_seat"].items()))
    if r["session"] == 7:
        fc = r["flash_check"]
        out += ["", (f"FLASHES: {fc['acted_within_5s']}/{fc['flashes']} acted on within 5 s "
                     f"(median in-process reaction {fc['median_reaction_ms_in_process']} ms), {fc['filled']} filled")]
        for f in r["flashes"]:
            out.append(f"  {f['t']} {f['symbol']:<5} {f['pct']:+.2f}%  order≤5s={'yes' if f['trader_order_within_5s'] else 'NO '}"
                       f"  {(f['fade'] or '-')[:70]}  → {(f['outcome'] or '-')[:60]}")
        q = r["quota"]
        out += ["", "QUOTA: trader " + (q["trader_stats"] or "-")[:120], "       broker " + (q["broker_stats"] or "-")[:220]]
        out += ["", "PURCHASE WINDOW 2:"] + [f"  {u['t']} {u['message']}" for u in r["upgrades_bought"]]
        out.append(f"  rejects in the block: {r['rejects_in_block'] or 'none'}")
    else:
        v = r["venues"]
        out += ["", f"VENUES: trader IOCs in the block by venue {v['trader_orders_by_venue']}",
                f"  broker fill lines by venue {v['broker_fill_lines_by_venue']}",
                "  trader " + (v["trader_stats"] or "-")[:400]]
        ll = r["leadlag"]
        out += ["", (f"LEAD-LAG: {ll['orders']} follower orders in the block, {ll['right_direction']} in the "
                     f"predicted direction ({100 * ll['share_right']:.0f}%); last at {ll['last_order']}")]
        for x in ll["rows"]:
            out.append(f"  {x['t']} {x['kind']:<6} {x['leader']}→{x['follower']}: bot saw {x['bot_saw_bps']:+.1f} bps,"
                       f" tape {x['tape_leader_bps_over_lag']} bps over the lag → {x['side']} "
                       f"(predicted {x['predicted']}) {'OK' if x['right_direction'] else 'WRONG'}")
        lu = r["luna"]
        out += ["", "LUNA:", f"  {lu['bid']}", f"  {lu['priced']}  (fill ratio {lu['fill_ratio']})",
                f"  allocation (from the log) {lu['allocation_logged']}; price path after listing {lu['price_path']}",
                f"  our LUNA fills on the tape: {lu['our_luna_fills']}"] + [f"  {x}" for x in lu["log"]]
        out += ["", "RISK LAYER IN THE BLOCK:"] + [f"  {x}" for x in r["risk"]]
    out += ["", "SCENARIO EVENTS (our fills in the next 30 s; first log lines)"]
    for s in r["scenario"]:
        out.append(f"  {s['t']} {s['event']:<16} {(s['symbol'] or 'market'):<6} fills={s['fills_30s']:<3} {s['message'][:70]}")
        for said in s["log"][:2]:
            out.append(f"      {said[:150]}")
    return "\n".join(out) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    ap.add_argument("session", type=int, choices=sorted(SESSIONS))
    args = ap.parse_args()
    cfg = SESSIONS[args.session]
    tape = read_tape(cfg["tape"])
    day = dt.date.fromtimestamp(tape.msgs[0]["ts"])  # noqa: DTZ012  (the logs' local date)
    logs = {seat: read_log(cfg["logs"] / f"stt_11_{seat}_1.log", day) for seat in ("trader", "broker")}
    report = session7(tape, logs) if args.session == 7 else session8(tape, logs)
    meta = {"date": cfg["date"], "tape": cfg["tape"].name, "messages": len(tape.msgs),
            "logs": str(cfg["logs"].relative_to(ROOT))}
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / f"replay_session{args.session}.json").write_text(json.dumps({"meta": meta, **report}, indent=2, default=str))
    text = render(report, meta)
    (RESULTS / f"replay_session{args.session}.txt").write_text(text)
    print(text)


if __name__ == "__main__":
    main()
