"""Phase 4: the structured decision log, the hot-path fixes, and the LUNA
oversell regression found in the session 8 replay.

Everything runs on a frozen TickClock, so no test depends on wall-clock time.
"""

from __future__ import annotations

import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "engine")]

from shared.messages import Signal

import team.broker as tb
from team.common import TickClock
from team.decision_log import DecisionLog, read
from team.risk import BROKER_LIMITS, KillSwitch, RiskManager
from team.trader import INFLIGHT_TICKS, MyTrader

SCENARIO = {"scenario": {"flags": {"shorts_allowed": True}, "position_limit": 1000,
                         "maintenance_fraction": 0.4,
                         "config": {"SSR_TRIGGER_PCT": 0.08, "SHORT_LOCATE_CAP": 2000,
                                    "LULD_BAND_PCT": 0.08}}, "tick": 100}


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
        bid, ask = self.touch.get(s, (None, None))
        return (bid + ask) / 2 if bid and ask else None


class FakePortfolio:
    def __init__(self, cash: float = 100_000.0, **positions: int) -> None:
        self.cash = cash
        self.positions = dict(positions)
        self.realized_pnl = 0.0
        self.total_fees_paid = 0.0

    def can_buy(self, symbol, qty, price):
        return self.cash >= qty * price


def seat(tmp_path: pathlib.Path, roles=("signal", "probe", "ipo"), log: bool = True,
         cash: float = 100_000.0, **positions: int) -> MyTrader:
    clock = TickClock(now=lambda: 0.0)
    clock.note(100)
    t = MyTrader(clock=clock, roles=set(roles), team_id="stt_11_trader_1", kill_dir=tmp_path)
    if log:
        t.dlog = DecisionLog(tmp_path / "t.decisions.jsonl", t.team_id, clock.now, wall=lambda: 1_700_000_000.0)
    t.portfolio = FakePortfolio(cash, **positions)
    t.on_open(SCENARIO)
    t.on_event("FEE_SCHEDULE", "fees", {"taker": 0.001, "rebate": 0.0})
    for sym, px in (("AMD", 100.0), ("MSFT", 400.0), ("LUNA", 62.7)):
        t.on_book(sym, px)
    return t


def lines(t: MyTrader) -> list[dict]:
    t.dlog.close()
    return read(t.dlog.path)


# ═══ 1. The decision log ═════════════════════════════════════════════════
def test_decision_log_writes_one_json_object_per_line_with_the_common_fields(tmp_path):
    log = DecisionLog(tmp_path / "x.jsonl", "seat_a", clock=lambda: 12.345, wall=lambda: 1_700_000_000.25)
    log.write("signal", source="probe", symbol="MSFT", side="buy", qty=5, px=400.0, tags={"a", "b"})
    log.close()
    (rec,) = read(tmp_path / "x.jsonl")
    assert rec["kind"] == "signal" and rec["seat"] == "seat_a" and rec["tick"] == 12.35
    assert rec["ts"] == 1_700_000_000.25 and rec["clock"].endswith(".250")
    assert rec["tags"] == ["a", "b"]                      # sets are written sorted


def test_a_log_with_no_path_is_a_no_op_and_decision_log_off_disables_it(tmp_path, monkeypatch):
    log = DecisionLog(None, "s")
    log.write("tick", equity=1.0)                         # never raises, writes nothing
    assert not log.enabled and log.lines == 0
    monkeypatch.setenv("DECISION_LOG", "off")
    assert not DecisionLog.from_env("s").enabled
    monkeypatch.setenv("DECISION_LOG", str(tmp_path / "run"))
    on = DecisionLog.from_env("stt_11_trader_1")
    assert on.enabled and on.path == tmp_path / "run" / "stt_11_trader_1.decisions.jsonl"
    on.close()


