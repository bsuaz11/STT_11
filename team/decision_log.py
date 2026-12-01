"""
STT_11 — the structured decision log (Phase 4).

One JSON object per line, one line per thing the bot decided or learned:

    tick     once per exchange tick: equity, session P&L, cash, positions,
             risk state, open strategies (the "what was it thinking" line)
    signal   a role proposed an order (which role, what, why)
    gate     the hard limits shrank or blocked it (and why)
    order    it went out (venue, route reason) — or was held (quota, no venue)
    fill     a fill, attributed to the role that owns the symbol
    reject   a venue reject
    risk     the risk state changed (kill switch, soft/hard stop, cool-downs)
    event    a session event (halt, print, flash, IPO, fee schedule, …)
    board    the venue's leaderboard view of this seat (net worth, positions)
    quote    (broker) the quotes it put up in a symbol, and why
    stats    once a minute: quota use, hot-path timing, per-role scorecards
    conn     connect / disconnect

Every line carries `ts` (unix seconds), `clock` (local HH:MM:SS.mmm, to match
the text log), `tick` (the exchange's logical clock) and `seat`, so
"what was the bot thinking at 14:32?" is a filter on `clock`
(scripts/decisions.py at 14:32).

Cost: the file is block-buffered and flushed at most once a second (a crash
loses under a second of lines). A write is one json.dumps of a small dict,
~7 µs for the state line, and it is off the per-message path: only decisions and once-a-tick
state are logged, never each book message (Phase4/profile_hot_path.py times
the decision path with this log on).
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import pathlib
import time
from collections.abc import Callable
from typing import IO, Any

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_DIR = ROOT / "Phase4" / "logs" / "decisions"
FLUSH_EVERY_SEC = 1.0


def _default(o: Any) -> Any:
    """json.dumps fallback: sets, tuples-as-keys, dataclasses, anything else."""
    if isinstance(o, (set, frozenset)):
        return sorted(o)
    if hasattr(o, "__dict__"):
        return {k: v for k, v in vars(o).items() if not k.startswith("_")}
    return str(o)


_ENCODE = json.JSONEncoder(default=_default, separators=(",", ":"), ensure_ascii=False).encode


class DecisionLog:
    """Append-only JSONL writer. A log with no path is a no-op (tests, tools)."""

    def __init__(self, path: pathlib.Path | str | None, seat: str,
                 clock: Callable[[], float] | None = None,
                 wall: Callable[[], float] = time.time) -> None:
        self.seat = seat
        self.path = pathlib.Path(path) if path else None
        self._clock = clock
        self._wall = wall
        self._fh: IO[str] | None = None
        self._flushed = 0.0
        self._sec = -1                      # the second the cached HH:MM:SS is for
        self._hms = ""
        self.lines = 0
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._fh = open(self.path, "a", buffering=1 << 16)  # noqa: SIM115  (open for the process lifetime)

    @property
    def enabled(self) -> bool:
        return self._fh is not None

    @classmethod
    def from_env(cls, seat: str, clock: Callable[[], float] | None = None) -> DecisionLog:
        """DECISION_LOG=off disables it; DECISION_LOG=<dir> picks the folder
        (run_week8.sh points it at the run's log folder); otherwise
        Phase4/logs/decisions/<date>/<seat>.jsonl."""
        spec = os.environ.get("DECISION_LOG", "").strip()
        if spec.lower() in ("off", "0", "none", "false"):
            return cls(None, seat, clock)
        folder = pathlib.Path(spec) if spec else DEFAULT_DIR / _dt.date.today().strftime("%Y%m%d")  # noqa: DTZ011  (local date, like the text logs)
        return cls(folder / f"{seat}.decisions.jsonl", seat, clock)

    def write(self, kind: str, **fields: Any) -> None:
        """One line. Never raises: the log must not take the bot down."""
        fh = self._fh
        if fh is None:
            return
        ts = self._wall()
        sec = int(ts)
        if sec != self._sec:                # strftime once a second, not per line
            self._sec, self._hms = sec, _dt.datetime.fromtimestamp(sec).strftime("%H:%M:%S")  # noqa: DTZ006  (local clock)
        rec = {"ts": round(ts, 3),
               "clock": f"{self._hms}.{int((ts - sec) * 1000):03d}",
               "tick": round(self._clock(), 2) if self._clock is not None else None,
               "seat": self.seat, "kind": kind, **fields}
        try:
            fh.write(_ENCODE(rec) + "\n")
        except (TypeError, ValueError, OSError):
            return
        self.lines += 1
        if ts - self._flushed >= FLUSH_EVERY_SEC:
            self._flushed = ts
            try:
                fh.flush()
            except OSError:
                pass

    def close(self) -> None:
        if self._fh is not None:
            try:
                self._fh.close()
            finally:
                self._fh = None


def read(path: pathlib.Path | str) -> list[dict]:
    """Every record in a decisions file (unreadable lines skipped)."""
    out = []
    with open(path) as fh:
        for line in fh:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out
