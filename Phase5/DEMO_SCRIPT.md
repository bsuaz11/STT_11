# STT_11 — Demo run sheet (8–10 min)

Replaces the first draft. Record one continuous screen capture; each person presents the part they owned. Keep `.env` and the team token off screen.

| Time | Who | Show | Say / point at |
|---|---|---|---|
| 0:00–0:45 | Hannah | `week1/ALLOCATION.md` | Who we are; the $1M split ($300k license, $400k brokers, $300k traders) and why. |
| 0:45–2:00 | Hannah | `homework4/` loaders, then `Phase4/results/replay_session8.txt` | How we turned the class tapes into SQLite and Parquet, and how a replayed tape joins up with our own logs. |
| 2:00–3:50 | Brett | `Phase5/demo.sh`, then `Phase5/demo.sh kill` and `release` | The bot starts, connects, trades a desk tell and a headline. P&L and positions on screen. The kill switch fires and flattens. |
| 3:50–5:10 | Brett | `Phase5/demo.sh stop`, then `dec3` | The real Dec 3 log: the reject-storm guard firing, and the bug that caused it. |
| 5:10–6:30 | Brett | `Phase5/demo.sh results` | What that bug cost, and where the P&L really came from. |
| 6:30–7:45 | Megan | `pytest homework3/test_messages.py -v`, then `make test`; `Phase4/results/ci_green.png` | How we know the bot rejects malformed messages, and that every push is checked. (414 passed on a clean clone.) |
| 7:45–9:30 | All | Postmortem, section 2 table and section 4 | Hannah: the result, $365k of upgrades and a flat trading book. Brett: one price per stock. Megan: the top three changes. |

## Before you hit record

- Everyone: `source ../.venv/bin/activate` (or your own environment after `make install`) and `export PYTHONPATH=engine:.`
- Run every command once first. Font 16 or larger, terminal at least 120 columns wide, notifications off.
- **Do not run `make trader` on camera.** The Makefile loads `.env`, so it connects to the real arena with our token. `Phase5/demo.sh` runs on localhost only.
- `Phase5/demo.sh dec3` reads the raw Dec 3 logs, which are only on Brett's laptop.
- Upload unlisted, or with link sharing on. Open the link in a private window to confirm the instructor can view it, then paste it into the submission statement.
