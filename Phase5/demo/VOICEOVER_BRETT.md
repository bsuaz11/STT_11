# Voiceover: Brett, the trader (clips 1–4, about 3½ minutes)

*Italic lines say what is on screen when you say the next part.*

## Clip 1. The trader on the real Dec 3 market (~1:15)

*The screen opens: log at the top, monitor in the middle.*

> We're STT_11. Our team ran two bots, a trader and a broker. I'll show the trader, and Megan will show the broker. Here our real trader is connected to a replay of the December 3rd finale market. The top pane is its log, and the middle is a monitor built from the decision log it writes.

*The "Connected" line, then the first TELL lines.*

> It connects, and the session opens. Before the house trading desk works a big order, it makes a tiny trade, which we call a tell. Our model reads the tell's size, and whether it's on the same side as the desk's previous small trade. This line says the desk bought one share, the opposite way to last time, so the model calls a sale, and the bot sells five a tenth of a tick later.

*The Tesla headline, then Alphabet and NVIDIA.*

> The finale also had live news. "Tesla doubles flagship device capacity on strong demand" scores plus 0.67, so the bot buys straight away. "Alphabet raises prices again as unit sales slump" scores negative, so it sells. "NVIDIA ad platform available in nine more languages" scores zero, so it doesn't trade.

*The red stale-feed line, if it's in your cut.*

> That red line is a risk guard: when market data stops, trading stops until it comes back.

## Clip 2. Orders filling, and the kill switch (~1:00)

*The local run starts.*

> A replay ignores our orders, so here's the same trader on a local copy of the course exchange, where a script plays the house desk and sends two headlines.

*The TELL line, the fill, then the TELL exit.*

> The desk buys one share, the same way as before, so the bot buys six. They fill, and it sells them a few seconds later.

*The two NEWS lines.*

> A new chief financial officer scores zero: no trade. "Beats estimates and raises guidance" scores plus one, so it buys 27 shares within a millisecond.

*Point at the monitor.*

> The monitor shows equity, P&L, positions, the risk state, and the last minute's orders, fills and rejects.

*Type kill; the red KILL lines appear. Then release.*

> Now I trip the kill switch by hand. Within a tick the bot sells its whole Apple position and blocks every new order, and the monitor shows "KILL: manual, flatten". Releasing it puts the bot back to normal.

## Clip 3. A guard firing for real on Dec 3 (~0:45)

*The Dec 3 log lines.*

> This guard fired by itself in the finale. At 2:06 the bot tries to sell Netflix at 730. Our price gate moves it to 814, and the venue rejects it. After 29 rejects in 30 ticks, the reject-storm guard shuts the trader off, and it comes back 90 seconds later.

*The table of ten-minute windows.*

> The cause was our bug. Each of the five venues had its own prices, but our code kept one price per stock. At 2:13 one order that no venue could fill got stuck at the front of the queue, so the orders sent drop to almost zero. Every row from then on is orders we wanted but never sent.

## Clip 4. The tell and news models (~0:30)

*The learned table, then the out-of-sample block.*

> The tell model is this table. We trained it on sessions 0 to 139 and tested it on 140 to 199. On those it was right 84.3 percent of the time, against 50.1 and 54.2 for the course's two baselines.

*The news table.*

> On the 1,000 practice headlines the news scorer is right on every directional headline and trades none of the neutral ones. That's partly because we tuned it on this set; before tuning it was 93 percent. Megan, over to you.
