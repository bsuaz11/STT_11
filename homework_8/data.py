"""
homework_8/data.py — load the week-8 history and build the labelled rows.

The history (week8/, gitignored, ~430 MB) holds 750 distinct simulated sessions
in three downloaded parts; week08_history-2 is a second copy of part 4, so it
is skipped. Sessions are numbered in the order they were generated and are
used as the time axis: walk-forward trains on lower session numbers and tests
on higher ones.

Universe: the ten equities that trade from the opening cross of EVERY session
(fixed before looking at any outcome). ARENA10 (a future, locked in week 8)
and LUNA (an IPO that only lists mid-session) are not in it. No session is
dropped for how it turned out: halts, gaps and crashes all stay in.
"""

from __future__ import annotations

import pathlib

import duckdb
import numpy as np
import pandas as pd

from team.ml_features import FEATURES, build_offline

ROOT = pathlib.Path(__file__).resolve().parent.parent
PARTS = ["week08_history", "week08_history-3", "week08_history-4"]   # -2 duplicates -4
UNIVERSE = ["AAPL", "AMD", "AMZN", "GOOGL", "INTC", "META", "MSFT", "NFLX", "NVDA", "TSLA"]

# Label and decision
HORIZON = 10          # k: ticks a position is held
STRIDE = 5            # one training row every STRIDE ticks per symbol
FEE = 0.0010          # taker fee per side (cheapest student venues: 7-11 bps)
WARMUP = 30           # first tick with a row (SD20/ret_20 need 21 books)


def history_root() -> pathlib.Path:
    return ROOT / "week8"


def list_sessions(root: pathlib.Path | None = None) -> list[tuple[str, pathlib.Path]]:
    """(session id, part dir) for every distinct session, in session order."""
    root = root or history_root()
    seen: dict[str, pathlib.Path] = {}
    for part in PARTS:
        for d in sorted((root / part / "books").glob("session=*")):
            seen.setdefault(d.name.split("=")[1], root / part)
    return sorted(seen.items())


def load_books(sessions: list[tuple[str, pathlib.Path]]) -> pd.DataFrame:
    con = duckdb.connect()
    files = [str(part / "books" / f"session={s}" / "part.parquet") for s, part in sessions]
    syms = ",".join(f"'{s}'" for s in UNIVERSE)
    df = con.execute(f"""
        SELECT CAST(regexp_extract(filename, 'session=(\\d+)', 1) AS INTEGER) AS session,
               tick, symbol, mark, bid1, ask1, bid_qty1, ask_qty1
        FROM read_parquet({files!r}, filename = true)
        WHERE symbol IN ({syms})
    """).df()
    df["symbol"] = df["symbol"].astype(str)
    return df


def load_events(sessions: list[tuple[str, pathlib.Path]]) -> pd.DataFrame:
    con = duckdb.connect()
    files = [str(part / "events" / f"session_{s}.parquet") for s, part in sessions]
    ev = con.execute(f"""
        SELECT CAST(session AS INTEGER) AS session, tick, symbol, pct, market_wide
        FROM read_parquet({files!r}) WHERE event = 'CALENDAR_EVENT'
    """).df()
    ev["market_wide"] = ev["market_wide"].fillna(False).astype(bool)
    return ev


def add_labels(df: pd.DataFrame, k: int = HORIZON, fee: float = FEE) -> pd.DataFrame:
    """Forward columns for the row at tick t (entry on book t, exit on book t+k):

    y         1 if mid[t+k] > mid[t] else 0       (the classification target)
    fwd_bps   log(mid[t+k] / mid[t]) in bps
    long_net  buy at ask[t], sell at bid[t+k], minus a taker fee each way
    short_net sell at bid[t], buy back at ask[t+k], minus a taker fee each way
    label_end t + k (the last tick the label looks at: used by the purge)

    Only real books count: a label is NaN if either end had an empty book.
    Shifts stay inside a (session, symbol) group, so no label crosses sessions.
    """
    key = [df["session"], df["symbol"]]
    mid_k = df["mid_raw"].groupby(key).shift(-k)
    bid_k = df["bid1"].where(df["mid_raw"].notna()).groupby(key).shift(-k)
    ask_k = df["ask1"].where(df["mid_raw"].notna()).groupby(key).shift(-k)
    df["fwd_bps"] = np.log(mid_k / df["mid_raw"]) * 1e4
    df["y"] = (df["fwd_bps"] > 0).astype(float).where(df["fwd_bps"].notna())
    df["long_net"] = bid_k / df["ask1"] - 1 - 2 * fee
    df["short_net"] = df["bid1"] / ask_k - 1 - 2 * fee
    df["label_end"] = df["tick"] + k
    return df


def build_dataset(n_sessions: int | None = None, k: int = HORIZON, stride: int = STRIDE,
                  fee: float = FEE, verbose: bool = True, lag: int = 1) -> pd.DataFrame:
    """Labelled rows, sorted in time order (session, tick, symbol)."""
    sessions = list_sessions()
    if n_sessions:
        sessions = sessions[:n_sessions]
    rows = []
    chunk = 50
    for i in range(0, len(sessions), chunk):
        part = sessions[i:i + chunk]
        books, events = load_books(part), load_events(part)
        df = add_labels(build_offline(books, events, lag=lag), k=k, fee=fee)
        keep = (df["tick"] >= WARMUP) & (df["tick"] % stride == 0)
        df = df[keep & df["y"].notna()].dropna(subset=FEATURES + ["long_net", "short_net"])
        rows.append(df[["session", "tick", "symbol", *FEATURES, "y", "fwd_bps",
                        "long_net", "short_net", "label_end"]])
        if verbose:
            print(f"  features: sessions {part[0][0]}..{part[-1][0]} -> {sum(map(len, rows)):,} rows",
                  flush=True)
    out = pd.concat(rows, ignore_index=True)
    return out.sort_values(["session", "tick", "symbol"], kind="mergesort").reset_index(drop=True)
