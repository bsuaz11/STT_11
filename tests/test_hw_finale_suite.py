"""
Homework: the finale bot (team.trader.MyTrader) as unattended software.

    1. signal math on hand-built inputs        (team/news.py: the headline score)
    2. position / P&L accounting               (team/risk.py: PositionBook, SessionStop)
    3. edge cases that kill live bots          (empty, one-sided, zero, NaN book;
                                                insufficient cash; None from on_tick)
    4. failure injection                       (a book that vanishes / goes NaN mid-stop)
    5. async                                   (TakerBot._place_order, the wire path)
    6. simulator integration and determinism   (team/sim_adapter.py)

No network: every market here is a fake or the offline simulator.
"""

from __future__ import annotations

import logging
import math
import time

import pytest
from shared.messages import PlaceOrder, Signal

from arena import Trader, as_signal_fn
from sim.session import SimSession
from team import news
from team.common import TickClock
from team.risk import TRADER_LIMITS, PositionBook, SessionStop
from team.sim_adapter import SimFinaleBot
from team.trader import MyTrader, TakerBot

NAN = float("nan")


# ── Fakes and fixtures ──────────────────────────────────────────────────
class FakeMarket:
    """The read surface on_tick uses. touch: symbol -> (bid, ask); either may
    be None (no quotes on that side) or NaN (a corrupt feed)."""

    def __init__(self, **touch: tuple) -> None:
        self.touch = touch

    def symbols(self):
        return list(self.touch)

    def best_bid(self, s):
        return self.touch.get(s, (None, None))[0]

    def best_ask(self, s):
        return self.touch.get(s, (None, None))[1]

    def mid_price(self, s):
        b, a = self.touch.get(s, (None, None))
        return (b + a) / 2 if b is not None and a is not None else None

    def prices(self, s):
        return []


class FakePortfolio:
    def __init__(self, cash: float = 100_000.0, positions: dict | None = None) -> None:
        self.cash = cash
        self.positions = dict(positions or {})

    def can_buy(self, symbol, qty, price):
        return self.cash >= qty * price * 1.001

    def can_sell(self, symbol, qty):
        return self.positions.get(symbol, 0) >= qty


@pytest.fixture(autouse=True)
def _quiet():
    logging.disable(logging.WARNING)
    yield
    logging.disable(logging.NOTSET)


@pytest.fixture
def clock():
    c = TickClock(now=lambda: 0.0)     # frozen: only note() moves time
    c.note(10)
    return c


@pytest.fixture
def bot(clock, tmp_path):
    """A finale seat after the open, with AAPL marked at 300."""
    t = MyTrader(clock=clock, roles={"signal", "probe"}, team_id="stt_11_trader_1",
                 kill_dir=tmp_path)
    t.on_open({"tick": 10, "scenario": {}})
    t.on_book("AAPL", 300.0)
    return t


@pytest.fixture
def long_aapl(bot):
    """bot holding 100 AAPL bought at 300, with the risk layer's baseline set."""
    bot.on_fill("buy", "AAPL", 100, 300.0)
    pf = FakePortfolio(cash=70_000.0, positions={"AAPL": 100})
    assert bot.on_tick(FakeMarket(AAPL=(299.9, 300.1)), pf) is None
    return bot, pf


def run_sim(seed, ticks=400, make_bot=SimFinaleBot):
    return SimSession().run(n_ticks=ticks, seed=seed, verbose=False,
                            strategies=[("my_bot", as_signal_fn(make_bot()))],
                            symbols=["AAPL"])


# ═══ 1. Signal math ═════════════════════════════════════════════════════
@pytest.mark.parametrize("headline, sign", [
    ("Acme beats estimates and raises guidance", +1),
    ("Acme cuts guidance after weak demand", -1),
    ("Acme files for bankruptcy", -1),
    ("Acme names new chief marketing officer", 0),
    ("", 0),
])
def test_headline_score_has_the_right_sign(headline, sign):
    s = news.score(headline)
    assert -1.0 <= s <= 1.0
    if sign == 0:
        assert abs(s) < news.THRESHOLD              # routine news is never traded
    else:
        assert s * sign >= news.THRESHOLD           # directional news clears the bar


