# Brett's demo script (2:00–6:30, about 4½ minutes)

**Do** = what to type or point at. Everything else is what to say.

## Set up before recording

1. Open Terminal full screen, font 16 or larger, and run `cd ~/STT_Base/STT_11`.
2. Rehearse once with `Phase5/demo.sh`, then `Phase5/demo.sh stop`.

The bot takes about 25 seconds to make its first trade. Start talking as soon as you press Enter.

## Part 1. The bot running (2:00–3:50)

**Do:** type `Phase5/demo.sh` and press Enter.

> I'm Brett. I built and ran the trading bots and the risk layer. The tournament is over, so this is our real Dec 3 trader running against a local copy of the course exchange, with a script playing the house desk and the news feed.
>
> The top is the bot's live log, and the middle is our monitor: equity, P&L, positions and risk state. At the top you can see it connect.

**Do:** wait for the first blue `TELL` line (about 25 seconds in). Point at it.

> There's its first decision. The house desk makes small trades that hint at a big order coming a few seconds later. The desk just bought one share, on the same side as its last small trade. Our model says that means follow it, so the bot buys six, and sells them a few seconds later, before the desk unwinds.
>
> We learned that rule from 140 practice sessions. On 60 sessions it had never seen, it was right 84 percent of the time. The baselines were 50 and 54.

**Do:** point at the two `NEWS` lines.

> Next, two headlines. A new chief financial officer scores zero, so it doesn't trade. "Beats estimates and raises guidance" scores plus one, so it buys 27 shares, one millisecond after the headline.

**Do:** click the bottom pane, type `Phase5/demo.sh kill`, press Enter. Point at the red lines, then at `KILL:manual flatten` in the panel.

> Now a risk guard. I'm pulling the kill switch by hand. The bot sees it within a tick, sells its whole Apple position, and won't send anything new until I release it.

**Do:** type `Phase5/demo.sh release`.

## Part 2. A guard firing for real (3:50–5:10)

**Do:** type `Phase5/demo.sh stop`, then `Phase5/demo.sh dec3`.

> That was me pulling it. This is the real log from the Dec 3 tournament, where a guard fired on its own.
>
> At 2:06 the bot wants to sell two shares of Netflix at 730.

**Do:** point at `Gate: sell NFLX 2 @ 730.49 -> 2 @ 814.55`.

> But our own risk gate changes the price to 814, and the venue rejects it for being outside its price band. It keeps retrying, and after 29 rejects the reject-storm guard shuts the bot off for about 90 seconds.
>
> So the guard worked. But the cause was our bug. On Dec 3 there were five venues, and each had its own prices. Our code kept one price per stock, the main venue's. At 1:30, Apple jumped 8 percent on the main venue and dropped 7 percent on another one, within three seconds. Our bot thought that was one event.

## Part 3. What it cost (5:10–6:30)

**Do:** type `Phase5/demo.sh results`. Point down the "sent" column, then "dropped".

> Here's the cost. Each row is ten minutes: orders sent, then orders dropped. We trade normally for the first hour. Then at 2:13, one Tesla order that can't fill gets stuck. The bot sends one order at a time, and that order ranks above tells and news, so it blocks everything behind it. Sent goes to zero, and it stays near zero for the rest of the block.
>
> 229 of our 231 tell trades came before that moment. And our monitor still said everything was healthy, because we were connected and never rate limited. Nothing checked whether we were still trading.

**Do:** point at the P&L lines.

> On P&L, our broker's accounts finished up 3.6 percent. But most of that came from a venue where it didn't trade once. It's stock we already held, going up. Our trader's own trades lost about fifteen hundred dollars.
>
> So the models worked, and the bot around them didn't. Megan will show how we test it.

## Your part of the closing (7:45–9:30)

> If we had another month, the first thing I'd fix in the bot is to give every venue its own prices and put an expiry on every order. That one change would have given us back most of the last two hours of the finale.

## If something goes wrong

- **Nothing in the top pane after 40 seconds:** `Phase5/demo.sh stop`, then start again.
- **`tmux` mouse clicks don't switch panes:** press Ctrl-B, then the down arrow.
- **You run long:** skip the P&L paragraph in Part 3. The postmortem table covers it.

## Likely questions

| Question | Answer | Where |
|---|---|---|
| Why does one stuck order block the rest? | Each pass returns the first role that wants an order: flash, news, tells, and so on. Stops come before all of them. | `team/trader.py:455` |
| Why did the flash order never expire? | When no venue can take it, the try count goes back down, and the age check only runs after the first try. | `team/trader.py:994`, `1431` |
| Where is the wrong price band? | The gate clamps to the primary's price even when the order is going to another venue. | `team/trader.py:1380` |
| Why didn't you trade the futures? | We chose to stay flat: no edge there, and a margin call fails that check. | `SKIP_SYMBOLS` in `team/trader.py` |
| Was the tell model really 84% live? | We can't see the hidden rule. Our best check says about 68%, and it's a noisy one. | `Phase5/results/finale_dec3.txt` |
| Why did you raise the leverage limits on Dec 3? | Stock we carried in was already over the cap, so every buy was blocked. Selling first would have been better. | `team/risk.py:82` |
