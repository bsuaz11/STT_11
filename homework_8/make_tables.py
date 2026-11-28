#!/usr/bin/env python
"""
homework_8/make_tables.py — print the HW8.md tables from homework_8/results/,
so every number in the write-up comes from a file a run produced.

    python homework_8/make_tables.py > homework_8/results/tables.md
"""

from __future__ import annotations

import json
import pathlib

import pandas as pd

RES = pathlib.Path(__file__).resolve().parent / "results"
ORDER = ["always_up", "momentum", "do_nothing", "logreg", "tree", "forest", "hgb", "mlp"]


FORMATS = {"p": "{:.3f}", "ll": "{:.4f}", "usd": "${:,.0f}", "x": "{:+.2f}", "n": "{:,.1f}",
           "bps": "{:+.1f}"}


def fmt(v, kind):
    if pd.isna(v):
        return "—"
    if kind == "pct":
        return f"{100 * v:.1f}%"
    return FORMATS[kind].format(v)


def main() -> None:
    s = pd.read_csv(RES / "metrics_summary.csv").set_index("model")
    meta = json.loads((RES.parent.parent / "models" / "signal_v1.json").read_text())
    kept = {r["rung"]: r for r in meta["ladder"]}
    cols = [("accuracy", "p"), ("precision", "p"), ("recall", "p"), ("f1", "p"), ("roc_auc", "p"),
            ("log_loss", "ll"), ("ic", "p"), ("hit_rate", "pct"), ("trades_per_session", "n"),
            ("net_bps_per_trade", "bps"), ("pnl_per_session", "usd"), ("sharpe_session", "x"),
            ("turnover_per_session", "usd"), ("max_drawdown", "usd")]
    print("### Walk-forward metric panel (mean ± sd across the 6 folds)\n")
    print("| model | " + " | ".join(c for c, _ in cols) + " | ladder |")
    print("|---" * (len(cols) + 2) + "|")
    for m in ORDER:
        if m not in s.index:
            continue
        r = s.loc[m]
        cells = []
        for c, k in cols:
            sd = r.get(c + "_sd")
            cell = fmt(r[c], k)
            if c in ("roc_auc", "log_loss", "pnl_per_session", "sharpe_session", "hit_rate") and pd.notna(sd):
                cell += f" ± {fmt(sd, k).lstrip('+')}"
            cells.append(cell)
        lad = ("baseline" if m in ("always_up", "momentum", "do_nothing")
               else ("**kept**" if kept.get(m, {}).get("kept") else "dropped"))
        print(f"| {m} | " + " | ".join(cells) + f" | {lad} |")

    f = pd.read_csv(RES / "metrics_folds.csv")
    dep = meta["model"]
    print(f"\n### Per-fold, deployed model ({dep})\n")
    print("| fold | test sessions | train rows | log-loss | ROC-AUC | IC | hit rate | trades | net P&L | "
          "P&L/session | Sharpe/session | max DD |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for _, r in f[f["model"] == dep].iterrows():
        print(f"| {r['fold']} | {r['test_sessions']} | {r['n_train']:,} | {r['log_loss']:.4f} | "
              f"{r['roc_auc']:.3f} | {r['ic']:.3f} | {100 * r['hit_rate']:.1f}% | {r['trades']:,} | "
              f"${r['net_pnl']:,.0f} | ${r['pnl_per_session']:,.0f} | {r['sharpe_session']:+.2f} | "
              f"${r['max_drawdown']:,.0f} |")

    print("\n### Ladder decisions\n")
    for r in meta["ladder"]:
        print(f"- **{r['rung']}** — {'kept' if r['kept'] else 'dropped'}: {r['why']}")

    c = RES / "controls.json"
    if c.exists():
        ctl = json.loads(c.read_text())
        print("\n### Leakage gap (shuffled 6-fold − walk-forward)\n")
        print("| model | metric | shuffled K-fold | walk-forward | gap |")
        print("|---|---|---|---|---|")
        for k, v in ctl.items():
            if not k.startswith("leakage_gap_"):
                continue
            for metric, d in v.items():
                print(f"| {k[12:]} | {metric} | {d['shuffled_kfold']:.4f} | {d['walk_forward']:.4f} | "
                      f"{d['gap']:+.4f} |")
        sl = ctl.get("shuffled_label_control")
        if sl:
            print(f"\n### Shuffled-label control ({sl['model']})\n")
            print(f"ROC-AUC {sl['roc_auc']:.3f}, log-loss {sl['log_loss']:.4f}, "
                  f"trades/session {sl['trades_per_session']:.2f}, P&L/session ${sl['pnl_per_session']:,.0f}, "
                  f"hit rate {sl['hit_rate']}")

    b = RES / "backtest_oos.json"
    if b.exists():
        bt = json.loads(b.read_text())
        print(f"\n### Week 4 backtester, out-of-sample ({bt['model']})\n")
        print("| fold | sessions | net P&L | P&L/session | Sharpe/session | Sharpe (×√252) | max DD | fees | "
              "entries/session | sessions > 0 |")
        print("|---|---|---|---|---|---|---|---|---|---|")
        for fo, r in list(bt["per_fold"].items()) + [("all", bt["total"])]:
            print(f"| {fo} | {r['sessions']} | ${r['net_pnl']:,.0f} | ${r['pnl_per_session']:,.0f} | "
                  f"{r['sharpe_session']:+.2f} | {r['sharpe_ann']:+.1f} | ${r['max_drawdown']:,.0f} | "
                  f"${r['fees']:,.0f} | {r['entries_per_session']:.1f} | {100 * r['positive_sessions']:.0f}% |")


if __name__ == "__main__":
    main()
