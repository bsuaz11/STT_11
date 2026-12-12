#!/usr/bin/env python
"""
Phase5/demo/broker_dec3.py — what the broker seat (stt_11_broker_1) did in the
Dec 3 finale, from its own logs. Writes Phase5/results/broker_dec3.txt.

    python Phase5/demo/broker_dec3.py [Phase5/logs/20261203_125605]

Same window, venue names, fees and P&L method as Phase5/finale_report.py.
"""

from __future__ import annotations

import collections
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from finale_report import (
    CLOSE,
    DEFAULT,
    OPEN,
    OUT,
    REBATE,
    TAKER,
    VENUES,
    Marks,
    fills_pnl,
    load,
)

ORDER = ("primary", "STT_11", "2026Autumn 3", "Group 8", "3-sigma")


def main(folder: pathlib.Path) -> None:
    br = load(folder / "stt_11_broker_1.decisions.jsonl")
    tr = load(folder / "stt_11_trader_1.decisions.jsonl")
    live = [r for r in br if OPEN <= r["clock"] <= CLOSE]
    fills = [r for r in live if r["kind"] == "fill"]
    log = [ln for ln in (folder / "stt_11_broker_1.log").read_text(errors="replace").splitlines()
           if OPEN <= ln[:8] <= CLOSE]
    lines: list[str] = []
    say = lines.append

    say("STT_11 broker (stt_11_broker_1) on Dec 3, 13:10-16:00, from its own logs\n")
    say("1. FEES: each venue publishes its own; the broker reads them when it connects")
    for v in ORDER:
        t, r = TAKER[v] * 1e4, REBATE[v] * 1e4
        what = ("makers PAY 100 bps -> stood aside, no quotes" if r < 0
                else f"rebate {r:.0f} bps -> quoted, half-spread >= 10 bps")
        say(f"  {v:<13} taker {t:>3.0f} bps, {what}")

    say("\n2. FILLS")
    by_v = collections.Counter(VENUES[f["venue"]] for f in fills)
    maker = sum(1 for f in fills if f.get("maker"))
    say(f"  {len(fills):,} fills, {maker / len(fills):.0%} as maker (someone traded against our resting quote)")
    say("  by venue: " + ", ".join(f"{v} {by_v[v]:,}" for v in ORDER))
    cp = collections.Counter(f["cpty"] for f in fills)
    say("  top counterparties: " + ", ".join(f"{c} {n:,}" for c, n in cp.most_common(3)))

    say("\n3. TOXIC FLOW: fills that the price then moved against, by counterparty")
    tox = collections.Counter(m.group(1) for ln in log if (m := re.search(r"Toxic: (\S+)", ln)))
    wid = collections.Counter(m.group(1) for ln in log if (m := re.search(r"Widening \S+ for \d+s: filled by toxic (\S+)", ln)))
    first = next((ln for ln in log if "Toxic: house_desk" in ln), "")
    say(f"  flagged toxic {sum(tox.values()):,} times, house_desk {tox['house_desk']:,} of them")
    say(f"  first: {first[:8]} {first[first.find('Toxic'):].strip()}")
    say(f"  widened a symbol's quotes 2x for 30 s: {sum(wid.values()):,} times, {wid['house_desk']:,} after a house_desk fill")

    say("\n4. RISK GUARDS")
    kills = [(ln[:8], m.group(1)) for ln in log if (m := re.search(r"KILL SWITCH ON \[(\w+)\]", ln))]
    stops = collections.Counter(m.group(1) for ln in log if (m := re.search(r"ERROR\s+POSITION STOP (\w+):", ln)))
    say("  kill switch: " + (", ".join(f"{why} at {t}" for t, why in kills) or "never")
        + "; never by a session loss stop")
    say(f"  position stops: {sum(stops.values())} ({', '.join(f'{s} {n}' for s, n in stops.most_common(4))}, ...)")
    resent = sum(1 for ln in log if "WARNING   POSITION STOP:" in ln)
    rate = sum(1 for ln in log if "RATE_LIMITED:" in ln)
    say(f"  but: {resent:,} stop orders re-sent until they filled, and {rate:,} rate-limit warnings")

    say("\n5. P&L")
    end = max(r["ts"] for r in live)
    pnl = fills_pnl(fills, Marks(br, tr), end)
    say(f"  fills, marked to each venue's own price, after fees: ${sum(pnl.values()):+,.0f}  ("
        + ", ".join(f"{v} {pnl.get(v, 0):+,.0f}" for v in ORDER[1:]) + ")")
    eq: dict[str, list[float]] = collections.defaultdict(list)
    for r in live:
        if r["kind"] == "tick":
            eq[VENUES[r["venue"]]].append(r["equity"])
    tot0, tot1 = sum(e[0] for e in eq.values()), sum(e[-1] for e in eq.values())
    say(f"  equity, all venues: {tot0:,.0f} -> {tot1:,.0f} ({tot1 / tot0 - 1:+.2%})")
    p = eq["primary"]
    say(f"  of which primary: {p[-1] - p[0]:+,.0f}, where it never traded: stock held from earlier weeks, rising")

    text = "\n".join(lines)
    OUT.mkdir(exist_ok=True)
    (OUT / "broker_dec3.txt").write_text(text + "\n")
    print(text)


if __name__ == "__main__":
    main(pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT)