def test_a_negator_flips_and_weakens_the_word_after_it():
    plain, negated = news.score("Acme fraud"), news.score("Acme denies fraud")
    assert plain < 0 < negated and abs(negated) < abs(plain)


# ═══ 2. Position and P&L accounting ═════════════════════════════════════
@pytest.mark.parametrize("fills, entry", [
    ([("buy", 100, 300.0)], 300.0),
    ([("buy", 100, 300.0), ("buy", 100, 310.0)], 305.0),     # adding: weighted average
    ([("buy", 100, 300.0), ("sell", 40, 320.0)], 300.0),     # trimming keeps the entry
    ([("buy", 100, 300.0), ("sell", 150, 320.0)], 320.0),    # flipping: a new entry
    ([("buy", 100, 300.0), ("sell", 100, 320.0)], None),     # flat: no entry
])
def test_position_book_entry_price(fills, entry):
    book = PositionBook(TRADER_LIMITS)
    for side, qty, px in fills:
        book.on_fill("AAPL", side, qty, px)
    assert book.entry("AAPL") == entry


def test_session_pnl_is_equity_against_the_opening_baseline():
    stop = SessionStop(TRADER_LIMITS, capital=100_000.0)
    stop.update(100_000.0)
    stop.update(101_250.0)
    assert stop.pnl == pytest.approx(1_250.0)
    stop.update(99_500.0)
    assert stop.pnl == pytest.approx(-500.0) and not stop.soft and not stop.hard


def test_equity_marks_positions_at_the_venue_mark(bot):
    pf = FakePortfolio(cash=70_000.0, positions={"AAPL": 100})
    bot.on_book("AAPL", 310.0)
    assert bot._equity(FakeMarket(AAPL=(309.9, 310.1)), pf) == pytest.approx(101_000.0)


# ═══ 3. Edge cases that kill live bots ══════════════════════════════════
BAD_BOOKS = {
    "empty book": FakeMarket(),
    "one-sided (no bid)": FakeMarket(AAPL=(None, 300.1)),
    "one-sided (no ask)": FakeMarket(AAPL=(299.9, None)),
    "zero price": FakeMarket(AAPL=(0.0, 0.0)),
    "NaN price": FakeMarket(AAPL=(NAN, NAN)),
}


@pytest.mark.parametrize("held", [{}, {"AAPL": 100}], ids=["flat", "long"])
@pytest.mark.parametrize("market", BAD_BOOKS.values(), ids=BAD_BOOKS.keys())
def test_a_broken_book_never_raises_and_never_sends_a_bad_price(bot, clock, market, held):
    pf = FakePortfolio(positions=held)
    for tick in range(11, 41):
        clock.note(tick)
        for s in market.symbols():
            bot.on_book(s, market.mid_price(s) or 0.0)
        sig = bot.on_tick(market, pf)
        if sig is not None:
            sig = bot.gate(sig, market, pf)
        assert sig is None or (math.isfinite(sig.price) and sig.price > 0)


@pytest.mark.parametrize("cash, qty_out", [(100_000.0, 10), (1_000.0, 3), (100.0, None), (0.0, None)])
def test_gate_never_spends_cash_the_seat_does_not_have(bot, cash, qty_out):
    pf = FakePortfolio(cash=cash)
    sig = bot.gate(Signal(symbol="AAPL", side="buy", quantity=10, price=300.0),
                   FakeMarket(AAPL=(299.9, 300.1)), pf)
    assert (sig.quantity if sig else None) == qty_out    # 90% of cash at most


class _Silent(Trader):
    def on_tick(self, market, portfolio):
        return None


def test_a_strategy_returning_none_leaves_the_sim_account_untouched():
    result = run_sim(seed=1, ticks=100, make_bot=_Silent)
    me = next(r for r in result.leaderboard if r["team_id"] == "my_bot")
    assert me["net_worth"] == me["cash"] == 100_000.0 and not me["positions"]


