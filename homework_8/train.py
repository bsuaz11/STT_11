#!/usr/bin/env python
"""
homework_8/train.py — features -> walk-forward model ladder -> versioned artifact.

    PYTHONPATH=engine:. python homework_8/train.py              # full run (~30-40 min)
    PYTHONPATH=engine:. python homework_8/train.py --sessions 120 --quick   # smoke run
    PYTHONPATH=engine:. python homework_8/train.py --verify     # refit and check the artifact

Target (k = HORIZON = 10 ticks, fee = 10 bps a side, entry on book t):
    2 "long"   buying at ask[t] and selling at bid[t+k] clears two taker fees
    0 "short"  selling at bid[t] and buying back at ask[t+k] clears two taker fees
    1 "flat"   neither
Decision: trade the argmax class (no threshold to tune). $10k notional a trade.

Walk-forward: TimeSeriesSplit(n_splits=6, gap=EMBARGO) over rows in time order
(session, tick, symbol): expanding train window, the test block after it, and
EMBARGO rows thrown away between them. assert_purged() checks that no training
label reaches into the test block. The scaler is a step of the Pipeline, so
each fold fits it on that fold's training rows only.

Ladder: LogisticRegression -> DecisionTree -> RandomForest -> HistGradientBoosting
-> MLP. A rung is kept only if it beats the last KEPT rung out of sample on BOTH
mean walk-forward log-loss (better in >= 4 of 6 folds) and the session Sharpe
of its net P&L. The deployed model is the last kept rung, refit on every row.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import subprocess
import sys
import time
from datetime import datetime, timezone

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "engine")]

import joblib
import numpy as np
import pandas as pd
import sklearn
from scipy.stats import spearmanr
from sklearn.ensemble import (
    HistGradientBoostingClassifier,
    RandomForestClassifier,
)
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    log_loss,
    precision_recall_fscore_support,
    roc_auc_score,
)
from sklearn.model_selection import KFold, TimeSeriesSplit
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.tree import DecisionTreeClassifier

from homework_8.data import FEE, HORIZON, STRIDE, UNIVERSE, build_dataset
from team.ml_features import FEATURES

SEED = 42
VER = 1
N_SPLITS = 6
EMBARGO = 200              # rows (~20 strides x 10 symbols = ~100 ticks > the 10-tick label)
NOTIONAL = 10_000.0        # dollars per trade
CLASSES = np.array([0, 1, 2])          # short, flat, long
RESULTS = ROOT / "homework_8" / "results"
CACHE = ROOT / "homework_8" / "cache"
MODELS = ROOT / "models"
FEATURE_CODE = ROOT / "team" / "ml_features.py"


def make_target(df: pd.DataFrame) -> np.ndarray:
    return np.where(df["long_net"] > 0, 2, np.where(df["short_net"] > 0, 0, 1)).astype(int)


# ── The ladder ───────────────────────────────────────────────────────────
def make_rung(name: str) -> Pipeline:
    """Scaler + model in ONE pipeline: whatever fits it fits both, on the same rows."""
    models = {
        "logreg": LogisticRegression(C=1.0, max_iter=2000, random_state=SEED),
        "tree": DecisionTreeClassifier(max_depth=8, min_samples_leaf=500, random_state=SEED),
        "forest": RandomForestClassifier(n_estimators=100, max_depth=12, min_samples_leaf=100,
                                         max_samples=0.1, n_jobs=-1, random_state=SEED),
        "hgb": HistGradientBoostingClassifier(max_iter=200, learning_rate=0.05, max_leaf_nodes=31,
                                              l2_regularization=1.0, early_stopping=False,
                                              random_state=SEED),
        "mlp": MLPClassifier(hidden_layer_sizes=(32, 16), alpha=1e-4, batch_size=1024,
                             max_iter=30, early_stopping=True, n_iter_no_change=4,
                             random_state=SEED),
    }
    return Pipeline([("scaler", StandardScaler()), ("model", models[name])])


LADDER = ["logreg", "tree", "forest", "hgb", "mlp"]


# ── Baselines (lab step 4) ───────────────────────────────────────────────
class AlwaysUp:
    """Decision: always long. Probabilities: the training class priors (the
    best constant forecast), so log-loss is defined; AUC is 0.5 by design."""

    def fit(self, X, y):
        self.p = np.bincount(y, minlength=3) / len(y)
        return self

    def predict_proba(self, X):
        return np.tile(self.p, (len(X), 1))

    def decide(self, X, P):
        return np.full(len(X), 2)


class Momentum:
    """Decision: long if the past 20-tick mid return is up, short if down.
    Probabilities: the training class frequencies in each of the two buckets."""

    col = FEATURES.index("ret_20")

    def fit(self, X, y):
        up = X[:, self.col] > 0
        self.p_up = (np.bincount(y[up], minlength=3) + 1) / (up.sum() + 3)
        self.p_dn = (np.bincount(y[~up], minlength=3) + 1) / ((~up).sum() + 3)
        return self

    def predict_proba(self, X):
        up = X[:, self.col] > 0
        return np.where(up[:, None], self.p_up, self.p_dn)

    def decide(self, X, P):
        return np.where(X[:, self.col] > 0, 2, 0)


class DoNothing(AlwaysUp):
    def decide(self, X, P):
        return np.full(len(X), 1)


BASELINES = {"always_up": AlwaysUp, "momentum": Momentum, "do_nothing": DoNothing}


def decide(model, X: np.ndarray, P: np.ndarray) -> np.ndarray:
    if hasattr(model, "decide"):
        return model.decide(X, P)
    return CLASSES[P.argmax(1)]


# ── Metrics (the lab's panel) ────────────────────────────────────────────
def evaluate(P: np.ndarray, act: np.ndarray, te: pd.DataFrame) -> dict:
    """Classification metrics next to trading metrics, for one block of rows."""
    y = te["y3"].to_numpy()
    pnl_ret = np.where(act == 2, te["long_net"], np.where(act == 0, te["short_net"], 0.0))
    traded = act != 1
    pnl = pnl_ret * NOTIONAL
    pre, rec, f1, _ = precision_recall_fscore_support(y, act, labels=[0, 2], average="micro",
                                                      zero_division=0)
    per_sess = pd.Series(pnl).groupby(te["session"].to_numpy()).sum()
    n_sess = te["session"].nunique()
    per_sess = per_sess.reindex(sorted(te["session"].unique()), fill_value=0.0)
    sd = per_sess.std(ddof=1)
    cum = np.cumsum(pnl)                                  # rows are in time order
    mdd = float(np.max(np.maximum.accumulate(np.r_[0.0, cum]) - np.r_[0.0, cum]))
    score = P[:, 2] - P[:, 0]
    ic = spearmanr(score, te["fwd_bps"]).statistic if np.ptp(score) > 1e-12 else 0.0
    try:
        auc = roc_auc_score(y, P, multi_class="ovr", labels=CLASSES)
    except ValueError:
        auc = float("nan")
    return {
        "accuracy": accuracy_score(y, act),
        "precision": pre, "recall": rec, "f1": f1,
        "roc_auc": auc,
        "log_loss": log_loss(y, np.clip(P, 1e-15, 1), labels=CLASSES),
        "ic": float(ic),
        "hit_rate": float((pnl_ret[traded] > 0).mean()) if traded.any() else float("nan"),
        "trades": int(traded.sum()),
        "trade_rate": float(traded.mean()),
        "trades_per_session": traded.sum() / n_sess,
        "net_pnl": float(pnl.sum()),
        "pnl_per_session": float(per_sess.mean()),
        "net_bps_per_trade": float(pnl_ret[traded].mean() * 1e4) if traded.any() else 0.0,
        "sharpe_session": float(per_sess.mean() / sd) if sd > 0 else 0.0,
        "sharpe_ann": float(per_sess.mean() / sd * np.sqrt(252)) if sd > 0 else 0.0,
        "turnover_per_session": float(traded.sum() * 2 * NOTIONAL / n_sess),
        "max_drawdown": mdd,
    }


# ── Walk-forward ─────────────────────────────────────────────────────────
def splits(n: int):
    return list(TimeSeriesSplit(n_splits=N_SPLITS, gap=EMBARGO).split(np.arange(n)))


def assert_purged(df: pd.DataFrame, tr: np.ndarray, te: np.ndarray) -> None:
    """No training label may reach the test block. Labels never cross a session
    (add_labels shifts inside a session), so only training rows from the test
    block's first session can overlap it: each of their labels (t .. t+k) must
    end before the first test row's tick."""
    assert tr.max() < te.min(), "a training row comes after a test row"
    first = df.iloc[te[0]]
    trd = df.iloc[tr]
    same = trd[trd["session"] == first["session"]]
    if len(same):
        assert same["label_end"].max() < first["tick"], (
            f"label leak in session {first['session']}: a training label ends at tick "
            f"{same['label_end'].max()}, the test block starts at tick {first['tick']}")


