"""
Phase5/news_eval.py — measure the headline model on the practice set.

    python Phase5/news_eval.py finale_headlines_practice.csv [--model lexicon|finbert]

Reads any CSV with a headline column (headline / text / title / message) and a
label column (label / sentiment / direction / y): positive/up/buy/1,
negative/down/sell/-1, neutral/none/0. Reports, for thresholds 0.1–0.6:

  directional accuracy   share of directional headlines traded in the right
                         direction (the finale bar: >= 65%)
  coverage               share of directional headlines traded at all
  neutral traded         share of no-direction headlines traded (bar: < 40%)

plus the model's latency per headline (the answer has to beat the move).
Misclassified examples are printed so the lexicon can be extended.
"""

from __future__ import annotations

import argparse
import csv
import pathlib
import statistics
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from team.news import NewsScorer, score

TEXT_COLS = ("headline", "text", "title", "message", "news")
LABEL_COLS = ("label", "tone", "sentiment", "direction", "y", "target", "class")
POS = {"positive", "pos", "up", "buy", "bullish", "1", "+1", "1.0"}
NEG = {"negative", "neg", "down", "sell", "bearish", "-1", "-1.0"}


def load(path: str) -> list[tuple[str, int]]:
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    cols = {c.lower().strip(): c for c in rows[0]}
    tc = next((cols[c] for c in TEXT_COLS if c in cols), None)
    lc = next((cols[c] for c in LABEL_COLS if c in cols), None)
    if tc is None or lc is None:
        sys.exit(f"need a headline and a label column; found {list(rows[0])}")
    out = []
    for r in rows:
        v = str(r[lc]).strip().lower()
        out.append((r[tc], 1 if v in POS else -1 if v in NEG else 0))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("csv")
    ap.add_argument("--model", default="lexicon")
    ap.add_argument("--show", type=int, default=15, help="misclassified examples to print")
    a = ap.parse_args()
    data = load(a.csv)
    if a.model == "lexicon":
        fn = score
    else:
        sc = NewsScorer(a.model)
        for _ in range(600):
            if sc.ready:
                break
            time.sleep(0.1)
        if not sc.ready:
            sys.exit(f"{a.model} did not load")
        fn = sc._slow
    lat, scores = [], []
    for text, _ in data:
        t0 = time.perf_counter()
        scores.append(fn(text))
        lat.append((time.perf_counter() - t0) * 1e3)
    n_dir = sum(1 for _, y in data if y)
    n_neu = len(data) - n_dir
    print(f"{a.csv}: {len(data)} headlines, {n_dir} directional, {n_neu} neutral; model {a.model}")
    print(f"latency per headline: median {statistics.median(lat):.3f} ms, max {max(lat):.3f} ms")
    print("  thr   dir.acc  coverage  neutral traded   (bars: acc >= 65%, neutral < 40%)")
    for thr in (0.1, 0.2, 0.3, 0.4, 0.5, 0.6):
        traded = [(s, y) for s, (_, y) in zip(scores, data) if abs(s) >= thr]
        d = [(s, y) for s, y in traded if y]
        acc = sum((s > 0) == (y > 0) for s, y in d) / max(1, len(d))
        neu = sum(1 for s, y in traded if not y) / max(1, n_neu)
        print(f"  {thr:.1f}   {acc:6.1%}   {len(d) / max(1, n_dir):6.1%}    {neu:6.1%}")
    thr = 0.3
    bad = [(s, y, t) for s, (t, y) in zip(scores, data)
           if (y and (abs(s) < thr or (s > 0) != (y > 0))) or (not y and abs(s) >= thr)]
    print(f"\nmisses at threshold {thr} ({len(bad)}):")
    for s, y, t in bad[:a.show]:
        print(f"  label {y:+d}  score {s:+.2f}  {t}")


if __name__ == "__main__":
    main()
