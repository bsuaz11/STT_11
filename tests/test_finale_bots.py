"""Phase 5 Part A (the finale, Thu Dec 3): the desk's tells, the NEWS tape, and
staying flat in the ARENA-10 future. One test per requirement or behaviour.

    trade the desk's tells in the hidden rule's direction   → TellTracker + tells role tests
    react to directional headlines, ignore routine ones     → score() + news role tests
    futures: stay deliberately flat                          → test_*_arena10_*

Run:  PYTHONPATH=engine:. pytest tests/test_finale_bots.py -v
"""

from __future__ import annotations

import asyncio
import pathlib
import sys
import time
from concurrent.futures import Future

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "engine")]

from shared.messages import Signal

import team.broker as tb
import team.trader as tt
from team.common import TickClock
from team.news import score
from team.tells import DEFAULT_TABLE, TellTracker, load_table
from team.trader import MyTrader, TakerBot

SCENARIO = {"scenario": {"flags": {"shorts_allowed": True}, "position_limit": 1000,
                         "order_quota": 10, "maintenance_fraction": 0.4,
                         "config": {"SSR_TRIGGER_PCT": 0.08, "SHORT_LOCATE_CAP": 600,
                                    "LULD_BAND_PCT": 0.08}}, "tick": 100}
DESK = "house_desk"


@pytest.fixture
def kill_dir(tmp_path, monkeypatch):
    import team.risk
    monkeypatch.setattr(team.risk, "KILL_DIR", tmp_path)
    return tmp_path


class FakeMarket:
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
        return (b + a) / 2 if b and a else None


# ═══ 1. Reading the tells ═══════════════════════════════════════════════
def feed(tr: TellTracker, prints, venue="primary"):
    """prints: (tick, qty, desk side +1/-1); fills of one tick 1 ms apart."""
    out = []
    for tick, qty, side in prints:
        tr.on_trade(venue, "AAPL", qty, DESK if side > 0 else "mm", "mm" if side > 0 else DESK,
                    tick=tick, wall=tick)
        out += tr.flush(tick + 1.0)
    return out


def test_the_learned_artifact_is_the_built_in_table():
    table, source = load_table()
    assert "tells_v1.json" in source
    assert table == {k: v for k, v in table.items() if k in DEFAULT_TABLE or v == 0}
    assert all(table.get(k, 0) == v for k, v in DEFAULT_TABLE.items())


def test_a_split_desk_fill_is_one_print_not_a_tell():
    tr = TellTracker(table=dict(DEFAULT_TABLE))
    tr.on_trade("primary", "AAPL", 13, DESK, "mm", tick=10, wall=10.000)
    tr.on_trade("primary", "AAPL", 4, DESK, "mm", tick=10, wall=10.001)   # the rest of a 17-lot child
    assert tr.flush(10.05) == []                                          # not quiet yet
    assert tr.flush(10.2) == [] and tr.seen == 0                          # 17 lots: no tell


def test_the_call_depends_on_size_and_the_previous_small_print():
    tr = TellTracker(table=dict(DEFAULT_TABLE))
    first, = feed(tr, [(10, 1, +1)])
    assert first.agree == 0 and first.direction == 0                      # nothing to compare with
    same, = feed(tr, [(40, 1, +1)])                                       # size 1, same side: follow it
    assert same.agree == 1 and same.call == "buy"
    opp, = feed(tr, [(70, 1, -1)])                                        # size 1, side flipped: buy
    assert opp.agree == -1 and opp.call == "buy"
    two, = feed(tr, [(90, 2, -1)])                                        # size 2, same side: fade
    assert two.agree == 1 and two.call == "buy"
    nothing, = feed(tr, [(120, 3, -1)])                                   # size 3 agreeing: no call
    assert nothing.direction == 0


def test_tells_are_kept_apart_per_venue_and_non_desk_prints_are_ignored():
    tr = TellTracker(table=dict(DEFAULT_TABLE))
    assert not tr.on_trade("primary", "AAPL", 2, "mm", "noise_1", tick=1, wall=1)
    feed(tr, [(10, 1, +1)], venue="primary")
    other, = feed(tr, [(20, 1, +1)], venue="8770")
    assert other.agree == 0                                               # its own history


