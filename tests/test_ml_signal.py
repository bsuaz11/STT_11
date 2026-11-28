"""Week 8 homework: the ML signal. Look-ahead audit, walk-forward set-up,
online/offline parity and model ops, one test per claim in homework_8/HW8.md.

    PYTHONPATH=engine:. pytest tests/test_ml_signal.py -v

Synthetic sessions make every test run without the (gitignored) week-8
history; the tests marked `history` also replay real sessions when week8/ is
there, and the artifact tests use models/signal_v1.* when it exists.
"""

from __future__ import annotations

import json
import math
import pathlib
import shutil
import sys
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "engine")]

from homework_8.data import HORIZON, UNIVERSE, add_labels, list_sessions
from team.ml_features import FEATURES, OnlineFeatures, build_offline

HAVE_HISTORY = bool(list_sessions()) if (ROOT / "week8").exists() else False
MODELS = ROOT / "models"
HAVE_MODEL = (MODELS / "signal_v1.joblib").exists() and (MODELS / "signal_v1.json").exists()
history = pytest.mark.skipif(not HAVE_HISTORY, reason="week8/ history not downloaded")
needs_model = pytest.mark.skipif(not HAVE_MODEL, reason="models/signal_v1.* not trained yet")


# ── Synthetic sessions ───────────────────────────────────────────────────
def synth(n_ticks: int = 400, syms=("AAPL", "MSFT", "NFLX"), seed: int = 0, session: int = 1):
    """Books like the history's: a mark random walk, a mid that lags it, an
    empty book at tick 0 and through a 'halt', and a few prints."""
    rng = np.random.default_rng(seed)
    rows = []
    for j, s in enumerate(syms):
        mark = 100.0 * (1 + j) * np.exp(np.cumsum(rng.normal(0, 4e-4, n_ticks)))
        mid = np.r_[mark[0], mark[:-1]] * (1 + rng.normal(0, 2e-4, n_ticks))
        half = mid * 8e-4
        for t in range(n_ticks):
            empty = t == 0 or (s == "NFLX" and 150 <= t < 165)
            rows.append({"session": session, "tick": t, "symbol": s, "mark": mark[t],
                         "bid1": np.nan if empty else round(mid[t] - half[t], 2),
                         "ask1": np.nan if empty else round(mid[t] + half[t], 2),
                         "bid_qty1": np.nan if empty else float(rng.integers(1, 50)),
                         "ask_qty1": np.nan if empty else float(rng.integers(1, 50))})
    ev = pd.DataFrame([{"session": session, "tick": 120, "symbol": "NFLX", "pct": -0.05, "market_wide": False},
                       {"session": session, "tick": 300, "symbol": None, "pct": 0.02, "market_wide": True}])
    return pd.DataFrame(rows), ev


def online_rows(books: pd.DataFrame, events: pd.DataFrame) -> dict:
    """Feed books tick by tick, as the bot sees them; return {(symbol, row tick): vector}."""
    f = OnlineFeatures()
    for r in events.itertuples():
        f.on_print(r.tick, r.pct, r.symbol, bool(r.market_wide))
    out = {}
    def nz(x):
        return None if x is None or (isinstance(x, float) and math.isnan(x)) else x
    for r in books.sort_values(["tick", "symbol"]).itertuples(index=False):
        f.update(int(r.tick), r.symbol, nz(r.bid1), nz(r.ask1), nz(r.bid_qty1), nz(r.ask_qty1), nz(r.mark))
        out[(r.symbol, int(r.tick) + 1)] = f.vector(r.symbol)
    return out


def assert_parity(books: pd.DataFrame, events: pd.DataFrame, tol: float = 1e-6) -> int:
    off = build_offline(books, events)
    off = off[off[FEATURES].notna().all(axis=1)]
    on = {}
    for sess, b in books.groupby("session"):                      # one bot run per session
        on.update({(sess, *k): v for k, v in
                   online_rows(b, events[events["session"] == sess]).items()})
    X = off[FEATURES].to_numpy(float)
    O = np.array([on.get((se, s, t)) or [np.nan] * len(FEATURES)
                  for se, s, t in zip(off["session"], off["symbol"], off["tick"])], float)
    assert not np.isnan(O).any(), "online has no row where offline has one"
    err = np.abs(O - X).max(axis=0)
    bad = {f: e for f, e in zip(FEATURES, err) if e > tol}
    assert not bad, f"online != offline: {bad}"
    return len(X)


