#!/usr/bin/env python
"""
Phase5/finale_smoke.py — the real trader seat against a local week-10 venue,
with a stand-in house desk and a NEWS headline, end to end over the socket.

    PYTHONPATH=engine:. python Phase5/finale_smoke.py [--port 8799] [--seconds 75]

The house desk exists only on the hosted venue, so this script plays it: a
client called "house_desk" sends small marketable orders against a resting
market maker ("smoke_mm"), and the script broadcasts a NEWS session event.
The trader (python -m team.trader, stt_11_trader_1's roles, no extra venues)
must: see the desk's prints, call the second tell, send its IOC within a tick,
exit it, and trade the directional headline but not the routine one.
Checks the trader's log and exits non-zero if any step is missing.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "engine")]
os.environ.setdefault("SEASON_DIR", str(ROOT / "season"))
os.environ.setdefault("SEASON_PERSIST", "false")
os.environ.setdefault("GAME_WEEK", "10")

SYM = "AAPL"


async def client(port: int, team: str, on_msg=None):
    import websockets
    from shared.messages import Handshake
    ws = await websockets.connect(f"ws://127.0.0.1:{port}")
    await ws.send(Handshake(team_id=team, role="trader", level=1, token="").model_dump_json())

    async def pump():
        async for raw in ws:
            if on_msg is not None:
                on_msg(json.loads(raw))
    asyncio.get_running_loop().create_task(pump())
    return ws


async def order(ws, team, side, qty, px, kind="limit"):
    from shared.messages import PlaceOrder
    await ws.send(PlaceOrder(team_id=team, symbol=SYM, side=side, order_type=kind,
                             price=round(px, 2), quantity=qty).model_dump_json())


async def run(port: int, seconds: float, log: pathlib.Path) -> int:
    import websockets
    from exchange.server import ExchangeServer
    from shared.messages import SessionEvent

    server = ExchangeServer()
    async with websockets.serve(server.handle_client, "127.0.0.1", port):
        loops = [asyncio.create_task(c) for c in (server._book_snapshot_loop(), server._leaderboard_loop(),
                                                  server._price_tick_loop())]
        env = {**os.environ, "TEAM_ID": "stt_11_trader_1", "EXCHANGE_URL": f"ws://127.0.0.1:{port}",
               "TRADER_VENUES": "none", "TRADER_ROLES": "tells,news,probe",
               "PYTHONPATH": f"{ROOT / 'engine'}:{ROOT}", "DECISION_LOG": str(log.parent)}
        with open(log, "w") as fh:  # noqa: ASYNC230 — setup, before the event loop matters
            trader = subprocess.Popen([sys.executable, "-m", "team.trader"], cwd=ROOT, env=env,  # noqa: ASYNC220
                                      stdout=fh, stderr=subprocess.STDOUT)
        try:
            ref: dict[str, float] = {}

            def book(m):
                if m.get("type") == "book_snapshot" and m.get("symbol") == SYM and m.get("ref_price"):
                    ref["px"] = float(m["ref_price"])
            mm = await client(port, "smoke_mm", book)
            desk = await client(port, "house_desk")
            await asyncio.sleep(2)
            await server.open_session()
            while not server.session_open or server.auction_phase:
                await asyncio.sleep(0.5)
            await asyncio.sleep(2)

            async def quote():
                px = ref.get("px") or 100.0
                await order(mm, "smoke_mm", "buy", 60, px * 0.999)
                await order(mm, "smoke_mm", "sell", 60, px * 1.001)

            async def tell(side, qty):
                await quote()
                await asyncio.sleep(0.3)
                px = ref.get("px") or 100.0
                await order(desk, "house_desk", side, qty, px * (1.01 if side == "buy" else 0.99), "ioc")

            await tell("buy", 1)            # first small print: no call
            await asyncio.sleep(4)
            await tell("buy", 1)            # size 1, same side: the call is BUY
            await asyncio.sleep(1.5)
            await quote()
            await asyncio.sleep(10)         # the exit
            await quote()
            await server._broadcast(SessionEvent(event="NEWS", message="",
                data={"symbol": SYM, "headline": "Acme Corp names new chief financial officer",
                      "source": "Smoke Wire", "id": "n-routine"}))
            await asyncio.sleep(3)
            await server._broadcast(SessionEvent(event="NEWS", message="",
                data={"symbol": SYM, "headline": "Acme beats estimates and raises guidance",
                      "source": "Smoke Wire", "id": "n-up"}))
            for _ in range(int(max(0, seconds - 25) // 2)):
                await quote()
                await asyncio.sleep(2)
        finally:
            trader.terminate()
            trader.wait(10)
            for t in loops:
                t.cancel()

    text = log.read_text()
    checks = {
        "tell call -> buy": r"TELL AAPL on primary: desk bought 1 \(agree \+1\) -> buy",
        "tell order sent": r"Order: IOC buy \d+ AAPL",
        "tell exit": r"TELL exit AAPL on primary: sell",
        "routine headline passed": r"NEWS AAPL: not trading \(no direction",
        "directional headline bought": r"NEWS AAPL on primary: buy \d+",
        "news reaction timed": r"NEWS AAPL reaction: order sent \d+ ms",
    }
    bad = 0
    for name, pat in checks.items():
        ok = re.search(pat, text) is not None
        bad += not ok
        print(f"  {'OK ' if ok else 'MISSING'}  {name}")
    for line in text.splitlines():
        if re.search(r"TELL|NEWS|Order: IOC|Traceback|ERROR", line):
            print("   |", line[:160])
    print(f"log: {log}")
    return 1 if bad else 0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8799)
    ap.add_argument("--seconds", type=float, default=75)
    ap.add_argument("--log", default=str(pathlib.Path(tempfile.mkdtemp()) / "stt_11_trader_1.log"))
    a = ap.parse_args()
    sys.exit(asyncio.run(run(a.port, a.seconds, pathlib.Path(a.log))))


if __name__ == "__main__":
    main()
