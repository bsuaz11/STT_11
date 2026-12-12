# Voiceover: Brett (clips 1–3, about 4½ minutes)

*Italic lines say what is on screen when you say the next part.*

## Clip 1. The bot on the real Dec 3 market

*The screen opens: log at the top, monitor in the middle.*

> This is STT_11's trading bot. We're replaying the real market tape from the December 3rd finale, and our actual trader is connected to it. The top pane is the bot's log. The middle pane is our monitor, which reads the decision log the bot writes as it goes.

*The "Connected" line, then "Session open".*

> It connects and sees the session open.

*The first TELL lines.*

> Each venue had a house trading desk. Before it works a big order, it makes a tiny trade, one to eight shares, which we call a tell. Our model reads two things: how big the tell is, and whether it's on the same side as the desk's previous small trade. That decides whether the big order is coming in the same direction or the opposite one.
>
> This line says the desk bought one share, on the opposite side to its last small trade, so our model says the big order will be a sale and the bot sells five. A tenth of a tick after the tell, the order is out. Every line like this is a decision, with the reason written next to it.

*The first NEWS lines, Tesla.*

> The finale also had a live news tape. Here's a real headline: "Tesla doubles flagship device capacity on strong demand." Our scorer gives it plus 0.67, which is a buy, and the order goes out right away. The log records exactly how long it took.

*The red stale-feed line flashes on and off, if it's in your cut.*

> That red line is one of our risk guards. If market data stops for too long, the bot stops trading. Data paused for a moment, the guard fired, and it cleared as soon as data came back.

*The Alphabet and NVIDIA headlines.*

> "Alphabet raises prices again as unit sales slump" scores negative, so it sells. "NVIDIA ad platform available in nine more languages" scores zero. That's routine news, so it doesn't trade. Not trading the headlines that have no direction is half of what was graded.
>
> One limit of a replay: it plays the market back but ignores our orders, so nothing new fills here. For that we go to a live exchange.

## Clip 2. Fills, P&L and the kill switch

*The local run starts.*

> This is the same trader against a local copy of the course exchange. A small script plays the house desk and sends two headlines, so this time the orders really fill.

*The TELL line, the fill, then the TELL exit.*

> The desk buys one share, on the same side as before. Our model says follow it, so the bot buys six. They fill, and a few seconds later it sells them, before the desk's big order is over and the desk starts unwinding.

*The two NEWS lines.*

> Then two headlines. A new chief financial officer scores zero, so no trade. "Beats estimates and raises guidance" scores plus one, so it buys 27 shares, one millisecond after the headline arrived.

*Point at the monitor.*

> The monitor shows equity, session P&L, cash, every position, the risk state, and what happened in the last minute: signals, orders, fills, anything the risk gate blocked, and rejects.

*Type the kill command; the red KILL lines appear.*

> Now the kill switch. I trip it by hand from the bottom pane. Within a tick the bot sees it, sells the whole Apple position, and blocks every new order. The monitor's risk line changes to "KILL: manual, flatten".

*Type release.*

> Releasing it puts the bot back to normal.

## Clip 3. A guard firing for real on Dec 3

*The Dec 3 log lines.*

> That was a guard I fired by hand. This one fired by itself during the finale. At 2:06 the bot tries to sell two Netflix shares at 730. Our own risk gate moves the price to 814, and the venue rejects it for being outside its price band. The bot keeps retrying. After 29 rejects in 30 ticks, the reject-storm guard shuts the bot off, and it turns itself back on about 90 seconds later.
>
> The guard did its job, but the cause was our bug. The finale had five venues, and each one had its own prices. Our code kept one price per stock, taken from the main venue. On another venue Netflix was much lower, so the gate pushed the price to where the main venue was. Megan will show what that cost us.