def test_arena10_desk_prints_are_never_called():
    tr = TellTracker(table=dict(DEFAULT_TABLE), skip=("ARENA10",))
    for t in (1, 30):
        tr.on_trade("primary", "ARENA10", 1, DESK, "mm", tick=t, wall=t)
    assert tr.flush(100.0) == []


# ═══ 2. The tells role ══════════════════════════════════════════════════
def two_venue_bot(kill_dir, roles=("tells", "news"), primary_fee=0.0005):
    clock = TickClock(now=lambda: 0.0)
    clock.note(100)
    t = MyTrader(clock=clock, roles=set(roles), team_id="stt_11_trader_1", kill_dir=kill_dir)
    t.venue_spec = "8770"
    bot = TakerBot(t)
    bot.portfolio.cash = 100_000.0
    t.on_open(SCENARIO)
    t.on_event("FEE_SCHEDULE", "", {"taker": primary_fee, "rebate": 0.0})
    now = time.monotonic()
    for sym, (b, a) in {"AAPL": (299.9, 300.1), "MSFT": (399.8, 400.2)}.items():
        t.venue_primary.on_book(sym, [[b, 100]], [[a, 100]], (a + b) / 2, now=now)
        t.on_book(sym, (a + b) / 2)
    link = bot.links[0]
    st = link.state
    st.connected, st.cash, st.base_worth, st.taker = True, 25_000.0, 25_000.0, 0.0008
    st.on_book("AAPL", [[299.8, 100]], [[300.2, 100]], 300.0, now=now)
    prim, ven = [], []

    async def to_primary(msg):
        prim.append(msg)

    async def to_venue(symbol, side, quantity, price, order_type="ioc"):
        ven.append((symbol, side, quantity, price))
        return True
    bot._send = to_primary
    bot._ws = object()
    bot._session_open = True
    link.send_order = to_venue
    bot._market = FakeMarket(AAPL=(299.9, 300.1), MSFT=(399.8, 400.2))
    return t, bot, prim, ven


def desk_print(t, venue, qty, side, tick):
    t.clock.note(tick)
    t.on_public_trade(venue, "AAPL", qty, DESK if side > 0 else "mm", "mm" if side > 0 else DESK)
    return t.flush_tells(time.monotonic() + 1.0)


def step(t, bot):
    for sym in ("AAPL", "MSFT"):                  # the feed is live (no stale-feed kill)
        t.on_book(sym, 300.0 if sym == "AAPL" else 400.0)
    sig = t.on_tick(bot.market, t.portfolio)
    if sig is not None:
        asyncio.run(bot._place_order(sig))
    return sig


def test_a_called_tell_buys_on_the_venue_it_printed_on(kill_dir):
    t, bot, prim, ven = two_venue_bot(kill_dir)
    desk_print(t, "8770", 1, +1, 200)
    assert desk_print(t, "8770", 1, +1, 230) == 1                         # size 1, same side: buy
    sig = step(t, bot)
    assert sig.side == "buy" and not prim and ven and ven[0][:2] == ("AAPL", "buy")
    assert ven[0][2] == int(tt.TELL_NOTIONAL / 300.2)                     # cheap venue: full size


def test_a_sell_call_with_no_borrow_left_is_skipped_not_sent(kill_dir):
    t, bot, prim, _ven = two_venue_bot(kill_dir)
    t._short_interest["AAPL"] = 590                                       # cap 600, all but gone
    desk_print(t, "primary", 1, -1, 200)
    assert desk_print(t, "primary", 1, -1, 230) == 1                      # size 1, same side: sell
    assert step(t, bot) is None and not prim
    assert t.tell_stats["no_short"] == 1


def test_the_tell_trade_exits_after_the_hold_and_flips_in_one_order(kill_dir):
    t, bot, prim, _ven = two_venue_bot(kill_dir)
    desk_print(t, "primary", 1, +1, 200)
    desk_print(t, "primary", 1, +1, 230)
    step(t, bot)
    qty = prim[0].quantity
    t.on_fill("buy", "AAPL", qty, 300.1)
    bot.portfolio.positions = {"AAPL": qty}
    t.clock.note(232)
    assert step(t, bot) is None                                           # still inside the hold
    t.clock.note(230 + tt.TELL_HOLD_TICKS + 0.1)
    sig = step(t, bot)
    assert sig.side == "sell" and prim[-1].quantity == qty
    # A new call against the position flips it in one order.
    t._tell_open[("primary", "AAPL")]["held"] = qty
    t.clock.note(300)
    assert desk_print(t, "primary", 2, +1, 300) == 1                      # size 2 after a buy: sell
    t._pending.clear()
    bot._sent_at.clear()                                                  # a new second of quota
    sig = step(t, bot)
    assert sig.side == "sell" and prim[-1].quantity == qty + int(tt.TELL_NOTIONAL / 299.9)


