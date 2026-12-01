"""
team/news.py — score NEWS headlines (Phase 5, the finale).

    score(text) -> float in [-1, +1]      the fast lexicon: microseconds, no I/O

A headline arrives as a session_event NEWS; the price moves within about a
minute. A directional headline is traded in its direction; one that only
sounds like news (a routine appointment, a scheduled meeting) is not.

The lexicon works on phrases first ("raises guidance", "cuts forecast"), then
single words, with a negation window ("fails to win", "no evidence of fraud"
flips the next few words). Routine-corporate markers ("names", "appoints",
"to present at", "annual meeting") damp the score, so a headline needs a real
directional phrase to pass the threshold.

A slower model can sit behind the same interface (NEWS_MODEL=finbert): it runs
in a worker thread, never in on_event, and the trader takes its answer only if
it lands within NEWS_DEADLINE ticks; otherwise the lexicon's call stands.
Measure either one on the practice set: python Phase5/news_eval.py <csv>.
"""

from __future__ import annotations

import logging
import os
import re
import time
from concurrent.futures import Future, ThreadPoolExecutor

logger = logging.getLogger(__name__)

THRESHOLD = float(os.environ.get("NEWS_THRESHOLD", "0.3"))

# Phrases (matched on the normalised text before single words). Weight per hit.
POS_PHRASES = {
    "beats estimates": 2, "beats expectations": 2, "beat estimates": 2, "tops estimates": 2,
    "tops expectations": 2, "above expectations": 2, "better than expected": 2,
    "better-than-expected": 2, "raises guidance": 2, "raises forecast": 2, "raises outlook": 2,
    "lifts guidance": 2, "lifts forecast": 2, "boosts guidance": 2, "boosts forecast": 2,
    "raises dividend": 2, "hikes dividend": 2, "increases dividend": 2, "special dividend": 1,
    "share buyback": 2, "stock buyback": 2, "buyback program": 2, "repurchase program": 2,
    "record revenue": 2, "record profit": 2, "record quarter": 2, "record sales": 2,
    "wins contract": 2, "awarded contract": 2, "lands contract": 2, "secures contract": 2,
    "wins approval": 2, "receives approval": 2, "fda approval": 2, "gets approval": 2,
    "approves merger": 1, "agrees to acquire": 1, "to be acquired": 2, "takeover bid": 2,
    "takeover offer": 2, "buyout offer": 2, "upgraded to buy": 2, "upgrade to buy": 2,
    "price target raised": 2, "raises price target": 2, "strong demand": 2,
    "demand surges": 2, "probe closed": 2, "investigation closed": 2, "settles lawsuit": 1,
    "wins lawsuit": 2, "wins patent": 2, "returns to profit": 2, "swings to profit": 2,
    "margin expands": 2, "margins expand": 2, "expands margin": 2, "strategic partnership": 1,
    "breakthrough": 2, "cleared by regulators": 2, "dismisses lawsuit": 2,
}
NEG_PHRASES = {
    "misses estimates": 2, "misses expectations": 2, "missed estimates": 2, "below expectations": 2,
    "worse than expected": 2, "worse-than-expected": 2, "falls short": 2, "cuts guidance": 2,
    "cuts forecast": 2, "cuts outlook": 2, "lowers guidance": 2, "lowers forecast": 2,
    "lowers outlook": 2, "slashes guidance": 2, "slashes forecast": 2, "withdraws guidance": 2,
    "suspends guidance": 2, "profit warning": 2, "cuts dividend": 2, "suspends dividend": 2,
    "slashes dividend": 2, "downgraded to sell": 2, "downgrade to sell": 2,
    "price target cut": 2, "cuts price target": 2, "lowers price target": 2,
    "opens probe": 2, "opens investigation": 2, "launches probe": 2, "launches investigation": 2,
    "under investigation": 2, "sec charges": 2, "class action": 2, "files for bankruptcy": 3,
    "chapter 11": 3, "data breach": 2, "product recall": 2, "recalls": 2, "loses contract": 2,
    "loses lawsuit": 2, "loses patent": 2, "ceo resigns": 2, "ceo steps down": 2,
    "cfo resigns": 2, "abruptly resigns": 2, "steps down abruptly": 2, "accounting irregularities": 3,
    "restates earnings": 2, "restates results": 2, "halts production": 2, "production halt": 2,
    "plant fire": 2, "weak demand": 2, "demand slumps": 2, "swings to loss": 2,
    "posts loss": 2, "wider loss": 2, "margin squeeze": 2, "margins shrink": 2,
    "rejects merger": 1, "deal collapses": 2, "deal falls through": 2, "blocks merger": 2,
    "fda rejects": 3, "fails trial": 3, "trial fails": 3, "antitrust suit": 2, "fined": 2,
    "short seller": 2, "short report": 2, "credit downgrade": 2, "default on": 2,
    "layoffs": 1, "job cuts": 1, "cuts jobs": 1, "outage": 1, "supply shortage": 1,
}
POS_WORDS = {
    "beats": 2, "beat": 1, "tops": 1, "surpasses": 2, "exceeds": 2, "raises": 1, "lifts": 1,
    "boosts": 1, "upgrade": 2, "upgrades": 2, "upgraded": 2, "outperform": 1, "record": 1,
    "soars": 2, "surges": 2, "jumps": 2, "rallies": 2, "climbs": 1, "gains": 1, "rises": 1,
    "strong": 1, "stronger": 1, "robust": 1, "growth": 1, "profit": 1, "profitable": 1,
    "wins": 1, "win": 1, "awarded": 1, "approval": 1, "approved": 1, "approves": 1,
    "buyback": 2, "repurchase": 1, "acquire": 1, "acquisition": 1, "partnership": 1,
    "expands": 1, "expansion": 1, "launch": 1, "launches": 1, "bullish": 2, "optimistic": 1,
    "upbeat": 2, "accelerates": 1, "accelerating": 1, "outperforms": 2, "breakthrough": 2,
    "rebound": 1, "rebounds": 1, "recovery": 1, "milestone": 1, "upside": 1,
    "soar": 2, "surge": 2, "jump": 2, "rally": 2, "climb": 1, "rise": 1, "outperformed": 2,
    "raised": 1, "boosted": 1, "exceeded": 2, "surpassed": 2, "beating": 2, "soaring": 2,
}
NEG_WORDS = {
    "misses": 2, "miss": 1, "missed": 2, "cuts": 1, "cut": 1, "lowers": 1, "slashes": 2,
    "downgrade": 2, "downgrades": 2, "downgraded": 2, "underperform": 1, "probe": 2,
    "investigation": 2, "investigates": 2, "subpoena": 2, "lawsuit": 1, "sues": 1, "sued": 1,
    "fraud": 3, "scandal": 2, "recall": 2, "breach": 2, "hack": 2, "hacked": 2,
    "plunges": 2, "plummets": 2, "tumbles": 2, "slumps": 2, "sinks": 2, "falls": 1, "drops": 1,
    "slides": 1, "weak": 1, "weaker": 1, "loss": 1, "losses": 1, "warning": 2, "warns": 2,
    "bankruptcy": 3, "default": 2, "delay": 1, "delays": 1, "delayed": 1, "halts": 2,
    "halt": 1, "suspends": 1, "suspended": 1, "resigns": 1, "ousted": 2, "fired": 1,
    "fine": 1, "fined": 2, "penalty": 2, "violation": 2, "violations": 2, "bearish": 2,
    "pessimistic": 1, "shortfall": 2, "decline": 1, "declines": 1, "declining": 1,
    "layoffs": 1, "restructuring": 1, "writedown": 2, "impairment": 2, "glitch": 1,
    "outage": 1, "shortage": 1, "headwinds": 1, "disappoints": 2, "disappointing": 2,
    "downside": 1, "collapse": 2, "collapses": 2, "crash": 2, "antitrust": 1,
    "slump": 2, "plunge": 2, "tumble": 2, "sink": 2, "fall": 1, "drop": 1, "slashed": 2,
    "lowered": 1, "missing": 2, "plunging": 2, "investigating": 2, "warned": 2, "recalled": 2,
}
# Twists the word lists get backwards ("loss smaller than feared", "fails to
# miss", "regulators close probe with no action"): signed regexes matched first,
# and the matched text is removed. Learned from the practice set's misses
# (week9/finale_headlines_practice.csv), each mirrored in the other direction.
PATTERNS: list[tuple[re.Pattern[str], int]] = [(re.compile(p), w) for p, w in (
    (r"loss(es)? (smaller|narrower) than (feared|expected)", 3),
    (r"loss(es)? (bigger|larger|wider) than (feared|expected)", -3),
    (r"narrows? (its |the )?loss(es)?", 3), (r"widens? (its |the )?loss(es)?", -3),
    (r"fails? to (miss|disappoint)", 3), (r"fails? to (beat|meet|impress)", -3),
    (r"short interest (falls|drops|declines|eases)\w*", 3),
    (r"short interest (spikes|rises|jumps|surges|climbs)\w*", -3),
    (r"(close[sd]?|drops?|ends?) [\w\-. ]{0,25}(probe|investigation)[\w ]{0,15}(with )?no action", 3),
    (r"(probe|investigation)[\w ]{0,15}closed? with no action", 3),
    (r"\bno action\b", 2),
    (r"wins appeal|overturns (the )?fine|court (sides|rules) (with|in favou?r)", 3),
    (r"loses appeal|upholds (the )?fine", -3),
    (r"no (material )?impact from", 3), (r"material impact from", -2),
    (r"restores? (full )?(production|operations|service)", 3),
    (r"ahead of (schedule|forecasts?|estimates|plan)", 2),
    (r"behind schedule", -2),
    (r"revised (up )?from negative to (stable|positive)|from stable to positive", 3),
    (r"revised (down )?from (positive|stable) to negative|from positive to stable", -3),
    (r"(fears|worries|concerns)[\w ]{0,40}(prove|proves|proved) (unfounded|overblown)", 3),
    (r"no longer expects? (any )?delays?", 3),
    (r"no longer expects? to (hit|meet|reach)", -3),
    (r"(avoids|rules out) (layoffs|job cuts)", 3), (r"reaffirms hiring", 1),
    (r"(lifts|raises|boosts) [\w\- ]{0,12}margin target", 3),
    (r"(cuts|lowers|slashes) [\w\- ]{0,12}margin target", -3),
    (r"growth stalls|no improvement", -3),
    (r"recovery will take longer|takes? longer than expected", -3),
    (r"auditor (flags|raises)|going concern|revenue recognition", -3),
    (r"well below consensus|below consensus", -3), (r"well above consensus|above consensus", 3),
    (r"pulls (its )?(guidance|forecast|outlook)", -3),
    (r"not enough|guidance disappoints", -3),
    (r"delays? [\w\- ]{0,30}launch", -3), (r"launch(es)? [\w\- ]{0,30}early", 2),
    (r"cash burn (widens|grows|rises|jumps)", -3), (r"cash burn (narrows|shrinks|falls|eases)", 3),
    (r"backlog (shrinks|falls|drops|declines)", -3), (r"backlog (grows|swells|rises|hits)", 3),
    (r"loses [\w\- ]{0,25}contract", -3), (r"wins [\w\- ]{0,25}contract", 3),
    (r"cautious (forecast|outlook|guidance)", -3), (r"demand (weakens|softens|slows)", -3),
    (r"demand (strengthens|accelerates|picks up)", 3),
    (r"margin (contracts|shrinks|narrows|compresses)", -3), (r"margin (expands|widens|improves)", 3),
    (r"below (forecasts?|estimates)", -2), (r"above (forecasts?|estimates)", 2),
    (r"ends? [\w\- ]{0,20}overhang", 3), (r"clean audit", 2),
)]
# Phrases that only look directional: removed before anything is scored.
NEUTRAL_PHRASES = re.compile(
    r"record date|(launch(es)? )?(a )?(new )?careers? (site|page|portal)|"
    r"(lawsuit |court |trial )?hearing (is )?(postponed|rescheduled|moved|delayed)|"
    r"(new|opens?) (an? )?office|a beat and a miss|in equal measure")

