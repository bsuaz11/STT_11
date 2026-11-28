"""
team/ml_features.py — the Week 8 ML signal's features, defined ONCE for
training and for the live bot.

Two implementations of the same 15 features:

  build_offline(df)   pandas, vectorised over every (session, symbol) series.
                      Used by homework_8/train.py. Every feature is a raw
                      series computed from snapshot t and then .shift(1), so
                      the row for tick t only sees snapshots 0..t-1.
  OnlineFeatures      O(1) per tick per symbol (fixed-size state: a few EMAs,
                      two ring buffers, running sums). Used by team/ml_signal.py
                      inside the trader. After update(t) its vector() is the
                      feature row for tick t+1, the same shift(1).

tests/test_ml_signal.py checks that the two agree to 1e-6 on a recorded
session (lab step 8) and that no feature changes when the future is cut off.

Row timing (one tick of latency, as in the Week 4 backtester):
    snapshot t-1 arrives -> features -> predict -> IOC -> fills on book t
    label: sign of log(mid[t+k] / mid[t]), the move of a position entered at t

| feature      | raw series at snapshot t                         | shift |
|--------------|--------------------------------------------------|-------|
| ret_1        | log(mid_t / mid_{t-1})                  (bps)    | 1     |
| ret_5        | log(mid_t / mid_{t-5})                  (bps)    | 1     |
| ret_20       | log(mid_t / mid_{t-20})                 (bps)    | 1     |
| mark_ret_1   | log(mark_t / mark_{t-1})                (bps)    | 1     |
| mark_ret_5   | log(mark_t / mark_{t-5})                (bps)    | 1     |
| mark_gap     | log(mark_t / mid_t)                     (bps)    | 1     |
| ema_gap      | log(mid_t / EMA20(mid)_t)               (bps)    | 1     |
| rsi_14       | (Wilder RSI14(mid)_t - 50) / 50                  | 1     |
| macd_hist    | (EMA12 - EMA26 - EMA9 of that)_t / mid_t (bps)   | 1     |
| boll_z       | (mid_t - SMA20_t) / SD20_t                       | 1     |
| rvol_20      | sqrt(EWMA20 of ret_1^2)_t               (bps)    | 1     |
| spread_bps   | (ask1_t - bid1_t) / mid_t               (bps)    | 1     |
| imb_1        | (bidq1_t - askq1_t) / (bidq1_t + askq1_t)        | 1     |
| news         | sum over prints at t_e <= t of pct*exp(-(t-t_e)/30) (bps) | 1 |
| tod          | t / 2400 (ticks since the opening cross)         | 1     |

`mid` is (bid1 + ask1) / 2 carried forward from the LAST valid book while a
book is empty (a halt): past data only, never back-filled. `mark` is the
venue's reference price (BookSnapshot.ref_price), carried forward the same
way. `news` uses CALENDAR_EVENT prints (pct is in the event message the bot
receives at t_e): a print for this symbol, or a market-wide one.
"""

from __future__ import annotations

import math
from collections import deque

import numpy as np
import pandas as pd

FEATURES = [
    "ret_1", "ret_5", "ret_20", "mark_ret_1", "mark_ret_5", "mark_gap",
    "ema_gap", "rsi_14", "macd_hist", "boll_z", "rvol_20", "spread_bps",
    "imb_1", "news", "tod",
]

# Windows. Fixed a priori from textbook defaults; none of them was searched.
EMA_GAP_SPAN = 20
RSI_N = 14
MACD_FAST, MACD_SLOW, MACD_SIGNAL = 12, 26, 9
BOLL_N = 20
RVOL_SPAN = 20
NEWS_TAU = 30.0          # ticks
SESSION_TICKS = 2400
BPS = 1e4
FLAT_SD = 1e-6           # SD20 below this fraction of the price: z := 0


def _alpha_span(span: int) -> float:
    return 2.0 / (span + 1.0)


def _rsi_c(avg_gain: np.ndarray | float, avg_loss: np.ndarray | float):
    """Centred RSI in [-1, 1] from Wilder averages: (g - l) / (g + l), which
    equals (RSI - 50) / 50; 0 when both are zero (a flat start)."""
    g, l = np.asarray(avg_gain, float), np.asarray(avg_loss, float)
    tot = g + l
    with np.errstate(invalid="ignore", divide="ignore"):
        out = np.where(tot > 0, (g - l) / np.where(tot > 0, tot, 1.0), 0.0)
    return np.where(np.isnan(g) | np.isnan(l), np.nan, out)