def test_a_call_that_comes_too_late_is_dropped(kill_dir):
    t, bot, prim, _ = two_venue_bot(kill_dir)
    desk_print(t, "primary", 1, +1, 200)
    desk_print(t, "primary", 1, +1, 230)
    t.clock.note(230 + tt.TELL_MAX_DELAY_TICKS + 1)
    assert step(t, bot) is None and not prim and t.tell_stats["late"] == 1


def test_a_punitive_fee_means_one_share_and_a_fee_budget(kill_dir, monkeypatch):
    t, bot, prim, _ = two_venue_bot(kill_dir, primary_fee=0.02)
    monkeypatch.setattr(tt, "TELL_BUDGET_HEAD", 13.0)                     # one round trip of 1 share
    monkeypatch.setattr(tt, "TELL_FEE_BUDGET", 0.0)
    desk_print(t, "primary", 1, +1, 200)
    desk_print(t, "primary", 1, +1, 230)
    step(t, bot)
    assert prim and prim[0].quantity == 1
    desk_print(t, "primary", 1, +1, 260)
    t._pending.clear()
    t._tell_open.clear()
    assert step(t, bot) is None and t.tell_stats["budget"] == 1


# ═══ 3. News ════════════════════════════════════════════════════════════
@pytest.mark.parametrize("headline, sign", [
    ("Acme Corp names new chief financial officer", 0),
    ("Microsoft to hold annual shareholder meeting on Dec 10", 0),
    ("Netflix announces date of fourth-quarter earnings call", 0),
    ("Apple beats estimates, raises guidance", 1),
    ("AMD wins contract with major cloud provider", 1),
    ("Tesla misses estimates as deliveries slump", -1),
    ("Regulator opens probe into Nvidia sales practices", -1),
    ("Google cuts forecast on weak ad demand", -1),
    # the practice set's twists (week9/finale_headlines_practice.csv)
    ("Alphabet loss smaller than feared as cost cuts take hold", 1),
    ("Regulators close Amazon probe with no action", 1),
    ("Alphabet fails to miss estimates for the third straight quarter", 1),
    ("NFLX short interest falls to a 2-year low", 1),
    ("NFLX credit outlook revised from negative to stable", 1),
    ("Amazon growth stalls; no improvement seen before 2026", -1),
    ("Alphabet record revenue not enough as guidance disappoints", -1),
    ("AMD auditor flags doubts and concerns over revenue recognition", -1),
    ("Netflix sets record date for quarterly dividend", 0),
    ("Meta lawsuit hearing postponed to Friday", 0),
    ("Apple launches new careers site", 0),
    ("Meta to report results Thursday; analysts expect a beat and a miss in equal measure", 0),
])

def test_score_is_directional_only_for_directional_headlines(headline, sign):
    s = score(headline)
    if sign == 0:
        assert abs(s) < tt.NEWS_THRESHOLD
    else:
        assert s * sign >= tt.NEWS_THRESHOLD


PRACTICE = pathlib.Path(__file__).resolve().parent.parent / "week9" / "finale_headlines_practice.csv"


@pytest.mark.skipif(not PRACTICE.exists(), reason="practice headlines not downloaded (gitignored)")
def test_practice_set_clears_the_finale_bars():
    import csv
    rows = list(csv.DictReader(PRACTICE.open()))
    sign = {"positive": 1, "negative": -1, "neutral": 0}
    d = [(score(r["headline"]), sign[r["tone"]]) for r in rows]
    directional = [(s, y) for s, y in d if y]
    right = sum(1 for s, y in directional if s * y >= tt.NEWS_THRESHOLD)
    neutral_traded = sum(1 for s, y in d if not y and abs(s) >= tt.NEWS_THRESHOLD)
    assert right / len(directional) >= 0.9
    assert neutral_traded / sum(1 for _, y in d if not y) < 0.1