# Routine corporate news: sounds like news, carries no direction.
NEUTRAL_MARKERS = (
    "names", "appoints", "appointed", "hires", "elects", "nominates", "welcomes", "promotes",
    "to present", "presents at", "to participate", "will participate", "to host", "to hold",
    "annual meeting", "shareholder meeting", "general meeting", "investor day", "conference call",
    "webcast", "schedules", "scheduled", "to report", "will report", "sets date", "announces date",
    "files", "filed", "10-q", "10-k", "reaffirms", "maintains", "in line", "inline", "unchanged",
    "routine", "board member", "director", "relocates", "rebrands", "new logo", "new headquarters",
    "fireside chat", "conference",
)
NEGATORS = {"not", "no", "never", "without", "fails", "failed", "denies", "denied",
            "dismisses", "dismissed", "avoids", "averts", "avoided", "averted",
            "resolves", "resolved", "ends", "ended", "rejects", "rejected"}
NEGATE_WINDOW = 3
# A negator only flips words that are themselves directional and come AFTER it,
# e.g. "denies fraud", "no evidence of wrongdoing", "avoids downgrade".

_TOKEN = re.compile(r"[a-z0-9][a-z0-9\-']*")


def _phrase_hits(text: str, phrases: dict[str, int]) -> tuple[int, str]:
    total = 0
    for p, w in phrases.items():
        if p in text:
            total += w
            text = text.replace(p, " ")
    return total, text