# ═══ Lab step 8: on_tick features reproduce the training features ═══════
def test_online_features_reproduce_the_training_features_synthetic():
    books, ev = synth()
    assert assert_parity(books, ev) > 1000


@history
def test_online_features_reproduce_the_training_features_on_recorded_sessions():
    from homework_8.data import load_books, load_events
    s = list_sessions()[:2]
    assert assert_parity(load_books(s), load_events(s)) > 40_000


def test_online_update_is_constant_time_per_tick():
    """O(1): the state never grows with the session (fixed-size buffers only)."""
    books, _ev = synth(n_ticks=2000, syms=("AAPL",))
    f = OnlineFeatures()
    for r in books.itertuples(index=False):
        f.update(int(r.tick), r.symbol, None if math.isnan(r.bid1) else r.bid1,
                 None if math.isnan(r.ask1) else r.ask1, r.bid_qty1, r.ask_qty1, r.mark)
        st = f.state["AAPL"]
        assert len(st.mids) <= 21 and len(st.marks) <= 6


# ═══ Look-ahead audit ════════════════════════════════════════════════════
def test_no_feature_changes_when_the_future_is_cut_off():
    """The catch-all: features at ticks <= T are identical whether or not the
    data after T exists (rules out centred windows, bfill, full-sample stats,
    a forward as-of merge...). Future EVENTS are passed in on purpose."""
    books, ev = synth()
    full = build_offline(books, ev).set_index(["session", "symbol", "tick"])[FEATURES]
    for T in (60, 125, 158, 301, 399):
        cut = build_offline(books[books["tick"] <= T], ev).set_index(["session", "symbol", "tick"])[FEATURES]
        pd.testing.assert_frame_equal(full.loc[cut.index], cut, check_exact=True)


@history
def test_no_feature_changes_when_the_future_is_cut_off_on_a_recorded_session():
    from homework_8.data import load_books, load_events
    s = list_sessions()[:1]
    b, e = load_books(s), load_events(s)
    full = build_offline(b, e).set_index(["session", "symbol", "tick"])[FEATURES]
    for T in (299, 705, 1001):          # around an earnings print, a halt, the econ print
        cut = build_offline(b[b["tick"] <= T], e).set_index(["session", "symbol", "tick"])[FEATURES]
        pd.testing.assert_frame_equal(full.loc[cut.index], cut, check_exact=True)


def test_every_feature_is_shifted_one_tick():
    """Changing snapshot t must not change row t (it may change row t+1)."""
    books, ev = synth()
    base = build_offline(books, ev).set_index(["symbol", "tick"])[FEATURES]
    b2 = books.copy()
    hit = (b2["symbol"] == "AAPL") & (b2["tick"] == 200)
    b2.loc[hit, ["bid1", "ask1", "mark"]] *= 1.01
    b2.loc[hit, "bid_qty1"] = 999.0
    alt = build_offline(b2, ev).set_index(["symbol", "tick"])[FEATURES]
    pd.testing.assert_series_equal(base.loc[("AAPL", 200)], alt.loc[("AAPL", 200)])
    assert not np.allclose(base.loc[("AAPL", 201)], alt.loc[("AAPL", 201)])


def test_news_is_a_backward_asof_merge():
    """A print at t_e reaches row t_e + 1 first (t_e <= t-1), never earlier."""
    books, ev = synth()
    off = build_offline(books, ev).set_index(["symbol", "tick"])["news"]
    assert off.loc[("NFLX", 120)] == 0.0 and off.loc[("NFLX", 121)] == pytest.approx(-500.0)
    assert off.loc[("AAPL", 121)] == 0.0                           # not AAPL's print
    assert off.loc[("AAPL", 300)] == 0.0 and off.loc[("AAPL", 301)] == pytest.approx(200.0)
    # A FORWARD merge (an event stamped later leaking earlier) would show up here:
    late = ev.assign(tick=ev["tick"] + 50)
    off2 = build_offline(books, late).set_index(["symbol", "tick"])["news"]
    assert (off2.loc["NFLX"].loc[1:170] == 0).all() and off2.loc[("NFLX", 171)] < 0


def test_empty_books_are_carried_forward_never_back_filled():
    """NFLX's book is empty at ticks 150-164: its mid-based features use the
    last book BEFORE the gap; the first book after it is not pulled back."""
    books, ev = synth()
    off = build_offline(books, ev).set_index(["symbol", "tick"])
    before = books[(books["symbol"] == "NFLX") & (books["tick"] == 149)]
    mid_149 = float((before["bid1"] + before["ask1"]).iloc[0] / 2)
    for t in range(151, 166):                                      # rows inside the gap (+1 shift)
        assert off.loc[("NFLX", t), "ret_1"] == 0.0               # mid frozen at the 149 book
    assert off.loc[("NFLX", 165), "spread_bps"] == off.loc[("NFLX", 150), "spread_bps"]
    assert np.isnan(off.loc[("NFLX", 150), "mid_raw"])            # and labels see the gap
    assert mid_149 > 0


