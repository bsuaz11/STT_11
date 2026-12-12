#!/usr/bin/env python
"""
Phase5/demo/broker_local.py — the real broker seat (team/broker.py) quoting a
local week-10 venue, with order flow for it to trade against.

    PYTHONPATH=engine:. python Phase5/demo/broker_local.py [--port 8797] [--seconds 420]

The hosted venue's house bots don't exist locally, so this script plays them:

    retail_flow   small market orders on both sides, at random: the flow a
                  market maker earns its spread from
    house_mm      a wider resting quote (±MM_BPS) that the broker's exits can
                  trade against; the broker's tighter quote gets the flow first
    house_desk    from DESK_START seconds in, sells AAPL while the script walks
                  AAPL's price down: a desk that knows the move is coming.
                  Its fills mark out against the broker, so the toxic-flow
                  guard should catch it and widen AAPL

Nothing reaches the hosted arena: the broker's EXCHANGE_URL is localhost and
no token is used. The broker's log and decision log go to --log's directory.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import pathlib
import random
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "engine")]
os.environ.setdefault("SEASON_DIR", str(ROOT / "season"))
os.environ.setdefault("SEASON_PERSIST", "false")
os.environ.setdefault("GAME_WEEK", "10")

FLOW_SYMS = ("AAPL", "MSFT", "NVDA")
MM_SYMS = FLOW_SYMS
MM_BPS = 40
MM_QTY = 60
DESK_START = 60          # seconds after the open
DESK_SECONDS = 22
DESK_DRIFT = 0.0007       # AAPL's price walks down 0.07% a second
DESK_QTY = 5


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


async def ioc(ws, team: str, sym: str, side: str, qty: int, ref: float) -> None:
    from shared.messages import PlaceOrder
    px = ref * (1.01 if side == "buy" else 0.99)
    await ws.send(PlaceOrder(team_id=team, symbol=sym, side=side, order_type="ioc",
                             price=round(px, 2), quantity=qty).model_dump_json())


async def limit(ws, team: str, sym: str, side: str, qty: int, px: float) -> None:
    from shared.messages import PlaceOrder
    await ws.send(PlaceOrder(team_id=team, symbol=sym, side=side, order_type="limit",
                             price=round(px, 2), quantity=qty).model_dump_json())


async def run(port: int, seconds: float, log: pathlib.Path) -> None:
    import websockets
    from exchange.server import ExchangeServer

    server = ExchangeServer()
    async with websockets.serve(server.handle_client, "127.0.0.1", port):
        loops = [asyncio.create_task(c) for c in (server._book_snapshot_loop(), server._leaderboard_loop(),
                                                  server._price_tick_loop())]
        env = {**os.environ, "TEAM_ID": "stt_11_broker_1", "EXCHANGE_URL": f"ws://127.0.0.1:{port}",
               "EXCHANGE_URLS": f"ws://127.0.0.1:{port}", "BROKER_VENUES": "",
               "PYTHONPATH": f"{ROOT / 'engine'}:{ROOT}", "DECISION_LOG": str(log.parent)}
        with open(log, "w") as fh:  # noqa: ASYNC230 — setup, before the event loop matters
            broker = subprocess.Popen([sys.executable, "-m", "team.broker"], cwd=ROOT, env=env,  # noqa: ASYNC220
                                      stdout=fh, stderr=subprocess.STDOUT)
        try:
            rng = random.Random(11)
            flow = await client(port, "retail_flow")
            desk = await client(port, "house_desk")
            mm_live: list[tuple[str, str]] = []
            mm = await client(port, "house_mm", lambda m: m.get("type") == "order_ack" and m.get("quantity")
                              and mm_live.append((m["order_id"], m["symbol"])))
            await asyncio.sleep(3)
            await server.open_session()
            while not server.session_open or server.auction_phase:
                await asyncio.sleep(0.5)
            start = asyncio.get_running_loop().time()

            async def desk_run():
                await asyncio.sleep(DESK_START)
                aapl = server.registry.securities["AAPL"]
                for _ in range(DESK_SECONDS):
                    aapl["current_price"] *= 1 - DESK_DRIFT    # the move the desk knows is coming
                    await ioc(desk, "house_desk", "AAPL", "sell", DESK_QTY, server.ref_prices["AAPL"])
                    await asyncio.sleep(1)
            async def mm_run():
                from shared.messages import CancelOrder
                while True:
                    for oid, sym in mm_live[:]:
                        await mm.send(CancelOrder(team_id="house_mm", order_id=oid, symbol=sym).model_dump_json())
                    mm_live.clear()
                    for sym in MM_SYMS:
                        ref = server.ref_prices[sym]
                        await limit(mm, "house_mm", sym, "buy", MM_QTY, ref * (1 - MM_BPS / 1e4))
                        await limit(mm, "house_mm", sym, "sell", MM_QTY, ref * (1 + MM_BPS / 1e4))
                    await asyncio.sleep(3)
            tasks = [asyncio.create_task(desk_run()), asyncio.create_task(mm_run())]
            while asyncio.get_running_loop().time() - start < seconds:
                sym = rng.choice(FLOW_SYMS)
                ref = server.ref_prices.get(sym)
                if ref:
                    await ioc(flow, "retail_flow", sym, rng.choice(("buy", "sell")), rng.randint(3, 12), ref)
                await asyncio.sleep(rng.uniform(0.6, 1.4))
            for task in tasks:
                task.cancel()
        finally:
            broker.terminate()
            broker.wait(10)
            for loop in loops:
                loop.cancel()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8797)
    ap.add_argument("--seconds", type=float, default=420)
    ap.add_argument("--log", default=str(pathlib.Path(tempfile.mkdtemp()) / "stt_11_broker_1.log"))
    a = ap.parse_args()
    asyncio.run(run(a.port, a.seconds, pathlib.Path(a.log)))


if __name__ == "__main__":
    main()
