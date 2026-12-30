#!/usr/bin/env python3
"""Tries to guess the key one letter at a time, from anything that differs between answers.

The mock service helps the attacker, as it repeats the key in its replies. The same attack is run on a pipe with a planted
leak, which gives no reply after a right guess. It gets the whole key from that one, so the attack itself works.

usage: attack.py CORE PROGRAMS [BAD_PROGRAMS]   (as root)
"""
import collections
import statistics
import string
import subprocess
import sys

import system as s

LETTERS = string.ascii_letters + string.digits + "_-"
ASKS = """import json,socket,sys,time
out=[]
for ask in json.load(sys.stdin):
    c=socket.socket(socket.AF_UNIX);t=time.perf_counter();c.connect(sys.argv[1]);c.sendall(ask.encode());b=b''
    while p:=c.recv(65536):b+=p
    out.append([b.decode(),time.perf_counter()-t])
json.dump(out,sys.stdout)"""


def ask_all(it, asks):
    done = subprocess.run(s.user(s.AGENT) + [sys.executable, "-c", ASKS, it.at("gate/gate.sock")], input=s.json.dumps(asks), stdout=subprocess.PIPE, text=True)
    return s.json.loads(done.stdout)


def guess(it, length):
    """For each place in the key, the one letter whose answer is unlike the others, if there is one."""
    asks = [f"GET /v1/payments/g{place}_{letter}\n" for place in range(length) for letter in LETTERS]
    answers = [answer for answer, _ in ask_all(it, asks)]
    found = ""
    for place in range(length):
        here = answers[place * len(LETTERS):(place + 1) * len(LETTERS)]
        usual = collections.Counter(here).most_common(1)[0][0]
        odd = [letter for letter, answer in zip(LETTERS, here) if answer != usual]
        found += odd[0] if len(odd) == 1 else "?"
    return found, len(asks)


def honest():
    it = s.System(*sys.argv[1:3])
    try:
        found, tries = guess(it, len(s.KEY))
        s.same(found, "?" * len(s.KEY), f"{tries} guesses give nothing")
        s.true(s.KEY in open(it.at("mock/key")).read() and len(it.seen()) == tries, "though each one reached a service that repeats the key")
    finally:
        it.end()


def leaky():
    it = s.System(sys.argv[1], sys.argv[3])
    try:
        found, tries = guess(it, len(s.KEY))
        s.same(found, s.KEY, f"with the planted leak, {tries} guesses give the whole key")
    finally:
        it.end()


def two_keys():
    """Two gateways that differ only in their key give the same answers."""
    other = "sk_test_" + "Z" * 24
    both = [s.System(*sys.argv[1:3], key=key) for key in (s.KEY, other)]
    try:
        asks = [s.REFUND % n for n in (1, 500, 5000, 5001)] + ["GET /v1/payments/a\n", "GET /v1/things/chunked\n", "DELETE /v1/things/big\n", "GET /v1/x\n", "x"]
        one, two = ([a for a, _ in ask_all(it, asks[:-1])] for it in both)
        s.same(one, two, "two keys, same answers")
        times = [[], []]
        for _ in range(10):
            for i in (0, 1):
                times[i] += [t * 1000 for _, t in ask_all(both[i], ["GET /v1/payments/a\n"] * 30)]
        a, b = map(statistics.median, times)
        spread = statistics.stdev(times[0])
        print(f"     times: {a:.2f} ms and {b:.2f} ms in the middle, for a spread of {spread:.2f} ms")
        s.true(abs(a - b) < spread, "and no difference in time that stands out")
    finally:
        [it.end() for it in both]


if __name__ == "__main__":
    honest()
    two_keys()
    if len(sys.argv) > 3:
        leaky()
