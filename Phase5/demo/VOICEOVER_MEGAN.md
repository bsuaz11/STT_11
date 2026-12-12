# Voiceover: Megan, the broker (clips 5–8, about 3¼ minutes)

*Italic lines say what is on screen when you say the next part.*

## Clip 5. The broker quoting, filling, and its guards (~1:45)

*The screen opens; the "Connected" and "Venue fees" lines.*

> This is our second bot, the broker. It's a market maker: it keeps a buy price and a sell price in every stock, and earns the gap between them when other people trade with it. It's running on a local copy of the course exchange, where a script sends it order flow. First it reads the venue's fees: takers pay 15 basis points and makers earn 10, so it never quotes a half-spread narrower than 10.

*The Quoted AAPL lines and the green Fill lines.*

> Each "Quoted" line is a decision: the buy and sell price it posts around its estimate of the stock's value, at least 30 basis points wide. Each green line is a fill, and nearly all of them are people trading against our resting quotes.

*The red POSITION STOP NFLX line.*

> Here's a risk guard. Netflix fell more than 2 percent against the shares we held, so the position stop fires: it stops quoting Netflix for a minute and tries to sell.

*The AAPL fills, then the yellow Toxic and Widening lines.*

> Now the script's house desk starts selling Apple just before the price drops, like a desk that knows the news. Five seconds after every fill the broker checks whether the price moved against it. After six fills the desk's trades average more than 15 basis points against us, so the broker flags it as toxic and doubles its Apple spread for 30 seconds.

*Point at the monitor.*

> The monitor shows the broker's equity, session P&L, and every position. As it builds up Apple, it shifts both prices down so it's more likely to sell than buy.

*Type kill; the red KILL lines appear. Then release.*

> And the kill switch: within a tick the broker pulls every quote. Releasing it starts quoting again.

## Clip 6. What the broker did on Dec 3 (~0:50)

*The fees section.*

> This is the broker in the finale, from its own log. Each venue set its own fees. The main venue made market makers pay 100 basis points, so the broker didn't quote there at all. It quoted on the four student venues.

*Fills and toxic flow.*

> It got 11,331 fills, 94 percent as the maker. It flagged the house desk as toxic within the first minute, and widened a stock's spread 410 times after a desk fill.

*Risk guards.*

> It had 83 position stops. The weak spot: a stop re-sent its sell order until it filled, over 8,000 times, which used up our message limit.

*P&L.*

> Its trading made 2,293 dollars after fees. Its accounts rose 3.6 percent, but most of that was on the main venue, where it never traded: stock it already held, rising.

## Clip 7. Dec 3 for the team (~0:25)

*The uptime and futures lines.*

> Across the whole team, both bots stayed connected for the full three hours, with no restarts and no liquidation. We stayed flat in the ARENA-10 futures on purpose, so there was never a margin call.

*The P&L lines.*

> The trader's own trades lost about 1,500 dollars, and the broker's made about 2,300. So the result was mostly the market, not our trading.

## Clip 8. The tests (~0:20)

*The test results.*

> All 420 tests pass, and GitHub runs them again on every push. These last ones check our message schemas: zero quantity, a missing field, the wrong type, or an unknown message is rejected before the bot acts on it.
>
> Next, Hannah walks through the code that makes these decisions.