def test_labels_need_real_books_and_never_cross_a_session():
    books, ev = synth()
    b2 = books.copy()
    b2["session"] = np.where(b2["tick"] < 200, 1, 2)               # split into two sessions
    b2.loc[b2["session"] == 2, "tick"] -= 200
    df = add_labels(build_offline(b2, ev))
    for (sess, sym), g in df.groupby(["session", "symbol"]):
        assert g.sort_values("tick")["y"].tail(HORIZON).isna().all()   # no t+k inside the session
    gap = df[(df["symbol"] == "NFLX") & (df["session"] == 1) & df["tick"].between(140, 164)]
    assert gap.loc[gap["tick"] >= 150, "y"].isna().all()           # entry on an empty book
    assert gap.loc[gap["tick"].between(140, 149), "y"].isna().all()  # exit on an empty book


def test_walk_forward_has_a_purge_gap_and_assert_purged_catches_a_leak():
    from homework_8 import train
    rows = []
    for sess in range(3):
        for t in range(30, 2370, 5):
            for s in UNIVERSE:
                rows.append((sess, t, s, t + HORIZON))
    df = pd.DataFrame(rows, columns=["session", "tick", "symbol", "label_end"])
    folds = train.splits(len(df))
    assert len(folds) == train.N_SPLITS
    for tr, te in folds:
        assert te.min() - tr.max() - 1 == train.EMBARGO
        train.assert_purged(df, tr, te)
    # gap=0 lets the last training labels run into the test block: must be caught
    from sklearn.model_selection import TimeSeriesSplit
    tr, te = list(TimeSeriesSplit(n_splits=6, gap=0).split(df))[2]
    with pytest.raises(AssertionError, match="label leak"):
        train.assert_purged(df, tr, te)


def test_the_scaler_is_fit_inside_each_fold_not_on_the_full_sample():
    from homework_8 import train
    pipe = train.make_rung("logreg")
    assert [n for n, _ in pipe.steps] == ["scaler", "model"]
    rng = np.random.default_rng(0)
    X = np.r_[rng.normal(0, 1, (500, len(FEATURES))), rng.normal(5, 1, (500, len(FEATURES)))]
    y = rng.integers(0, 3, 1000)
    pipe.fit(X[:500], y[:500])                                     # the "training fold"
    sc = pipe.named_steps["scaler"]
    assert np.allclose(sc.mean_, X[:500].mean(0)) and not np.allclose(sc.mean_, X.mean(0))


@history
def test_universe_is_fixed_before_outcomes_and_trades_from_the_open():
    """Survivorship: the ten names are listed in every session from the
    opening ticks (not chosen by how they did); LUNA lists mid-session."""
    import duckdb
    for s, part in list_sessions()[::150]:
        syms = duckdb.connect().execute(
            f"SELECT DISTINCT symbol FROM read_parquet('{part}/books/session={s}/part.parquet') "
            "WHERE tick <= 5").df()["symbol"].tolist()
        assert set(UNIVERSE) <= set(syms), (s, syms)
        assert "LUNA" not in UNIVERSE


# ═══ Model ops: load once, validate, fall back ═══════════════════════════
@pytest.fixture
def model_copy(tmp_path):
    if not HAVE_MODEL:
        pytest.skip("models/signal_v1.* not trained yet")
    for f in MODELS.glob("signal_v1*"):
        shutil.copy(f, tmp_path / f.name)
    return tmp_path


@needs_model
def test_the_artifact_loads_and_matches_the_live_feature_list():
    from team.ml_signal import MLSignal
    m = MLSignal()
    assert m.live, m.reason
    assert m.meta["features"] == FEATURES
    for key in ("version", "features", "trained_through", "metrics", "git_sha"):
        assert key in m.meta


def test_missing_artifact_falls_back_to_doing_nothing(tmp_path):
    from team.ml_signal import MLSignal
    m = MLSignal(model_dir=tmp_path)
    assert not m.live and m.status == "fallback:missing"
    books, _ev = synth(n_ticks=200, syms=("AAPL",))
    for r in books.itertuples(index=False):
        m.on_snapshot(int(r.tick), r.symbol, [] if math.isnan(r.bid1) else [[r.bid1, r.bid_qty1]],
                      [] if math.isnan(r.ask1) else [[r.ask1, r.ask_qty1]], r.mark)
        assert m.decide() == []


