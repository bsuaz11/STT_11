# Voiceover: Megan (clips 4–7, about 2¼ minutes)

*Italic lines say what is on screen when you say the next part.*

## Clip 4. How Dec 3 went

*The top lines: uptime and futures.*

> This is our summary of the finale, built from the bot's own logs. Both bots stayed connected for the whole three hours, with no restarts and no liquidation. We stayed flat in the ARENA-10 futures on purpose: zero orders, so there was never a margin call.

*The table of ten-minute windows.*

> Each row is ten minutes: orders sent, orders dropped, tells our model called, and headlines. For the first hour the bot trades normally. Then at 2:13 one order gets stuck. No venue could fill it, and it never expired. The bot sends one order at a time, and this one ranked above tells and news, so it blocked everything behind it. Sent drops to almost zero and dropped climbs into the thousands. 229 of our 231 tell trades came before 2:13.

*The P&L lines.*

> On P&L, our broker's accounts rose 3.6 percent, but most of that came from a venue where it didn't trade at all. That's stock we already held, rising with the market. The trader's own trades lost about fifteen hundred dollars. So the result was mostly the market, not our trading.

## Clip 5. The tell model

*The learned table.*

> This is the tell model, retrained from scratch in about two seconds. The table is the whole model: for each tell size, and for whether the tell agrees with the desk's previous small trade, it says follow, fade, or no call.

*The out-of-sample block.*

> We trained it on sessions 0 to 139 and tested it on sessions 140 to 199, which it never saw. On those it called the move correctly 84.3 percent of the time. The two baselines from the course's starter file score 50.1 and 54.2. The worst test session was still 81.4 percent.

## Clip 6. The news model

*The practice-set table.*

> This is our news scorer on the 1,000 practice headlines. It scores each one in about three hundredths of a millisecond. At our threshold of 0.3 it gets every directional headline right and trades none of the neutral ones. To be honest, that's partly because we tuned it on this same set; before tuning it was 93 percent. The bars were 65 percent right, and trading under 40 percent of the neutral ones.

## Clip 7. The tests

*The test results.*

> Finally, the tests: all 420 pass, and GitHub runs them again on every push. These last ones check our message schemas. A message with zero quantity, a missing field, the wrong type, or an unknown message type is rejected before the bot acts on it.
>
> Next, Hannah walks through the code that makes these decisions.