def test_the_lexicon_is_fast():
    t0 = time.perf_counter()
    for _ in range(1000):
        score("Regulator opens probe into Nvidia sales practices after short report")
    assert (time.perf_counter() - t0) / 1000 < 0.001                      # < 1 ms a headline


def test_a_directional_headline_is_traded_at_once_in_its_direction(kill_dir):
    t, bot, prim, _ = two_venue_bot(kill_dir)
    t.on_event("NEWS", "Apple beats estimates", {"symbol": "AAPL", "tick": 300, "id": "n-1",
                                                 "headline": "Apple beats estimates, raises guidance"})
    sig = step(t, bot)
    assert sig.side == "buy" and prim and prim[0].symbol == "AAPL"
    row = t.news_log[0]
    assert row["acted"] and row["react_ms"] is not None
    assert "AAPL" in t._news_open


def test_a_routine_headline_is_not_traded(kill_dir):
    t, bot, prim, _ = two_venue_bot(kill_dir)
    t.on_event("NEWS", "", {"symbol": "AAPL", "id": "n-2",
                            "headline": "Acme Corp names new chief financial officer"})
    assert step(t, bot) is None and not prim
    assert "no direction" in t.news_log[0]["why"]


def test_a_headline_on_another_venue_is_traded_there(kill_dir):
    t, bot, prim, ven = two_venue_bot(kill_dir)
    bot.links[0].handle('{"type": "session_event", "event": "NEWS", "message": "x", "data": '
                        '{"symbol": "AAPL", "headline": "Regulator opens probe into Acme", "id": "n-3"}}')
    sig = step(t, bot)
    assert sig.side == "sell" and not prim and ven and ven[0][:2] == ("AAPL", "sell")


def test_a_slow_model_is_used_only_if_it_answers_in_time(kill_dir):
    t, bot, _prim, _ = two_venue_bot(kill_dir)
    fut: Future = Future()
    t.news.submit = lambda text: (0.0, fut)                               # lexicon: neutral
    t.on_event("NEWS", "", {"symbol": "AAPL", "headline": "Acme in talks", "id": "n-4"})
    assert step(t, bot) is None                                           # waiting for the model
    fut.set_result(-0.9)
    sig = step(t, bot)
    assert sig.side == "sell" and t.news_log[0]["score"] == -0.9
    # Too slow: the lexicon's call stands.
    fut2: Future = Future()
    t.news.submit = lambda text: (0.0, fut2)
    t.on_event("NEWS", "", {"symbol": "MSFT", "headline": "Microsoft in talks", "id": "n-5"})
    t.clock.note(t.clock.now() + tt.NEWS_DEADLINE_TICKS + 0.5)
    t._pending.clear()
    assert step(t, bot) is None and "no direction" in t.news_log[1]["why"]


def test_the_news_trade_exits_after_the_hold(kill_dir):
    t, bot, prim, _ = two_venue_bot(kill_dir)
    t.on_event("NEWS", "", {"symbol": "AAPL", "headline": "Apple beats estimates", "id": "n-6"})
    step(t, bot)
    q = prim[0].quantity
    t.on_fill("buy", "AAPL", q, 300.1)
    bot.portfolio.positions = {"AAPL": q}
    t.clock.note(t.clock.now() + tt.NEWS_HOLD_TICKS + 1)
    sig = step(t, bot)
    assert sig.side == "sell" and prim[-1].quantity == q


# ═══ 4. Futures: deliberately flat ══════════════════════════════════════
def test_no_seat_trades_or_quotes_arena10():
    assert "ARENA10" in tt.SKIP_SYMBOLS
    assert "ARENA10" in tb.SKIP_SYMBOLS


def test_the_finale_seat_runs_tells_and_news():
    assert {"tells", "news"} <= tt.SEAT_ROLES["stt_11_trader_1"]


def test_an_ordinary_order_is_still_routed_not_pinned(kill_dir):
    t, _bot, _prim, _ven = two_venue_bot(kill_dir)
    assert t.venue_for(Signal(symbol="AAPL", side="buy", quantity=1, price=300.5)) is None
