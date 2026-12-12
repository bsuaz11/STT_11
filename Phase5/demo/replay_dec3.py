#!/usr/bin/env python
"""Phase 5 — replay the Dec 3 tape to our trader, and wait for it first.

    python Phase5/demo/replay_dec3.py [TAPE] [--speed 3] [--port 8798]

Serves the recorded Dec 3 market (the primary venue, 13:10-14:26 CT) as a
local exchange through scripts/replay_session.py, but holds the first message
until a client connects, so the bot sees SESSION_OPEN. Start the trader with
EXCHANGE_URL=ws://127.0.0.1:<port>. A replay only plays the market back: it
ignores our orders, so nothing new fills. The tape's own Dec 3 fills of
stt_11_trader_1 come through as fills.
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import replay_session

TAPE = ROOT / "Phase5" / "session_week10_20261203_191018_market.jsonl.gz"


class WaitingReplay(replay_session.ReplayServer):
    """Starts the stream only once the first client is connected."""

    async def stream(self) -> None:
        while not self.clients:
            await asyncio.sleep(0.2)
        await asyncio.sleep(1.0)            # let the bot finish its handshake
        await super().stream()


def main() -> None:
    ap = argparse.ArgumentParser(description="Replay the Dec 3 tape to our bot")
    ap.add_argument("tape", nargs="?", default=str(TAPE))
    ap.add_argument("--speed", type=float, default=3.0)
    ap.add_argument("--port", type=int, default=8798)
    a = ap.parse_args()
    path = pathlib.Path(a.tape)
    if path.suffix == ".gz":                # replay_session.load reads plain JSONL
        plain = pathlib.Path(tempfile.mkdtemp()) / path.stem
        with gzip.open(path) as fh:
            plain.write_bytes(fh.read())
        path = plain
    server = WaitingReplay(replay_session.load(str(path)), a.speed, loop=False)
    try:
        asyncio.run(server.run(a.port))
    except KeyboardInterrupt:
        print("\n  replay stopped")


if __name__ == "__main__":
    main()
