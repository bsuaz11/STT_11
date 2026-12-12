# STT_11 — Demo recording: what to run

Record each clip with Cmd-Shift-5 (Record Entire Screen), no audio. Brett and Megan add the voiceover afterwards, and Hannah's walk through the code comes after clip 7. Cut the waiting time in editing; don't speed up the rest.

**Setup, once:** open Terminal full screen, font 16 or larger, at least 120 columns wide, notifications off. Then:

```
cd ~/STT_Base/STT_11
source ../.venv/bin/activate
export PYTHONPATH=engine:.
```

Everything below runs on this laptop only. Never run `make trader` or `scripts/run_finale.sh` on camera: they connect to the real arena with our token.

## Brett's clips (about 4½ minutes once cut)

| Clip | Run | Keep recording until | Cut to |
|---|---|---|---|
| 1. The bot on the real Dec 3 market | `Phase5/demo/demo.sh replay` | the line `NEWS NVDA: not trading` (about 3 minutes) | ~1:45 |
| 2. The bot trading, with fills, P&L and the kill switch | first, in clip 1's bottom pane, `Phase5/demo/demo.sh stop` (you're back in your normal terminal). Start recording, run `Phase5/demo/demo.sh`. After the line `NEWS AAPL on primary: buy 27`, type `Phase5/demo/demo.sh kill`, wait 10 seconds, type `Phase5/demo/demo.sh release`, wait 5 seconds, then `Phase5/demo/demo.sh stop` | the stop | ~1:45 |
| 3. A guard firing for real on Dec 3 | `Phase5/demo/demo.sh dec3` | 30 seconds after | ~0:50 |

## Megan's clips (about 2¼ minutes)

| Clip | Run | Keep recording until | Cut to |
|---|---|---|---|
| 4. How Dec 3 went | `Phase5/demo/demo.sh results` | 40 seconds after | ~0:45 |
| 5. The tell model's out-of-sample test | `Phase5/demo/demo.sh model` | 20 seconds after | ~0:35 |
| 6. The news model's practice-set test | `Phase5/demo/demo.sh news` | 15 seconds after | ~0:20 |
| 7. The tests | `Phase5/demo/demo.sh tests` | 15 seconds after | ~0:30 |

## What the assignment asks for, and where the video shows it

| Requirement | Clip |
|---|---|
| Bot starts and connects | 1, 2 |
| Decisions you can point at in the log | 1 (real Dec 3 tells and headlines), 2 |
| A risk guard firing | 2 (manual kill switch and flatten), 3 (automatic reject-storm guard on Dec 3), 1 (stale-feed guard) |
| P&L / position view | 2 (monitor panel), 4 (Dec 3 P&L) |
| Futures: flat in ARENA10 | 4 |
| Desk tells (model, split, out-of-sample vs baselines, live) | 1, 5, 4 |
| News (model, practice accuracy, live decisions) | 1, 2, 6 |
| Uptime, no liquidation | 4 |
| Tested and checked code | 7 |

## Checks

- Rehearse every clip once before recording. A clip that goes wrong: `Phase5/demo/demo.sh stop`, then start it again.
- Clicking a pane selects it. If clicks don't work, press Ctrl-B, then an arrow key.
- Upload the finished video unlisted on YouTube, or on Google Drive with "Anyone with the link can view". Open the link in a private window to check it plays, then paste it into `Phase5/SUBMISSION.md`.