def score(text: str) -> float:
    """Direction of a headline in [-1, +1]; ~0 for routine or unclear news."""
    t = " " + (text or "").lower().replace("’", "'") + " "
    t = NEUTRAL_PHRASES.sub(" ", t)
    pos = neg = 0
    for pat, w in PATTERNS:
        t, k = pat.subn(" ", t)
        if k:
            pos, neg = (pos + w, neg) if w > 0 else (pos, neg - w)
    p, t = _phrase_hits(t, POS_PHRASES)
    pos += p
    n, t = _phrase_hits(t, NEG_PHRASES)
    neg += n
    words = _TOKEN.findall(t)
    flip_left = 0
    for w in words:
        if w in NEGATORS:
            flip_left = NEGATE_WINDOW
            continue
        p, n = POS_WORDS.get(w, 0), NEG_WORDS.get(w, 0)
        if flip_left:                     # "denies fraud": weaker than the word itself
            p, n = n / 2, p / 2
        pos += p
        neg += n
        flip_left = max(0, flip_left - 1)
    raw = pos - neg
    if not raw:
        return 0.0
    damp = 0.5 if any(m in t for m in NEUTRAL_MARKERS) and abs(raw) < 2 else 1.0
    return max(-1.0, min(1.0, raw * damp / 3.0))


