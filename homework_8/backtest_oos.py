#!/usr/bin/env python
"""
homework_8/backtest_oos.py — run the OUT-OF-SAMPLE walk-forward decisions
through the Week 4 event-driven backtester (homework4/backtest_parquet.py),
with fees, and draw the equity curve.

    PYTHONPATH=engine:. python homework_8/backtest_oos.py [--model logreg]

Each test session of each fold becomes a Week 4 `Tape` built from the week-8
books (5 levels). The strategy only reads the decision the fold's model made
for row t+1, which used snapshots up to t: the same information the strategy
has at backtester tick t. Orders go out with latency=1, so they fill on book
t+1 at whatever depth they sweep (mode="sweep"), paying the taker fee. The
position is closed with an IOC sent at entry + k - 1 (fills on book entry + k).
One position per symbol at a time; signals while holding are skipped.

Differences from the vectorised panel in train.py, on purpose: real depth
(a $10k order can walk past the touch), one position per symbol (the panel
counts overlapping rows as separate $10k trades), and exits that wait for a
fresh book during a halt.
"""

from __future__ import annotations

import argparse
import json
import math
import pathlib
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "engine"), str(ROOT / "homework4")]

import backtest_parquet as bp
import duckdb
import numpy as np
import pandas as pd

from homework_8.data import FEE, HORIZON, UNIVERSE, list_sessions

RESULTS = ROOT / "homework_8" / "results"
NOTIONAL = 10_000.0
CASH = 100_000.0
LIMIT_SLIP = 0.003          # IOC limit this far through the touch


def load_tape(session: int, part: pathlib.Path) -> bp.Tape:
    """One week-8 session as a Week 4 Tape (only ticks with a two-sided book)."""
    lv = ", ".join(f"bid{i}, bid_qty{i}, ask{i}, ask_qty{i}" for i in range(1, 6))
    syms = ",".join(f"'{s}'" for s in UNIVERSE)
    df = duckdb.connect().execute(f"""
        SELECT tick, symbol, {lv} FROM read_parquet('{part}/books/session={session:04d}/part.parquet')
        WHERE symbol IN ({syms}) AND bid1 > 0 AND ask1 > 0 ORDER BY tick, symbol
    """).df()
    books_at: dict[int, list] = defaultdict(list)
    for r in df.itertuples(index=False):
        bids = [(getattr(r, f"bid{i}"), getattr(r, f"bid_qty{i}")) for i in range(1, 6)]
        asks = [(getattr(r, f"ask{i}"), getattr(r, f"ask_qty{i}")) for i in range(1, 6)]
        bids = [(p, q) for p, q in bids if p is not None and not math.isnan(p) and q and q > 0]
        asks = [(p, q) for p, q in asks if p is not None and not math.isnan(p) and q and q > 0]
        books_at[int(r.tick)].append((r.symbol, bp.Book(int(r.tick), (bids[0][0] + asks[0][0]) / 2,
                                                         bids, asks)))
    ticks = list(range(min(books_at), max(books_at) + 1))
    return bp.Tape(ticks, books_at, {}, {})