def test_the_trader_logs_its_state_once_a_tick_and_every_order_a_role_proposes(tmp_path):
    t = seat(tmp_path)
    market = FakeMarket(MSFT=(399.9, 400.1), AMD=(99.9, 100.1))
    t.clock.note(110)
    assert t.on_tick(market, t.portfolio) is None          # the probe waits for the book to settle
    t.clock.note(114)
    sig = t.on_tick(market, t.portfolio)
    assert sig is not None and sig.symbol == "MSFT"        # the opening probe
    t.on_tick(market, t.portfolio)                         # same tick: no second state line
    recs = lines(t)
    ticks = [r for r in recs if r["kind"] == "tick"]
    assert len(ticks) == 2
    state = ticks[-1]
    for key in ("equity", "session_pnl", "cash", "pos", "risk", "open", "halted", "state"):
        assert key in state
    assert state["risk"]["kill"] == [] and state["open"]["probe"] == "MSFT"
    (signal,) = [r for r in recs if r["kind"] == "signal"]
    assert (signal["source"], signal["symbol"], signal["side"]) == ("probe", "MSFT", "buy")


def test_gate_logs_why_it_blocked_or_shrank_an_order(tmp_path):
    t = seat(tmp_path, cash=1_000.0)
    market = FakeMarket(AMD=(99.9, 100.1))
    out = t.gate(Signal(symbol="AMD", side="buy", quantity=50, price=100.0), market, t.portfolio)
    assert out is not None and out.quantity == 9           # 90% of $1,000 at $100
    t.halts.on_event("TRADING_HALT", {"symbol": "AMD", "duration": 60})
    assert t.gate(Signal(symbol="AMD", side="buy", quantity=5, price=100.0), market, t.portfolio) is None
    gates = [r for r in lines(t) if r["kind"] == "gate"]
    assert gates[0]["outcome"] == "shrunk" and gates[0]["why"].startswith("cash")
    assert gates[1]["outcome"] == "blocked" and gates[1]["why"] == "symbol halted"


def test_fills_are_logged_with_their_venue_and_the_role_that_owns_them(tmp_path):
    t = seat(tmp_path, AMD=100)
    market = FakeMarket(AMD=(94.0, 94.2))
    t.risk.book.on_fill("AMD", "buy", 100, 100.0)          # entry $100, mark $94: past the stop
    t.on_book("AMD", 94.1)
    sig = t.on_tick(market, t.portfolio)
    assert sig is not None and sig.side == "sell"
    t.on_venue_fill("sell", "AMD", 100, 94.0, "Group 8")
    recs = lines(t)
    (fill,) = [r for r in recs if r["kind"] == "fill"]
    assert fill["venue"] == "Group 8" and fill["role"] == "position_stop"
    assert any(r["kind"] == "signal" and r["source"] == "position_stop" for r in recs)


def test_risk_state_changes_get_their_own_line(tmp_path):
    t = seat(tmp_path)
    market = FakeMarket(MSFT=(399.9, 400.1))
    t.on_tick(market, t.portfolio)
    t.risk.kill.trip("reject_storm", t.clock.now(), until=t.clock.now() + 50)
    t.clock.note(101)
    t.on_tick(market, t.portfolio)
    (risk,) = [r for r in lines(t) if r["kind"] == "risk"]
    assert risk["kill"] == ["reject_storm"]


