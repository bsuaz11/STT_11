"""
STT_11 — run the finale seat inside the offline simulator (sim/session.py).

    from arena import as_signal_fn
    from sim.session import SimSession
    from team.sim_adapter import SimFinaleBot

    SimSession().run(n_ticks=2000, seed=7, symbols=["AAPL", "NVDA", "TSLA"],
                     strategies=[("my_finale_bot", as_signal_fn(SimFinaleBot()))])

team.trader.MyTrader is event driven: live, TakerBot feeds it the venue mark
(on_book), the opening cross (on_open), book depth for the ML features
(ml_on_book), public prints for the tells, and NEWS headlines, and only then
calls on_tick. The simulator calls nothing but on_tick. SimFinaleBot does the
feeding the simulator can support, so the bot that runs here is the finale
bot itself, risk layer and gate() included, not a copy of its signal.

What the simulator cannot supply, and so never fires here: desk tells and the
NEWS tape (finale only), the hidden lead-lag links, a probe on MSFT (not a sim
symbol), and the ML model's calls (trained on arena books; on sim books it
calls "flat"). Offline, the seat is expected to stay flat. That is reported,
not hidden: see `stats`.

Determinism: the clock is the simulator's tick count (len(history)), never the
wall clock, so the same seed gives the same session.
"""

from __future__ import annotations

import collections
import pathlib
import tempfile
from typing import Any

from shared.messages import Signal

from arena import Trader
from team.common import TickClock
from team.trader import MyTrader

SIM_SEAT = "stt_11_trader_1"   # the finale seat: every role switched on


class SimFinaleBot(Trader):
    """The finale seat, driven by the simulator's prices and tick count."""

    def __init__(self, roles: set[str] | None = None, team_id: str = SIM_SEAT,
                 kill_dir: pathlib.Path | None = None) -> None:
        super().__init__()
        self.clock = TickClock(now=lambda: 0.0)     # frozen: only note() moves it
        # The kill switch reads a KILL file from kill_dir. Never share the live
        # seat's directory: a KILL left there would silently stop the sim run.
        kill_dir = kill_dir or pathlib.Path(tempfile.mkdtemp(prefix="stt11-sim-kill-"))
        self.bot = MyTrader(clock=self.clock, roles=roles, team_id=team_id, kill_dir=kill_dir)
        self._tick = -1
        self.stats: collections.Counter[str] = collections.Counter()

    def on_tick(self, market: Any, portfolio: Any) -> Signal | None:
        syms = market.symbols()
        tick = len(market.prices(syms[0])) if syms else 0
        if tick != self._tick:                       # once per sim tick, not per symbol
            self._new_tick(tick, market)
        self._feed_depth(market)
        sig = self.bot.on_tick(market, portfolio)    # the risk layer runs first in here
        self.stats["calls"] += 1
        if sig is None:
            return None
        sig = self.bot.gate(sig, market, portfolio)  # the one place orders leave the bot
        if sig is None:
            self.stats["blocked"] += 1
            return None
        self.bot.note_sent(sig)
        self.stats["sent"] += 1
        return sig

    def _new_tick(self, tick: int, market: Any) -> None:
        self.clock.note(float(tick))
        if self._tick < 0:                           # first tick: the session opens
            self.bot.on_open({"tick": float(tick), "scenario": {}})
        self._tick = tick
        for s in market.symbols():
            self.bot.on_book(s, market.mid_price(s) or 0.0)

    def _feed_depth(self, market: Any) -> None:
        """The sim shows the book of the symbol it is asking about: top of book
        only, so the ML features see the touch with a nominal size."""
        for s in market.symbols():
            bid, ask = market.best_bid(s), market.best_ask(s)
            if bid and ask:
                self.bot.ml_on_book(s, [[bid, 100]], [[ask, 100]], market.mid_price(s) or 0.0)
