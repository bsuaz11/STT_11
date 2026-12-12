"""
Homework: the kill switch, driven past its thresholds and proven to stay fired.

The guard (team/trader.py, top of MyTrader._decide, which on_tick calls first):

    max position per symbol   gate() -> _seat_caps(): 830 shares a seat, team ≤ 980
    max gross notional        gate() -> risk.check() -> notional_room(): 2.0 × equity
    daily-loss stop           risk.update() -> SessionStop: at −5% of capital the
                              kill switch trips WITH flatten; one closing IOC a
                              tick, then None for the rest of the session

"Before any signal logic" is tested, not just claimed: the signal role is
replaced by a greedy one that always wants to buy, and its call count must
stop growing the moment the stop trips.
"""

from __future__ import annotations

import logging

import pytest
from shared.messages import Signal

import team.trader as tt
from arena import as_signal_fn
from sim.session import SimSession
from team.common import TickClock
from team.risk import TRADER_LIMITS, RiskLimits
from team.sim_adapter import SimFinaleBot
from team.trader import MyTrader

CAPITAL = 100_000.0
HARD_STOP = TRADER_LIMITS.hard_stop_pct * CAPITAL          # $5,000


# ── Fakes and fixtures ──────────────────────────────────────────────────
class Market:
    """A two-sided book 10 cents wide around each mid; set_mid() moves it."""

    def __init__(self, **mids: float) -> None:
        self.mids = dict(mids)

    def set_mid(self, sym, mid):
        self.mids[sym] = mid

    def symbols(self):
        return list(self.mids)

    def best_bid(self, s):
        return round(self.mids[s] - 0.05, 2) if s in self.mids else None

    def best_ask(self, s):
        return round(self.mids[s] + 0.05, 2) if s in self.mids else None

    def mid_price(self, s):
        return self.mids.get(s)

    def prices(self, s):
        return []


class Portfolio:
    def __init__(self, cash, **positions):
        self.cash, self.positions = cash, dict(positions)

    def can_buy(self, symbol, qty, price):
        return self.cash >= qty * price

    def fill(self, sig):
        """The venue fills the IOC in full at its limit price."""
        d = sig.quantity if sig.side == "buy" else -sig.quantity
        self.positions[sig.symbol] = self.positions.get(sig.symbol, 0) + d
        self.cash -= d * sig.price
        if not self.positions[sig.symbol]:
            del self.positions[sig.symbol]


@pytest.fixture(autouse=True)
def _quiet():
    logging.disable(logging.CRITICAL)
    yield
    logging.disable(logging.NOTSET)


@pytest.fixture
def desk(tmp_path):
    """A finale seat long 400 AMD @ 100 and 100 MSFT @ 400 ($80k gross),
    whose signal role wants to buy 10 AMD on every tick it is asked."""
    clock = TickClock(now=lambda: 0.0)
    clock.note(100)
    t = MyTrader(clock=clock, roles={"signal"}, team_id="stt_11_trader_1", kill_dir=tmp_path)
    t.on_open({"tick": 100, "scenario": {"flags": {"shorts_allowed": True}}})
    m = Market(AMD=100.0, MSFT=400.0)
    pf = Portfolio(CAPITAL - 400 * 100.0 - 100 * 400.0, AMD=400, MSFT=100)
    t.on_fill("buy", "AMD", 400, 100.0)
    t.on_fill("buy", "MSFT", 100, 400.0)
    t.role_calls = 0

    def greedy(market, portfolio):
        t.role_calls += 1
        return Signal(symbol="AMD", side="buy", quantity=10, price=market.best_ask("AMD"))
    t._signal_order = greedy
    return t, m, pf


def tick(t, m, pf, n):
    """Tick n: feed the book, ask the bot, gate and fill what it sends."""
    t.clock.note(float(n))
    for s in m.symbols():
        t.on_book(s, m.mid_price(s))
    sig = t.on_tick(m, pf)
    sig = t.gate(sig, m, pf) if sig is not None else None
    if sig is not None:
        pf.fill(sig)
        t.on_fill(sig.side, sig.symbol, sig.quantity, sig.price)
    return sig


