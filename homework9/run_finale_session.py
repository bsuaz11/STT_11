"""
HW9 Task 4: one integrated offline run of the finale bot, measured risk-adjusted.

    PYTHONPATH=engine:. python homework9/run_finale_session.py

Runs the assignment's session (2,000 ticks, seed 7, AAPL/NVDA/TSLA) with the
finale seat (team.sim_adapter.SimFinaleBot, i.e. team.trader.MyTrader with every
role on) and writes, under artifacts/:

    finale_session.csv          the full trade log          (result.to_csv)
    finale_session_summary.txt  print_summary() + plot_pnl() output
    finale_pnl.png              net worth over the session
    finale_metrics.json         the risk-adjusted table, machine-readable
    finale_metrics.md           the same table, for the write-up

No network. The run is deterministic: the same command gives the same files.
"""

from __future__ import annotations

import contextlib
import io
import json
import logging
import math
import pathlib
import statistics

from arena import as_signal_fn
from exchange.scoring import score_equity
from sim.session import SimSession
from team.sim_adapter import SimFinaleBot

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "artifacts"
TEAM = "my_finale_bot"
N_TICKS, SEED, SYMBOLS = 2000, 7, ["AAPL", "NVDA", "TSLA"]


def run():
    logging.basicConfig(level=logging.WARNING)
    bot = SimFinaleBot()
    result = SimSession().run(n_ticks=N_TICKS, seed=SEED, verbose=False,
                              strategies=[(TEAM, as_signal_fn(bot))], symbols=SYMBOLS)
    return bot, result


def metrics(bot: SimFinaleBot, result) -> dict:
    me = next(t for t in result.traders if t.team_id == TEAM)
    eq = list(me.pnl_curve)
    r = [b / a - 1.0 for a, b in zip(eq, eq[1:])] if len(eq) > 1 else []
    vol = statistics.pstdev(r) if len(r) > 1 else 0.0
    mean = statistics.fmean(r) if r else 0.0
    peak, mdd = -math.inf, 0.0
    for v in eq:
        peak = max(peak, v)
        mdd = max(mdd, (peak - v) / peak if peak > 0 else 0.0)

    # Fees: the sim charges a flat fee_rate per trade, half to each side, and
    # pays no maker rebate. Our half is "taker" when our side was the aggressor.
    taker = maker_paid = notional = 0.0
    fills = 0
    for t in result.exchange.trade_log:
        side = "buy" if t.buyer_id == TEAM else "sell" if t.seller_id == TEAM else None
        if side is None:
            continue
        fills += 1
        notional += t.price * t.quantity
        if t.aggressor == side:
            taker += t.fee / 2
        else:
            maker_paid += t.fee / 2
    start = eq[0] if eq else 0.0
    return {
        "ticks": N_TICKS, "seed": SEED, "symbols": SYMBOLS,
        "start_equity": start, "end_equity": eq[-1] if eq else 0.0,
        "total_return": (eq[-1] / start - 1.0) if start else 0.0,
        "vol_per_tick": vol,
        "sharpe_like": (mean / vol * math.sqrt(len(r))) if vol > 0 else None,
        "max_drawdown": mdd,
        "season_score": score_equity(eq),
        # score_equity assumes one snapshot per SEASON_SNAPSHOT_TICKS (60): the same
        # path sampled at the season's cadence, for comparison.
        "season_score_60tick": score_equity(eq[::60]),
        "turnover": notional / start if start else 0.0,
        "traded_notional": notional, "fills": fills,
        "taker_fees": taker, "maker_fees_paid": maker_paid, "maker_rebate_earned": 0.0,
        "orders_sent": bot.stats["sent"], "orders_blocked_by_gate": bot.stats["blocked"],
        "on_tick_calls": bot.stats["calls"],
        "ml_model_calls": bot.bot.ml.calls if bot.bot.ml else None,
        "ml_decisions": len(bot.bot.ml.timing_us) if bot.bot.ml else None,
        "kill_switch": bot.bot.risk.kill.reasons(),
    }


def table(m: dict) -> str:
    s = m["season_score"]
    sharpe = "n/a (no variance: flat all session)" if m["sharpe_like"] is None else f"{m['sharpe_like']:.3f}"
    rows = [
        ("Total return", f"{m['total_return']:+.4%}  (${m['start_equity']:,.2f} → ${m['end_equity']:,.2f})"),
        ("Volatility of returns (per tick)", f"{m['vol_per_tick']:.6f}"),
        ("Sharpe-like (mean/vol × √n, per session)", sharpe),
        ("Max drawdown", f"{m['max_drawdown']:.4%}"),
        ("Season score (`score_equity`, risk_adjusted)", f"{s['risk_adjusted']:.4f} on the per-tick path; "
         f"{m['season_score_60tick']['risk_adjusted']:.4f} sampled every 60 ticks (the season cadence)"),
        ("Turnover (traded notional / start equity)", f"{m['turnover']:.4f}×  (${m['traded_notional']:,.2f}, {m['fills']} fills)"),
        ("Fees: taker cost", f"${m['taker_fees']:,.2f}"),
        ("Fees: maker rebate earned", f"${m['maker_rebate_earned']:,.2f}  (the sim pays no rebates; maker fees paid ${m['maker_fees_paid']:,.2f})"),
    ]
    out = ["| Metric | Value |", "|---|---|"] + [f"| {a} | {b} |" for a, b in rows]
    out += ["", f"Orders: {m['orders_sent']} sent, {m['orders_blocked_by_gate']} blocked by gate(), "
                f"over {m['on_tick_calls']} on_tick calls. ML model: {m['ml_model_calls']} calls in "
                f"{m['ml_decisions']} decisions. Kill switch: {m['kill_switch'] or 'never tripped'}."]
    return "\n".join(out)


def plot(result, path: pathlib.Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    me = next(t for t in result.traders if t.team_id == TEAM)
    fig, ax = plt.subplots(figsize=(9, 4))
    ax.plot(me.pnl_curve, lw=1.5, label=TEAM)
    ax.set(title=f"Finale bot, offline: net worth over {N_TICKS} ticks (seed {SEED}, {', '.join(SYMBOLS)})",
           xlabel="tick", ylabel="net worth ($)")
    ax.ticklabel_format(useOffset=False, style="plain", axis="y")
    ax.grid(alpha=0.3)
    ax.legend()
    fig.tight_layout()
    fig.savefig(path, dpi=120)
    plt.close(fig)


def main() -> None:
    OUT.mkdir(exist_ok=True)
    bot, result = run()
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        result.print_summary()
        result.to_csv(str(OUT / "finale_session.csv"))
        result.plot_pnl()
    text = buf.getvalue().replace(str(OUT) + "/", "artifacts/")
    (OUT / "finale_session_summary.txt").write_text(text)
    plot(result, OUT / "finale_pnl.png")
    m = metrics(bot, result)
    (OUT / "finale_metrics.json").write_text(json.dumps(m, indent=2) + "\n")
    (OUT / "finale_metrics.md").write_text(table(m) + "\n")
    print(text)
    print(table(m))


if __name__ == "__main__":
    main()
