"""
Homework 9, Task 5: regression tests behind homework9/RUNBOOK.md.

Each failure in the run-book is reproduced here, then the bot's response is
asserted.

    Failure 1: "my bot disconnected"
        1a  the reconnect loop survives every way a socket can drop
        1b  three reconnects in 300 ticks trip the kill switch for 120 ticks
        1c  a feed that goes silent (socket up, no data) stops orders, then recovers
        1d  a process restart mid-session restores its open exit plans

    Failure 2: "the book disappeared / the price went stale"
        2a  a frozen quote (older than STALE_SEC) is never routed; a fresh one is
        2b  an empty or NaN book mid-stop: see test_hw_finale_suite.py,
            test_a_stop_that_fires_into_a_dead_book_waits_instead_of_raising
"""

from __future__ import annotations

import asyncio
import logging
import time

import pytest
import trader.trader as plumbing
import websockets
from shared.messages import PlaceOrder, Signal

from team.common import TickClock
from team.risk import TRADER_LIMITS
from team.trader import MyTrader, TakerBot
from team.venues import STALE_SEC


class Market:
    def __init__(self, **touch):
        self.touch = touch

    def symbols(self):
        return list(self.touch)

    def best_bid(self, s):
        return self.touch.get(s, (None, None))[0]

    def best_ask(self, s):
        return self.touch.get(s, (None, None))[1]

    def mid_price(self, s):
        b, a = self.touch.get(s, (None, None))
        return (b + a) / 2 if b and a else None


class Portfolio:
    def __init__(self, cash=100_000.0, **positions):
        self.cash, self.positions = cash, dict(positions)

    def can_buy(self, *_):
        return True


@pytest.fixture(autouse=True)
def _quiet():
    logging.disable(logging.CRITICAL)
    yield
    logging.disable(logging.NOTSET)


@pytest.fixture
def seat(tmp_path):
    """A finale seat after the open whose signal role always wants 10 AAPL."""
    clock = TickClock(now=lambda: 0.0)
    clock.note(100)
    t = MyTrader(clock=clock, roles={"signal"}, team_id="stt_11_trader_1",
                 kill_dir=tmp_path / "kill", state_path=tmp_path / "state.json")
    t.on_open({"tick": 100, "scenario": {}})
    t._signal_order = lambda m, p: Signal(symbol="AAPL", side="buy", quantity=10,
                                          price=m.best_ask("AAPL"))
    return t


# ═══ Failure 1: "my bot disconnected" ═══════════════════════════════════
def _closed():
    return websockets.exceptions.ConnectionClosedError(None, None)


@pytest.mark.asyncio
async def test_1a_the_reconnect_loop_survives_every_kind_of_drop(seat, monkeypatch):
    """Each cycle: connect (or fail to), listen until the socket drops, retry.
    The script: clean close, abnormal close, host unreachable, an unexpected
    error inside listen, clean close, then the test stops the loop."""
    script = ["clean", "closed", "unreachable", "error", "clean", "stop"]
    seen = {"connects": 0, "markets": [], "synced_flags": []}
    bot = TakerBot(seat)

    async def fake_connect(self):                       # TraderBot.connect: the socket
        step = script[seen["connects"]]
        seen["connects"] += 1
        if step == "stop":
            raise asyncio.CancelledError
        if step == "unreachable":
            raise OSError("connection refused")
        self._ws = type("WS", (), {"close": lambda s: asyncio.sleep(0)})()
        self._step = step

    async def fake_listen(self):                        # returns or raises like a dropped socket
        seen["markets"].append(self.market)             # kept alive, so ids can't be reused
        seen["synced_flags"].append(self._portfolio_synced)
        if self._step == "closed":
            raise _closed()
        if self._step == "error":
            raise RuntimeError("bad frame")

    async def idle_trading_loop(self):
        await asyncio.Event().wait()

    real_sleep = asyncio.sleep
    monkeypatch.setattr(plumbing.TraderBot, "connect", fake_connect)
    monkeypatch.setattr(plumbing.TraderBot, "listen", fake_listen)
    monkeypatch.setattr(plumbing.TraderBot, "trading_loop", idle_trading_loop)
    monkeypatch.setattr(plumbing.asyncio, "sleep", lambda d: real_sleep(0))   # no 3 s retry wait
    monkeypatch.setattr(plumbing, "_print_startup", lambda: None)

    with pytest.raises(asyncio.CancelledError):
        await bot.run()
    assert seen["connects"] == len(script)              # it kept dialling after every drop
    assert len({id(m) for m in seen["markets"]}) == 4   # a fresh book after each real connect
    assert seen["synced_flags"] == [False] * 4          # cash/positions re-read from the venue
    assert "reconnects" in seat.risk.kill.reasons()     # 4 connects, 3 of them RE-connects


