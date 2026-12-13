# STT_11 — Submission statement

**Team:** Brett Suazo, Hannah Kong, Megan Maloney

**Repository:** https://github.com/bsuaz11/STT_11/tree/season-2026-autumn (tag `season-2026-autumn`)

**Demo recording:** https://www.capcut.com/sv2/ZP9a1d3c3mSL6-mw8WZ/ 

## Who did what

**Brett Suazo** built and ran the trading system: the trader, broker and exchange bots in `team/`, the Phase 2 signal and backtests, the Phase 3 risk layer and stress tests, the Phase 4 profiling, decision log and CI, the Week 8 machine-learning model, and the Phase 5 finale bot (desk tells and news), and operated it on Dec 3; he built the demo and narrates its trader half. **Hannah Kong** wrote the Phase 0 capital allocation and the first trader handlers (IPO, events, mean reversion), the Phase 1 writeup, the session-recording pipeline into SQLite and Parquet, the homework 2 producer–consumer pipeline, and the homework 6–7 order-book and vectorisation work, and drafted the season postmortem; she presents the code walkthrough in the demo. **Megan Maloney** wrote the message schemas and their validation and negative tests (homework 3), and the concurrency and blocking-call work in homework 2, and narrates the broker and results half of the demo. All three of us analysed the season.

## Repository checks

- A clean clone passes `make install && make test && make sim` (483 passed, 8 skipped); test and sim need no network.
- No `.env` file and no team token in the history of any branch.