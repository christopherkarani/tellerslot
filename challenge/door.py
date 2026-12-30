#!/usr/bin/env python3
"""The way in to the challenge from the internet. One line in, one answer out, and as many as you like on one connection.

It runs as the Linux user of the agent, so a player is the agent. It decides nothing about a request. It only keeps one
player from taking all of the machine.

usage: door.py GATE_SOCKET PORT
"""
import asyncio
import collections
import ipaddress
import sys
import time

GATE, PORT = sys.argv[1], int(sys.argv[2])
A_SECOND, AT_ONCE, A_DAY = 5, 50, 10000  # requests, for each player
CONNECTIONS, FOR_ONE = 300, 5
LONGEST = 1000  # bytes, so that a month of play fits on the disk
PATIENCE = 60

open_now = collections.Counter()
players = {}
turns = asyncio.Semaphore(8)  # fewer than the gate lets wait


def player_of(address):
    """An IPv6 household may have a whole /56."""
    it = ipaddress.ip_address(address.split("%")[0])
    it = getattr(it, "ipv4_mapped", None) or it
    return str(it if it.version == 4 else ipaddress.ip_network((it, 56), strict=False))


def may_ask(player):
    now = time.time()
    if len(players) > 100000:
        players.clear()
    left, then, day, count = players.get(player, (AT_ONCE, now, 0, 0))
    left = min(AT_ONCE, left + (now - then) * A_SECOND)
    if day != now // 86400:
        day, count = now // 86400, 0
    is_ok = left >= 1 and count < A_DAY
    players[player] = (left - is_ok, now, day, count + is_ok)
    return is_ok


async def ask(line):
    async with turns:
        reader, writer = await asyncio.open_unix_connection(GATE)
        try:
            writer.write(line)
            writer.write_eof()
            return await asyncio.wait_for(reader.read(1 << 20), 40)
        finally:
            writer.close()


async def serve(reader, writer):
    player = player_of(writer.get_extra_info("peername")[0])
    if sum(open_now.values()) >= CONNECTIONS or open_now[player] >= FOR_ONE:
        writer.write(b"too many connections\n")
        return writer.close()
    open_now[player] += 1
    try:
        while line := await asyncio.wait_for(read_line(reader), PATIENCE):
            if len(line) > LONGEST:
                writer.write(b"too long for the challenge\n")
                break
            answer = await ask(line) if may_ask(player) else b"slow down\n"
            # An empty line shows where one answer ends.
            writer.write((answer or b"no answer\n") + b"\n")
            await asyncio.wait_for(writer.drain(), PATIENCE)
    except (OSError, asyncio.TimeoutError):
        pass
    finally:
        open_now[player] -= 1
        if not open_now[player]:
            del open_now[player]
        writer.close()


async def read_line(reader):
    """A line, or what there is if it is too long or has no end."""
    try:
        return await reader.readuntil(b"\n")
    except asyncio.IncompleteReadError as e:
        return e.partial
    except asyncio.LimitOverrunError:
        return await reader.read(LONGEST + 1)


async def main():
    async with await asyncio.start_server(serve, None, PORT, limit=LONGEST) as server:
        await server.serve_forever()


asyncio.run(main())
