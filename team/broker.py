"""
STT_11 — broker (market maker).

Posts two-sided quotes and earns the spread plus maker rebates on every
passive fill. Three decisions, three methods — override any of them.
Inventory management (skew) is the key to staying solvent: the exchange
charges margin interest and liquidates teams below maintenance.

Risk (Phase 3, team/risk.py): every PlaceOrder passes _guard(), which asks
the RiskManager for the kill switch, the session and position stops and the
notional caps; requote_loop() runs the stops once a pass and turns a trip
into pulled quotes and closing IOCs.

Fees (week 8: fee wars). Each venue publishes its own schedule (FEE_SCHEDULE
at connect). The width on a venue always covers its maker cost plus
MAKER_EDGE_BPS; on a venue where makers PAY more than PUNITIVE_MAKER_BPS
(the primary charged makers 50 bps in week 7) the bot stands aside, and an
IOC exit only goes out where the taker fee is under FLATTEN_MAX_TAKER_BPS —
otherwise a stop pulls the quotes instead of paying 2% to cross.

Run (one process quotes every venue in EXCHANGE_URLS):
    TEAM_ID=stt_11_broker_1 python -m team.broker
    EXCHANGE_URLS=wss://feed.<arena>,wss://feed-8767.<arena> TEAM_ID=stt_11_broker_1 python -m team.broker
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from collections import deque
from collections.abc import AsyncIterator, Iterable
from typing import TYPE_CHECKING, Any

import broker.config as _broker_config
from shared.messages import CancelOrder, PlaceOrder

from arena import Broker
from arena.broker import _AdaptedBrokerBot, _AdaptedState
from team.common import (
    HaltTracker,
    HotPathMeter,
    PriceTrack,
    TickClock,
    capital_baseline,
    short_interest,
    single_instance,
)
from team.config import CAPITAL
from team.decision_log import DecisionLog
from team.risk import BROKER_LIMITS, RiskManager

if TYPE_CHECKING:
    from shared.messages import (
        Leaderboard,
        OrderAck,
        PortfolioUpdate,
        SessionEvent,
        TradeExecution,
    )

logger = logging.getLogger(__name__)

# The venue allows 20 order/cancel messages per exchange tick (1 s), metered
# per TEAM — the trader seats share it — with a burst allowance of 3× that
# (exchange/config.py ORDER_QUOTA_PER_TICK, ORDER_QUOTA_BURST_MULTIPLE; weeks
# 1-6 use the default, week 7+ set "order_quota" in the scenario). If the
# scenario sets a quota, or a RATE_LIMITED reject names one, the budget drops
# to that quota minus TRADER_RESERVE.
#
# Week 7: quota 8/tick for the whole team. trader_1 holds itself to 2/s (4/s
# in a flash), so the broker spends at most 5 in any rolling second: the
# steady state is 7 < 8 and the venue's burst bucket (24) stays nearly full
# for the flash bursts and the pull-everything moments (halts, close).
# One quote level per side (QUOTE_LEVELS) makes a requote 2 cancels + 2
# orders instead of 6 + 6, and a requote only when the centre has moved
# REQUOTE_HALF_FRACTION of our half-width keeps cancels — and the $0.05
# cancel fee on each — sparing.
# 5/s fits the week-7 quota (8) even before the bot has heard the week's
# rules — the block starts at the week switch, ten minutes before the open
# that carries them — and is far more than open play (quota 20) needs.
MESSAGE_BUDGET = 5
TRADER_RESERVE = 3
QUOTE_LEVELS = int(os.environ.get("STT_QUOTE_LEVELS", "1"))
QUOTE_SIZE = int(os.environ.get("STT_QUOTE_SIZE", "20"))
REQUOTE_HALF_FRACTION = 0.5
RATE_LIMIT_BACKOFF_SEC = 1.0
CANCEL_FEE = 0.05                   # week 7 config CANCEL_FEE_PER_ORDER, per order cancelled
STATS_EVERY_SEC = 60.0
_broker_config.QUOTE_LEVELS = QUOTE_LEVELS      # read by the stock quote_symbol()
_broker_config.QUOTE_SIZE = QUOTE_SIZE

# ── Flashes (week 7+) ────────────────────────────────────────────────────
# A flash jumps one symbol's mark 1.5–2.5% for ~2 s, then walks back. Our
# resting quotes around the pre-flash price are the RIGHT quotes: whoever
# lifts them trades at fair ± half-spread. The loss comes from requoting AT
# the flashed price and being hit on the way back. So on a FLASH event — or a
# single-snapshot jump of FLASH_JUMP_PCT, whichever we see first — freeze the
# symbol: no cancel, no requote, until the flash is over.
FLASH_JUMP_PCT = 0.01
FLASH_FREEZE_SEC = 3.0              # revert_ticks (2) + 1, when the event doesn't say

# Pricing. In the headless simulator at the fees of the time (30 bps taker,
# 5 bps rebate; the venue now charges 40/0, see /api/venues), a 30 bps minimum width plus inventory skew beat the default
# quoting on every one of 5 seeds: wider quotes get picked off less, and the
# skew sheds inventory before a trend turns it into a loss. Replayed on 30
# minutes of the real public order book, reaching full skew at 100 shares
# instead of 300 did better (+$1,222 vs +$961) and lost on fewer symbols;
# 20 bps looked better on the replay but was the worst in the simulator.
MIN_SPREAD_BPS = 30   # never quote narrower than this (default width is ≤25 bps)
MAX_INVENTORY = 100   # shares at which the skew reaches a full half-spread

# ── Event safety ─────────────────────────────────────────────────────────
# Never quote a name through a scheduled print: a ramp moves 26-78 bps a
# tick, far past our width, so every resting quote on the wrong side gets
# hit. The full calendar is broadcast at the open, so instead of skipping a
# named symbol all session we step aside only around each event, timed in
# exchange ticks (1 s each):
#   earnings   EVENT_PRE_TICKS before: quote only the side that shrinks
#              inventory, at the centre; EVENT_FLATTEN_TICKS before: pull
#              quotes and IOC out of what is left; back EVENT_POST_TICKS after
#              (ramp 15 + settle ~8 + margin)
#   econ print every symbol: pull quotes ECON_PRE_TICKS before, back
#              ECON_POST_TICKS after (no flatten: the move is small and its
#              sign a coin flip, so flattening only buys variance with fees)
#   dividend   pull the symbol's quotes across the ex-dividend price drop
# Never quoted (keep in sync with team/trader.py). ARENA10: the finale's index
# future — the team stays deliberately flat in it, so no margin call can happen.
SKIP_SYMBOLS: set[str] = {"ARENA10"}
SHOCK_PAUSE_SEC = 30                # pull quotes this long after an unscheduled SHOCK
EVENT_PRE_TICKS = 20
EVENT_FLATTEN_TICKS = 8             # room for a retry after the cancel grace (3 s)
FLATTEN_RETRY_SEC = 1.5
EVENT_POST_TICKS = 35
ECON_PRE_TICKS = 3
ECON_POST_TICKS = 25
DIVIDEND_PRE_TICKS = 2
DIVIDEND_POST_TICKS = 3
FLATTEN_SLIP_BPS = 30               # IOC this far through the centre so it fills

# ── New listings ─────────────────────────────────────────────────────────
# A listing opens at the offer and walks to a hidden value: one-way flow
# that runs a market maker over. Quote it wider and smaller at first.
LISTING_WIDE_SEC = 300
LISTING_SPREAD_MULT = 3.0
LISTING_MAX_SHARES = 50             # long and short, instead of the BROKER_MAX_ caps

# ── Fees per venue (week 8) ──────────────────────────────────────────────
# Half-spread ≥ maker cost + MAKER_EDGE_BPS on every venue. Where makers pay
# more than PUNITIVE_MAKER_BPS, no quote earns its fee against a house maker
# quoting ~25 bps wide: stand aside there (inventory held there is market
# exposure with zero expected value; paying 50–200 bps to trade it is a sure
# loss). Exits by IOC only where the taker fee is under FLATTEN_MAX_TAKER_BPS.
MAKER_EDGE_BPS = 10
PUNITIVE_MAKER_BPS = 20
FLATTEN_MAX_TAKER_BPS = 50

# ── Volatility ───────────────────────────────────────────────────────────
# Width = max(the floor above, VOL_MULT × the std dev of the last VOL_WINDOW
# mark-to-mark returns), so a half-spread covers ~1.5 moves of the mark. In a
# calm market the floor wins and nothing changes.
VOL_WINDOW = 30
VOL_MULT = 3.0
VOL_HORIZON_SEC = 0.5               # VOL_MULT was calibrated on 0.5 s snapshot returns
MAX_SPREAD_BPS = 300                # never quote wider than this, all widening included

# ── Toxic flow ───────────────────────────────────────────────────────────
# Mark out every passive fill MARKOUT_SEC later: how far the mark moved
# against us, in bps. A counterparty whose last TOXIC_MIN_FILLS+ fills average
# worse than TOXIC_MARKOUT_BPS is picking us off; when it trades a symbol we
# widen that symbol TOXIC_SPREAD_MULT× for TOXIC_WIDEN_SEC. (The SDK's
# toxic() hook is never called by the plumbing, so this lives here.)
MARKOUT_SEC = 5.0
TOXIC_MIN_FILLS = 6
TOXIC_MARKOUT_BPS = -15.0
TOXIC_SPREAD_MULT = 2.0
TOXIC_WIDEN_SEC = 30
OWN_TEAM_PREFIX = "stt_11_"         # our own seats are never toxic

# ── Reject safety ────────────────────────────────────────────────────────
# Every PlaceOrder passes _guard() first, which sizes it against the WORST
# case: every order we have sent and not seen die is assumed to fill, even if
# its ack or fill hasn't reached us yet. Under that assumption the venue's
# own checks cannot fail:
#   SHORTS_LOCKED     sell ≤ position − every other sell we may still have out
#                     (+ BROKER_MAX_SHORT once the scenario allows shorts)
#   SSR_RESTRICTED    no new shorts in a symbol under the short-sale rule
#   BORROW_UNAVAILABLE no new shorts unless leaderboard short interest leaves
#                     BORROW_HEADROOM under the locate cap; a reject pauses
#                     shorting that symbol for BORROW_PAUSE_SEC
#   POSITION_LIMIT    position + open bids + this bid ≤ BROKER_MAX_SHARES and
#                     position − open asks − this ask ≥ −BROKER_MAX_SHORT;
#                     the limit is per TEAM, so team/trader.py sizes its own
#                     trades around both numbers
#   INSUFFICIENT_CASH open bid notional + this bid ≤ CASH_USE × cash
#   UNKNOWN_SYMBOL    only symbols the venue has sent a book for
#   AUCTION_ONLY...   no orders from SESSION_PRECLOSE until the next open
BROKER_MAX_SHARES = 150             # keep in sync with team/trader.py
BROKER_MAX_SHORT = 150              # keep in sync with team/trader.py
SHORT_LOCATE_CAP = 2000             # replaced at SESSION_OPEN from the scenario
BORROW_HEADROOM = 300
BORROW_PAUSE_SEC = 120
SHORT_REJECTS = ("SHORTS_LOCKED", "SSR_RESTRICTED", "BORROW_UNAVAILABLE")
CASH_USE = 0.85                     # bid with at most this share of cash
CANCEL_GRACE_SEC = 3.0              # a cancelled order may still report fills this long
ACK_TIMEOUT_SEC = 5.0               # an order never acked was never live

# ── Halts and liquidation (week 5+) ──────────────────────────────────────
# A halted symbol's quotes stay on the book, frozen at the pre-halt price,
# while the ramp keeps moving the mark — at TRADING_RESUMED they are free
# money for whoever lifts them first. So on TRADING_HALT / MARKET_HALT we
# cancel them at once (cancels are allowed during a halt), send nothing
# there while it lasts, and requote RESUME_SETTLE_SEC after it reopens, once
# other makers have repriced and our vol estimate has seen the jump.
# Below RISK_OFF_MARGIN above the maintenance line (net worth from the
# leaderboard) the caps drop to zero: we only quote the side that shrinks
# inventory, well before the venue would force-liquidate us.
RESUME_SETTLE_SEC = 5
MAINTENANCE_FRACTION = 0.4          # replaced at SESSION_OPEN from the scenario
RISK_OFF_MARGIN = 0.20


def _venue_name(url: str | None) -> str:
    """A short venue label for the log: the host's first label
    (feed = the primary, feed-8767 = a student venue on port 8767)."""
    if not url:
        return "primary"
    host = url.split("://", 1)[-1].split("/", 1)[0]
    first = host.split(".", 1)[0]
    return "primary" if first == "feed" else first if not first.startswith(("localhost", "127")) else host


class _RejectTap:
    """Wraps the websocket so the bot sees rejects (ErrorMsg), which the
    stock bot only logs."""

    def __init__(self, ws: Any, bot: BudgetedBrokerBot) -> None:
        self._ws, self._bot = ws, bot

    def __getattr__(self, name: str) -> Any:
        return getattr(self._ws, name)

    def __aiter__(self) -> AsyncIterator[str]:
        return self._tap()

    async def _tap(self) -> AsyncIterator[str]:
        hot = self._bot.hot
        clock = time.perf_counter
        async for raw in self._ws:
            t0 = clock()
            if '"error"' in raw:
                try:
                    msg = json.loads(raw)
                    if msg.get("type") == "error":
                        self._bot._on_reject(msg.get("code"), msg.get("message"))
                except Exception:
                    logger.exception("ignoring unreadable error")
            yield raw                             # the listener handles it before we resume
            hot.record(clock() - t0)


class _History(dict):
    """price_history whose every series is a PriceTrack, including the ones
    the stock listener creates with setdefault() for new listings."""

    def setdefault(self, key: str, default: Any = None) -> PriceTrack:
        track = self.get(key)
        if track is None:
            track = self[key] = PriceTrack(maxlen=100, window=VOL_WINDOW, jump_pct=FLASH_JUMP_PCT)
        return track


class _RollingState(_AdaptedState):
    """Hands spread() the live PriceTrack (O(1) vol) instead of a copied list."""

    def __init__(self, owner: Broker) -> None:
        super().__init__(owner)
        hist = _History()
        for sym in self.price_history:
            hist.setdefault(sym)
        self.price_history = hist

    def _price_and_history(self, symbol: str):
        price = self.exchange_prices.get(symbol) or self.yahoo_prices.get(symbol)
        return price, self.price_history.setdefault(symbol)

    #: This venue's maker cost as a fraction (−rebate; 0 when makers are paid).
    maker_cost: float = 0.0

    def compute_spread(self, symbol: str) -> float:
        """The owner's width, floored so the half-spread pays this venue's
        maker fee plus MAKER_EDGE_BPS (the owner's spread() sees no venue)."""
        width = super().compute_spread(symbol)
        price = self.exchange_prices.get(symbol) or self.yahoo_prices.get(symbol)
        if price:
            width = max(width, 2 * price * (self.maker_cost + MAKER_EDGE_BPS / 1e4))
        return width


class BudgetedBrokerBot(_AdaptedBrokerBot):
    """Standard quoting with a message budget, event avoidance and a
    worst-case order ledger that keeps every order inside the venue's checks.

    Symbols that need a requote are served most-urgent first (no quote at
    all, then biggest price move); whatever doesn't fit in this pass's budget
    waits for the next pass, 0.5s later.
    """

    def __init__(self, owner: MyBroker, exchange_url: str | None = None) -> None:
        super().__init__(owner, exchange_url)
        self.state = _RollingState(owner)
        self._sent = deque()                    # send times, for the quota
        self._backoff_until = 0.0               # after a RATE_LIMITED
        self._frozen: dict[str, float] = {}     # symbol -> flash freeze end (monotonic)
        self.msgs = self.cancels = self.rate_limited = self.not_found = 0
        self.flashes = 0
        self.hot = HotPathMeter()
        self._stats_at = time.monotonic()
        self._orders: dict[int, dict] = {}      # our orders that may still fill
        self._by_oid: dict[str, int] = {}       # venue order id -> ledger key
        self._filled_oids: set[str] = set()     # certainly filled: don't cancel them
        self._next_key = 0
        self._cash_est: float | None = None     # last PortfolioUpdate ± fills since
        self._skip = set(SKIP_SYMBOLS)
        self._paused: dict[str, float] = {}     # symbol -> pause end (monotonic)
        self.blocked = 0                        # orders _guard() dropped or shrank
        self._warned_at = 0.0
        self._shorts_ok = False                 # set from the scenario at SESSION_OPEN
        self._locate_cap = SHORT_LOCATE_CAP
        self._ssr: set[str] = set()             # symbols under the short-sale rule
        self._no_short_until: dict[str, float] = {}
        self._short_interest: dict[str, int] = {}
        self._budget = MESSAGE_BUDGET
        self._clock = TickClock()
        self._events: dict[tuple, dict] = {}    # (kind, symbol, tick) -> public event
        self._flatten_retry: dict[str, float] = {}   # symbol -> next flatten attempt
        self._markouts_due: deque = deque()     # passive fills awaiting their markout
        self._halts = HaltTracker(self._clock)
        self._closing = False                   # SESSION_PRECLOSE until the next open
        self._maint = MAINTENANCE_FRACTION
        self._start_equity: float | None = None   # set from the first leaderboard
        self._risk_off = False
        self.risk = RiskManager(_broker_config.TEAM_ID, BROKER_LIMITS,
                                float(CAPITAL.get(_broker_config.TEAM_ID, 100_000.0)))
        self._kill_pulled = False               # quotes already pulled for this trip
        self._closing_msg: PlaceOrder | None = None   # the IOC a stop wants out
        self._last_risk_log = 0.0
        self._taker: float | None = None        # this venue's fees (FEE_SCHEDULE)
        self._rebate: float | None = None
        # Structured decision log: one file per seat, shared by every venue's bot
        # (MyBroker._run_venues opens it before it builds the bots).
        self.dlog: DecisionLog = (getattr(owner, "dlog", None)
                                  or DecisionLog(None, _broker_config.TEAM_ID))
        self.venue = _venue_name(self.exchange_url)
        self._dlog_tick = -1
        self._dlog_risk: tuple | None = None

    def _log(self, kind: str, **fields: Any) -> None:
        """One decision-log line, tagged with this bot's venue."""
        self.dlog.write(kind, venue=self.venue, **fields)

    def _log_state(self, budget: int) -> None:
        """Once an exchange tick: inventory, P&L, risk, and why each symbol
        that isn't quoted isn't."""
        tick = int(self._clock.now())
        if tick == self._dlog_tick or not self.dlog.enabled:
            return
        self._dlog_tick = tick
        now, r = self._clock.now(), self.risk
        risk = {"kill": r.kill.reasons() if r.kill.active(now) else [], "flatten": r.kill.flatten(now),
                "soft_stop": r.session.soft, "hard_stop": r.session.hard, "risk_off": self._risk_off,
                "cooldown": sorted(s for s, t in r.book.cooldown.items() if t > now)}
        key = tuple((k, tuple(v) if isinstance(v, list) else v) for k, v in risk.items())
        if key != self._dlog_risk:
            if self._dlog_risk is not None:
                self._log("risk", **risk, session_pnl=round(r.session.pnl, 2))
            self._dlog_risk = key
        mono = time.monotonic()
        idle = {}
        for sym in self._quote_symbols:
            why = ("punitive maker fee" if self._punitive() else "skipped" if sym in self._skip
                   else "halted" if self._halts.is_halted(sym)
                   else "paused (print/shock/stop)" if mono < self._paused.get(sym, 0)
                   else "event window" if self._event_phase(sym)[0] == "out"
                   else "flash freeze" if self._is_frozen(sym) else None)
            if why:
                idle[sym] = why
        eq = self._equity()
        self._log("tick", equity=None if eq is None else round(eq, 2),
                  session_pnl=round(r.session.pnl, 2),
                  cash=None if self._cash_est is None else round(self._cash_est, 2),
                  pos={s: q for s, q in self.state.positions.items() if q}, risk=risk,
                  quoting=sorted(self.state.last_quote_prices), not_quoting=idle,
                  reducing=sorted(self._owner._reducing), budget=self._budget, room=budget,
                  msgs=self.msgs, cancels=self.cancels, rate_limited=self.rate_limited,
                  blocked=self.blocked, fees_bps={"taker": None if self._taker is None else self._taker * 1e4,
                                                  "rebate": None if self._rebate is None else self._rebate * 1e4})

    # ── Fees ────────────────────────────────────────────────────────────
    def _punitive(self) -> bool:
        """Makers pay more than PUNITIVE_MAKER_BPS here: stand aside."""
        return self._rebate is not None and -self._rebate * 1e4 > PUNITIVE_MAKER_BPS

    def _flatten_ok(self) -> bool:
        """An IOC exit is worth its taker fee here."""
        return self._taker is None or self._taker * 1e4 <= FLATTEN_MAX_TAKER_BPS

    # ── Event schedule ──────────────────────────────────────────────────
    def _event_phase(self, sym: str) -> tuple[str | None, dict | None]:
        """("out" | "reduce" | None, the earnings event to flatten for)."""
        now = self._clock.now()
        phase, flatten = None, None
        for (kind, esym, etick), ev in self._events.items():
            d = etick - now                       # ticks until the event
            if kind == "earnings" and esym == sym:
                if -EVENT_POST_TICKS < d <= EVENT_FLATTEN_TICKS:
                    phase, flatten = "out", ev
                elif d <= EVENT_PRE_TICKS and d > EVENT_FLATTEN_TICKS and phase is None:
                    phase = "reduce"
            elif ev.get("market_wide") and kind != "dividend":
                if -ECON_POST_TICKS < d <= ECON_PRE_TICKS:
                    phase = "out"
            elif kind == "dividend" and esym == sym:
                if -DIVIDEND_POST_TICKS < d <= DIVIDEND_PRE_TICKS:
                    phase = "out"
        return phase, flatten

    # ── Halts ───────────────────────────────────────────────────────────
    def _resume(self, sym: str) -> None:
        self.risk.on_resume(sym, self._clock.now())
        self._paused[sym] = time.monotonic() + RESUME_SETTLE_SEC
        self.state.last_quote_prices.pop(sym, None)   # requote from scratch
        logger.info("RESUMED %s — quoting again in %ds", sym, RESUME_SETTLE_SEC)

    def _caps(self, sym: str) -> tuple[int, int]:
        """(most shares long, most shares short) this symbol may reach."""
        if self._risk_off:
            return 0, 0                           # near liquidation: only shrink
        if time.monotonic() < self._owner._listing_until.get(sym, 0.0):
            return LISTING_MAX_SHARES, LISTING_MAX_SHARES
        return BROKER_MAX_SHARES, BROKER_MAX_SHORT

    async def _flatten_for_events(self) -> None:
        """IOC out of inventory in a symbol whose earnings print is imminent
        (only where the taker fee is worth paying: the print is a coin flip)."""
        if not self._flatten_ok():
            return
        now = time.monotonic()
        for sym in list(self._quote_symbols):
            phase, ev = self._event_phase(sym)
            pos = self.state.positions.get(sym, 0)
            if ev is None or not pos or ev["tick"] < self._clock.now():
                continue                          # nothing to do, or the print already hit
            centre = self.quote_centre(sym)
            # Retry until flat: the guard may shrink the first IOC while the
            # quotes just cancelled are still counted as open.
            if not centre or now < self._flatten_retry.get(sym, 0.0):
                continue
            if self._room() < self._requote_cost(sym) - 2 * _broker_config.QUOTE_LEVELS + 1:
                continue                          # no quota this pass: next one
            self._flatten_retry[sym] = now + FLATTEN_RETRY_SEC
            await self.cancel_quotes(sym)
            side = "sell" if pos > 0 else "buy"
            slip = FLATTEN_SLIP_BPS / 1e4
            px = round(centre * (1 - slip if side == "sell" else 1 + slip), 2)
            logger.info("Flatten before %s print: %s %d %s @ %.2f",
                        sym, side, abs(pos), sym, px)
            await self._send(PlaceOrder(
                team_id=_broker_config.TEAM_ID, symbol=sym, side=side,
                order_type="ioc", price=px, quantity=min(abs(pos), 500)))

    # ── Risk: stops and the kill switch ─────────────────────────────────
    def _equity(self) -> float | None:
        """Cash plus inventory at the venue mark, or None before a portfolio."""
        if self._cash_est is None:
            return None
        marks = self.state.exchange_prices
        return self._cash_est + sum(q * marks.get(s, 0.0)
                                    for s, q in self.state.positions.items() if q)

    async def _close(self, sym: str, why: str) -> None:
        """Pull sym's quotes and IOC out of its inventory (retried each
        FLATTEN_RETRY_SEC until flat). Halted symbols wait for the resume."""
        pos = self.state.positions.get(sym, 0)
        now = time.monotonic()
        centre = self.quote_centre(sym)
        if (not pos or not centre or self._halts.is_halted(sym)
                or now < self._flatten_retry.get(sym, 0.0)):
            return
        self._flatten_retry[sym] = now + FLATTEN_RETRY_SEC
        if sym in self.state.last_quote_prices:
            await self.cancel_quotes(sym)
        side = "sell" if pos > 0 else "buy"
        slip = FLATTEN_SLIP_BPS / 1e4
        px = round(centre * (1 - slip if side == "sell" else 1 + slip), 2)
        logger.warning("%s: %s %d %s @ %.2f", why, side, abs(pos), sym, px)
        self._log("order", status="sent", type="ioc", symbol=sym, side=side,
                  qty=min(abs(pos), 500), px=px, why=why)
        self._closing_msg = PlaceOrder(team_id=_broker_config.TEAM_ID, symbol=sym, side=side,
                                       order_type="ioc", price=px, quantity=min(abs(pos), 500))
        await self._send(self._closing_msg)

    async def _run_risk(self) -> bool:
        """Run the stops. True when the kill switch is on (quote nothing)."""
        d = self.risk.update(self._clock.now(), self._equity(), self.state.positions,
                             self.state.exchange_prices)
        if d.kill:
            if not self._kill_pulled:
                logger.error("KILL SWITCH [%s] — pulling every quote%s",
                             ",".join(self.risk.kill.reasons()),
                             " and flattening" if d.flatten_all else "")
                await self.cancel_all_quotes()
                self._kill_pulled = True
            if d.flatten_all and self._flatten_ok():
                for sym, q in list(self.state.positions.items()):
                    if q:
                        await self._close(sym, "KILL SWITCH flatten")
            return True
        if self._kill_pulled:
            logger.warning("Kill switch released — quoting again")
            self._kill_pulled = False
        for sym in d.flatten:                   # per-position stop
            if self._flatten_ok():
                await self._close(sym, "POSITION STOP")
            else:                               # crossing costs more than it saves: stop quoting it
                self._paused[sym] = time.monotonic() + self.risk.limits.stop_cooldown_ticks
                if sym in self.state.last_quote_prices:
                    await self.cancel_quotes(sym)
                logger.warning("POSITION STOP %s: taker %.0f bps — quotes pulled, no IOC",
                               sym, (self._taker or 0) * 1e4)
        return False

    # ── Toxic flow ──────────────────────────────────────────────────────
    def _mark_out(self) -> None:
        """Score fills old enough to judge: + means the mark moved our way."""
        now = time.monotonic()
        while self._markouts_due and now - self._markouts_due[0][0] >= MARKOUT_SEC:
            _, cpty, sym, side, px = self._markouts_due.popleft()
            mark = self.state.exchange_prices.get(sym)
            if not mark or not px:
                continue
            bps = (mark / px - 1) * 1e4 * (1 if side == "buy" else -1)
            self._owner._markouts.setdefault(cpty, deque(maxlen=20)).append(bps)
            if self._owner.toxic(cpty):
                logger.info("Toxic: %s avg markout %.1f bps over %d fills", cpty,
                            sum(self._owner._markouts[cpty]) / len(self._owner._markouts[cpty]),
                            len(self._owner._markouts[cpty]))

    def _may_short(self, sym: str) -> bool:
        return (self._shorts_ok and sym not in self._ssr
                and time.monotonic() >= self._no_short_until.get(sym, 0.0)
                and self._short_interest.get(sym, 0) + BROKER_MAX_SHORT + BORROW_HEADROOM
                <= self._locate_cap)

    # ── The ledger ──────────────────────────────────────────────────────
    def _live(self) -> Iterable[dict]:
        """Orders that may still fill. Drops filled orders once their ack is
        matched (kept until then so the ack can't land on the wrong order),
        cancelled orders past their grace period, and orders never acked."""
        now = time.monotonic()
        for k, o in list(self._orders.items()):
            if ((o["rem"] <= 0 and o["oid"] is not None)   # filled; ack matched
                    or (o["dead"] is not None and now - o["dead"] > CANCEL_GRACE_SEC)
                    or (o["oid"] is None and now - o["sent"] > ACK_TIMEOUT_SEC)):
                self._orders.pop(k)
                if o["oid"]:
                    self._by_oid.pop(o["oid"], None)
        return self._orders.values()

    def _open(self, symbol: str, side: str) -> int:
        return sum(o["rem"] for o in self._live()
                   if o["sym"] == symbol and o["side"] == side)

    def _open_bid_cash(self) -> float:
        return sum(o["rem"] * o["px"] for o in self._live() if o["side"] == "buy")

    def _guard(self, msg: PlaceOrder) -> PlaceOrder | None:
        """Shrink or drop an order so no venue check can reject it."""
        sym, qty = msg.symbol, msg.quantity
        if (not self._session_open or self._closing
                or sym not in self.state.exchange_prices or self._halts.is_halted(sym)
                or sym in self._skip or time.monotonic() < self._paused.get(sym, 0)):
            return None
        closing = msg is self._closing_msg
        self._closing_msg = None
        allowed, why = self.risk.check(
            sym, msg.side, qty, msg.price, self._clock.now(), self.state.positions,
            self.state.exchange_prices, self._equity(), closing=closing, book_known=False)
        if allowed < qty:
            now = time.monotonic()
            if now - self._last_risk_log > 10:  # quotes retry every pass: log sparingly
                self._last_risk_log = now
                logger.info("Risk: %s %s %d -> %d (%s)", msg.side, sym, qty, allowed, why)
            if allowed <= 0:
                self.blocked += 1
                return None
            qty = allowed
        pos = self.state.positions.get(sym, 0)
        max_long, max_short = self._caps(sym)
        if self._event_phase(sym)[0] and msg.order_type != "ioc":
            max_long = max_short = 0              # print coming: only shrink inventory
        if msg.side == "sell":
            short_room = max_short if self._may_short(sym) else 0
            qty = min(qty, pos + short_room - self._open(sym, "sell"))
        else:
            qty = min(qty, max_long - pos - self._open(sym, "buy"))
            if self._cash_est is None:          # no portfolio yet
                if time.monotonic() - self._warned_at > 30:
                    self._warned_at = time.monotonic()
                    logger.warning("No portfolio from the venue yet — not bidding "
                                   "until a PortfolioUpdate or leaderboard arrives")
                return None
            per_share = msg.price * 1.01        # price + fee, with room
            free = CASH_USE * self._cash_est - self._open_bid_cash()
            qty = min(qty, int(free // per_share)) if per_share > 0 else 0
        qty = min(qty, 500)                     # venue max per order
        if qty != msg.quantity:
            self.blocked += 1
        if qty <= 0:
            return None
        return msg if qty == msg.quantity else msg.model_copy(update={"quantity": qty})

    async def _send(self, msg: Any) -> None:
        if isinstance(msg, PlaceOrder):
            msg = self._guard(msg)
            if msg is None:
                return
            self.risk.on_send(self._clock.now())
            self._orders[self._next_key] = {
                "sym": msg.symbol, "side": msg.side, "px": round(msg.price, 2),
                "rem": msg.quantity, "oid": None,
                # An IOC is dead on arrival: count it only while its fills land.
                "dead": time.monotonic() if msg.order_type == "ioc" else None,
                "sent": time.monotonic()}
            self._next_key += 1
        elif isinstance(msg, CancelOrder):
            if msg.order_id not in self._filled_oids:
                self.cancels += 1
            if msg.order_id in self._filled_oids:
                # Already filled: cancelling it only earns an ORDER_NOT_FOUND.
                self._filled_oids.discard(msg.order_id)
                return
            k = self._by_oid.get(msg.order_id)
            if k is not None and k in self._orders:
                self._orders[k]["dead"] = time.monotonic()
        self._sent.append(time.monotonic())
        self.msgs += 1
        await super()._send(msg)

    def _on_order_ack(self, msg: OrderAck) -> None:
        super()._on_order_ack(msg)
        if msg.team_id != _broker_config.TEAM_ID:
            return
        unacked = [k for k, o in self._orders.items()
                   if o["oid"] is None and o["sym"] == msg.symbol
                   and o["side"] == msg.side]
        same_px = [k for k in unacked if self._orders[k]["px"] == round(msg.price, 2)]
        if same_px or unacked:
            k = (same_px or unacked)[0]
            self._orders[k]["oid"] = msg.order_id
            self._by_oid[msg.order_id] = k
            if self._orders[k]["rem"] <= 0 and self._orders[k].get("sure"):
                self._filled_oids.add(msg.order_id)

    def _on_trade(self, msg: TradeExecution) -> None:
        super()._on_trade(msg)
        me = _broker_config.TEAM_ID
        side = "buy" if msg.buyer_id == me else "sell" if msg.seller_id == me else None
        if side is None:
            return
        self.risk.on_fill(msg.symbol, side, msg.quantity, msg.price)
        cpty = msg.seller_id if side == "buy" else msg.buyer_id
        self._log("fill", side=side, symbol=msg.symbol, qty=msg.quantity, px=msg.price,
                  maker=msg.maker_id == me, cpty=cpty, inv=self.state.positions.get(msg.symbol, 0))
        if msg.maker_id == me and not cpty.startswith(OWN_TEAM_PREFIX):
            self._markouts_due.append((time.monotonic(), cpty, msg.symbol, side, msg.price))
            if self._owner.toxic(cpty) and time.monotonic() >= self._owner._toxic_until.get(msg.symbol, 0):
                self._owner._toxic_until[msg.symbol] = time.monotonic() + TOXIC_WIDEN_SEC
                self.state.last_quote_prices.pop(msg.symbol, None)   # requote wider now
                logger.info("Widening %s for %ds: filled by toxic %s",
                            msg.symbol, TOXIC_WIDEN_SEC, cpty)
        if self._cash_est is not None:
            self._cash_est += msg.quantity * msg.price * (-1 if side == "buy" else 1)
        # A resting order fills at its own price. Charge the fill to a
        # cancelled order first: if we guess wrong we over-count what's open,
        # which only makes the guard stricter.
        left = msg.quantity
        match = sorted((o for o in self._live() if o["sym"] == msg.symbol
                        and o["side"] == side and o["px"] == round(msg.price, 2)),
                       key=lambda o: o["dead"] is None)
        for o in match:
            take = min(left, o["rem"])
            o["rem"] -= take
            left -= take
            if left <= 0:
                break
        # Skip the later cancel only when the fill could belong to just this
        # one order — a wrong guess would leave a live quote uncancelled.
        if len(match) == 1 and match[0]["rem"] <= 0:
            match[0]["sure"] = True
            if match[0]["oid"]:
                self._filled_oids.add(match[0]["oid"])

    def _on_portfolio(self, msg: PortfolioUpdate) -> None:
        super()._on_portfolio(msg)
        self._cash_est = msg.cash

    async def connect_to_exchange(self) -> None:
        """Connect, then tap the socket for rejects."""
        await super().connect_to_exchange()
        self._ws = _RejectTap(self._ws, self)
        self.risk.on_connect(self._clock.now())
        self._log("conn", status="connected", url=self.exchange_url)

    def _on_reject(self, code: str | None, message: str | None) -> None:
        self._log("reject", code=code, message=message)
        self.risk.on_reject(code, self._clock.now())
        if code == "RATE_LIMITED":
            self.rate_limited += 1
            self._backoff_until = time.monotonic() + RATE_LIMIT_BACKOFF_SEC
            m = re.search(r"send (\d+)", message or "")
            if m:
                self._budget = min(self._budget, max(2, int(m.group(1)) - TRADER_RESERVE))
            logger.warning("RATE_LIMITED: %s — budget now %d/s, pausing %.0fs",
                           message, self._budget, RATE_LIMIT_BACKOFF_SEC)
            return
        if code == "ORDER_NOT_FOUND":           # spent quota, no fee: already filled or gone
            self.not_found += 1
            return
        if code == "STP_CANCEL":                # a team order crossed our quote: that side is gone
            m = re.search(r"resting (buy|sell) \d+ (\S+) @", message or "")
            if m:
                resting = self.state.resting_orders.get(m.group(2))
                if resting is not None:
                    resting[f"{m.group(1)}_qty"] = 0   # needs_requote() now sees a missing side
            return
        if code == "SYMBOL_HALTED":             # a halt we never heard about (reconnect)
            self._halts.on_reject(message)
            return
        if code not in SHORT_REJECTS:
            return
        sym = next((s for s in self._quote_symbols
                    if re.search(rf"\b{re.escape(s)}\b", message or "")), None)
        logger.warning("Short rejected [%s] %s — no new shorts there for now", code, sym or "(all)")
        if code == "SHORTS_LOCKED":
            self._shorts_ok = False
        elif code == "SSR_RESTRICTED" and sym:
            self._ssr.add(sym)
        else:
            until = time.monotonic() + BORROW_PAUSE_SEC
            for s in [sym] if sym else self._quote_symbols:
                self._no_short_until[s] = until

    def _on_leaderboard(self, msg: Leaderboard) -> None:
        super()._on_leaderboard(msg)
        self._short_interest = short_interest(msg)
        self._clock.note(getattr(msg, "tick", None))
        self.risk.on_data(self._clock.now())
        me = next((e for e in msg.brokers if e.get("team_id") == _broker_config.TEAM_ID), None)
        if me and "net_worth" in me:
            if self._start_equity is None:
                self._start_equity = capital_baseline(float(me["net_worth"]),
                                                      CAPITAL.get(_broker_config.TEAM_ID))
            risk_off = float(me["net_worth"]) < self._start_equity * (self._maint + RISK_OFF_MARGIN)
            if risk_off != self._risk_off:
                logger.warning("RISK %s: net worth %.0f vs reduce-only line %.0f "
                               "(liquidation at %.0f)", "OFF — only shrinking inventory"
                               if risk_off else "back ON", float(me["net_worth"]),
                               self._start_equity * (self._maint + RISK_OFF_MARGIN),
                               self._start_equity * self._maint)
                self._risk_off = risk_off
        # The venue sends a PortfolioUpdate only on a seat's FIRST connect of
        # a session, at the open and on fills — a reconnect gets none, which
        # left the guard with no cash and no shares (so no quotes at all).
        # The leaderboard (every ~2 s) carries the same numbers: seed from it.
        if self._cash_est is not None:
            return
        for entry in msg.brokers:
            if entry.get("team_id") == _broker_config.TEAM_ID:
                self._cash_est = float(entry.get("cash", 0.0))
                self.state.cash = self._cash_est
                self.state.positions = {k: int(v) for k, v in
                                        (entry.get("positions") or {}).items()}
                logger.info("Portfolio seeded from leaderboard: cash=%.2f positions=%s",
                            self._cash_est, self.state.positions)
                break

    async def flatten_all(self) -> None:
        """Pull the quotes at the close instead of selling into a closed venue."""
        # The stock bot sells everything at market on SESSION_CLOSED, after
        # the venue has closed: every one of those orders is rejected. Just
        # pull the quotes (cancels are never rejected for a closed session).
        await self.cancel_all_quotes()

    async def _on_session_event(self, msg: SessionEvent) -> None:
        await super()._on_session_event(msg)
        data = msg.data or {}
        self._clock.note(data.get("tick"))
        if self.dlog.enabled:
            self._log("event", event=msg.event, message=msg.message,
                      data={k: v for k, v in data.items() if k not in ("scenario", "config", "events")})
        for sym in self._halts.on_event(msg.event, data):
            self._resume(sym)
        if msg.event == "SESSION_OPEN":
            self._closing = False
            sc = data.get("scenario") or {}
            self._shorts_ok = bool((sc.get("flags") or {}).get("shorts_allowed", False))
            self._locate_cap = int((sc.get("config") or {}).get("SHORT_LOCATE_CAP",
                                                               self._locate_cap))
            quota = sc.get("order_quota")
            self._budget = (min(MESSAGE_BUDGET, max(2, int(quota) - TRADER_RESERVE))
                            if quota else MESSAGE_BUDGET)
            self._maint = float(sc.get("maintenance_fraction") or self._maint)
            if not data.get("late_join"):       # SSR is sticky until the next open
                self._ssr.clear()
                self._events.clear()
                self._halts.clear()
                self._start_equity = None
                self.risk.new_session(self._clock.now())
            logger.info("Session rules: shorts=%s (up to %d per symbol), locate cap %d, "
                        "venue quota %s/tick → broker budget %d/s",
                        self._shorts_ok, BROKER_MAX_SHORT, self._locate_cap,
                        quota or "default (20)", self._budget)
        elif msg.event == "WEEK_CHANGED":
            # The graded block starts here: count its messages and fees alone.
            self._maybe_log_stats(force=True)
            self.msgs = self.cancels = self.rate_limited = self.not_found = self.flashes = 0
            self.risk.new_session(self._clock.now())  # open-play losses don't count
            quota = data.get("order_quota")
            if quota:
                self._budget = min(MESSAGE_BUDGET, max(2, int(quota) - TRADER_RESERVE))
            logger.info("WEEK → %s: counters reset, broker budget %d/s",
                        data.get("week"), self._budget)
        elif msg.event == "FEE_SCHEDULE" and isinstance(data.get("taker"), (int, float)):
            self._taker = float(data["taker"])
            self._rebate = float(data.get("rebate") or 0.0)
            self.state.maker_cost = max(0.0, -self._rebate)
            logger.info("Venue fees: taker %.1f bps, rebate %.1f bps → %s", self._taker * 1e4,
                        self._rebate * 1e4, "STANDING ASIDE (makers pay)" if self._punitive()
                        else f"min half-spread {(self.state.maker_cost * 1e4 + MAKER_EDGE_BPS):.0f} bps")
            if self._punitive():
                await self.cancel_all_quotes()
        elif msg.event == "SSR_ON" and data.get("symbol"):
            self._ssr.add(data["symbol"])
        elif msg.event == "FLASH" and data.get("symbol"):
            self.flashes += 1
            revert = data.get("revert_ticks")
            secs = (float(revert) + 1) if isinstance(revert, (int, float)) else FLASH_FREEZE_SEC
            self._frozen[data["symbol"]] = max(self._frozen.get(data["symbol"], 0.0),
                                               time.monotonic() + secs)
            logger.info("FLASH %s %s: holding its quotes as they are for %.0fs",
                        data["symbol"], data.get("pct"), secs)
        elif msg.event == "TRADING_HALT" and data.get("symbol"):
            await self.cancel_quotes(data["symbol"])
        elif msg.event in ("MARKET_HALT", "SESSION_PRECLOSE"):
            # A closing cross fills whatever rests in it at one price set by
            # the imbalance. We are a continuous-market quoter: stand aside.
            self._closing = self._closing or msg.event == "SESSION_PRECLOSE"
            logger.warning("%s — pulling every quote", msg.event)
            await self.cancel_all_quotes()
            self._maybe_log_stats(force=True)
        elif msg.event == "SESSION_PREOPEN":
            self._closing = False
        elif msg.event == "CALENDAR":
            for ev in data.get("events", []) + data.get("imminent", []):
                key = (ev.get("kind"), ev.get("symbol"), ev.get("tick"))
                if isinstance(key[2], int) and key not in self._events:
                    self._events[key] = ev
                    logger.info("Scheduled: %s %s at tick %d — stepping aside around it",
                                key[0], key[1] or "MARKET", key[2])
        elif msg.event == "IPO_LISTED" and data.get("symbol"):
            self._owner._listing_until[data["symbol"]] = time.monotonic() + LISTING_WIDE_SEC
            logger.info("New listing %s: %.0f× width, ±%d shares for %ds", data["symbol"],
                        LISTING_SPREAD_MULT, LISTING_MAX_SHARES, LISTING_WIDE_SEC)
        elif msg.event in ("SHOCK", "CALENDAR_EVENT"):
            syms = data.get("affected") or ([data["symbol"]] if data.get("symbol") else [])
            for sym in syms:
                self._paused[sym] = time.monotonic() + SHOCK_PAUSE_SEC
            logger.info("Pulling quotes for %ss: %s", SHOCK_PAUSE_SEC, ", ".join(syms))

    # ── Flash freeze ────────────────────────────────────────────────────
    def _is_frozen(self, sym: str) -> bool:
        """During a flash (announced, or a one-snapshot jump we saw first)."""
        now = time.monotonic()
        if now < self._frozen.get(sym, 0.0):
            return True
        track = self.state.price_history.get(sym)
        return track is not None and now - track.last_jump < FLASH_FREEZE_SEC

    def needs_requote(self, symbol: str, centre: float) -> bool:
        """Stock rule, but the drift that triggers a requote is at least
        REQUOTE_HALF_FRACTION of our half-width: each requote costs 4 messages
        of an 8-per-tick team quota and $0.05 per cancel."""
        last = self.state.last_quote_prices.get(symbol)
        if last is None:
            return True
        resting = self.state.resting_orders.get(symbol, {})
        if not resting.get("buy_qty") or not resting.get("sell_qty"):
            return True
        half = self._owner._half_spread.get(symbol, 0.0)
        if abs(centre - last) >= max(self.requote_threshold(centre), REQUOTE_HALF_FRACTION * half):
            return True
        age = time.time() - self.state.last_quote_time.get(symbol, 0.0)
        return age >= _broker_config.QUOTE_MAX_AGE_SEC

    def _maybe_log_stats(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._stats_at < STATS_EVERY_SEC:
            return
        self._stats_at = now
        billed = max(0, self.cancels - self.not_found)
        logger.info("STATS quota: %d msgs sent (%d cancels, %d not found), %d RATE_LIMITED (%.1f%%), "
                    "budget %d/s | cancel fees ≈ $%.2f (%d × $%.2f) | flashes %d | hot path: %s",
                    self.msgs, self.cancels, self.not_found, self.rate_limited,
                    100 * self.rate_limited / max(1, self.msgs), self._budget,
                    billed * CANCEL_FEE, billed, CANCEL_FEE, self.flashes, self.hot.report())
        hot = self.hot
        self._log("stats", msgs=self.msgs, cancels=self.cancels, not_found=self.not_found,
                  rate_limited=self.rate_limited,
                  rate_limited_pct=round(100 * self.rate_limited / max(1, self.msgs), 2),
                  budget=self._budget, cancel_fees=round(billed * CANCEL_FEE, 2), flashes=self.flashes,
                  hot={"n": hot.n, "p50_us": hot.pct(0.5), "p99_us": hot.pct(0.99),
                       "max_us": round(hot.max_us, 1)})
        self.hot.reset()

    # ── Requoting under the budget ──────────────────────────────────────
    def _room(self) -> int:
        """Messages we may still send without exceeding the per-second quota."""
        now = time.monotonic()
        while self._sent and now - self._sent[0] > 1.05:
            self._sent.popleft()
        if now < self._backoff_until:
            return 0
        return self._budget - len(self._sent)

    def _requote_cost(self, symbol: str) -> int:
        """Messages a requote of `symbol` sends: cancels + new ladder."""
        resting = self.state.resting_orders.get(symbol, {})
        cancels = 0
        for id_key, ids_key in (("buy_id", "buy_ids"), ("sell_id", "sell_ids")):
            ids = set(resting.get(ids_key) or [])
            if resting.get(id_key):
                ids.add(resting[id_key])
            cancels += len(ids)
        return cancels + 2 * _broker_config.QUOTE_LEVELS

    def _urgency(self, symbol: str, centre: float) -> float:
        """Higher = requote sooner. Unquoted symbols come first."""
        last = self.state.last_quote_prices.get(symbol)
        if last is None:
            return float("inf")
        return abs(centre - last) / centre

    def _blocked_symbol(self, sym: str) -> bool:
        return (self._punitive() or sym in self._skip or time.monotonic() < self._paused.get(sym, 0)
                or self._halts.is_halted(sym) or self._event_phase(sym)[0] == "out")

    async def requote_loop(self) -> None:
        """Requote what moved most, inside the message budget, every pass."""
        while True:
            await asyncio.sleep(_broker_config.REQUOTE_INTERVAL_SEC)
            if not self._session_open or self._closing:
                continue
            for sym in self._halts.expired():
                self._resume(sym)
            try:
                if await self._run_risk():
                    continue                    # kill switch: no quotes this pass
            except Exception:
                logger.exception("risk pass failed — quoting nothing this pass")
                continue
            self._mark_out()
            # Shrink-only quoting before a print: skew the reducing side to the centre.
            self._owner._reducing = {s for s in self._quote_symbols
                                     if self._risk_off or self._event_phase(s)[0] == "reduce"}
            await self._flatten_for_events()
            budget = self._room()

            # Pull whatever is resting in a symbol we've stopped quoting.
            for sym in list(self._quote_symbols):
                if self._blocked_symbol(sym) and sym in self.state.last_quote_prices:
                    cost = self._requote_cost(sym) - 2 * _broker_config.QUOTE_LEVELS
                    if cost <= budget:
                        budget -= cost
                        await self.cancel_quotes(sym)
            self._maybe_log_stats()
            self._log_state(budget)
            due = []
            for sym in list(self._quote_symbols):
                if self._blocked_symbol(sym) or self._is_frozen(sym):
                    continue
                centre = self.quote_centre(sym)
                if centre and self.needs_requote(sym, centre):
                    due.append((self._urgency(sym, centre), sym))
            due.sort(reverse=True)

            for urgency, sym in due:
                cost = self._requote_cost(sym)
                if cost > budget:
                    continue                    # next pass
                budget -= cost
                try:
                    await self.quote_symbol(sym)
                except Exception:
                    logger.exception("requote_loop error for %s", sym)
                    continue
                if self.dlog.enabled:
                    q = self.state.last_quote_prices.get(sym)
                    half = self._owner._half_spread.get(sym)
                    inv = self.state.positions.get(sym, 0)
                    self._log("quote", symbol=sym, centre=None if q is None else round(q, 4),
                              half=None if half is None else round(half, 4), inv=inv,
                              skew=self._owner.skew(sym, inv),
                              why=("no quote up" if urgency == float("inf")
                                   else f"moved {urgency * 1e4:.1f} bps"),
                              toxic=time.monotonic() < self._owner._toxic_until.get(sym, 0.0),
                              listing=time.monotonic() < self._owner._listing_until.get(sym, 0.0),
                              msgs=cost)


class MyBroker(Broker):
    """Your market-making logic. An empty subclass already quotes."""

    def __init__(self) -> None:
        super().__init__()
        self._half_spread = {}                    # symbol -> last half-width ($)
        # Written by BudgetedBrokerBot (shared across venues):
        self._listing_until: dict[str, float] = {}   # new listing -> wide-quote end
        self._toxic_until: dict[str, float] = {}     # symbol -> toxic-widening end
        self._markouts: dict[str, deque] = {}        # counterparty -> recent markouts (bps)
        self._reducing: set[str] = set()             # symbols with a print coming
        self.dlog = DecisionLog(None, _broker_config.TEAM_ID)   # _run_venues opens the file

    def spread(self, symbol: str, price: float | None, history: list[float]) -> float | None:
        """Dollar width: the floor, or volatility, widened for listings and toxic flow."""
        # `history` is the recent reference prices, oldest first.
        # Return the dollar width, or None for the fixed default.
        if not price:
            return None
        width = max(min(0.30, price * 25 / 1e4),  # the default width
                    price * MIN_SPREAD_BPS / 1e4)
        if isinstance(history, PriceTrack):     # live: O(1) rolling stats
            vol = (history.vol(VOL_HORIZON_SEC)
                   if history.returns.n >= VOL_WINDOW // 2 else None)
        else:                                   # a plain list (tests, other callers)
            h = list(history)[-(VOL_WINDOW + 1):]
            rets = [b / a - 1 for a, b in zip(h, h[1:], strict=False) if a > 0]
            vol = None
            if len(rets) >= VOL_WINDOW // 2:
                mean = sum(rets) / len(rets)
                vol = (sum((r - mean) ** 2 for r in rets) / len(rets)) ** 0.5
        if vol:
            width = max(width, VOL_MULT * vol * price)
        now = time.monotonic()
        if now < self._listing_until.get(symbol, 0.0):
            width *= LISTING_SPREAD_MULT
        if now < self._toxic_until.get(symbol, 0.0):
            width *= TOXIC_SPREAD_MULT
        width = min(width, price * MAX_SPREAD_BPS / 1e4)
        self._half_spread[symbol] = width / 2
        return width

    def skew(self, symbol: str, inventory: int) -> float | None:
        """Shift both quotes against inventory (see the comment below)."""
        # Shift both quotes against our inventory: long → quote lower so our
        # offer gets lifted first. At MAX_INVENTORY the shift is a full
        # half-spread, which puts the reducing side at the mid. With a print
        # coming, any inventory gets the full shift.
        half = self._half_spread.get(symbol)
        if not half or not inventory:
            return None
        if symbol in self._reducing:
            return -half if inventory > 0 else half
        ratio = max(-1.0, min(1.0, inventory / MAX_INVENTORY))
        return -ratio * half

    def toxic(self, trader_id: str) -> bool:
        """True if this counterparty's recent fills mark out badly against us."""
        marks = self._markouts.get(trader_id)
        return (marks is not None and len(marks) >= TOXIC_MIN_FILLS
                and sum(marks) / len(marks) < TOXIC_MARKOUT_BPS)

    # Optional extra hooks:
    #   def toxic(self, trader_id): ...                 # Level 5
    #   def on_fill(self, side, symbol, quantity, price): ...

    async def _run_venues(self) -> None:
        # Same as Broker._run_venues, but with the budgeted bot.
        self.dlog = DecisionLog.from_env(_broker_config.TEAM_ID)
        urls = [u.strip() for u in _broker_config.EXCHANGE_URLS if u.strip()]
        if os.environ.get("BROKER_VENUES", "").lower() == "auto" and len(urls) == 1:
            # Week 8: quote every venue. Each one's fees decide what we do
            # there (punitive → stand aside; otherwise a fee-covering width).
            from team.venues import discover_venues
            urls += [v["url"] for v in discover_venues(urls[0]) if v["url"] not in urls]
            logger.info("Quoting %d venues: %s", len(urls), ", ".join(urls))
        if len(urls) <= 1:
            await BudgetedBrokerBot(self, urls[0] if urls else None).run()
            return
        bots = [BudgetedBrokerBot(self, url) for url in urls]
        for b in bots[1:]:
            b.state.yahoo_prices = bots[0].state.yahoo_prices
            b._own_yahoo_feed = False
        await asyncio.gather(*(b.run() for b in bots))


if __name__ == "__main__":
    _lock = single_instance(_broker_config.TEAM_ID)
    MyBroker().run()
