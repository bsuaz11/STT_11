| Tape | Stage | Before mean / p50 / p99 / max µs | After, log off | After, log on |
|---|---|---|---|---|
| Session 8 tape (Fri Nov 20, 30,132 msgs) | decide (n=3828) | 40.6 / 31.0 / 222.5 / 448 | 18.4 / 17.9 / 62.4 / 80 | 28.1 / 32.2 / 85.4 / 166 |
| Session 8 tape (Fri Nov 20, 30,132 msgs) | book (n=28955) | 9.4 / 10.9 / 51.0 / 123 | 9.3 / 11.0 / 51.2 / 118 | 9.5 / 11.1 / 52.2 / 137 |
| Session 8 tape (Fri Nov 20, 30,132 msgs) | parse (n=30132) | 5.5 / 5.4 / 9.6 / 44 | 5.5 / 5.4 / 8.0 / 48 | 5.5 / 5.5 / 8.1 / 49 |
| Session 8 tape (Fri Nov 20, 30,132 msgs) | tick (n=1914) | 310.5 / 302.7 / 903.5 / 1451 | 263.9 / 268.2 / 891.6 / 1294 | 287.1 / 291.2 / 949.6 / 2470 |
| Session 8 tape (Fri Nov 20, 30,132 msgs) | orders proposed / passed gate | 112 / 97 | 112 / 92 | 112 / 92 |
| Session 6 tape (Fri Nov 6, 47,861 msgs) | decide (n=4302) | 26.2 / 29.5 / 71.5 / 553 | 16.5 / 16.8 / 48.5 / 108 | 25.4 / 31.2 / 72.0 / 144 |
| Session 6 tape (Fri Nov 6, 47,861 msgs) | book (n=42337) | 8.6 / 4.0 / 44.1 / 216 | 8.4 / 4.0 / 43.9 / 216 | 8.5 / 4.0 / 44.4 / 218 |
| Session 6 tape (Fri Nov 6, 47,861 msgs) | parse (n=47861) | 7.7 / 8.0 / 12.5 / 61 | 7.6 / 8.0 / 10.9 / 50 | 7.7 / 8.0 / 10.9 / 51 |
| Session 6 tape (Fri Nov 6, 47,861 msgs) | tick (n=2151) | 392.7 / 416.3 / 882.5 / 2015 | 366.3 / 399.0 / 836.3 / 1927 | 388.7 / 420.0 / 870.2 / 1856 |
| Session 6 tape (Fri Nov 6, 47,861 msgs) | orders proposed / passed gate | 95 / 93 | 95 / 91 | 95 / 91 |

Method: perf_counter_ns per call; median over runs of each statistic; 1 warm-up run dropped; Python 3.13.12; seat roles ipo, leadlag, ml, probe, signal. Before = git d322b36, after = the working tree on top of it.
