#!/usr/bin/env python
"""
homework_8/leak_demo.py — positive control for the look-ahead audit: what a
FORGOTTEN shift(1) would have been worth.

    PYTHONPATH=engine:. python homework_8/leak_demo.py [--sessions 150]

Same rows, labels, walk-forward and model (logreg) as train.py, twice:
  lag=1  the real features: row t sees snapshots up to t-1
  lag=0  a small leak: row t also sees snapshot t, the book the entry fills on
  lag=-1 a look-ahead: row t sees snapshot t+1, the first tick inside the label
  lag=-10 a gross look-ahead: row t sees snapshot t+k, the end of the label
If a leaky version scores much better, the shift is doing real work, and
tests/test_ml_signal.py::test_every_feature_is_shifted_one_tick is what stops
it from creeping back in.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "engine")]

import numpy as np

from homework_8 import train
from homework_8.data import HORIZON, build_dataset
from team.ml_features import FEATURES


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sessions", type=int, default=150)
    args = ap.parse_args()
    out = {}
    for lag in (1, 0, -1, -HORIZON):
        df = build_dataset(args.sessions, lag=lag, verbose=False)
        df["y3"] = train.make_target(df)
        X, y = df[FEATURES].to_numpy(np.float64), df["y3"].to_numpy()
        print(f"\nlag={lag} ({ {1: 'honest', 0: 'sees the entry book', -1: 'LEAK: sees t+1'}.get(lag, 'LEAK: sees t+k') })")
        rows = train.walk_forward("logreg", df, X, y, train.splits(len(df)))
        s = train.summarize(rows)
        out[f"lag{lag:+d}"] = {k: s[k] for k in ("roc_auc", "log_loss", "hit_rate", "net_bps_per_trade",
                                               "pnl_per_session", "sharpe_session")}
    print(json.dumps(out, indent=2))
    (train.RESULTS / "leak_demo.json").write_text(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
