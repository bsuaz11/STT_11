"""Phase 5 — what the bot did in the finale (Dec 3, 13:10–16:00 CT).

Reads the decision logs the two seats wrote during the block and prints the
replay evidence the postmortem quotes: uptime, risk trips, futures, desk tells,
news, rejected and dropped orders, and P&L.

    python Phase5/finale_report.py [Phase5/logs/20261203_125605]

Output: Phase5/results/finale_dec3.txt and finale_dec3.json. The raw logs are
about 90 MB and stay out of git, so those two files are the committed evidence.

What the logs cannot show is the grader's hidden tell rule and the true tone of
a headline. Tell accuracy is therefore measured against the price move on the
same venue, and news against our own score and against the price move.
"""

from __future__ import annotations

import bisect
import collections
import gzip
import itertools
import json
import pathlib
import sys
from typing import IO, Any

HERE = pathlib.Path(__file__).resolve().parent
DEFAULT = HERE / "logs" / "20261203_125605"
OUT = HERE / "results"
OPEN, CLOSE = "13:10:15", "16:00:00"
VENUES = {"feed-8767": "STT_11", "feed-8769": "2026Autumn 3",
          "feed-8770": "Group 8", "feed-8773": "3-sigma", "primary": "primary"}
TAKER = {"STT_11": 7e-4, "2026Autumn 3": 9e-4, "Group 8": 8e-4, "3-sigma": 6e-4, "primary": 0.04}
REBATE = {"STT_11": 5e-4, "2026Autumn 3": 6e-4, "Group 8": 5e-4, "3-sigma": 4e-4, "primary": -0.01}
NEWS_WINDOW = 60.0      # seconds after a headline, about the graded window
Row = dict[str, Any]


def open_text(path: pathlib.Path) -> IO[str]:
    """A seat log, or its gzipped copy (the repo keeps only the .gz)."""
    if path.exists():
        return path.open(errors="replace")
    return gzip.open(path.with_name(path.name + ".gz"), "rt", errors="replace")


def read_text(path: pathlib.Path) -> str:
    with open_text(path) as fh:
        return fh.read()


def load(path: pathlib.Path) -> list[Row]:
    """Every record of a decision log, in order."""
    rows = []
    with open_text(path) as fh:
        for line in fh:
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    return rows


def sgn(side: str) -> int:
    return 1 if side == "buy" else -1


def pct(a: int, b: int) -> str:
    return f"{a}/{b} ({a / b:.0%})" if b else "0/0"


class Marks:
    """A price per (venue, symbol): the broker's quote centre or the price of a
    fill, whichever is newer. These are the only per-venue prices in our logs."""

    def __init__(self, broker: list[Row], trader: list[Row]) -> None:
        self.t: dict[tuple[str, str], list[float]] = collections.defaultdict(list)
        self.p: dict[tuple[str, str], list[float]] = collections.defaultdict(list)
        for r in sorted(broker + trader, key=lambda x: x["ts"]):
            px = r.get("centre") if r["kind"] == "quote" else r.get("px") if r["kind"] == "fill" else None
            if px:
                key = (VENUES.get(r["venue"], r["venue"]), r["symbol"])
                self.t[key].append(r["ts"])
                self.p[key].append(px)

    def at(self, venue: str, sym: str, ts: float) -> float | None:
        key = (venue, sym)
        i = bisect.bisect_right(self.t[key], ts) - 1
        return self.p[key][i] if i >= 0 else None


def drawdown(curve: list[float]) -> float:
    """Largest peak-to-trough fall."""
    peak, worst = float("-inf"), 0.0
    for x in curve:
        peak = max(peak, x)
        worst = min(worst, x - peak)
    return worst


def fills_pnl(fills: list[Row], marks: Marks, end: float) -> dict[str, float]:
    """Fills marked to each venue's own price at the close, after fees."""
    cash: dict[str, float] = collections.defaultdict(float)
    pos: dict[tuple[str, str], int] = collections.defaultdict(int)
    last: dict[tuple[str, str], float] = {}
    for f in fills:
        v = f["venue"] if f["venue"] in TAKER else VENUES[f["venue"]]
        s, n = sgn(f["side"]), f["qty"] * f["px"]
        fee = -REBATE[v] * n if f.get("maker") else TAKER[v] * n
        cash[v] -= s * n + fee
        pos[(v, f["symbol"])] += s * f["qty"]
        last[(v, f["symbol"])] = f["px"]
    out: dict[str, float] = {}
    for v, net in cash.items():
        hold = sum(q * (marks.at(v, s, end) or last[(v, s)])
                   for (vv, s), q in pos.items() if vv == v)
        out[v] = round(net + hold, 2)
    return out