# ═══ The daily-loss stop ════════════════════════════════════════════════
@pytest.mark.parametrize("loss, trips", [
    (HARD_STOP - 100, False),            # −$4,900: soft stop only, still running
    (HARD_STOP, True),                   # exactly −5%: trips
    (HARD_STOP + 2_000, True),           # past it
    (0.5 * CAPITAL, True),               # a disaster
])
def test_the_daily_loss_stop_trips_exactly_at_its_threshold(desk, loss, trips):
    t, m, pf = desk
    tick(t, m, pf, 101)                                   # baseline equity: $100k
    pf.cash -= loss                                       # realized losses and fees
    tick(t, m, pf, 102)
    assert ("session_loss" in t.risk.kill.reasons()) is trips
    assert t.risk.session.hard is trips


@pytest.mark.parametrize("how", ["gap", "bleed"])
def test_past_the_loss_limit_the_bot_flattens_then_goes_silent_for_the_session(desk, how):
    t, m, pf = desk
    assert tick(t, m, pf, 101) is not None                # healthy: the role trades
    if how == "gap":                                      # AMD gaps −16% in one tick
        m.set_mid("AMD", 84.0)
    n = 102
    while "session_loss" not in t.risk.kill.reasons():
        if how == "bleed":                                # −$400 of fees/slippage a tick
            pf.cash -= 400
        sent = tick(t, m, pf, n)
        n += 1
        assert n < 200, "the stop never fired"
    calls_at_trip = t.role_calls

    # Flatten: closing IOCs only, largest position first, never past flat.
    closes = [sent] if sent is not None else []
    while pf.positions:
        sig = tick(t, m, pf, n)
        n += 1
        assert sig is not None and sig.side == "sell", "flatten stalled"
        closes.append(sig)
    assert sorted(c.symbol for c in closes) == ["AMD", "MSFT"]     # one full close each
    assert {c.symbol: c.quantity for c in closes}["MSFT"] == 100 and not pf.positions

    # ...and then nothing, for the rest of the session, whatever happens.
    m.set_mid("AMD", 150.0)                               # the market rips back
    pf.cash += 20_000                                     # P&L is positive again
    for k in range(n, n + 300):
        assert tick(t, m, pf, k) is None
    assert t.role_calls == calls_at_trip                  # the role was never even asked
    assert t.risk.kill.reasons() == ["session_loss"]
    assert t.gate(Signal(symbol="AMD", side="buy", quantity=1, price=150.05), m, pf) is None


def test_only_the_next_session_rearms_the_bot(desk):
    t, m, pf = desk
    tick(t, m, pf, 101)
    pf.cash -= HARD_STOP + 1
    for n in range(102, 110):
        tick(t, m, pf, n)
    assert not pf.positions and t.risk.kill.active(110)
    t.on_open({"tick": 500, "scenario": {}})              # next SESSION_OPEN
    assert tick(t, m, pf, 501) is not None                # trading again
    assert not t.risk.kill.active(501)


# ═══ Position and gross-notional caps (gate) ═══════════════════════════
@pytest.mark.parametrize("held, want, allowed", [
    (0, 500, 500),          # inside the cap
    (400, 500, 430),        # shrunk to the 830-share seat cap
    (830, 10, None),        # at the cap: nothing new
    (-200, 500, 500),       # covering a short first: well inside
])
def test_max_position_per_symbol(tmp_path, held, want, allowed):
    clock = TickClock(now=lambda: 0.0)
    clock.note(100)
    t = MyTrader(clock=clock, roles={"signal"}, team_id="stt_11_trader_1", kill_dir=tmp_path)
    t.on_open({"tick": 100, "scenario": {"flags": {"shorts_allowed": True}}})
    t.on_book("AMD", 10.0)                                # cheap: only the share cap binds
    m, pf = Market(AMD=10.0), Portfolio(CAPITAL - held * 10.0, AMD=held)
    out = t.gate(Signal(symbol="AMD", side="buy", quantity=want, price=10.05), m, pf)
    assert (out.quantity if out else None) == allowed
    assert t._seat_caps("AMD") == (830, 830)