# ── Offline (training) ───────────────────────────────────────────────────
def build_offline(books: pd.DataFrame, events: pd.DataFrame | None = None, lag: int = 1) -> pd.DataFrame:
    """Feature rows for every (session, symbol, tick) in `books`.

    books:  session, symbol, tick, mark, bid1, ask1, bid_qty1, ask_qty1, one
            row per tick per symbol, every tick present.
    events: session, tick, symbol, pct, market_wide (CALENDAR_EVENT rows).

    Returns `books` sorted by (session, symbol, tick) with the FEATURES columns
    plus `mid_raw` (NaN where the book was empty: labels use only real books).

    lag is 1 everywhere except homework_8/leak_demo.py, which sets lag=0 (row t
    sees snapshot t, the entry book) and lag=-1 (row t sees snapshot t+1, a
    true look-ahead) to measure what a forgotten or wrong shift is worth.
    """
    df = books.sort_values(["session", "symbol", "tick"], kind="mergesort").reset_index(drop=True)
    key = [df["session"], df["symbol"]]
    valid = df["bid1"].notna() & df["ask1"].notna() & (df["bid1"] > 0) & (df["ask1"] > 0)
    df["mid_raw"] = ((df["bid1"] + df["ask1"]) / 2).where(valid)
    # Carry the last REAL book forward through gaps. ffill, never bfill.
    mid = df["mid_raw"].groupby(key).ffill()
    mark = df["mark"].where(df["mark"] > 0).groupby(key).ffill()
    spread = ((df["ask1"] - df["bid1"]) / df["mid_raw"] * BPS).groupby(key).ffill()
    imb = ((df["bid_qty1"] - df["ask_qty1"]) / (df["bid_qty1"] + df["ask_qty1"])).where(valid)
    imb = imb.groupby(key).ffill()
    lmid, lmark = np.log(mid), np.log(mark)
    g_lmid, g_lmark, g_mid = lmid.groupby(key), lmark.groupby(key), mid.groupby(key)

    raw = pd.DataFrame(index=df.index)
    raw["ret_1"] = g_lmid.diff(1) * BPS
    raw["ret_5"] = g_lmid.diff(5) * BPS
    raw["ret_20"] = g_lmid.diff(20) * BPS
    raw["mark_ret_1"] = g_lmark.diff(1) * BPS
    raw["mark_ret_5"] = g_lmark.diff(5) * BPS
    raw["mark_gap"] = (lmark - lmid) * BPS

    def ewm(s: pd.Series, alpha: float) -> pd.Series:
        return s.groupby(key).transform(lambda x: x.ewm(alpha=alpha, adjust=False).mean())

    ema20 = ewm(mid, _alpha_span(EMA_GAP_SPAN))
    raw["ema_gap"] = (lmid - np.log(ema20)) * BPS
    d = g_mid.diff(1)
    gain, loss = d.clip(lower=0), (-d).clip(lower=0)
    raw["rsi_14"] = _rsi_c(ewm(gain, 1.0 / RSI_N), ewm(loss, 1.0 / RSI_N))
    macd = ewm(mid, _alpha_span(MACD_FAST)) - ewm(mid, _alpha_span(MACD_SLOW))
    raw["macd_hist"] = (macd - ewm(macd, _alpha_span(MACD_SIGNAL))) / mid * BPS
    sma = g_mid.transform(lambda x: x.rolling(BOLL_N).mean())
    sd = g_mid.transform(lambda x: x.rolling(BOLL_N).std(ddof=1))
    z = (mid - sma) / sd
    raw["boll_z"] = z.where(sd > FLAT_SD * mid, 0.0).where(sd.notna())
    raw["rvol_20"] = np.sqrt(ewm(raw["ret_1"] ** 2, _alpha_span(RVOL_SPAN)))
    raw["spread_bps"] = spread
    raw["imb_1"] = imb
    raw["news"] = _news_offline(df, events)
    raw["tod"] = df["tick"] / SESSION_TICKS

    # THE shift: the row for tick t sees snapshots up to t-1 only.
    for f in FEATURES:
        df[f] = raw[f].groupby(key).shift(lag) if lag else raw[f]
    return df