def test_momentum_fallback_is_gated_by_costs(tmp_path):
    from team.ml_signal import MOMENTUM_GATE_BPS, MLSignal
    m = MLSignal(model_dir=tmp_path, fallback="momentum")
    j = FEATURES.index("ret_20")
    vec = [0.0] * len(FEATURES)
    vec[j] = MOMENTUM_GATE_BPS + 1
    m._due = {"AAPL": (100, list(vec))}
    out = m.decide()
    assert [(i.symbol, i.side, i.source) for i in out] == [("AAPL", "buy", "fallback")]
    vec[j] = MOMENTUM_GATE_BPS / 2
    m._due = {"AAPL": (105, list(vec))}
    assert m.decide() == []


def test_stale_artifact_falls_back(model_copy):
    from team.ml_signal import MAX_AGE_DAYS, MLSignal
    meta = json.loads((model_copy / "signal_v1.json").read_text())
    later = datetime.fromisoformat(meta["created_at"]) + timedelta(days=MAX_AGE_DAYS + 1)
    assert MLSignal(model_dir=model_copy, now=later).status == "fallback:stale"


def test_feature_list_mismatch_falls_back(model_copy):
    from team.ml_signal import MLSignal
    p = model_copy / "signal_v1.json"
    meta = json.loads(p.read_text())
    meta["features"] = meta["features"][:-1]
    p.write_text(json.dumps(meta))
    assert MLSignal(model_dir=model_copy).status == "fallback:features"


def test_tampered_artifact_falls_back(model_copy):
    from team.ml_signal import MLSignal
    p = model_copy / "signal_v1.joblib"
    p.write_bytes(p.read_bytes() + b"\0")
    assert MLSignal(model_dir=model_copy).status == "fallback:corrupt"


def test_changed_feature_code_falls_back(model_copy):
    from team.ml_signal import MLSignal
    p = model_copy / "signal_v1.json"
    meta = json.loads(p.read_text())
    meta["feature_code_sha256"] = "0" * 64
    p.write_text(json.dumps(meta))
    assert MLSignal(model_dir=model_copy).status == "fallback:skew"


@needs_model
def test_drift_monitor_switches_to_the_fallback():
    from team.ml_signal import DRIFT_MIN, MLSignal
    m = MLSignal()
    assert m.live
    for _ in range(DRIFT_MIN):
        m.hits.append(0)
        m._check_drift()
    assert m.status == "fallback:drift" and m.decide() == []


@needs_model
@history
def test_the_bot_path_reproduces_the_offline_predictions_and_meets_the_budget():
    """Replay a recorded session through MLSignal exactly as the trader feeds
    it; its calls must equal the offline pipeline's argmax on the same rows,
    and features + predict must fit the per-tick budget."""
    import joblib

    from homework_8.data import STRIDE, WARMUP, load_books, load_events
    from team.ml_signal import BUDGET_US, MLSignal
    s = list_sessions()[-1:]
    b, e = load_books(s), load_events(s)
    off = build_offline(b, e)
    off = off[(off["tick"] >= WARMUP) & (off["tick"] % STRIDE == 0)].dropna(subset=FEATURES)
    pipe = joblib.load(MODELS / "signal_v1.joblib")
    P = pipe.predict_proba(off[FEATURES].to_numpy(float))
    want = {(sym, int(t), "buy" if c == 2 else "sell")
            for sym, t, c in zip(off["symbol"], off["tick"], P.argmax(1)) if c != 1}
    m = MLSignal()
    assert m.live
    for r in e.itertuples():
        m.on_print(int(r.tick), float(r.pct), [r.symbol] if r.symbol else [], bool(r.market_wide))
    got = set()
    for t, g in b.sort_values(["tick", "symbol"]).groupby("tick"):
        for r in g.itertuples(index=False):
            bids = [] if pd.isna(r.bid1) else [[r.bid1, r.bid_qty1]]
            asks = [] if pd.isna(r.ask1) else [[r.ask1, r.ask_qty1]]
            m.on_snapshot(int(t), r.symbol, bids, asks, r.mark)
        got |= {(i.symbol, i.row_tick, i.side) for i in m.decide() if i.row_tick >= WARMUP}
    assert got == want
    ts = sorted(m.timing_us)
    assert ts[int(0.99 * len(ts))] < BUDGET_US, f"p99 {ts[int(0.99 * len(ts))]:.0f} µs"


