"""HW9 feature flag: an optional per-order notional cap in MyTrader.gate().

STT_MAX_ORDER_NOTIONAL (dollars) turns it on; unset or 0 leaves gate()
exactly as it was. Closing orders (stops, kill-switch flattens) are never cut.

Run:  PYTHONPATH=engine:. python -m pytest tests/test_hw_feature_flag.py -v
"""

from __future__ import annotations

import pytest
from shared.messages import Signal

import team.trader
from team.common import TickClock
from team.trader import MyTrader

SCENARIO = {"scenario": {"flags": {"shorts_allowed": True}, "position_limit": 1000,
                         "order_quota": 8, "maintenance_fraction": 0.4,
                         "config": {"LULD_BAND_PCT": 0.08}}, "tick": 100}
PRICES = {"AMD": 100.0, "MSFT": 400.0, "NFLX": 700.0}


class FakeMarket:
    def symbols(self):
        return list(PRICES)

    def best_bid(self, s):
        return PRICES[s] - 0.1

    def best_ask(self, s):
        return PRICES[s] + 0.1

    def mid_price(self, s):
        return PRICES[s]


class FakePortfolio:
    def __init__(self, cash=100_000.0, **positions):
        self.cash = cash
        self.positions = dict(positions)
        self.realized_pnl = 0.0
        self.total_fees_paid = 0.0

    def can_buy(self, symbol, qty, price):
        return self.cash >= qty * price


@pytest.fixture
def make_seat(tmp_path, monkeypatch):
    import team.risk
    monkeypatch.setattr(team.risk, "KILL_DIR", tmp_path)

    def _make(**positions):
        clock = TickClock(now=lambda: 0.0)
        clock.note(100)
        t = MyTrader(clock=clock, roles={"signal"}, team_id="stt_11_trader_1",
                     kill_dir=tmp_path)
        t.portfolio = FakePortfolio(**positions)
        t.on_open(SCENARIO)
        for sym, px in PRICES.items():
            t.on_book(sym, px)
        return t
    return _make


def run_gate(seat, sym, side, qty, closing=False):
    sig = Signal(symbol=sym, side=side, quantity=qty, price=PRICES[sym])
    if closing:
        seat._closing_sig = sig          # what a stop / kill-switch flatten sets
    out = seat.gate(sig, FakeMarket(), seat.portfolio)
    return None if out is None else (out.symbol, out.side, out.quantity)


CASES = [
    ("AMD", "buy", 10, False, {}),               # small buy
    ("AMD", "buy", 500, False, {}),              # max-size buy
    ("MSFT", "buy", 100, False, {}),             # $40k buy
    ("MSFT", "sell", 50, False, {"MSFT": 200}),  # sell part of a long
    ("NFLX", "sell", 40, True, {"NFLX": 40}),    # a closing order
]


def test_flag_is_off_by_default():
    assert team.trader.MAX_ORDER_NOTIONAL == 0


@pytest.mark.parametrize("sym, side, qty, closing, pos", CASES)
def test_off_path_is_unchanged(make_seat, monkeypatch, sym, side, qty, closing, pos):
    """Flag OFF (0) and flag absurdly high give the same order: the cap never bites."""
    monkeypatch.setattr(team.trader, "MAX_ORDER_NOTIONAL", 0)
    off = run_gate(make_seat(**pos), sym, side, qty, closing)
    monkeypatch.setattr(team.trader, "MAX_ORDER_NOTIONAL", 1e12)
    huge = run_gate(make_seat(**pos), sym, side, qty, closing)
    assert off is not None and off == huge


def test_on_cuts_an_order_to_the_dollar_cap(make_seat, monkeypatch):
    monkeypatch.setattr(team.trader, "MAX_ORDER_NOTIONAL", 10_000)
    assert run_gate(make_seat(), "MSFT", "buy", 100) == ("MSFT", "buy", 25)   # $40k -> $10k
    assert run_gate(make_seat(), "AMD", "buy", 50) == ("AMD", "buy", 50)      # $5k: under the cap


def test_on_never_cuts_a_closing_order(make_seat, monkeypatch):
    monkeypatch.setattr(team.trader, "MAX_ORDER_NOTIONAL", 10_000)
    assert run_gate(make_seat(NFLX=100), "NFLX", "sell", 100, closing=True) == ("NFLX", "sell", 100)
