# Phase 5 demo recording

Everything for the recorded demo. Run all commands from the repo root.

| File | What it is |
|---|---|
| `RECORDING.pdf` | What to run for each clip, and which clip covers each requirement |
| `VOICEOVER_BRETT.pdf` | Voiceover for clips 1–4: the trader |
| `VOICEOVER_MEGAN.pdf` | Voiceover for clips 5–8: the broker, the Dec 3 results, the tests |
| `demo.sh` | Runs every clip: `replay`, `trader`, `dec3`, `models`, `broker`, `brokerdec3`, `results`, `tests`, plus `kill`, `release`, `stop` |
| `replay_dec3.py` | Plays the Dec 3 tape to the trader (`demo.sh replay`) |
| `broker_local.py` | The broker on a local venue, with stand-in order flow and an informed desk (`demo.sh broker`) |
| `broker_dec3.py` | The broker's Dec 3 summary, from its logs; writes `Phase5/results/broker_dec3.txt` (`demo.sh brokerdec3`) |

`demo.sh` also uses `Phase5/finale_smoke.py`, `Phase5/finale_report.py`, the Dec 3 tape and logs in `Phase5/`, and `Phase5/results/finale_dec3.txt`. Rebuild the PDFs with `uv run --no-project --with markdown python Phase5/make_pdfs.py`.