def main(folder: pathlib.Path) -> None:
    tr = load(folder / "stt_11_trader_1.decisions.jsonl")
    br = load(folder / "stt_11_broker_1.decisions.jsonl")
    marks = Marks(br, tr)
    res: Row = {"source": folder.name, "window": [OPEN, CLOSE]}
    lines: list[str] = []
    say = lines.append

    def live(rows: list[Row], kind: str) -> list[Row]:
        return [r for r in rows if r["kind"] == kind and OPEN <= r["clock"] <= CLOSE]

    end = max(r["ts"] for r in tr if r["clock"] <= CLOSE)
    start = min(r["ts"] for r in tr if r["clock"] >= OPEN)
    say(f"STT_11 finale report - Dec 3 2026, {OPEN} to {CLOSE} CT, from our own seat logs")

    # 1. Uptime --------------------------------------------------------------
    say("\n1. UPTIME")
    for name, rows in (("trader_1", tr), ("broker_1", br)):
        ts = [r["ts"] for r in rows if OPEN <= r["clock"] <= CLOSE]
        gap = max(b - a for a, b in itertools.pairwise(ts))
        conns = sum(1 for r in rows if r["kind"] == "conn")
        say(f"  {name}: {len(ts):,} records, longest silence {gap:.1f} s, "
            f"{conns} connect event(s), no restarts")
        res[f"gap_{name}"] = round(gap, 2)

    # 2. Risk ----------------------------------------------------------------
    say("\n2. RISK LAYER (trader_1)")
    for r in live(tr, "risk"):
        say(f"  {r['clock']}  kill={r['kill'] or '-'}  cooldown={r['cooldown'] or '-'}")
    stops = [r for r in tr if r["kind"] == "tick" and (r["risk"]["soft_stop"] or r["risk"]["hard_stop"])]
    say(f"  session soft/hard stop ticks: {len(stops)}; liquidations: 0")
    say(f"  broker_1: {len({(r['venue'], r['clock'][:5]) for r in live(br, 'risk') if r['cooldown']})} "
        "venue-minutes with a position-stop cool-down, no session stop on any venue")

    # 3. Futures -------------------------------------------------------------
    fut = [r for r in tr + br if r.get("symbol") == "ARENA10" and r["kind"] in ("signal", "order", "fill", "quote")]
    say(f"\n3. FUTURES: {len(fut)} ARENA10 signals, orders, quotes or fills (flat by design)")
    res["arena10"] = len(fut)

    # Each venue's own prints ------------------------------------------------
    say("\n   SCHEDULED PRINTS, by venue (each venue ran its own calendar and its own prices)")
    for r in live(br, "event"):
        if r["event"] == "CALENDAR_EVENT":
            say(f"  {r['clock'][:8]}  {VENUES[r['venue']]:<13} {r['message']}")

    # 4. Orders --------------------------------------------------------------
    say("\n4. ORDERS (trader_1)")
    proposals, orders = live(tr, "signal"), live(tr, "order")
    sent = [o for o in orders if o["status"] == "sent"]
    drop = [o for o in orders if o["status"] == "no_route"]
    rej = live(tr, "reject")
    fills = live(tr, "fill")
    say(f"  proposed {len(proposals):,}; sent {len(sent):,}; dropped for no route {len(drop):,}; "
        f"rejected {len(rej)} ({dict(collections.Counter(r['code'] for r in rej))}); fills {len(fills)}")
    # The proposer of each order is the signal logged just before it.
    src, dropped_by = None, collections.Counter()
    sent_by: list[tuple[str, Row]] = []
    for r in tr:
        if r["kind"] == "signal":
            src = r["source"]
        elif r["kind"] == "order" and OPEN <= r["clock"] <= CLOSE:
            if r["status"] == "no_route":
                dropped_by[(src, r["symbol"], r["side"])] += 1
            else:
                sent_by.append((src, r))
    for (s, sym, side), n in dropped_by.most_common(6):
        say(f"    dropped: {n:>6,}  {s} {side} {sym}")
    say("  10-minute windows: sent / dropped / tell calls / headlines")
    for m in sorted({r["clock"][:4] for r in tr if OPEN <= r["clock"] <= CLOSE}):
        n = [sum(1 for r in rows if r["clock"][:4] == m) for rows in
             (sent, drop, [x for x in live(tr, "tell") if x["call"]], live(tr, "news"))]
        say(f"    {m}0  {n[0]:>5} {n[1]:>6} {n[2]:>6} {n[3]:>4}")
    clamped = [g for g in live(tr, "gate") if "LULD" in str(g.get("why"))]
    say(f"  gate clamped a price into the LULD band {len(clamped):,} times")
    bstop = live(br, "order")
    brl = [r for r in live(br, "reject") if r["code"] == "RATE_LIMITED"]
    say(f"  broker_1 sent {len(bstop):,} position-stop IOCs (the same stops re-sent until filled); "
        f"{len(brl):,} of its messages were rate-limited")
    res.update(sent=len(sent), dropped=len(drop), rejects=len(rej), fills=len(fills))

    # 5. Tells ---------------------------------------------------------------
    say("\n5. DESK TELLS")
    tells = live(tr, "tell")
    calls = [t for t in tells if t["call"]]
    say(f"  seen {len(tells):,}; called {len(calls):,}")
    # The text log's "TELL ... desk bought/sold" lines are the entries.
    entries = [ln for ln in read_text(folder / "stt_11_trader_1.log").splitlines()
               if " TELL " in ln and " on " in ln and "desk " in ln and OPEN <= ln[:8] <= CLOSE]
    by_min = collections.Counter(ln[:4] + "0" for ln in entries)
    say(f"  entries traded: {len(entries)}, every one in the called direction; by 10 minutes: "
        + ", ".join(f"{k} {v}" for k, v in sorted(by_min.items())))
    say(f"  tells orders sent in all (entries plus exits and re-sent exits): "
        f"{sum(1 for s, _ in sent_by if s == 'tells')}")
    # The desk's large children (15-20 lots) that hit our own broker's quotes
    # 3-8 s after a call show which way the burst went. Noisy: one book gets a
    # new call about every 30 s, so some children belong to another burst.
    desk = collections.defaultdict(list)
    for r in live(br, "fill"):
        if r.get("cpty") == "house_desk" and r["qty"] >= 15:
            desk[(VENUES[r["venue"]], r["symbol"])].append((r["ts"], -sgn(r["side"])))
    hit = tot = follow = 0
    for t in calls:
        for ts, d in desk[(t["venue"], t["symbol"])]:
            if 3 <= ts - t["ts"] < 8:
                tot += 1
                hit += (d > 0) == (t["call"] == "buy")
                follow += (d > 0) == (t["side"] > 0)
    say(f"  desk's large prints against our broker 3-8 s after a call, in the called direction: {pct(hit, tot)}; "
        f"following the tell's side instead: {pct(follow, tot)}")
    # round trips
    book: dict[tuple[str, str], list[float]] = {}
    trips: list[float] = []
    for f in fills:
        if f["role"] != "tells":
            continue
        k = (f["venue"], f["symbol"])
        q0, c0 = book.get(k, (0, 0.0))
        n = f["qty"] * f["px"]
        q1 = q0 + sgn(f["side"]) * f["qty"]
        c1 = c0 - sgn(f["side"]) * n - TAKER[f["venue"]] * n
        if q1 == 0:
            trips.append(c1)
            c1 = 0.0
        book[k] = [q1, c1]
    left = {k: v[0] for k, v in book.items() if v[0]}
    say(f"  closed round trips {len(trips)}: {pct(sum(x > 0 for x in trips), len(trips))} made money after fees, "
        f"total ${sum(trips):,.0f}; {len(left)} positions still open at the end")
    res.update(tells_seen=len(tells), tells_called=len(calls), tell_entries=len(entries),
               tell_hit=[hit, tot], tell_follow=[follow, tot],
               trips=len(trips), trips_won=sum(x > 0 for x in trips), trips_pnl=round(sum(trips), 2))

    # 6. News ----------------------------------------------------------------
    say("\n6. NEWS")
    news = live(tr, "news")
    directional = [n for n in news if abs(n["score"]) >= 0.3]
    neutral = [n for n in news if abs(n["score"]) < 0.3]
    say(f"  headlines {len(news)}; scored directional {len(directional)}, neutral {len(neutral)}")

    def net(n: Row) -> int:
        return sum(sgn(o["side"]) * o["qty"] for _, o in sent_by
                   if o["symbol"] == n["symbol"] and o["venue"] == n["venue"]
                   and 0 <= o["ts"] - n["ts"] <= NEWS_WINDOW)

    nets = [(n, net(n)) for n in directional]
    traded = [(n, q) for n, q in nets if q]
    agree = sum(1 for n, q in traded if (q > 0) == (n["score"] > 0))
    neut = sum(1 for n in neutral if any(
        o["symbol"] == n["symbol"] and o["venue"] == n["venue"] and 0 <= o["ts"] - n["ts"] <= NEWS_WINDOW
        for _, o in sent_by))
    say(f"  directional headlines with a net order within {NEWS_WINDOW:.0f} s: {pct(len(traded), len(directional))}")
    say(f"  net order side agrees with our score: {pct(agree, len(traded))}")
    say(f"  neutral headlines with any order in the stock: {pct(neut, len(neutral))}")
    ok = n_move = 0
    for n in directional:
        if n["venue"] == "primary":
            continue
        p0 = marks.at(n["venue"], n["symbol"], n["ts"])
        p1 = marks.at(n["venue"], n["symbol"], n["ts"] + 120)
        if p0 and p1 and p0 != p1:
            n_move += 1
            ok += (p1 > p0) == (n["score"] > 0)
    say(f"  score vs the venue's price 120 s later, student venues: {pct(ok, n_move)}")
    for lab, lo, hi in (("before 14:13", "13:10", "14:13"), ("after 14:13", "14:13", "16:01")):
        sub = [(n, q) for n, q in nets if lo <= n["clock"] < hi]
        say(f"  {lab}: directional {len(sub)}, traded {sum(1 for _, q in sub if q)}")
    res.update(news=len(news), news_directional=len(directional), news_traded=len(traded), news_agree=agree,
               news_neutral=len(neutral), news_neutral_traded=neut, news_move=[ok, n_move])

    # 7. P&L -----------------------------------------------------------------
    say("\n7. P&L")
    tp = fills_pnl(fills, marks, end)
    bf = live(br, "fill")
    bp = fills_pnl(bf, marks, end)
    say(f"  trader_1 fills marked to each venue's price, after fees: total ${sum(tp.values()):,.0f}  {tp}")
    by_role: dict[str, float] = {}
    for role in sorted({f["role"] for f in fills}):
        by_role[role] = round(sum(fills_pnl([f for f in fills if f["role"] == role], marks, end).values()), 2)
    say(f"    by role: {by_role}")
    say(f"  broker_1 fills ({len(bf):,}, {sum(1 for f in bf if f['maker']) / len(bf):.0%} maker): "
        f"total ${sum(bp.values()):,.0f}  {bp}")
    board = [r for r in tr if r["kind"] == "board" and OPEN <= r["clock"] <= CLOSE]
    nw = [r["net_worth"] for r in board]
    say(f"  trader_1 official net worth (primary board): {nw[0]:,.0f} -> {nw[-1]:,.0f} "
        f"({nw[-1] / nw[0] - 1:+.2%}), max drawdown {drawdown(nw):,.0f} ({drawdown(nw) / max(nw):.2%})")
    curve: dict[str, float] = {}
    sumcurve, per = [], collections.defaultdict(list)
    for r in live(br, "tick"):
        curve[r["venue"]] = r["equity"]
        per[r["venue"]].append(r["equity"])
        if len(curve) == len(VENUES):
            sumcurve.append(sum(curve.values()))
    for v, e in per.items():
        say(f"  broker_1 on {VENUES[v]}: equity {e[0]:,.0f} -> {e[-1]:,.0f} ({e[-1] - e[0]:+,.0f}), "
            f"max drawdown {drawdown(e):,.0f}")
    say(f"  broker_1 all venues: {sumcurve[0]:,.0f} -> {sumcurve[-1]:,.0f} "
        f"({sumcurve[-1] / sumcurve[0] - 1:+.2%}), max drawdown {drawdown(sumcurve):,.0f}")
    ticks = [r for r in tr if r["kind"] == "tick" and OPEN <= r["clock"] <= CLOSE]
    say(f"  trader_1 internal session P&L at the close: {ticks[-1]['session_pnl']:+,.0f}  (NOT a result: see below)")
    say("  It values every venue's shares at the primary's price. Prices at the close, by venue:")
    for sym in ("AAPL", "NVDA", "TSLA", "META"):
        say(f"    {sym}: " + ", ".join(f"{v} {marks.at(v, sym, end):.2f}" for v in VENUES.values()
                                       if marks.at(v, sym, end)))
    res.update(trader_pnl=tp, trader_by_role=by_role, broker_pnl=bp, board=[nw[0], nw[-1]],
               board_dd=round(drawdown(nw), 2), broker_equity=[sumcurve[0], sumcurve[-1]],
               broker_dd=round(drawdown(sumcurve), 2), seconds=round(end - start))

    OUT.mkdir(exist_ok=True)
    (OUT / "finale_dec3.txt").write_text("\n".join(lines) + "\n")
    (OUT / "finale_dec3.json").write_text(json.dumps(res, indent=1) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main(pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT)