def _news_offline(df: pd.DataFrame, events: pd.DataFrame | None) -> pd.Series:
    """news_t = sum over prints with t_e <= t of pct * exp(-(t - t_e)/tau), in bps.

    A BACKWARD as-of join: a print only reaches ticks at or after its own tick
    (and the caller's shift(1) moves it one tick later still)."""
    out = np.zeros(len(df))
    if events is None or events.empty:
        return pd.Series(out, index=df.index)
    ev = events[events["pct"].notna()]
    decay = math.exp(-1.0 / NEWS_TAU)
    ticks = df["tick"].to_numpy()
    # df is sorted by (session, symbol, tick) with every tick present
    for (sess, sym), idx in df.groupby(["session", "symbol"], sort=False).indices.items():
        e = ev[(ev["session"] == sess) & ((ev["symbol"] == sym) | ev["market_wide"].astype(bool))]
        if e.empty:
            continue
        t = ticks[idx]
        add = np.zeros(len(idx))
        pos = np.searchsorted(t, e["tick"].to_numpy())         # the row AT t_e
        ok = pos < len(idx)
        np.add.at(add, pos[ok], e["pct"].to_numpy()[ok] * BPS)
        acc, s = np.empty(len(idx)), 0.0
        for i in range(len(idx)):                              # the same recursion as online
            s = s * decay + add[i]
            acc[i] = s
        out[idx] = acc
    return pd.Series(out, index=df.index)


# ── Online (the bot) ─────────────────────────────────────────────────────
class _SymbolState:
    """Fixed-size state for one symbol: every update is O(1)."""

    __slots__ = (
        "ag",
        "al",
        "anchor",
        "ema12",
        "ema20",
        "ema26",
        "imb",
        "mark",
        "marks",
        "mid",
        "mids",
        "news",
        "ret1",
        "s1",
        "s2",
        "sig9",
        "spread",
        "tick",
        "var",
        "vec",
    )

    def __init__(self) -> None:
        self.tick = -1
        self.mid = self.mark = self.spread = self.imb = math.nan
        self.mids: deque[float] = deque(maxlen=21)      # mid_{t-20..t} for ret_20, SMA20/SD20
        self.marks: deque[float] = deque(maxlen=6)      # mark_{t-5..t}
        self.s1 = self.s2 = 0.0                         # running sum / sum of squares of the last 20
        self.anchor = math.nan                          # mids, taken about this first mid (precision)
        self.ema20 = self.ema12 = self.ema26 = self.sig9 = math.nan
        self.ag = self.al = self.var = math.nan
        self.news = 0.0
        self.ret1 = math.nan
        self.vec: list[float] | None = None