# ═══ 4. Failure injection ═══════════════════════════════════════════════
class VanishingMarket(FakeMarket):
    """A healthy book until `die_at`, then gone (mode="empty") or NaN."""

    def __init__(self, clock: TickClock, die_at: int, mode: str) -> None:
        super().__init__(AAPL=(249.9, 250.1))
        self.clock, self.die_at, self.mode = clock, die_at, mode

    def _dead(self):
        return self.clock.now() >= self.die_at

    def best_bid(self, s):
        return (None if self.mode == "empty" else NAN) if self._dead() else super().best_bid(s)

    def best_ask(self, s):
        return (None if self.mode == "empty" else NAN) if self._dead() else super().best_ask(s)

    def mid_price(self, s):
        return (None if self.mode == "empty" else NAN) if self._dead() else super().mid_price(s)


@pytest.mark.parametrize("mode", ["empty", "nan"])
def test_a_stop_that_fires_into_a_dead_book_waits_instead_of_raising(long_aapl, clock, mode):
    """Regression: a NaN bid is truthy, so the position stop used to send
    `sell 100 AAPL @ nan` and gate() passed it."""
    bot, pf = long_aapl
    market = VanishingMarket(clock, die_at=12, mode=mode)
    clock.note(12)
    bot.on_book("AAPL", 250.0)                    # mark crashes 17%: the stop wants out
    for tick in range(12, 20):                    # ...but the book is gone
        clock.note(tick)
        assert bot.on_tick(market, pf) is None
    market.die_at = 10_000                        # the book comes back
    clock.note(20)
    sig = bot.gate(bot.on_tick(market, pf), market, pf)
    assert sig.side == "sell" and sig.quantity == 100 and sig.price == pytest.approx(249.4, abs=0.1)


# ═══ 5. Async: the wire path ════════════════════════════════════════════
@pytest.fixture
def wired(bot):
    """bot behind a TakerBot whose socket writes land in a list."""
    taker = TakerBot(bot)
    taker.portfolio.cash = 100_000.0
    sent: list = []

    async def to_wire(msg):
        sent.append(msg)
    taker._send, taker._ws, taker._session_open = to_wire, object(), True
    taker._market = FakeMarket(AAPL=(299.9, 300.1))
    bot.venue_primary.on_book("AAPL", [[299.9, 100]], [[300.1, 100]], 300.0, now=time.monotonic())
    return taker, sent


@pytest.mark.asyncio
@pytest.mark.parametrize("price, reaches_wire", [(300.2, True), (NAN, False), (0.0, False), (-5.0, False)])
async def test_only_a_sane_price_reaches_the_socket(wired, price, reaches_wire):
    taker, sent = wired
    await taker._place_order(Signal(symbol="AAPL", side="buy", quantity=5, price=price))
    orders = [m for m in sent if isinstance(m, PlaceOrder)]
    assert bool(orders) is reaches_wire
    if orders:
        assert orders[0].quantity == 5 and orders[0].order_type == "ioc"


# ═══ 6. The simulator ═══════════════════════════════════════════════════
def test_the_finale_bot_runs_a_whole_sim_session_and_stays_flat():
    """Offline the finale bot has no tells, no NEWS tape, no lead-lag links,
    and its ML model calls flat on sim books (team/sim_adapter.py), so the
    honest expectation is: it runs every tick without error and trades nothing."""
    adapters = []

    def make():
        adapters.append(SimFinaleBot())
        return adapters[0]
    result = run_sim(seed=3, make_bot=make)
    me = next(r for r in result.leaderboard if r["team_id"] == "my_bot")
    stats = adapters[0].stats
    assert stats["calls"] == 400                  # one call per tick per symbol
    assert stats["sent"] == 0 and not me["positions"]
    assert me["net_worth"] == pytest.approx(100_000.0)
    assert not adapters[0].bot.risk.kill.active(adapters[0].clock.now())


def test_session_is_deterministic_under_a_seed():
    a, b = run_sim(seed=3), run_sim(seed=3)
    assert [r["net_worth"] for r in a.leaderboard] == [r["net_worth"] for r in b.leaderboard]
    # The market replays exactly too. (Prices are a pure function of symbol and
    # tick in plugins/securities/defaults.py, so this holds for any seed.)
    assert a.price_history == b.price_history
