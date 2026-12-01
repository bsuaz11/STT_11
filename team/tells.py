"""
team/tells.py — read the house desk's tells live (Phase 5, the finale).

The finale venues run a house execution desk (prints with buyer_id or
seller_id "house_desk"). A small desk print (1–8 lots) is a tell: a few ticks
later the desk works a large order, in a direction set by a hidden rule. The
rule was learned from the week-9 history by Phase5/tells_train.py and lives in
models/tells_v1.json as a lookup table:

    direction = m[size][agree] × the tell's side
    agree     = +1 if the tell is on the same side as the desk's previous
                small print in this symbol ON THIS VENUE, −1 if opposite,
                0 if none was seen (a fresh start: no call)
    m = 0     no call (the tells that mean nothing)

Out of sample: 84% against the move, on sessions the table never saw.

One desk order can fill against several resting orders, and each fill is a
separate trade message, arriving back to back. So prints are summed per
(venue, symbol, side) and judged only once no more arrive for AGG_SEC: a
17-lot child that fills 13 + 4 is one 17-lot print, not a 4-lot tell.

Pure and clock-free: the caller passes wall-clock seconds (for the grouping)
and the exchange tick (for the record). TakerBot feeds it; the `tells` role
in team/trader.py trades what it returns.
"""

from __future__ import annotations

import json
import logging
import pathlib
from dataclasses import dataclass

logger = logging.getLogger(__name__)

DESK_ID = "house_desk"
ARTIFACT = pathlib.Path(__file__).resolve().parent.parent / "models" / "tells_v1.json"
AGG_SEC = 0.12            # a desk order's fills arrive within ms of each other
TELL_MAX = 8

# The table Phase5/tells_train.py learned (used if the artifact is missing or
# unreadable). Key (size, agree) → m.
DEFAULT_TABLE: dict[tuple[int, int], int] = {
    (1, 1): 1, (1, -1): -1, (2, 1): -1, (2, -1): 1,
    (3, 1): 0, (3, -1): 1, (4, 1): -1, (4, -1): 0,
    (5, 1): 0, (5, -1): -1, (6, 1): 1, (6, -1): 0,
    (7, 1): -1, (7, -1): 1, (8, 1): 1, (8, -1): -1,
}


def load_table(path: pathlib.Path = ARTIFACT) -> tuple[dict[tuple[int, int], int], str]:
    """The learned table and where it came from."""
    try:
        raw = json.loads(path.read_text())
        table = {}
        for key, m in raw["table"].items():
            q, a = key.split("|")
            table[(int(q), int(a))] = int(m)
        if not any(table.values()):
            raise ValueError("empty table")
        return table, f"{path.name} (oos {raw.get('oos', {}).get('accuracy_mark', '?')})"
    except Exception as exc:  # noqa: BLE001 — any problem: the built-in table
        logger.warning("Tells: %s unreadable (%s) — using the built-in table", path, exc)
        return dict(DEFAULT_TABLE), "built-in"


@dataclass
class Tell:
    """One judged small desk print."""
    venue: str
    symbol: str
    side: int             # +1 the desk bought, −1 it sold
    qty: int
    tick: float           # exchange tick of its first fill
    agree: int            # vs the previous small print (+1 / −1 / 0)
    direction: int        # +1 buy, −1 sell, 0 no call
    wall: float           # wall-clock seconds of its first fill

    @property
    def call(self) -> str | None:
        return {1: "buy", -1: "sell"}.get(self.direction)


class TellTracker:
    """Groups desk fills into prints and calls each tell."""

    def __init__(self, table: dict[tuple[int, int], int] | None = None,
                 skip: tuple[str, ...] = ()) -> None:
        if table is None:
            table, self.source = load_table()
        else:
            self.source = "given"
        self.table = table
        self.skip = set(skip)
        self._open: dict[tuple[str, str, int], list] = {}    # key -> [qty, tick, first wall, last wall]
        self._prev: dict[tuple[str, str], int] = {}          # (venue, symbol) -> side of the last small print
        self.seen = 0
        self.called = 0

    def on_trade(self, venue: str, symbol: str, quantity: int, buyer_id: str, seller_id: str,
                 tick: float, wall: float) -> bool:
        """Feed every public print. True if it was the desk's."""
        if buyer_id == DESK_ID:
            side = 1
        elif seller_id == DESK_ID:
            side = -1
        else:
            return False
        if symbol in self.skip:
            return True
        key = (venue, symbol, side)
        cur = self._open.get(key)
        if cur is None:
            self._open[key] = [int(quantity), tick, wall, wall]
        else:
            cur[0] += int(quantity)
            cur[3] = wall
        return True

    def pending(self) -> bool:
        return bool(self._open)

    def flush(self, wall: float, force: bool = False) -> list[Tell]:
        """Judge every print that has been quiet for AGG_SEC. Returns the tells
        (calls and no-calls) in arrival order."""
        done = [k for k, v in self._open.items() if force or wall - v[3] >= AGG_SEC]
        done.sort(key=lambda k: self._open[k][2])
        out = []
        for key in done:
            qty, tick, first, _ = self._open.pop(key)
            venue, symbol, side = key
            if qty > TELL_MAX:
                continue
            prev = self._prev.get((venue, symbol))
            agree = 0 if prev is None else (1 if prev == side else -1)
            self._prev[(venue, symbol)] = side
            m = self.table.get((qty, agree), 0)
            tell = Tell(venue, symbol, side, qty, tick, agree, m * side, first)
            self.seen += 1
            self.called += tell.direction != 0
            out.append(tell)
        return out

    def new_session(self) -> None:
        self._open.clear()
        self._prev.clear()
