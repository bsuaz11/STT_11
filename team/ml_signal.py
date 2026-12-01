"""
team/ml_signal.py — the Week 8 ML model inside the trader (the "ml" role).

Loads models/signal_v{N}.joblib (scaler + model in one sklearn Pipeline) and
its metadata JSON ONCE, in __init__. Nothing is trained or loaded per tick.

Load-time checks; any failure puts the signal on the FALLBACK path:
    missing     the .joblib or .json is not there / will not load
    corrupt     the file's sha256 differs from the one recorded at training
    features    the recorded feature list differs from team.ml_features.FEATURES
    skew        team/ml_features.py changed since training (feature_code_sha256)
    stale       the artifact is older than ML_MAX_AGE_DAYS (default 30)
    version     a different scikit-learn major.minor than the one that pickled it
    replay      predicting the recorded sample rows gives different probabilities
Fallback = ML_FALLBACK: "none" (default: do nothing) or "momentum" (the
baseline rule, gated so a trade needs a 20-tick move larger than the costs).
The walk-forward shows plain momentum losing money after fees, hence the
do-nothing default.

Per tick:
    on_snapshot()   O(1) feature update for that symbol (OnlineFeatures)
    decide()        one predict_proba over every symbol whose row is due,
                    argmax -> long / short / nothing. Pure: it returns
                    intents and never sends an order or touches a position.
Only symbols in the artifact's recorded universe are scored (an IPO listed
mid-session, like LUNA, was never in the training data).
Rows are due on the training grid: session tick t with t % STRIDE == 0, from
the snapshot of tick t-1 (the shift(1) the model was trained with).

Budget: features + predict are timed every tick (p50/p99/max against
ML_BUDGET_US). Drift monitor: every model call is scored k ticks later the
way the training hit rate was (did the trade clear spread + two fees?), over
a rolling window. If the rolling hit rate falls more than DRIFT_DROP below
the walk-forward hit rate, the signal switches itself to the fallback.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import pathlib
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone

from team.ml_features import FEATURES, OnlineFeatures

logger = logging.getLogger(__name__)

ROOT = pathlib.Path(__file__).resolve().parent.parent
MODEL_VERSION = int(os.environ.get("ML_MODEL_VERSION", "1"))
MODEL_DIR = pathlib.Path(os.environ.get("ML_MODEL_DIR") or ROOT / "models")
MAX_AGE_DAYS = float(os.environ.get("ML_MAX_AGE_DAYS", "30"))
FALLBACK = os.environ.get("ML_FALLBACK", "none")          # none | momentum
BUDGET_US = float(os.environ.get("ML_BUDGET_US", "2000"))  # features + predict, per tick
DRIFT_WINDOW = 100          # resolved calls in the rolling hit rate
DRIFT_MIN = 50              # calls before the monitor may act
DRIFT_DROP = 0.20           # alarm when rolling hit rate < walk-forward hit rate - this
MOMENTUM_GATE_BPS = 40.0    # fallback momentum: |ret_20| must beat spread + fees


@dataclass
class Intent:
    symbol: str
    side: str               # "buy" | "sell"
    row_tick: int           # session tick the entry should fill on
    p: tuple[float, float, float]
    source: str             # "model" | "fallback"


def _linear_form(pipe, sample, probs, tol: float = 1e-12):
    """(mean, scale, coef.T, intercept) if `pipe` is StandardScaler → multinomial
    LogisticRegression and that arithmetic reproduces its probabilities on the
    recorded sample (same argmax, |Δp| ≤ tol); else None (keep sklearn)."""
    import numpy as np
    try:
        scaler, model = pipe.named_steps["scaler"], pipe.named_steps["model"]
        mean = np.asarray(scaler.mean_ if scaler.with_mean else 0.0, dtype=np.float64)
        scale = np.asarray(scaler.scale_ if scaler.with_std else 1.0, dtype=np.float64)
        wt = np.asarray(model.coef_, dtype=np.float64).T.copy()
        b = np.asarray(model.intercept_, dtype=np.float64)
        if wt.shape[1] != len(model.classes_) or wt.shape[1] < 3:
            return None                   # binary/OvR models: keep sklearn
        z = ((sample - mean) / scale) @ wt + b
        z -= z.max(axis=1, keepdims=True)
        e = np.exp(z)
        fast = e / e.sum(axis=1, keepdims=True)
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
    if fast.shape != probs.shape or not (fast.argmax(1) == probs.argmax(1)).all() \
            or float(np.abs(fast - probs).max()) > tol:
        logger.info("ML: numpy form differs from the pipeline on the sample — using sklearn")
        return None
    return mean, scale, wt, b


class MLSignal:
    def __init__(self, model_dir: pathlib.Path | None = None, version: int | None = None,
                 now: datetime | None = None, fallback: str | None = None) -> None:
        self.dir = pathlib.Path(model_dir or MODEL_DIR)
        self.version = version or MODEL_VERSION
        self.fallback = fallback or FALLBACK
        self.features = OnlineFeatures()
        self.pipe = None
        self._linear = None                   # (mean, scale, coef.T, intercept): numpy fast path
        self.meta: dict = {}
        self.status = "model"
        self.reason = ""
        self.k = 10
        self.stride = 5
        self.fee = 0.001
        self.wf_hit = None
        self.universe: set[str] = set()       # the symbols the model was trained on
        self._load(now or datetime.now(timezone.utc))
        self._due: dict[str, tuple[int, list[float]]] = {}   # symbol -> (row tick, vector)
        self._watch: dict[str, deque] = {}                   # symbol -> calls awaiting their outcome
        self._last_px: dict[str, tuple[float, float]] = {}   # symbol -> (bid, ask)
        self.hits: deque[int] = deque(maxlen=DRIFT_WINDOW)
        self.calls = 0
        self.timing_us: deque[float] = deque(maxlen=2000)
        self.over_budget = 0
        self._feat_us = 0.0

    # ── Load once ───────────────────────────────────────────────────────
    def _load(self, now: datetime) -> None:
        jpath = self.dir / f"signal_v{self.version}.joblib"
        mpath = self.dir / f"signal_v{self.version}.json"
        try:
            meta = json.loads(mpath.read_text())
            raw = jpath.read_bytes()
        except (OSError, ValueError) as e:
            return self._fail("missing", f"{e}")
        self.meta = meta
        if hashlib.sha256(raw).hexdigest() != meta.get("artifact_sha256"):
            return self._fail("corrupt", f"{jpath.name} sha256 differs from the metadata")
        if meta.get("features") != FEATURES:
            return self._fail("features", f"artifact features {meta.get('features')} != live {FEATURES}")
        code = (ROOT / "team" / "ml_features.py").read_bytes()
        if hashlib.sha256(code).hexdigest() != meta.get("feature_code_sha256"):
            return self._fail("skew", "team/ml_features.py changed since the model was trained")
        try:
            created = datetime.fromisoformat(meta["created_at"])
        except (KeyError, ValueError):
            return self._fail("stale", "no created_at in the metadata")
        age = (now - created).total_seconds() / 86400
        if age > MAX_AGE_DAYS:
            return self._fail("stale", f"artifact is {age:.0f} days old (max {MAX_AGE_DAYS:.0f})")
        import sklearn
        if sklearn.__version__.split(".")[:2] != str(meta.get("sklearn_version", "")).split(".")[:2]:
            return self._fail("version", f"sklearn {sklearn.__version__} != {meta.get('sklearn_version')}")
        try:
            import joblib
            import numpy as np
            pipe = joblib.load(jpath)
            sample = np.load(self.dir / f"signal_v{self.version}_sample.npy")
            probs = pipe.predict_proba(sample)
        except Exception as e:             # noqa: BLE001 — any load error means: don't trade on it
            return self._fail("missing", f"cannot load the pipeline: {e}")
        if hashlib.sha256(np.round(probs, 12).tobytes()).hexdigest() != meta.get("sample_proba_sha256"):
            return self._fail("replay", "the recorded sample rows predict differently")
        self.pipe = pipe
        self._linear = _linear_form(pipe, sample, probs)
        self.universe = set(meta.get("universe") or [])
        self.k = int(meta.get("horizon_ticks", self.k))
        self.stride = int(meta.get("stride_ticks", self.stride))
        self.fee = float(meta.get("fee_per_side", self.fee))
        self.wf_hit = (meta.get("metrics", {}).get("walk_forward_summary", {}) or {}).get("hit_rate")
        logger.info("ML model v%d loaded: %s, %d features, trained through %s, walk-forward hit %.2f, "
                    "Sharpe/session %.2f", self.version, meta.get("model"), len(FEATURES),
                    meta.get("trained_through"), self.wf_hit or float("nan"),
                    meta["metrics"]["walk_forward_summary"].get("sharpe_session", float("nan")))

    def _proba(self, X):
        """Class probabilities. The numpy form of the pipeline when it was
        proven equal to sklearn's on the recorded sample at load (~10 µs for
        ten rows instead of ~140 µs of sklearn's per-call validation)."""
        if self._linear is None:
            return self.pipe.predict_proba(X)
        import numpy as np
        mean, scale, wt, b = self._linear
        z = ((X - mean) / scale) @ wt + b
        z -= z.max(axis=1, keepdims=True)
        e = np.exp(z)
        return e / e.sum(axis=1, keepdims=True)

    def _fail(self, status: str, why: str) -> None:
        self.status, self.reason, self.pipe = f"fallback:{status}", why, None
        logger.warning("ML model NOT used (%s): %s -> fallback '%s'", status, why, self.fallback)

    @property
    def live(self) -> bool:
        return self.pipe is not None and self.status == "model"

    # ── Market data (O(1) per message) ──────────────────────────────────
    def new_session(self) -> None:
        self.features.reset()
        self._due.clear()
        self._watch.clear()

    def on_print(self, tick: int, pct: float, symbols: list[str] | None, market_wide: bool) -> None:
        if market_wide:
            self.features.on_print(tick, pct, None, True)
        else:
            for s in symbols or []:
                self.features.on_print(tick, pct, s, False)

    def on_snapshot(self, tick: int, symbol: str, bids: list, asks: list, mark: float) -> None:
        """One book snapshot at session tick `tick`. Updates the features and
        queues the row for tick+1 if that tick is on the decision grid."""
        if self.universe and symbol not in self.universe:    # e.g. LUNA, listed mid-session
            return
        t0 = time.perf_counter()
        bid, bq = (bids[0][0], bids[0][1]) if bids else (None, None)
        ask, aq = (asks[0][0], asks[0][1]) if asks else (None, None)
        self.features.update(tick, symbol, bid, ask, bq, aq, mark or None)
        if bid and ask:
            self._last_px[symbol] = (bid, ask)
            self._score(symbol, tick, bid, ask)
        if (tick + 1) % self.stride == 0:
            vec = self.features.vector(symbol)
            if vec is not None and len(vec) == len(FEATURES) and all(math.isfinite(v) for v in vec):
                self._due[symbol] = (tick + 1, vec)
        self._feat_us += (time.perf_counter() - t0) * 1e6

    # ── Decide (pure) ───────────────────────────────────────────────────
    def decide(self) -> list[Intent]:
        """Predict every due row in one batch. Returns intents; sends nothing."""
        if not self._due:
            return []
        t0 = time.perf_counter()
        due, self._due = self._due, {}
        syms = list(due)
        out: list[Intent] = []
        if self.live:
            import numpy as np
            X = np.array([due[s][1] for s in syms], dtype=np.float64)
            P = self._proba(X)
            for s, p in zip(syms, P):
                cls = int(p.argmax())
                if cls != 1:
                    side = "buy" if cls == 2 else "sell"
                    out.append(Intent(s, side, due[s][0], (float(p[0]), float(p[1]), float(p[2])), "model"))
                    self._remember(s, due[s][0], side)
        elif self.fallback == "momentum":
            j = FEATURES.index("ret_20")
            for s in syms:
                r = due[s][1][j]
                if abs(r) > MOMENTUM_GATE_BPS:
                    out.append(Intent(s, "buy" if r > 0 else "sell", due[s][0], (0, 0, 0), "fallback"))
        us = (time.perf_counter() - t0) * 1e6 + self._feat_us
        self._feat_us = 0.0
        self.timing_us.append(us)
        if us > BUDGET_US:
            self.over_budget += 1
            if self.over_budget in (1, 10, 100) or self.over_budget % 1000 == 0:
                logger.warning("ML tick took %.0f µs (budget %.0f µs), %d times so far",
                               us, BUDGET_US, self.over_budget)
        return out

    # ── Drift monitor ───────────────────────────────────────────────────
    def _remember(self, symbol: str, row_tick: int, side: str) -> None:
        self.calls += 1
        self._watch.setdefault(symbol, deque(maxlen=8)).append([row_tick, side, None])

    def _score(self, symbol: str, tick: int, bid: float, ask: float) -> None:
        """Entry price on the row's tick, outcome k ticks later, scored like the
        walk-forward hit rate: did the trade clear spread + two taker fees?"""
        q = self._watch.get(symbol)
        if not q:
            return
        for c in q:
            if c[0] == tick and c[2] is None:
                c[2] = ask if c[1] == "buy" else bid
        while q and (q[0][2] is None and tick > q[0][0]):        # no entry book: drop
            q.popleft()
        while q and q[0][2] is not None and tick >= q[0][0] + self.k:
            _row, side, entry = q.popleft()
            net = (bid / entry - 1 if side == "buy" else entry / ask - 1) - 2 * self.fee
            self.hits.append(1 if net > 0 else 0)
            self._check_drift()

    def hit_rate(self) -> float | None:
        return sum(self.hits) / len(self.hits) if self.hits else None

    def _check_drift(self) -> None:
        hr = self.hit_rate()
        if len(self.hits) % 25 == 0:
            logger.info("ML drift monitor: rolling hit rate %.2f over %d calls (walk-forward %.2f)",
                        hr, len(self.hits), self.wf_hit or float("nan"))
        if (self.live and self.wf_hit is not None and len(self.hits) >= DRIFT_MIN
                and hr < self.wf_hit - DRIFT_DROP):
            self._fail("drift", f"rolling hit rate {hr:.2f} over {len(self.hits)} calls < "
                                f"walk-forward {self.wf_hit:.2f} - {DRIFT_DROP:.2f}")

    def summary(self) -> str:
        ts = sorted(self.timing_us)
        def q(x):
            return ts[min(len(ts) - 1, int(x * len(ts)))] if ts else float("nan")
        hr = self.hit_rate()
        return (f"ml {self.status}: {self.calls} calls, rolling hit "
                f"{'n/a' if hr is None else f'{hr:.2f}'} ({len(self.hits)}), "
                f"tick µs p50 {q(0.5):.0f} p99 {q(0.99):.0f} max {ts[-1] if ts else float('nan'):.0f} "
                f"(budget {BUDGET_US:.0f}, over {self.over_budget})")
