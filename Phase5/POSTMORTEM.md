# STT_11 — Season Postmortem

Brett Suazo · Hannah Kong · Megan Maloney | Evidence: the official market tapes for weeks 2–8, the posted leaderboards, our seat logs for weeks 7, 8 and 10, and the official scoring code (`engine/exchange/scoring.py`). Finale numbers come from `Phase5/finale_report.py` (`Phase5/results/finale_dec3.txt`); the finale's replay evidence from `Phase5/replay_evidence_dec3.py` (`Phase5/results/replay_dec3.txt`).

## 1. Strategy

**The firm.** In Phase 0 we bet that flow pays more steadily than direction. We split $1M as **$300K** for an exchange license (14 bps taker, 11 bps maker rebate, undercutting the 15/10 default), **$400K** for two broker desks ($300k + $100k) and **$300K** for three $100k trader seats. About 70% went to roles that earn from fees, spread and rebates whatever the market does; 30% went to directional trading.

**The edge we harvested** changed as the rules opened up. The broker quoted a skewed, volatility-scaled ladder and pulled its quotes around prints. The trader went from simple signals to event-gap trades on announced prints, flash fades, IPO bids at the top of the range sized to a small share of cash, and multi-venue routing with a lead-lag signal in week 8. For the finale we added a desk-tell model and a news scorer (section 5).

**How the allocation worked out.** Badly, for two reasons. First, we never used the breadth we paid for. Trader 3 never traded, broker 2 traded only in session 3, and trader 2 only in sessions 2 and 6. From session 4 on, almost all our activity came from one trader seat (trader_1, running several roles) and one broker (broker_1). Second, we spent **$365K on upgrades** mid-season, more than the license itself, and the two biggest ($325K in session 7) were never needed (section 3). We cannot value the license from our logs: they do not record our venue's fee income. In session 8 our own trader sent our venue one order.

## 2. Result, risk-adjusted

| Block | Conditions | Return | Score | Rank* | Fills / maker | P&L of our fills** | What drove it |
|---|---|---|---|---|---|---|---|
| S2 Oct 9 | long-only, 2 prints | +0.59% | +0.088 | 3 | 16 / 0% | +$466 | Mostly the market rising on shares we held |
| S3 Oct 16 | long-only, 2 earnings | +0.37% | −0.083 | 5 | 25 / 28% | +$122 | Just above do-nothing (−0.09) |
| S4 Oct 23 | shorts, ORCA IPO | −4.46% | −0.201 | 8 of 19 | 366 / 65% | −$163 | $40k Prime-brokerage upgrade |
| S5 Oct 29 | breakers, liquidation | −0.23% | −0.142 | 6 | 83 / 37% | +$4,366 | Reacted to only 1 of 3 events |
| S6 Nov 6 | VLTA IPO (no board) | — | — | — | 593 / 52% | −$13,397 | Broker long ~1,100 shares into −2.2% print |
| S7 Nov 13 | fees, latency, flashes | −29.93% | −0.420 | 4 of 18 | 320 / 59% | −$7,110 | $325k of upgrades; fees $7,034 |
| S8 Nov 20 | multi-venue, LUNA IPO | +0.19% | −0.026 | 9 of 18 | 1,573 / 82% | n/a | Trader hard stop at 6 minutes |
| Finale Dec 3 | 3 h, five venues (no board) | see below | — | — | 11,710 / 91% | ≈ +$0.8k | Inventory we carried in; trader silent from 14:13 |

<small>*Rank among real teams (test registrations removed). **Our fills marked to the house mid, IPO allocations included, excluding inventory carried in and upgrade costs. It isolates what our trading did. The week 8 tape shows the house venue only. Finale: both seats' logs, all five venues, marked to each venue's last price and after fees, so approximate.</small>

**Return and its variability.** Across the six scored blocks our mean return was **−5.58%** per block, with a standard deviation of **11.0%** and a median of −0.02%. That dispersion comes almost entirely from two purchases. Without the $40k and $325k upgrades, the per-block returns are roughly +0.59, +0.37, ≈−0.4, −0.23, ≈−0.6, +0.19%: mean ≈0.0%, standard deviation ≈0.43%. (Removing an upgrade adds its cost over a team equity of about $0.9–1.1M, which is what the −29.93% implies.) Underneath the headline numbers, the trading book was nearly flat. It beat the do-nothing line in S3 (−0.083 vs −0.09) and S5 (−0.142 vs −0.164) and fell below it in S4 (−0.201 vs −0.184).

**The finale's gain was inventory, not trading.** Broker_1's accounts rose 3.6% ($1.002M to $1.039M, maximum drawdown $8.3k) and trader_1's account on the primary rose 2.3% (maximum drawdown $2.8k). But $26.5k of the broker's $36.2k came from the primary venue, where it did not trade once; that is stock we carried in, in a market that rose. The broker's 11,331 fills (94% maker) added about $2.3k, and the trader's 379 fills lost about $1.5k.