def walk_forward(name: str, df: pd.DataFrame, X: np.ndarray, y: np.ndarray,
                 folds: list, oos: dict | None = None, shuffle_labels: bool = False) -> list[dict]:
    rows = []
    rng = np.random.default_rng(SEED)
    for i, (tr, te) in enumerate(folds):
        assert_purged(df, tr, te)
        model = BASELINES[name]() if name in BASELINES else make_rung(name)
        ytr = rng.permutation(y[tr]) if shuffle_labels else y[tr]
        t0 = time.perf_counter()
        model.fit(X[tr], ytr)
        fit_s = time.perf_counter() - t0
        P = model.predict_proba(X[te])
        act = decide(model, X[te], P)
        m = evaluate(P, act, df.iloc[te])
        m.update(model=name, fold=i + 1, n_train=len(tr), n_test=len(te), fit_s=round(fit_s, 1),
                 test_sessions=f"{df['session'].iloc[te[0]]}-{df['session'].iloc[te[-1]]}")
        rows.append(m)
        if oos is not None:
            oos.setdefault(name, []).append(pd.DataFrame({
                "row": te, "p_short": P[:, 0], "p_flat": P[:, 1], "p_long": P[:, 2], "act": act}))
        print(f"    {name:<10} fold {i + 1}: logloss {m['log_loss']:.4f} auc {m['roc_auc']:.3f} "
              f"trades {m['trades']:6d} net ${m['net_pnl']:>+11,.0f} sharpe {m['sharpe_session']:+.2f} "
              f"({fit_s:.0f}s)", flush=True)
    return rows