class OnlineFeatures:
    """O(1)-per-tick features for the live bot.

        f = OnlineFeatures()
        f.on_print(tick, pct, symbol=None, market_wide=False)   # CALENDAR_EVENT
        f.update(tick, symbol, bid, ask, bid_qty, ask_qty, mark)  # each snapshot
        x = f.vector(symbol)    # the feature row for tick+1 (list, FEATURES order)

    A missed tick is filled by repeating the last snapshot (what the offline
    ffill does), so the per-symbol series always has one step per tick.
    """

    def __init__(self) -> None:
        self.state: dict[str, _SymbolState] = {}
        self._prints: dict[int, list[tuple[float, str | None, bool]]] = {}

    def reset(self) -> None:
        self.state.clear()
        self._prints.clear()

    def on_print(self, tick: int, pct: float, symbol: str | None = None,
                 market_wide: bool = False) -> None:
        """A CALENDAR_EVENT print. Symbols already past its tick get it now,
        decayed to where they are; the rest pick it up at that tick."""
        tick, add = int(tick), float(pct) * BPS
        self._prints.setdefault(tick, []).append((add, symbol, bool(market_wide)))
        for sym, st in self.state.items():
            if st.tick >= tick and (market_wide or sym == symbol):
                st.news += add * math.exp(-(st.tick - tick) / NEWS_TAU)
                if st.vec is not None:
                    st.vec[FEATURES.index("news")] = st.news

    def update(self, tick: int, symbol: str, bid: float | None, ask: float | None,
               bid_qty: float | None, ask_qty: float | None, mark: float | None) -> None:
        st = self.state.get(symbol)
        if st is None:
            st = self.state[symbol] = _SymbolState()
            st.tick = tick - 1
        if tick <= st.tick:
            return
        while st.tick < tick - 1:                 # missed ticks: repeat the last snapshot
            self._step(st, st.tick + 1, symbol, None, None, None, None, None)
        self._step(st, tick, symbol, bid, ask, bid_qty, ask_qty, mark)

    def vector(self, symbol: str) -> list[float] | None:
        st = self.state.get(symbol)
        return None if st is None else st.vec

    def last_tick(self, symbol: str) -> int:
        st = self.state.get(symbol)
        return -1 if st is None else st.tick

    # One tick of one symbol. Mirrors build_offline line by line.
    def _step(self, st: _SymbolState, t: int, symbol: str, bid, ask, bq, aq, mark) -> None:
        st.tick = t
        prev_mid = st.mid
        if bid is not None and ask is not None and bid > 0 and ask > 0:   # else: carry forward
            st.mid = (bid + ask) / 2
            st.spread = (ask - bid) / st.mid * BPS
            if bq is not None and aq is not None and bq + aq > 0:
                st.imb = (bq - aq) / (bq + aq)
        if mark is not None and mark > 0:
            st.mark = mark
        st.news *= math.exp(-1.0 / NEWS_TAU)      # decay one tick, then this tick's prints
        for add, sym, mw in self._prints.get(t, ()):
            if mw or sym == symbol:
                st.news += add
        if not math.isnan(st.mark):
            st.marks.append(st.mark)
        mid = st.mid
        if math.isnan(mid):                       # no valid book yet: nothing else is defined
            st.vec = None
            return
        # 20-tick window: ring buffer + running sums
        st.mids.append(mid)
        n = len(st.mids)
        if math.isnan(st.anchor):
            st.anchor = mid
        dm = mid - st.anchor
        st.s1 += dm
        st.s2 += dm * dm
        if n > BOLL_N:                            # mids[0] = mid_{t-20} just left the window
            out = st.mids[0] - st.anchor
            st.s1 -= out
            st.s2 -= out * out
        # EMAs (adjust=False: the first value seeds the average)
        a20, a12, a26, a9 = (_alpha_span(EMA_GAP_SPAN), _alpha_span(MACD_FAST),
                             _alpha_span(MACD_SLOW), _alpha_span(MACD_SIGNAL))
        st.ema20 = mid if math.isnan(st.ema20) else st.ema20 + a20 * (mid - st.ema20)
        st.ema12 = mid if math.isnan(st.ema12) else st.ema12 + a12 * (mid - st.ema12)
        st.ema26 = mid if math.isnan(st.ema26) else st.ema26 + a26 * (mid - st.ema26)
        macd = st.ema12 - st.ema26
        st.sig9 = macd if math.isnan(st.sig9) else st.sig9 + a9 * (macd - st.sig9)
        if not math.isnan(prev_mid):
            d = mid - prev_mid
            g, l = max(d, 0.0), max(-d, 0.0)
            ar = 1.0 / RSI_N
            st.ag = g if math.isnan(st.ag) else st.ag + ar * (g - st.ag)
            st.al = l if math.isnan(st.al) else st.al + ar * (l - st.al)
            st.ret1 = math.log(mid / prev_mid) * BPS
            r2 = st.ret1 * st.ret1
            av = _alpha_span(RVOL_SPAN)
            st.var = r2 if math.isnan(st.var) else st.var + av * (r2 - st.var)
        lmid = math.log(mid)
        mids, marks, nm = st.mids, st.marks, len(st.marks)
        lmark = math.log(st.mark) if not math.isnan(st.mark) else math.nan
        if n >= BOLL_N:
            mean = st.s1 / BOLL_N                 # of (mid - anchor)
            sd = math.sqrt(max((st.s2 - BOLL_N * mean * mean) / (BOLL_N - 1), 0.0))
            z = (dm - mean) / sd if sd > FLAT_SD * mid else 0.0
        else:
            z = math.nan
        st.vec = [
            st.ret1,
            (lmid - math.log(mids[-6])) * BPS if n >= 6 else math.nan,
            (lmid - math.log(mids[-21])) * BPS if n >= 21 else math.nan,
            (lmark - math.log(marks[-2])) * BPS if nm >= 2 else math.nan,
            (lmark - math.log(marks[-6])) * BPS if nm >= 6 else math.nan,
            (lmark - lmid) * BPS,
            (lmid - math.log(st.ema20)) * BPS,
            float(_rsi_c(st.ag, st.al)),
            (macd - st.sig9) / mid * BPS,
            z,
            math.sqrt(st.var) if not math.isnan(st.var) else math.nan,
            st.spread, st.imb, st.news, t / SESSION_TICKS,
        ]