# ── Optional slow model behind the same interface ───────────────────────────
class NewsScorer:
    """The lexicon now; a slower model's answer if it comes back in time.

    submit(text) -> (lexicon score, Future | None); the trader polls the future.
    """

    def __init__(self, model: str | None = None) -> None:
        self.model = (model or os.environ.get("NEWS_MODEL", "lexicon")).lower()
        self._pool: ThreadPoolExecutor | None = None
        self._slow = None
        self.ready = False
        if self.model == "finbert":
            self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="news")
            self._pool.submit(self._load_finbert)
        elif self.model != "lexicon":
            logger.warning("NEWS_MODEL=%s unknown — lexicon only", self.model)
            self.model = "lexicon"

    def _load_finbert(self) -> None:
        try:
            from transformers import pipeline
            pipe = pipeline("text-classification", model="ProsusAI/finbert", top_k=None)
            sign = {"positive": 1.0, "negative": -1.0, "neutral": 0.0}

            def run(text: str) -> float:
                out = pipe(text[:512])[0]
                return float(sum(sign.get(d["label"].lower(), 0.0) * d["score"] for d in out))
            run("warm up")
            self._slow, self.ready = run, True
            logger.info("News: FinBERT loaded")
        except Exception as exc:  # noqa: BLE001 — the lexicon carries on
            logger.warning("News: FinBERT unavailable (%s) — lexicon only", exc)

    def submit(self, text: str) -> tuple[float, Future | None]:
        fast = score(text)
        if self._pool is None or not self.ready:
            return fast, None
        return fast, self._pool.submit(self._slow, text)

    @staticmethod
    def timed(text: str) -> tuple[float, float]:
        """(lexicon score, microseconds) — for the eval script."""
        t0 = time.perf_counter()
        s = score(text)
        return s, (time.perf_counter() - t0) * 1e6