def shuffled_kfold(name: str, df: pd.DataFrame, X: np.ndarray, y: np.ndarray) -> list[dict]:
    """The leaky way (lab step 4): shuffled K-fold mixes past and future rows."""
    rows = []
    for i, (tr, te) in enumerate(KFold(N_SPLITS, shuffle=True, random_state=SEED).split(X)):
        model = make_rung(name).fit(X[tr], y[tr])
        order = np.sort(te)                               # keep metrics in time order
        P = model.predict_proba(X[order])
        m = evaluate(P, decide(model, X[order], P), df.iloc[order])
        m.update(model=name, fold=i + 1)
        rows.append(m)
        print(f"    {name:<10} shuffled fold {i + 1}: logloss {m['log_loss']:.4f} auc {m['roc_auc']:.3f} "
              f"net ${m['net_pnl']:>+11,.0f}", flush=True)
    return rows


def leakage_gap(name: str, df: pd.DataFrame, X: np.ndarray, y: np.ndarray, wf: dict) -> dict:
    sk = summarize(shuffled_kfold(name, df, X, y))
    return {k: {"shuffled_kfold": sk[k], "walk_forward": wf[k], "gap": sk[k] - wf[k]}
            for k in ("log_loss", "roc_auc", "accuracy", "ic", "hit_rate", "net_bps_per_trade", "trade_rate")}


def summarize(rows: list[dict]) -> dict:
    df = pd.DataFrame(rows)
    out = {"model": rows[0]["model"]}
    for c in ["accuracy", "precision", "recall", "f1", "roc_auc", "log_loss", "ic", "hit_rate", "trade_rate",
              "trades_per_session", "net_bps_per_trade", "pnl_per_session", "sharpe_session",
              "sharpe_ann", "turnover_per_session", "max_drawdown", "net_pnl"]:
        out[c] = df[c].mean()
        out[c + "_sd"] = df[c].std(ddof=1)
    # Sharpe over ALL test sessions pooled (not the mean of fold Sharpes)
    out["folds_positive"] = int((df["net_pnl"] > 0).sum())
    return out