def test_the_broker_logs_its_quotes_fills_and_state(tmp_path, monkeypatch):
    import team.risk
    monkeypatch.setattr(team.risk, "KILL_DIR", tmp_path)
    owner = tb.MyBroker()
    owner.dlog = DecisionLog(tmp_path / "b.jsonl", "stt_11_broker_1")
    b = tb.BudgetedBrokerBot(owner)
    b._clock = TickClock(now=lambda: 0.0)
    b._clock.note(100)
    b.risk = RiskManager("stt_11_broker_1", BROKER_LIMITS, 300_000.0, kill_dir=tmp_path)
    b._cash_est = 300_000.0
    b._log_state(budget=5)
    b._on_reject("ORDER_NOT_FOUND", "gone")
    from shared.messages import TradeExecution
    b._on_trade(TradeExecution(trade_id="1", symbol="AMD", price=100.0, quantity=10,
                               buyer_id=tb._broker_config.TEAM_ID, seller_id="x", aggressor="sell",
                               fee=0.0, maker_id=tb._broker_config.TEAM_ID, taker_id="x"))
    owner.dlog.close()
    kinds = [r["kind"] for r in read(tmp_path / "b.jsonl")]
    assert kinds == ["tick", "reject", "fill"]
    assert all(r["venue"] == b.venue for r in read(tmp_path / "b.jsonl"))   # one label per bot


# ═══ 2. Hot-path fixes keep their behaviour ══════════════════════════════
def test_kill_file_poll_sees_a_new_file_a_changed_one_and_a_removed_one(tmp_path):
    ks = KillSwitch("stt_11_trader_1", tmp_path)
    ks.poll_file(0.0)
    assert not ks.active(0.0)
    (tmp_path / "KILL.stt_11_trader_1").write_text("stop\n")
    ks.poll_file(1.0)
    assert ks.active(1.0) and not ks.flatten(1.0)
    (tmp_path / "KILL.stt_11_trader_1").write_text("flatten\n")    # same file, new content
    ks.poll_file(2.0)
    assert ks.flatten(2.0)
    (tmp_path / "KILL.stt_11_trader_1").unlink()
    ks.poll_file(3.0)
    assert not ks.active(3.0)


def test_kill_file_poll_does_not_open_files_while_the_folder_is_unchanged(tmp_path, monkeypatch):
    import os
    import time
    old = time.time_ns() - 60_000_000_000                   # a folder last changed a minute ago
    os.utime(tmp_path, ns=(old, old))
    ks = KillSwitch("stt_11_trader_1", tmp_path)
    ks.poll_file(0.0)
    opened = []
    real = pathlib.Path.read_text
    monkeypatch.setattr(pathlib.Path, "read_text", lambda self, *a, **k: opened.append(self) or real(self, *a, **k))
    for i in range(1, 6):
        ks.poll_file(float(i))
    assert opened == []


def test_kill_file_poll_sees_a_file_that_left_the_folder_mtime_unchanged(tmp_path):
    """Linux stamps mtimes with a coarse clock: a file created in the same few
    ms as the last poll can leave the folder's mtime exactly as cached."""
    import os
    ks = KillSwitch("stt_11_trader_1", tmp_path)
    ks.poll_file(0.0)
    cached = os.stat(tmp_path).st_mtime_ns
    (tmp_path / "KILL").write_text("stop\n")
    os.utime(tmp_path, ns=(cached, cached))                 # what a coarse clock would leave
    ks.poll_file(1.0)
    assert ks.active(1.0)


def test_marks_prefer_the_venue_mark_and_fall_back_for_held_symbols(tmp_path):
    t = seat(tmp_path, log=False, ORCA=60)
    t._offer["ORCA"] = 28.0                                 # held, no venue mark
    marks = t._marks(FakeMarket(), t.portfolio)
    assert marks["AMD"] == 100.0 and marks["MSFT"] == 400.0 and marks["ORCA"] == 28.0


