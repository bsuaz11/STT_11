# STT_11 — Demo recording: what to run

Brett's clips show the trader, and Megan's show the broker and the results. Hannah's walk through the code comes after clip 8. Record each clip as its own file, with no audio; the voiceover goes on afterwards. Cut the waiting in editing, and don't speed up the rest.

**Setup, once:** open Terminal full screen, font 16 or larger, notifications off. Then:

```
cd ~/STT_Base/STT_11
source ../.venv/bin/activate
export PYTHONPATH=engine:.
```

Everything below runs on this laptop only. Never run `make trader`, `make broker` or `scripts/run_finale.sh` on camera: they connect to the real arena with our token.

## Brett: the trader (about 3½ minutes once cut)

| Clip | Run | Keep recording until | Cut to |
|---|---|---|---|
| 1. The trader on the real Dec 3 market | `Phase5/demo/demo.sh replay` | the line `NEWS NVDA: not trading` (about 3 minutes) | ~1:15 |
| 2. The trader's orders filling, and the kill switch | in clip 1's bottom pane, `Phase5/demo/demo.sh stop`. Start recording and run `Phase5/demo/demo.sh trader`. After the line `NEWS AAPL on primary: buy 27`, type `Phase5/demo/demo.sh kill`, wait 10 seconds, `Phase5/demo/demo.sh release`, wait 5 seconds, then `Phase5/demo/demo.sh stop` | the stop | ~1:00 |
| 3. A guard firing for real on Dec 3 | `Phase5/demo/demo.sh dec3` | 30 seconds after | ~0:45 |
| 4. The tell and news models | `Phase5/demo/demo.sh models` | 20 seconds after it finishes | ~0:30 |

## Megan: the broker and the results (about 3¼ minutes)

| Clip | Run | Keep recording until | Cut to |
|---|---|---|---|
| 5. The broker quoting, filling, and its guards | `Phase5/demo/demo.sh broker`. Wait for the yellow `Widening AAPL for 30s` line (about 1¼ minutes after "Session open"), then 10 more seconds. Type `Phase5/demo/demo.sh kill`, wait 10 seconds, `Phase5/demo/demo.sh release`, wait 10 seconds, then `Phase5/demo/demo.sh stop` | the stop | ~1:45 |
| 6. What the broker did on Dec 3 | `Phase5/demo/demo.sh brokerdec3` | 40 seconds after | ~0:50 |
| 7. Dec 3 for the team | `Phase5/demo/demo.sh results` | 30 seconds after | ~0:25 |
| 8. The tests | `Phase5/demo/demo.sh tests` | 15 seconds after | ~0:20 |

## What the assignment asks for, and where the video shows it

| Requirement | Clip |
|---|---|
| Bot starts and connects | 1, 2 (trader), 5 (broker) |
| Decisions you can point at in the log | 1, 2 (tells and headlines), 5 (quotes, fills, toxic flow) |
| A risk guard firing | 2 and 5 (kill switch by hand), 5 (position stop, toxic-flow widening), 3 (reject-storm guard on Dec 3), 1 (stale-feed guard) |
| P&L / position view | 2, 5 (monitor panel), 6, 7 (Dec 3 P&L) |
| Futures: flat in ARENA10 | 7 |
| Desk tells (model, split, out-of-sample vs baselines, live) | 1, 2, 4 |
| News (model, practice accuracy, live decisions) | 1, 2, 4 |
| Uptime, no liquidation | 7 |
| Tested and checked code | 8 |

## Checks

- Rehearse every clip once before recording. A clip that goes wrong: `Phase5/demo/demo.sh stop`, then start it again.
- The local runs (clips 2 and 5) play out almost the same way every time, so what you rehearse is what you'll record.
- Clicking a pane selects it. If clicks don't work, press Ctrl-B, then an arrow key.
- Upload the finished video unlisted on YouTube, or on Google Drive with "Anyone with the link can view". Open the link in a private window to check it plays, then paste it into `Phase5/SUBMISSION.md`.
