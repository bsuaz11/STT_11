"""
Phase5/tells_train.py — learn the house desk's tells from the week-9 history.

    python Phase5/tells_train.py [week9/week09_history]      (~15 s)

Writes models/tells_v1.json (the table the trader's `tells` role loads) and
prints the out-of-sample scorecard that Phase5/TELLS.md quotes.

What a tell is, and the label
-----------------------------
The desk's prints come in three sizes. 1–8 lots are tells, a burst of five
equal 15–20 lot children starts exactly 3 ticks after a tell (the large
order being worked), and 9–14 lot prints are the desk working back to flat
afterwards. One desk order can fill against several resting orders, so prints
are first summed per (session, tick, symbol, side), as the bot does live.

Label: the sign of the mark's move from the tell's tick to 7 ticks later.
That is the end of the burst and before the unwind, which the starter warns
pollutes a longer label. (The script also reports agreement with the burst
itself: the side of the first 15–20 lot desk print exactly 3 ticks later.)

The rule
--------
Neither the tell's side nor momentum predicts it (both ~50%, below). What
does is the tell's size together with whether the tell is on the same side as
the desk's PREVIOUS small print in that symbol. The model is a lookup table:

    key (size 1–8, agree ∈ {+1 same as previous, −1 opposite, 0 no previous})
    →   m ∈ {+1, −1, 0}:  predicted direction = m × the tell's side; 0 = no call

fitted by majority vote on the TRAIN sessions only. A cell whose majority is
below MIN_CONFIDENCE, or that has fewer than MIN_SUPPORT tells, gets m = 0:
those are the tells that "mean nothing", and trading them is a coin flip.
Tested on sessions the table never saw (a session-level split, plus a
5-fold split grouped by session).
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import subprocess
import sys
import time

import duckdb
import numpy as np
import pandas as pd

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_HISTORY = ROOT / "week9" / "week09_history"
OUT = ROOT / "models" / "tells_v1.json"

TELL_MAX = 8            # desk prints of at most this many lots (after summing a tick) are tells
HORIZON = 7             # ticks: the label is the mark move tell → tell + HORIZON
BURST_LAG = 3           # the large order starts this many ticks after its tell
BURST_MIN, BURST_MAX = 15, 20
MIN_SUPPORT = 200       # tells a cell needs in the train sessions to get a call
MIN_CONFIDENCE = 0.60   # majority share a cell needs to get a call
TRAIN_SESSIONS = 140    # sessions 0..139 train, 140..199 test
CALENDAR_GUARD = 60     # ticks around a scheduled print excluded from the scorecard


def load(root: pathlib.Path) -> pd.DataFrame:
    """One row per summed small desk print, with its label and features."""
    con = duckdb.connect()
    con.execute(f"CREATE VIEW trades AS SELECT * FROM read_parquet('{root}/trades/*.parquet')")
    con.execute(f"CREATE VIEW books AS SELECT * FROM read_parquet('{root}/books/*/*.parquet', "
                "hive_partitioning = 1)")
    con.execute(f"CREATE VIEW events AS SELECT * FROM read_parquet('{root}/events/*.parquet')")
    desk = con.execute("""
        SELECT session, tick, symbol,
               CASE WHEN buyer_id = 'house_desk' THEN 1 ELSE -1 END AS side,
               sum(quantity) AS q
        FROM trades WHERE buyer_id = 'house_desk' OR seller_id = 'house_desk'
        GROUP BY ALL ORDER BY session, symbol, tick""").fetchdf()
    marks = con.execute("""
        SELECT CAST(session AS INT) AS session, tick, symbol, mark,
               lead(mark, ?) OVER (PARTITION BY session, symbol ORDER BY tick) AS mark_fwd,
               lag(mark, 10) OVER (PARTITION BY session, symbol ORDER BY tick) AS mark_m10
        FROM books""", [HORIZON]).fetchdf()
    cal = con.execute("SELECT session, tick FROM events WHERE event = 'CALENDAR_EVENT'").fetchdf()

    small = desk[desk.q <= TELL_MAX].copy()
    small["pside"] = small.groupby(["session", "symbol"]).side.shift(1)
    small["agree"] = np.where(small.pside.isna(), 0, np.where(small.side == small.pside, 1, -1))
    # The burst: the desk's 15–20 lot print exactly BURST_LAG ticks later.
    burst = desk[(desk.q >= BURST_MIN) & (desk.q <= BURST_MAX)][["session", "tick", "symbol", "side"]]
    burst = burst.rename(columns={"side": "burst"}).assign(tick=lambda d: d.tick - BURST_LAG)
    burst = burst.drop_duplicates(["session", "tick", "symbol"])
    small = small.merge(burst, on=["session", "tick", "symbol"], how="left")
    small = small.merge(marks, on=["session", "tick", "symbol"], how="left")
    small["move"] = np.sign(small.mark_fwd - small.mark)
    small["mom10"] = np.sign(small.mark - small.mark_m10)
    near = np.zeros(len(small), bool)
    for s, t in cal.itertuples(index=False):
        near |= (small.session.values == s) & (np.abs(small.tick.values - t) < CALENDAR_GUARD)
    small["near_print"] = near
    return small


def fit(train: pd.DataFrame) -> dict[tuple[int, int], int]:
    """Majority vote per (size, agree) cell on the label relative to the tell's side."""
    lab = train[train.move != 0]
    rel = lab.move * lab.side                       # +1: the move follows the tell's side
    table = {}
    for (q, agree), r in rel.groupby([lab.q.astype(int), lab.agree.astype(int)]):
        share = (r == 1).mean()
        m = 1 if share >= 0.5 else -1
        conf = max(share, 1 - share)
        table[(int(q), int(agree))] = m if (len(r) >= MIN_SUPPORT and conf >= MIN_CONFIDENCE) else 0
    return table