# ═══ 3. The LUNA oversell (session 8 replay, 15:54–15:58) ════════════════
def test_a_close_never_sells_past_flat_while_an_earlier_close_is_in_flight(tmp_path):
    """Nov 20: the kill-switch flatten re-sent LUNA sells before the first
    ones' fills came back (1–2 s venue latency) and sold 23 past flat."""
    t = seat(tmp_path, log=False, LUNA=207)
    market = FakeMarket(LUNA=(62.6, 62.8))
    first = t._close("LUNA", market, t.portfolio, "KILL SWITCH flatten")
    sent = t.gate(first, market, t.portfolio)
    assert sent.quantity == 207
    t.note_sent(sent)
    t.clock.note(101.5)                                     # past PENDING_TICKS, no fill yet
    again = t._close("LUNA", market, t.portfolio, "KILL SWITCH flatten")
    assert again is not None                                # the stop does try again…
    assert t.gate(again, market, t.portfolio) is None       # …but nothing past flat goes out
    t.on_fill("sell", "LUNA", 120, 62.7)                    # part of the first fills
    t.portfolio.positions["LUNA"] = 87
    t.clock.note(100 + INFLIGHT_TICKS + 0.5)                # the rest of the first IOC is dead
    third = t._close("LUNA", market, t.portfolio, "KILL SWITCH flatten")
    assert t.gate(third, market, t.portfolio).quantity == 87


# ═══ 4. The tools run ════════════════════════════════════════════════════
def test_the_profiler_times_every_stage_on_a_slice_of_a_recorded_tape(tmp_path):
    sys.path.insert(0, str(ROOT / "Phase4"))
    import profile_hot_path as ph
    raw = []
    for tick, text in ph.iter_raw(ph.DEFAULT_TAPE):
        raw.append((tick, text))
        if len(raw) >= 3000:
            break
    r = ph.replay(raw, tmp_path)
    assert len(r["parse"]) == 3000 and r["book"] and r["decide"] and r["tick"]
    assert r["log_lines"] > 0                                # the decision log was on
    s = ph.summarise([r])
    assert s["decide"]["mean_us"] > 0


def test_the_decisions_tool_reconstructs_a_session_and_answers_what_at_a_tick(tmp_path):
    sys.path.insert(0, str(ROOT / "scripts"))
    import decisions
    t = seat(tmp_path)
    market = FakeMarket(MSFT=(399.9, 400.1))
    for tick in (110, 114):
        t.clock.note(tick)
        t.on_tick(market, t.portfolio)
    t.on_event("TRADING_HALT", "halted", {"symbol": "AMD", "duration": 60})
    recs = lines(t)
    summary = decisions.summary(recs)
    assert "signals by role: probe 1" in summary and "TRADING_HALT" in summary
    moment = decisions.at(recs, None, 114, 1)
    assert "state=" in moment and "source=probe" in moment
    frame = decisions.panel([_tail(decisions, t.dlog.path)], now=1_700_000_001.0)
    assert "LIVE" in frame and "stt_11_trader_1" in frame


def _tail(decisions, path):
    tail = decisions.Tail(path)
    tail.poll()
    return tail


def test_replay_evidence_counts_connected_time_from_the_logs():
    sys.path.insert(0, str(ROOT / "Phase4"))
    import replay_evidence as re_
    L = re_.LogLine
    log = [L(0, "INFO", "Connected to wss://x"), L(100, "WARNING", "Exchange connection closed: ping"),
           L(110, "INFO", "Connected to wss://x")]
    share, gaps = re_.connected_share(log, 0.0, 200.0)
    assert share == pytest.approx(0.95) and len(gaps) == 1


# ═══ 5. The ML fast path is the model, or it is not used ═════════════════
def test_ml_numpy_form_reproduces_the_pipeline_exactly_or_falls_back_to_sklearn():
    np = pytest.importorskip("numpy")
    from team.ml_signal import MLSignal, _linear_form
    m = MLSignal()
    if not m.live:
        pytest.skip(f"model not loaded here ({m.status})")
    sample = np.load(ROOT / "models" / "signal_v1_sample.npy")
    assert m._linear is not None
    assert np.array_equal(m._proba(sample).argmax(1), m.pipe.predict_proba(sample).argmax(1))
    assert float(np.abs(m._proba(sample) - m.pipe.predict_proba(sample)).max()) <= 1e-12
    wrong = m.pipe.predict_proba(sample)[:, ::-1].copy()     # a pipeline that disagrees
    assert _linear_form(m.pipe, sample, wrong) is None
