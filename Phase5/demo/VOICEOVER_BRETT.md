# Voiceover: Brett, the trader (clips 1–4, about 3½ minutes)

*Italic lines say which piece of the edited clip is playing, and what is on screen when you say the next part. Each piece's length is roughly how long the words take to say at an easy pace. If you run long, hold the last frame of the piece a little longer.*

## Clip 1. The trader on the real Dec 3 market (~1:15)

### Piece 1 (~45 s): start of recording to `TELL META … desk bought 1 (agree +1) -> buy 2 @ 588.19`

*The screen opens: log at the top, monitor in the middle.*

> Hi this is Brett, our team was STT_11. We ran two bots, a trader and a broker. I'll show the trader, and Megan will show the broker. Here our real trader is connected to a replay of the December 3rd finale market. The top pane is its log, and the middle is a monitor built from the decision log it writes.

*The first TELL lines: `TELL AAPL on primary: desk bought 1 (agree -1) -> sell 5`. Add a freeze frame here if you need the time.*

> One way that our bot trades, is before the house trading desk works a big order, it makes a tiny trade, which we call a tell. Our model reads the tell's size, and whether it's on the same side as the desk's last small trade. You can see this occuring throughout the decision log for various tickers. In this clip you can see that the tell indicates the size of the desk's order, whether the side agrees or disagrees with the desk's last trade, and +1 or -1, whether to follow or fade the trade. The bot then places a corresponding IOC order. 

### Piece 2 (~10 s): `TELL TSLA … buy 6 @ 227.77` to `TELL AMD … sell 9 @ 160.78`

*The Tesla headline, the two red stale-feed lines, then `buy 26`.*

> Live news too. "Tesla doubles device capacity" scores plus 0.67, so it buys. The red lines are a guard: data paused, trading stopped, then resumed.

### Piece 3 (~10 s): `TELL META … buy 2 @ 590.48` to `TELL MSFT … sell 4 @ 368.72`

*The Alphabet headline, then `sell 18`.*

> "Alphabet raises prices as unit sales slump" scores negative, so it sells within a fraction of a second.

### Piece 4 (~5 s): `TELL NFLX … sell 1 @ 846.00` to `TELL GOOGL … sell 8 @ 181.62`

*`NEWS NVDA: not trading`.*

> NVIDIA's ad platform in nine more languages scores zero, so no trade.

## Clip 2. Orders filling, and the kill switch (~1:00)

### Piece 1 (~12 s): start of recording, until `Connected to ws://127.0.0.1:8799` is showing

*The screen opens.*

> A replay ignores our orders, so here's the same trader on a local copy of the course exchange. A script plays the house desk and sends two headlines.

### Piece 2 (~30 s): 2 s before `TELL AAPL … desk bought 1 (agree +1) -> buy 6`, to 10 s after `NEWS fill on primary: buy 27 AAPL`

*The TELL line, the fill, then the TELL exit.*

> The desk buys one share, the same way as before, so the bot buys six. They fill, and it sells them a few seconds later.

*The two NEWS lines.*

> A new finance chief scores zero, so no trade. "Beats estimates and raises guidance" scores plus one, so it buys 27 shares, one millisecond after the headline.

*Point at the monitor.*

> The monitor shows equity, P&L, positions, and the risk state.

### Piece 3 (~7 s): typing `kill`, to 3 s after `KILL SWITCH flatten AAPL: ended the news trade`

*The red KILL lines.*

> I trip the kill switch by hand. Within a tick, the bot sells all its Apple and blocks new orders.

### Piece 4 (~5 s): typing `release`, to 2 s after `KILL SWITCH released [manual]`

*The yellow released line.*

> Releasing it puts the bot back to normal.

## Clip 3. A guard firing for real on Dec 3 (~0:45)

### One piece: the full output on screen, until you finish talking

*The Dec 3 log lines at the top.*

> This guard fired by itself in the finale. At 2:06 the bot tries to sell Netflix at 730. Our price gate moves it to 814, and the venue rejects it. After 29 rejects in 30 ticks, the reject-storm guard shuts the trader off, and it comes back 90 seconds later.

*The table of ten-minute windows below.*

> The cause was our bug. Each of the five venues had its own prices, but our code kept one price per stock. At 2:13 one order that no venue could fill got stuck at the front of the queue, so orders sent drop to almost zero. Every row after that is orders we wanted but never sent.

## Clip 4. The tell and news models (~0:30)

### One piece: from the tell table and `OUT-OF-SAMPLE` block on screen, to about 15 s after the news table appears

*The learned table, then the out-of-sample block.*

> The tell model is this table. We trained it on sessions 0 to 139 and tested it on 140 to 199. On those it was right 84.3 percent of the time, against 50.1 and 54.2 for the course's two baselines.

*The news table.*

> On the 1,000 practice headlines the news scorer gets every directional headline right and trades none of the neutral ones. That's partly because we tuned it on this set; before tuning it was 93 percent. Megan, over to you.
