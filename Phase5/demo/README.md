# Phase 5 demo recording

Everything for the recorded demo. Run all commands from the repo root.

| File | What it is |
|---|---|
| `RECORDING.pdf` | What to run for each clip, and which clip covers each requirement |
| `VOICEOVER_BRETT.pdf` | Voiceover for clips 1–3 |
| `VOICEOVER_MEGAN.pdf` | Voiceover for clips 4–7 |
| `demo.sh` | Runs every clip: `Phase5/demo/demo.sh replay`, `Phase5/demo/demo.sh`, `kill`, `release`, `dec3`, `results`, `model`, `news`, `tests`, `stop` |
| `replay_dec3.py` | Plays the Dec 3 tape to the bot (used by `demo.sh replay`) |

`demo.sh` also uses `Phase5/finale_smoke.py`, the Dec 3 tape and logs in `Phase5/`, and `Phase5/results/finale_dec3.txt`. Rebuild the PDFs with `uv run --no-project --with markdown python Phase5/make_pdfs.py`.