**The risk we carried.** We were never liquidated and never breached a position limit. Our worst intra-block drawdowns from our own fills were S6: −$13.4k (the broker bought into a falling market and held about 1,100 long shares through the econ print); S7: −$7.4k (nearly equal to the $7,034 we paid in fees); and S8: −$5,094 on the trader seat, which tripped its hard stop. On Dec 3 we *loosened* a limit: carried stock already exceeded the trader's net cap, so minutes before the open we raised its caps from 1.5×/1.0× to 2.0×/1.6× of equity (gross/net) instead of selling. It paid only because the market rose. One caution on our own table: S7's 4th place is not a result. The score divides by volatility, so a large, volatile loss lands closer to zero than a small, steady one.

## 3. What the leaderboard taught us

**Where our model of the market was wrong.**

- **We assumed one price per stock. In the finale there were five.** Each venue ran its own prices and calendar. Within three seconds at 13:30, AAPL printed +8.2% on the primary and −7.3% on Group 8. Our trader read the primary's print and bought 162 AAPL near $199 on the other four venues, expecting $282. It could never sell at that price. The same assumption made the gate "correct" good prices into the primary's price band, and 141 orders were rejected. That tripped our reject-storm kill switch at 14:06:49 and 14:10:01.
- **One stuck order silenced the seat.** At 14:13 a TSLA flash order that no venue could fill lost its expiry and was proposed 14,618 times. Flash trades and stops rank above news and tells, and the seat sends one order per pass, so this order and a stuck NVDA stop starved both. Of our 231 tell trades, 229 came before 14:13. We traded 31 of 46 directional headlines before it and 4 of 98 after. The seat's health checks stayed green (connected, 0% rate-limited), because none of them asked whether the bot was still trading.
- **We treated capacity as free.** We bought a $175k locate desk and a $150k quota doubling without a measured constraint. Sessions 7–8 then showed zero borrow rejects and 0% rate-limited messages. The broker even kept its own 5 msg/s budget after the venue doubled it. A ratio score punishes paying for capacity you don't use: these two clicks were the season's largest drawdown.
- **Fees, not direction, decided thin trades.** In S7 fees ($7,034) were essentially our entire trading loss (−$7,110). The flash fader reacted to 9 of 9 flashes, but it demanded 415 bps of edge to clear two 200-bps fees, so it filled once. In S8 we paid $4,174 in fees, the second-highest of 18 teams, for +0.19%. 3-sigma paid $1,092 for 1,095 fills and made +0.88%.
- **Stops sized on nominal capital.** In S8 the trader's stops were set on $100k while the seat held $227k. Inventory carried in from S7 hit the soft stop at 15:45:43 and the hard stop at 15:46:10, and the seat sat out the rest of the block. The guard behaved as designed; the design was wrong.

**Opponents we failed to anticipate.** 2026Autumn 3 won S4, S5 and S7 and placed 3rd in S8, quoting 44–77% maker and acting on every event: steady, low-volatility, always present. That is exactly what the metric rewards. 3-sigma owned a venue and quoted it, with 740 of its 1,095 S8 fills on its own book, which is the license strategy we planned and did not execute. We expected activity to win. Steadiness did.

**What the shocks revealed.** The event logic worked where it ran: in S7 we sold 32 TSLA at $289.64 after the −9.1% print and covered at $285.10, and sold 40 AAPL at $227.03 after −5.3% and covered at $224.97. But it ran small and inconsistently: 1 of 3 events in S5, and in S6 the broker's inventory, not the trader, took the econ print. In S3 both prints were down and hit every long book, ours included.

**What the two IPOs revealed.** *VLTA* (S6, 2.4× oversubscribed): 171 shares on each of two seats. It broke issue ($34 to about $31) and the 4% listing stop cost $1,028. *LUNA* (S8, 1.77×): we bid 348 at the $52 top. It listed at $52 and ran to $63.28, and the latched kill switch sold at an average $62.51: +$2,180 gross, about +$1,550 after the primary venue's 400 bps. The profit was luck of timing, not design. Our log says 207 shares were allocated; the leaderboard says 199, a gap we have not resolved. Lesson: size the bid on the book's oversubscription, and plan the exit venue.

## 4. Another month: what we would change, ranked