@needs_model
def test_the_trader_loads_the_model_once_in_init_never_in_on_tick(monkeypatch, tmp_path):
    import joblib

    import team.risk
    monkeypatch.setattr(team.risk, "KILL_DIR", tmp_path)
    calls = []
    real = joblib.load
    monkeypatch.setattr(joblib, "load", lambda *a, **k: calls.append(a) or real(*a, **k))
    from team.common import TickClock
    from team.trader import MyTrader

    class Mkt:
        def best_bid(self, s): return 99.9
        def best_ask(self, s): return 100.1
        def mid_price(self, s): return 100.0
        def symbols(self): return ["AAPL"]

    class Pf:
        cash, positions = 100_000.0, {}

    t = MyTrader(clock=TickClock(), roles={"ml"}, team_id="stt_11_trader_1", kill_dir=tmp_path)
    assert t.ml is not None and t.ml.live and len(calls) == 1
    t.on_open({"scenario": {"flags": {"shorts_allowed": True}}, "tick": 100})
    for k in range(60):
        t.clock.note(101 + k)
        t.ml_on_book("AAPL", [[99.9 + 0.01 * k, 10]], [[100.1 + 0.01 * k, 10]], 100.0 + 0.01 * k)
        t._ml_order(Mkt(), Pf())
    assert len(calls) == 1                                   # nothing reloaded per tick


@needs_model
def test_symbols_outside_the_training_universe_are_never_scored():
    from team.ml_signal import MLSignal
    m = MLSignal()
    for t in range(60):
        m.on_snapshot(t, "LUNA", [[50.0, 10]], [[50.1, 10]], 50.05)
    assert m.features.vector("LUNA") is None and m.decide() == []


def _ml_seat(tmp_path, monkeypatch, intents):
    """An ml-only seat on a fake market whose model 'decides' the given intents once."""
    import team.risk
    monkeypatch.setattr(team.risk, "KILL_DIR", tmp_path)
    from team.common import TickClock
    from team.ml_signal import MLSignal
    from team.trader import MyTrader
    monkeypatch.setattr(MLSignal, "_load", lambda self, now: None)   # no artifact needed here
    t = MyTrader(clock=TickClock(), roles={"ml"}, team_id="stt_11_trader_1", kill_dir=tmp_path)
    t.clock.note(100)
    t.on_open({"scenario": {"flags": {"shorts_allowed": True}, "position_limit": 1000}, "tick": 100})
    pending = list(intents)
    t.ml.decide = lambda: [pending.pop(0)] if pending else []
    return t


class _Mkt:
    def best_bid(self, s): return 99.9
    def best_ask(self, s): return 100.1
    def mid_price(self, s): return 100.0
    def symbols(self): return ["AAPL"]


def test_ml_trades_a_name_the_seat_already_holds_and_exits_back_to_the_grant(tmp_path, monkeypatch):
    """The engine grants every seat shares of every name: the ml role must still
    trade them, and its exit must undo only its own shares."""
    from team.ml_signal import Intent
    t = _ml_seat(tmp_path, monkeypatch, [Intent("AAPL", "sell", 101, (0.9, 0.1, 0.0), "model")])

    class Pf:
        cash, positions = 100_000.0, {"AAPL": 4}           # the share grant

    sig = t._ml_order(_Mkt(), Pf())
    assert sig is not None and sig.side == "sell" and sig.quantity == 100  # $10k / 99.80
    t.on_fill("sell", "AAPL", 100, 99.85)
    Pf.positions = {"AAPL": 4 - 100}
    for k in range(1, 12):
        t.clock.note(100 + k)
        sig = t._ml_order(_Mkt(), Pf()) or sig
    assert sig.side == "buy" and sig.quantity == 100     # back to +4, not to flat


def test_a_position_stop_ends_the_ml_trade(tmp_path, monkeypatch):
    from team.ml_signal import Intent
    t = _ml_seat(tmp_path, monkeypatch, [Intent("AAPL", "buy", 101, (0.0, 0.1, 0.9), "model")])

    class Pf:
        cash, positions = 100_000.0, {}

    assert t._ml_order(_Mkt(), Pf()) is not None
    t.on_fill("buy", "AAPL", 99, 100.1)
    t._end_strategies("AAPL", "POSITION STOP")            # what _close() calls
    assert "AAPL" not in t._ml_open                      # no exit that would reverse the stop