class OOSModel(bp.Strategy):
    """Trade the walk-forward decisions. decisions[(tick, symbol)] = 0 short / 2 long."""

    name = "ml_oos"

    def __init__(self, decisions: dict[tuple[int, str], int], k: int = HORIZON) -> None:
        self.decisions, self.k = decisions, k
        self.open: dict[str, int] = {}          # symbol -> tick the entry fills (row tick)
        self.entries = 0

    def on_tick(self, now, market, pf):
        out = []
        for s in UNIVERSE:
            b = market.book(s)
            if b is None or b.t != now:          # no fresh book (halt): wait
                continue
            pos = pf.positions[s]
            if s in self.open:
                if pf.inflight[s]:
                    continue
                if pos == 0 and now >= self.open[s]:         # entry never filled
                    del self.open[s]
                elif now >= self.open[s] + self.k - 1:       # exit fills on book entry + k
                    if pos > 0 and b.best_bid:
                        out.append(bp.Signal(symbol=s, side="sell", quantity=pos,
                                             price=round(b.best_bid * (1 - LIMIT_SLIP), 2)))
                    elif pos < 0 and b.best_ask:
                        out.append(bp.Signal(symbol=s, side="buy", quantity=-pos,
                                             price=round(b.best_ask * (1 + LIMIT_SLIP), 2)))
                    elif pos == 0:
                        del self.open[s]
                continue
            act = self.decisions.get((now + 1, s))           # decided from snapshots <= now
            if act not in (0, 2) or pos != 0 or not (b.best_bid and b.best_ask):
                continue
            px = b.best_ask if act == 2 else b.best_bid
            qty = max(1, int(NOTIONAL / px))
            side = "buy" if act == 2 else "sell"
            lim = round(px * (1 + LIMIT_SLIP), 2) if act == 2 else round(px * (1 - LIMIT_SLIP), 2)
            out.append(bp.Signal(symbol=s, side=side, quantity=qty, price=lim))
            self.open[s] = now + 1
            self.entries += 1
        return out


def run_session(job: tuple[int, str, dict, int]) -> dict:
    session, part, decisions, latency = job
    tape = load_tape(session, pathlib.Path(part))
    strat = OOSModel(decisions)
    res = bp.run(strat, tape, fee=FEE, latency=latency, mode="sweep", long_only=False, cap=1000,
                 cash=CASH, seed_shares=0, split=10**9)
    eq = np.asarray(res.equity)
    return {"session": session, "pnl": res.pnl, "fees": res.fees, "fills": res.fills,
            "entries": strat.entries, "max_dd": res.max_dd, "digest": res.digest,
            "equity": (eq[::10] - eq[0]).tolist()}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=None, help="default: the deployed model in models/signal_v1.json")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--latency", type=int, default=1,
                    help="ticks from decision to fill; 2 = a stress test (one tick slower than trained)")
    args = ap.parse_args()
    meta = json.loads((ROOT / "models" / "signal_v1.json").read_text())
    model = args.model or meta["model"]
    oos = pd.read_parquet(RESULTS / "oos_predictions.parquet")
    folds = pd.read_csv(RESULTS / "metrics_folds.csv")
    oos = oos[oos["model"] == model]
    parts = dict(list_sessions())
    jobs = []
    for sess, g in oos.groupby("session"):
        dec = {(int(t), s): int(a) for t, s, a in zip(g["tick"], g["symbol"], g["act"]) if a != 1}
        jobs.append((int(sess), str(parts[f"{int(sess):04d}"]), dec, args.latency))
    print(f"{model}: {len(jobs)} out-of-sample sessions through the Week 4 backtester "
          f"(fee {FEE * 1e4:.0f} bps a side, latency {args.latency} tick, sweep fills)")
    with ProcessPoolExecutor(args.workers) as pool:
        rows = list(pool.map(run_session, jobs, chunksize=4))
    rows.sort(key=lambda r: r["session"])
    res = pd.DataFrame([{k: v for k, v in r.items() if k != "equity"} for r in rows])

    # fold of each session (from the walk-forward's test ranges)
    fr = folds[folds["model"] == model][["fold", "test_sessions"]]
    bounds = [(int(f), *map(int, ts.split("-"))) for f, ts in zip(fr["fold"], fr["test_sessions"])]
    res["fold"] = [next((f for f, a, b in bounds if a <= s <= b), 0) for s in res["session"]]

    eq_by_session = {r["session"]: np.asarray(r["equity"]) for r in rows}

    def stats(df: pd.DataFrame) -> dict:
        p = df["pnl"]
        # max drawdown on the INTRA-session equity curve (every 10 ticks), strung
        # together in session order: session totals alone would hide it
        base, curve = 0.0, []
        for sess, pnl in zip(df["session"], p):
            curve.append(base + eq_by_session[sess])
            base += pnl
        cum = np.concatenate(curve) if curve else np.zeros(1)
        mdd = float(np.max(np.maximum.accumulate(np.r_[0, cum]) - np.r_[0, cum]))
        return {"sessions": len(df), "net_pnl": float(p.sum()), "pnl_per_session": float(p.mean()),
                "sd_per_session": float(p.std(ddof=1)),
                "sharpe_session": float(p.mean() / p.std(ddof=1)) if p.std(ddof=1) > 0 else 0.0,
                "sharpe_ann": float(p.mean() / p.std(ddof=1) * np.sqrt(252)) if p.std(ddof=1) > 0 else 0.0,
                "max_drawdown": mdd, "fees": float(df["fees"].sum()),
                "entries_per_session": float(df["entries"].mean()),
                "fills": int(df["fills"].sum()), "positive_sessions": float((p > 0).mean()),
                "worst_session": float(p.min()), "worst_intra_session_dd": float(df["max_dd"].max())}

    per_fold = {int(f): stats(g) for f, g in res.groupby("fold")}
    total = stats(res)
    out = {"model": model, "fee_per_side": FEE, "notional": NOTIONAL, "latency": args.latency,
           "total": total, "per_fold": per_fold}
    tag = "" if args.latency == 1 else f"_latency{args.latency}"
    (RESULTS / f"backtest_oos{tag}.json").write_text(json.dumps(out, indent=2))
    res.to_csv(RESULTS / f"backtest_oos_sessions{tag}.csv", index=False)
    print(json.dumps(total, indent=2))
    for f, s in per_fold.items():
        print(f"  fold {f}: {s['sessions']} sessions, net ${s['net_pnl']:+,.0f}, "
              f"${s['pnl_per_session']:+,.0f}/session, Sharpe {s['sharpe_session']:+.2f}, "
              f"max DD ${s['max_drawdown']:,.0f}")
    if args.latency == 1:
        plot(rows, res, model, bounds)