1. **Govern purchases.** Buy an upgrade only against a binding constraint we have measured, with a written break-even. This one rule removes about 34 points of return and nearly all of our return dispersion.
2. **Trade each venue on its own prices, and expire every order.** Keep a mark, price band and calendar per venue; drop any order that fails to route three times; and alarm when a role keeps proposing but nothing fills. This cost us most of the finale's signals.
3. **Size stops on live equity and start every block flat.** Set each seat's stops as a share of its equity at the open, and sell carried inventory before the block. This lost S8 in six minutes, and in the finale it left our result to the market's direction.
4. **Cap broker inventory around scheduled prints.** Set a hard net cap per symbol and across the book, and flatten before every announced print. About $12.4k of S6's loss came from this.
5. **Trade only edge net of fees.** Require the expected edge to exceed the round-trip fee on the chosen venue, and push the trader toward resting orders.
6. **Use the seats we pay for, or don't buy them.** Give broker 2 and trader 2 distinct strategies, or move their capital to where it earns. Measure our venue's income so the license can be judged at all.

## 5. Evidence: the models, and how they did live

**Machine learning: desk tells.** *Features:* the size of the desk's small print (1–8 lots), and whether it is on the same side as the desk's previous small print in that stock. *Label:* the sign of the price move from the tell to 7 ticks later, before the desk unwinds. *Split:* by session; fitted on sessions 0–139 and tested on 140–199. *Out of sample:* **84.3%** of 29,247 calls (worst session 81.4%), against the `w9_starter.py` baselines of 50.1% (follow the tell's side) and 54.2% (10-tick momentum).

*Live:* the bot saw 19,013 tells, called 15,175 and traded 231, each in the called direction. Most were missed because of the starvation above, and 2,561 were skipped by our fee budget. The grader's rule is hidden from us, so we checked against our broker: the desk's 15–20-lot orders that hit its quotes 3–8 seconds after a call went the called way **210 of 311 times (68%)**, against 55% for following the tell's side. That beats the baseline but is well below 84%. The check is noisy, because one burst overlaps the next, but some of the gap may be real. The tells still lost about $2.2k: many of the exits were among the orders the price band rejected, and only 4 of 26 closed round trips made money.

**News.** A phrase-and-word lexicon with negation handling, about 30 µs a headline. On the 1,000 practice headlines it was right on **93.1%** of directional ones before tuning; after tuning it scored 100%, but that is in-sample. *Live:* of 193 headlines it scored 144 as directional and 49 as neutral. We traded 35 directional ones, with our net order on the scored side **35 of 35** times, and only 2 of 49 neutral ones. On the student venues the price moved the scored way within two minutes **47 of 59** times (80%). Median reaction was 1 ms. The model was good; the bot around it was not.

**Replay evidence.** We read the primary venue's official recording of the finale (13:10–14:26) with `scripts/replay_session.py`'s own loader and joined it to the trader's log. The tape's 31 trades by trader_1 match the log's 31 primary fills. Through the scenario events:

- *News:* 14 headlines on the primary, 12 directional. Within two minutes the primary's price moved the scored way 9 of 12 times. We sent orders on 9, all on the scored side, and the tape shows each one fill; neither neutral headline was traded. Of the three we missed, Alphabet (14:10) arrived while the reject-storm kill switch was on, Microsoft (14:21) came after the 14:13 stall, and the log gives no reason for Meta (13:59).
- *AAPL earnings (+8.2%, 13:29:58):* 13 buy orders went out within two minutes, none on the primary. They routed to the other venues, where AAPL was falling: the one-price bug in section 3.
- *TSLA flash (−1.09%, 14:13:01):* the order that stalled the seat. The flash role proposed 3,393 TSLA buys by the end of the tape and sent none. Through the market-wide econ print (+3.3%, 14:16:34) it proposed 565 more and the seat sent nothing at all, so we missed the print.
- *Five velocity halts:* zero orders into a halted symbol, zero `SYMBOL_HALTED` rejects.
- *Desk tells:* 2,880 desk prints on the primary; the model judged 972 small ones and called 745. Only 3 were traded there, because the primary charged takers 400 bps; the tell trades ran on the student venues.

Replaying the same tape into the current bot (`Phase5/demo/replay_dec3.py`, demo clip 1) reproduces the live news calls: Tesla +0.67 buy, Alphabet −0.33 sell, NVIDIA 0 no trade.

**What the trader did on Dec 3**, by half hour:

| | 13:10–13:30 | 13:30–14:00 | 14:00–14:30 | 14:30–15:00 | 15:00–15:30 | 15:30–16:00 |
|---|---|---|---|---|---|---|
| Orders sent | 280 | 526 | 363 | 5 | 14 | 1 |
| Orders dropped (no venue could fill) | 0 | 4,139 | 5,837 | 7,522 | 8,044 | 9,714 |
| Tell trades | 120 | 81 | 28 | 0 | 2 | 0 |
| Headlines received | 19 | 34 | 34 | 34 | 33 | 39 |

**The rest of the block.** Both seats stayed connected from open to close with no restart, and we stayed flat in ARENA10 by design (zero orders, so no margin call was possible).