@pytest.mark.parametrize("leg, room_shares", [
    (0, 500),               # nothing held: the 500-share order size binds first
    (187, 500),             # $149.6k gross: $50.4k of room, still capped at 500
    (238, 96),              # $190.4k gross: $9.6k of room = 96 AMD
    (250, None),            # $200k gross = 2.0 × equity: nothing new
])
def test_max_gross_notional(tmp_path, leg, room_shares):
    clock = TickClock(now=lambda: 0.0)
    clock.note(100)
    t = MyTrader(clock=clock, roles={"signal"}, team_id="stt_11_trader_1", kill_dir=tmp_path)
    t.on_open({"tick": 100, "scenario": {"flags": {"shorts_allowed": True}}})
    for sym, px in (("AMD", 100.0), ("MSFT", 400.0), ("NFLX", 400.0)):
        t.on_book(sym, px)
    m = Market(AMD=100.0, MSFT=400.0, NFLX=400.0)
    # Gross held as a long/short pair: net stays 0, so only the gross cap binds,
    # and equity stays $100k.
    pf = Portfolio(CAPITAL, MSFT=leg, NFLX=-leg)
    out = t.gate(Signal(symbol="AMD", side="buy", quantity=500, price=100.05), m, pf)
    assert (out.quantity if out else None) == room_shares


# ═══ End to end, in the simulator ═══════════════════════════════════════
def test_in_the_simulator_the_stop_fires_flattens_and_stays_fired(monkeypatch):
    """The finale bot inside sim.session with a $100 daily-loss limit and a
    role that round-trips AAPL every tick (buy at the ask, sell at the bid):
    spread and two fees a trip take it past the limit, it sells out, and it
    sends nothing more for the whole run."""
    # Soft stop = hard stop, or reduce-only would stop the bleeding first.
    tight = RiskLimits(**{**TRADER_LIMITS.__dict__, "soft_stop_pct": 0.001,
                          "hard_stop_pct": 0.001})            # −$100
    monkeypatch.setattr(tt, "TRADER_LIMITS", tight)
    adapter = SimFinaleBot(roles={"signal"})
    seat, log = adapter.bot, []

    def churn(market, portfolio):
        held = portfolio.positions.get("AAPL", 0)
        if held > 0:
            return Signal(symbol="AAPL", side="sell", quantity=held, price=market.best_bid("AAPL"))
        return Signal(symbol="AAPL", side="buy", quantity=20, price=market.best_ask("AAPL"))
    seat._signal_order = churn
    inner = adapter.on_tick

    def recording(market, portfolio):
        sig = inner(market, portfolio)
        log.append((adapter.clock.now(), sig))
        return sig
    adapter.on_tick = recording

    result = SimSession().run(n_ticks=400, seed=7, verbose=False, symbols=["AAPL"],
                              strategies=[("my_bot", as_signal_fn(adapter))])
    me = next(r for r in result.leaderboard if r["team_id"] == "my_bot")

    trip = next(at for at, _r, why in seat.risk.kill.history if why == "session_loss")
    before = [s for at, s in log if at < trip and s is not None]
    after = [s for at, s in log if at >= trip and s is not None]
    assert {s.side for s in before} == {"buy", "sell"}            # it was trading
    assert all(s.side == "sell" for s in after)                  # then only closes
    last_close = max(at for at, s in log if s is not None)
    assert all(s is None for at, s in log if at > last_close)    # then silence
    assert last_close < 390                                       # ...and a lot of it
    assert not me["positions"]                                    # ended flat
    assert seat.risk.kill.reasons() == ["session_loss"]