def plot(rows: list[dict], res: pd.DataFrame, model: str, bounds: list) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    # intra-session equity strung together in session order
    curve, x, base = [], [], 0.0
    for i, r in enumerate(rows):
        e = np.asarray(r["equity"])
        curve.append(base + e)
        x.append(i + np.linspace(0, 1, len(e), endpoint=False))
        base += r["pnl"]
    curve, x = np.concatenate(curve), np.concatenate(x)
    peak = np.maximum.accumulate(curve)
    fig, (a1, a2) = plt.subplots(2, 1, figsize=(10, 6), sharex=True,
                                 gridspec_kw={"height_ratios": [3, 1]})
    a1.plot(x, curve, color="#2a6fdb", lw=1.2, label=f"{model}, out of sample, net of fees")
    a1.axhline(0, color="#888", lw=0.6)
    sess = res["session"].to_numpy()
    for f, a, _ in bounds[1:]:
        i = int(np.searchsorted(sess, a))
        a1.axvline(i, color="#bbb", lw=0.6, ls="--")
        a2.axvline(i, color="#bbb", lw=0.6, ls="--")
    for f, a, b in bounds:
        i = (np.searchsorted(sess, a) + np.searchsorted(sess, b)) / 2
        a1.text(i, a1.get_ylim()[1] * 0.97 if a1.get_ylim()[1] > 0 else 0, f"fold {f}",
                ha="center", va="top", fontsize=8, color="#666")
    a1.set_ylabel("cumulative P&L ($)")
    a1.set_title(f"Week 4 backtester: walk-forward OOS decisions, $10k/trade, "
                 f"{FEE * 1e4:.0f} bps taker fee, 1-tick latency")
    a1.legend(loc="lower right", frameon=False)
    a2.fill_between(x, curve - peak, 0, color="#d9534f", alpha=0.5, lw=0)
    a2.set_ylabel("drawdown ($)")
    a2.set_xlabel("out-of-sample session (time order)")
    fig.tight_layout()
    fig.savefig(RESULTS / "equity_curve.png", dpi=140)
    print(f"  {RESULTS / 'equity_curve.png'}")


if __name__ == "__main__":
    main()