def predict(table: dict, df: pd.DataFrame) -> np.ndarray:
    m = np.array([table.get((int(q), int(a)), 0) for q, a in zip(df.q, df.agree)])
    return m * df.side.values


def score(pred: np.ndarray, truth: np.ndarray) -> tuple[float, int]:
    ok = (pred != 0) & (truth != 0) & ~np.isnan(truth)
    return (float(np.mean(pred[ok] == truth[ok])) if ok.any() else float("nan")), int(ok.sum())


def main() -> None:
    root = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_HISTORY
    t0 = time.perf_counter()
    df = load(root)
    df = df[df.mark_fwd.notna()].reset_index(drop=True)
    sess = df.session.astype(int)
    tr, te = df[sess < TRAIN_SESSIONS], df[sess >= TRAIN_SESSIONS]
    table = fit(tr)
    clean = te[~te.near_print]
    pred = predict(table, clean)
    acc, n = score(pred, clean.move.values)
    acc_burst, n_burst = score(pred, clean.burst.fillna(0).values)
    calls = pred != 0
    per_sess = (pd.DataFrame({"s": clean.session, "ok": pred == clean.move, "use": calls & (clean.move != 0)})
                .query("use").groupby("s").ok.mean())
    side_acc, _ = score(clean.side.values, clean.move.values)
    mom_acc, _ = score(clean.mom10.fillna(0).values, clean.move.values)
    skipped = clean[~calls]
    skip_follow, _ = score(skipped.side.values, skipped.move.values)
    # 5-fold, grouped by session
    folds = []
    for k in range(5):
        hold = (sess % 5) == k
        tb = fit(df[~hold])
        folds.append(score(predict(tb, df[hold & ~df.near_print]), df[hold & ~df.near_print].move.values)[0])

    print(f"history {root}  ({time.perf_counter() - t0:.1f} s)")
    print(f"tells (summed small desk prints): {len(df):,}   train sessions 0–{TRAIN_SESSIONS - 1}, "
          f"test {TRAIN_SESSIONS}–{sess.max()}")
    print("\nlearned table  m (direction = m × tell side; 0 = no call)")
    print("  size   agree=+1  agree=−1  first")
    for q in range(1, TELL_MAX + 1):
        print(f"  {q:>4}   {table.get((q, 1), 0):>+8}  {table.get((q, -1), 0):>+8}  {table.get((q, 0), 0):>+5}")
    print("\nOUT-OF-SAMPLE (test sessions, ±60 ticks around scheduled prints excluded)")
    print(f"  model, vs the {HORIZON}-tick mark move:   {acc:.1%}  on {n:,} calls "
          f"({calls.mean():.0%} of tells get a call)")
    print(f"  model, vs the desk's burst at t+{BURST_LAG}:     {acc_burst:.1%}  on {n_burst:,}")
    print(f"  per test session:  min {per_sess.min():.1%}  5th pct {per_sess.quantile(.05):.1%}  "
          f"median {per_sess.median():.1%}  ({len(per_sess)} sessions)")
    print(f"  5-fold by session: {', '.join(f'{a:.1%}' for a in folds)}")
    print(f"  baseline follow the tell's side: {side_acc:.1%}")
    print(f"  baseline 10-tick momentum:       {mom_acc:.1%}")
    print(f"  the no-call tells, follow side:  {skip_follow:.1%}  (n={len(skipped):,}: they mean nothing)")

    try:
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                             capture_output=True, text=True, check=False).stdout.strip()
    except OSError:
        sha = ""
    artifact = {
        "version": 1,
        "rule": "direction = m[size][agree] * tell_side; agree = +1 same side as the desk's "
                "previous small print in the symbol on this venue, -1 opposite, 0 none seen",
        "tell_max": TELL_MAX, "horizon_ticks": HORIZON, "burst_lag_ticks": BURST_LAG,
        "table": {f"{q}|{a}": m for (q, a), m in sorted(table.items())},
        "oos": {"accuracy_mark": round(acc, 4), "n": n, "accuracy_burst": round(acc_burst, 4),
                "per_session_min": round(float(per_sess.min()), 4), "folds": [round(f, 4) for f in folds],
                "baseline_side": round(side_acc, 4), "baseline_momentum": round(mom_acc, 4)},
        "train_sessions": f"0-{TRAIN_SESSIONS - 1}",
        "history_sha256": hashlib.sha256(
            "".join(sorted(p.name + str(p.stat().st_size) for p in root.rglob("*.parquet"))).encode()
        ).hexdigest()[:16],
        "git_sha": sha,
    }
    OUT.write_text(json.dumps(artifact, indent=2) + "\n")
    print(f"\nwrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