def pooled_sharpe(name: str, oos: dict, df: pd.DataFrame) -> float:
    o = pd.concat(oos[name])
    te = df.iloc[o["row"].to_numpy()]
    act = o["act"].to_numpy()
    pnl = np.where(act == 2, te["long_net"], np.where(act == 0, te["short_net"], 0.0)) * NOTIONAL
    ps = pd.Series(pnl).groupby(te["session"].to_numpy()).sum()
    ps = ps.reindex(sorted(te["session"].unique()), fill_value=0.0)
    return float(ps.mean() / ps.std(ddof=1)) if ps.std(ddof=1) > 0 else 0.0


def latency_us(model, X: np.ndarray, reps: int = 300) -> tuple[float, float]:
    """predict_proba on one tick's batch (one row per symbol): p50 / p99 in µs."""
    batch = X[: len(UNIVERSE)]
    model.predict_proba(batch)
    ts = []
    for _ in range(reps):
        t0 = time.perf_counter()
        model.predict_proba(batch)
        ts.append(time.perf_counter() - t0)
    return float(np.percentile(ts, 50) * 1e6), float(np.percentile(ts, 99) * 1e6)


# ── Artifact ─────────────────────────────────────────────────────────────
def sha256_file(p: pathlib.Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def git_sha() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def data_fingerprint(df: pd.DataFrame) -> str:
    h = hashlib.sha256()
    h.update(np.ascontiguousarray(df[FEATURES].to_numpy(np.float64)).tobytes())
    h.update(np.ascontiguousarray(df["y3"].to_numpy(np.int64)).tobytes())
    return h.hexdigest()


def sample_rows(df: pd.DataFrame) -> np.ndarray:
    """Fixed rows (every 997th) used to check that a reload/refit predicts identically."""
    return df[FEATURES].to_numpy(np.float64)[::997][:500]


def save_artifact(name: str, pipe: Pipeline, df: pd.DataFrame, summary: dict, folds_rows: list,
                  ladder_log: list, lat: tuple, xstd: dict, n_tried: dict) -> pathlib.Path:
    MODELS.mkdir(exist_ok=True)
    path = MODELS / f"signal_v{VER}.joblib"
    joblib.dump(pipe, path)
    last = df.iloc[-1]
    sample = sample_rows(df)
    probs = pipe.predict_proba(sample)
    np.save(MODELS / f"signal_v{VER}_sample.npy", sample)
    meta = {
        "version": VER,
        "model": name,
        "features": FEATURES,
        "classes": {"0": "short", "1": "flat", "2": "long"},
        "decision": "argmax class; trade long on 2, short on 0, nothing on 1",
        "target": f"long/short pays after spread + 2 x {FEE * 1e4:.0f} bps taker fee over {HORIZON} ticks",
        "horizon_ticks": HORIZON,
        "stride_ticks": STRIDE,
        "fee_per_side": FEE,
        "notional_per_trade": NOTIONAL,
        "universe": UNIVERSE,
        "trained_through": f"session {int(last['session']):04d} tick {int(last['tick'])}",
        "trained_through_session": int(last["session"]),
        "n_train_rows": len(df),
        "metrics": {"walk_forward_summary": summary, "per_fold": folds_rows},
        "ladder": ladder_log,
        "predict_latency_us_p50_p99": list(lat),
        "x_std": xstd,
        "parameter_explosion": n_tried,
        "seed": SEED,
        "git_sha": git_sha(),
        "sklearn_version": sklearn.__version__,
        "feature_code_sha256": sha256_file(FEATURE_CODE),
        "data_sha256": data_fingerprint(df),
        "sample_proba_sha256": hashlib.sha256(np.round(probs, 12).tobytes()).hexdigest(),
        "artifact_sha256": sha256_file(path),
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    with open(MODELS / f"signal_v{VER}.json", "w") as f:
        json.dump(meta, f, indent=2, default=float)
    return path


def load_data(n_sessions: int | None) -> pd.DataFrame:
    CACHE.mkdir(exist_ok=True)
    f = CACHE / f"rows_k{HORIZON}_s{STRIDE}_n{n_sessions or 'all'}.parquet"
    src = sha256_file(FEATURE_CODE)[:12] + sha256_file(ROOT / "homework_8" / "data.py")[:12]
    stamp = f.with_suffix(".src")
    if f.exists() and stamp.exists() and stamp.read_text() == src:
        df = pd.read_parquet(f)                 # same feature + label code: reuse
    else:
        df = build_dataset(n_sessions)
        df.to_parquet(f)
        stamp.write_text(src)
    df["y3"] = make_target(df)
    return df


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sessions", type=int, default=None, help="first N sessions only")
    ap.add_argument("--rungs", default=",".join(LADDER))
    ap.add_argument("--quick", action="store_true", help="skip the leakage/shuffle controls")
    ap.add_argument("--verify", action="store_true", help="refit the saved model, compare")
    ap.add_argument("--gap-only", default=None, metavar="MODELS",
                    help="only (re)measure the leakage gap for these rungs, merged into controls.json")
    args = ap.parse_args()
    RESULTS.mkdir(parents=True, exist_ok=True)
    t_start = time.perf_counter()

    df = load_data(args.sessions)
    X = df[FEATURES].to_numpy(np.float64)
    y = df["y3"].to_numpy()

    if args.verify:
        verify(df, X, y)
        return
    if args.gap_only:
        cpath = RESULTS / "controls.json"
        controls = json.loads(cpath.read_text()) if cpath.exists() else {}
        summ = pd.read_csv(RESULTS / "metrics_summary.csv").set_index("model")
        for name in args.gap_only.split(","):
            controls[f"leakage_gap_{name}"] = leakage_gap(name, df, X, y, summ.loc[name].to_dict())
        cpath.write_text(json.dumps(controls, indent=2, default=float))
        return

    print(f"\n{len(df):,} rows, {df['session'].nunique()} sessions "
          f"({df['session'].min()}..{df['session'].max()}), class rates short/flat/long "
          f"{np.round(np.bincount(y, minlength=3) / len(y), 4).tolist()}")
    xstd = df[FEATURES].std(ddof=0)
    print("\nX.std(0) before training:\n" + xstd.round(4).to_string())
    assert (xstd > 0).all(), "a constant feature"
    (RESULTS / "x_std.txt").write_text(xstd.to_string())

    folds = splits(len(df))
    print(f"\nWalk-forward: TimeSeriesSplit(n_splits={N_SPLITS}, gap={EMBARGO} rows)")
    for i, (tr, te) in enumerate(folds):
        assert_purged(df, tr, te)
        print(f"  fold {i + 1}: train rows {tr[0]}..{tr[-1]} (sessions ..{df['session'].iloc[tr[-1]]}), "
              f"test rows {te[0]}..{te[-1]} (sessions {df['session'].iloc[te[0]]}..{df['session'].iloc[te[-1]]})")

    all_rows, summaries, oos = [], {}, {}
    print("\nBaselines")
    for b in BASELINES:
        r = walk_forward(b, df, X, y, folds, oos)
        all_rows += r
        summaries[b] = summarize(r)

    print("\nModel ladder")
    ladder_log, kept, kept_rows = [], None, None
    lat = {}
    for name in args.rungs.split(","):
        r = walk_forward(name, df, X, y, folds, oos)
        all_rows += r
        summaries[name] = s = summarize(r)
        s["pooled_sharpe"] = pooled_sharpe(name, oos, df)
        lat[name] = latency_us(make_rung(name).fit(X[folds[0][0]][:200_000], y[folds[0][0]][:200_000]), X)
        s["predict_us_p50"], s["predict_us_p99"] = lat[name]
        if kept is None:
            verdict, why = True, "first rung"
        else:
            ll_now = np.array([x["log_loss"] for x in r])
            ll_prev = np.array([x["log_loss"] for x in kept_rows])
            better_folds = int((ll_now < ll_prev).sum())
            ll_ok = ll_now.mean() < ll_prev.mean() and better_folds >= 4
            sh_ok = s["pooled_sharpe"] > summaries[kept]["pooled_sharpe"]
            verdict = ll_ok and sh_ok
            why = (f"log-loss {ll_now.mean():.5f} vs {ll_prev.mean():.5f} (better in {better_folds}/6 folds), "
                   f"Sharpe {s['pooled_sharpe']:+.3f} vs {summaries[kept]['pooled_sharpe']:+.3f}")
        ladder_log.append({"rung": name, "kept": bool(verdict), "vs": kept, "why": why})
        print(f"  -> {name}: {'KEPT' if verdict else 'dropped'} ({why})")
        if verdict:
            kept, kept_rows = name, r

    pd.DataFrame(all_rows).to_csv(RESULTS / "metrics_folds.csv", index=False)
    summ = pd.DataFrame(summaries.values())
    summ.to_csv(RESULTS / "metrics_summary.csv", index=False)
    oos_df = pd.concat([pd.concat(v).assign(model=k) for k, v in oos.items()])
    oos_df = oos_df.merge(df[["session", "tick", "symbol"]], left_on="row", right_index=True)
    oos_df.to_parquet(RESULTS / "oos_predictions.parquet")

    n_tried = {
        "feature_windows": "13 window/span values (1,5,20 | 1,5 | 20 | 14 | 12,26,9 | 20 | 20 | tau 30), "
                           "textbook defaults, 1 value each, none searched",
        "prestudy_on_sessions_0_39": {"direction label": "k in {5,10,20} x 4 thresholds = 12",
                                      "cost-aware label": "k in {10,20,40} x 2 models x 4 thresholds = 24"},
        "walk_forward": f"{len(BASELINES)} baselines + {len(args.rungs.split(','))} rungs, 1 hyperparameter set each, "
                        "decision = argmax (no threshold)",
        "total_configurations_evaluated": 12 + 24 + len(BASELINES) + len(args.rungs.split(",")),
    }

    controls = {}
    if not args.quick:
        print("\nLeakage gap: shuffled 6-fold minus walk-forward (lab step 4)")
        for name in sorted({"logreg", "hgb", kept} & set(summaries)):
            controls[f"leakage_gap_{name}"] = leakage_gap(name, df, X, y, summaries[name])
        print("\nShuffled-label control (labels permuted inside each training fold)")
        r = walk_forward(kept, df, X, y, folds, shuffle_labels=True)
        controls["shuffled_label_control"] = {"model": kept, **summarize(r)}
        with open(RESULTS / "controls.json", "w") as f:
            json.dump(controls, f, indent=2, default=float)

    print(f"\nRefit {kept} on all {len(df):,} rows and save the artifact")
    pipe = make_rung(kept).fit(X, y)
    path = save_artifact(kept, pipe, df, summaries[kept], [x for x in all_rows if x["model"] == kept],
                         ladder_log, lat[kept], xstd.to_dict(), n_tried)
    print(f"  {path}  ({path.stat().st_size / 1e6:.1f} MB)")
    print(f"\nDone in {(time.perf_counter() - t_start) / 60:.1f} min")


def verify(df: pd.DataFrame, X: np.ndarray, y: np.ndarray) -> None:
    """Reproducibility: same data + same seed -> the same model, bit for bit on
    the recorded sample; and the saved file loads and predicts the same."""
    meta = json.loads((MODELS / f"signal_v{VER}.json").read_text())
    path = MODELS / f"signal_v{VER}.joblib"
    checks = {
        "artifact sha256": sha256_file(path) == meta["artifact_sha256"],
        "feature code unchanged": sha256_file(FEATURE_CODE) == meta["feature_code_sha256"],
        "same training data": data_fingerprint(df) == meta["data_sha256"],
    }
    sample = np.load(MODELS / f"signal_v{VER}_sample.npy")
    loaded = joblib.load(path).predict_proba(sample)
    checks["reloaded predictions"] = hashlib.sha256(np.round(loaded, 12).tobytes()).hexdigest() == \
        meta["sample_proba_sha256"]
    t0 = time.perf_counter()
    refit = make_rung(meta["model"]).fit(X, y).predict_proba(sample)
    checks["refit from scratch, same seed"] = hashlib.sha256(np.round(refit, 12).tobytes()).hexdigest() == \
        meta["sample_proba_sha256"]
    checks_s = {k: ("OK" if v else "FAIL") for k, v in checks.items()}
    print(json.dumps(checks_s, indent=2), f"\n(refit {time.perf_counter() - t0:.0f}s, "
          f"max |refit - saved| = {np.abs(refit - loaded).max():.2e})")
    (RESULTS / "verify.json").write_text(json.dumps(checks_s, indent=2))
    if not all(checks.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
