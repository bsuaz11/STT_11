| Tape | Stage | Before mean / p50 / p99 / max µs | After, log off | After, log on |
|---|---|---|---|---|
| Session 8 tape (Fri Nov 20, 30,132 msgs) | decide (n=3828) | 40.6 / 31.0 / 222.5 / 448 | 18.3 / 17.7 / 62.2 / 100 | 26.8 / 31.6 / 82.7 / 105 |
| Session 8 tape (Fri Nov 20, 30,132 msgs) | book (n=28955) | 9.4 / 10.9 / 51.0 / 123 | 9.4 / 11.0 / 52.2 / 137 | 9.4 / 11.0 / 51.3 / 107 |
| Session 8 tape (Fri Nov 20, 30,132 msgs) | parse (n=30132) | 5.5 / 5.4 / 9.6 / 44 | 5.6 / 5.4 / 12.3 / 64 | 5.7 / 5.4 / 13.6 / 44 |
| Session 8 tape (Fri Nov 20, 30,132 msgs) | tick (n=1914) | 310.5 / 302.7 / 903.5 / 1451 | 266.3 / 269.8 / 892.0 / 1330 | 286.0 / 289.6 / 933.2 / 1339 |
| Session 8 tape (Fri Nov 20, 30,132 msgs) | orders proposed / passed gate | 112 / 97 | 112 / 92 | 112 / 92 |
| Session 6 tape (Fri Nov 6, 47,861 msgs) | decide (n=4302) | 26.2 / 29.5 / 71.5 / 553 | 16.4 / 16.6 / 45.5 / 76 | 25.1 / 30.7 / 67.8 / 100 |
| Session 6 tape (Fri Nov 6, 47,861 msgs) | book (n=42337) | 8.6 / 4.0 / 44.1 / 216 | 8.4 / 4.1 / 43.8 / 214 | 8.4 / 4.0 / 43.8 / 215 |
| Session 6 tape (Fri Nov 6, 47,861 msgs) | parse (n=47861) | 7.7 / 8.0 / 12.5 / 61 | 7.8 / 8.0 / 16.5 / 49 | 7.8 / 8.0 / 16.3 / 44 |
| Session 6 tape (Fri Nov 6, 47,861 msgs) | tick (n=2151) | 392.7 / 416.3 / 882.5 / 2015 | 372.7 / 405.2 / 854.9 / 1862 | 390.4 / 421.5 / 877.7 / 1873 |
| Session 6 tape (Fri Nov 6, 47,861 msgs) | orders proposed / passed gate | 95 / 93 | 95 / 91 | 95 / 91 |

Method: perf_counter_ns per call; median over runs of each statistic; 1 warm-up run dropped; Python 3.13.12; seat roles ipo, leadlag, ml, probe, signal. Before = git d322b36, after = the working tree on top of it.