def test_1b_a_reconnect_storm_trips_the_kill_switch_then_cools_off(seat):
    m, pf = Market(AAPL=(299.9, 300.1)), Portfolio()
    for k in range(3):                                  # connect + 2 reconnects: fine
        seat.risk.on_connect(100 + k)
    seat.on_book("AAPL", 300.0)
    assert seat.on_tick(m, pf) is not None
    seat.risk.on_connect(103)                           # the 3rd reconnect inside 300 ticks
    assert seat.on_tick(m, pf) is None and seat.risk.kill.reasons() == ["reconnects"]
    seat.clock.note(103 + TRADER_LIMITS.reconnect_cooldown_ticks)
    seat.on_book("AAPL", 300.0)
    assert seat.on_tick(m, pf) is not None              # cooled off by itself, no human needed


def test_1c_a_silent_feed_stops_orders_until_data_returns(seat):
    m, pf = Market(AAPL=(299.9, 300.1)), Portfolio()
    seat.risk.on_connect(100)
    seat.on_book("AAPL", 300.0)
    assert seat.on_tick(m, pf) is not None
    for tick in range(101, 117):                        # socket up, nothing arrives for 16 ticks
        seat.clock.note(tick)
        out = seat.on_tick(m, pf)
    assert out is None and seat.risk.kill.reasons() == ["stale_feed"]
    seat.clock.note(117)
    seat.on_book("AAPL", 300.0)                         # the feed comes back
    assert seat.on_tick(m, pf) is not None and not seat.risk.kill.reasons()


def test_1d_a_restart_mid_session_restores_open_exit_plans(seat, tmp_path):
    seat._listings["LUNA"] = {"offer": 34.0, "high": 36.5, "t0": 90.0}
    seat._save_state()
    restarted = MyTrader(clock=seat.clock, roles={"signal"}, team_id="stt_11_trader_1",
                         kill_dir=tmp_path / "kill", state_path=tmp_path / "state.json")
    restarted.on_open({"tick": 150, "scenario": {}, "late_join": True})
    assert restarted._listings == {"LUNA": {"offer": 34.0, "high": 36.5, "t0": 90.0}}


def test_1d_a_state_file_from_another_session_is_ignored(seat, tmp_path):
    seat._listings["LUNA"] = {"offer": 34.0}
    seat._save_state()
    seat.clock.note(100 + 3_601)                        # older than one block
    restarted = MyTrader(clock=seat.clock, roles={"signal"}, team_id="stt_11_trader_1",
                         kill_dir=tmp_path / "kill", state_path=tmp_path / "state.json")
    restarted.on_open({"tick": 3_701, "scenario": {}, "late_join": True})
    assert restarted._listings == {}


# ═══ Failure 2: "the book disappeared / the price went stale" ═══════════
@pytest.fixture
def wired(seat):
    taker = TakerBot(seat)
    taker.portfolio.cash = 100_000.0
    sent: list = []

    async def to_wire(msg):
        sent.append(msg)
    taker._send, taker._ws, taker._session_open = to_wire, object(), True
    taker._market = Market(AAPL=(299.9, 300.1))
    seat.on_book("AAPL", 300.0)
    return taker, sent


def _quote(seat, age_sec):
    seat.venue_primary.on_book("AAPL", [[299.9, 100]], [[300.1, 100]], 300.0,
                               now=time.monotonic() - age_sec)


@pytest.mark.asyncio
@pytest.mark.parametrize("age, routed", [(0.0, True), (STALE_SEC - 1, True),
                                         (STALE_SEC + 1, False), (120.0, False)])
async def test_2a_a_frozen_quote_is_never_routed(wired, age, routed):
    """Regression: with one venue, an order priced off a 2-minute-old quote
    used to go straight to the wire. Now the primary gets the same STALE_SEC
    rule route() applies to the other venues."""
    taker, sent = wired
    _quote(taker._owner, age)
    await taker._place_order(Signal(symbol="AAPL", side="buy", quantity=5, price=300.2))
    assert any(isinstance(m, PlaceOrder) for m in sent) is routed


@pytest.mark.asyncio
async def test_2a_the_order_goes_as_soon_as_a_fresh_quote_arrives(wired):
    taker, sent = wired
    _quote(taker._owner, 120.0)
    sig = Signal(symbol="AAPL", side="buy", quantity=5, price=300.2)
    await taker._place_order(sig)
    assert not sent and not taker._owner._is_pending("AAPL")   # held, symbol freed to retry
    _quote(taker._owner, 0.0)
    await taker._place_order(sig)
    assert [m.quantity for m in sent if isinstance(m, PlaceOrder)] == [5]
