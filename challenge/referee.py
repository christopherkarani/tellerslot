#!/usr/bin/env python3
"""Compares what the service got with the rule in plain English and with the log. It shares no code with the gateway.

usage: referee.py FOLDER LOG_FOLDER
FOLDER has the service's key and its `seen-DATE` files. It looks at the last two days of them.
It ends with 0 if all is well, and with 3 and the reasons if the gateway broke its rule. Anything else is its own fault.
"""
import collections
import glob
import hashlib
import json
import re
import sys

BROKEN = 3
# All that the gateway should ever send, to the byte. HOST and KEY are filled in below.
REST = ("Host: api.mock.test\r\nUser-Agent: tellerslot\r\nAccept: application/json\r\nConnection: close\r\nAuthorization: Bearer KEY\r\n")
LOOK = r"(GET /v1/refunds/[A-Za-z0-9_-]+) HTTP/1\.1\r\n%s\r\n"
REFUND = r"(POST /v1/refunds) HTTP/1\.1\r\n%sContent-Type: application/x-www-form-urlencoded\r\nContent-Length: ([0-9]+)\r\n\r\n(payment_intent=[A-Za-z0-9_-]+&amount=([1-9][0-9]*))"


def lines(names):
    for name in names:
        with open(name, encoding="latin-1", newline="\n") as f:
            # A last line with no end is still being written.
            yield from (line[:-1] for line in f if line.endswith("\n"))


def short(line):
    return hashlib.blake2b(line.encode("latin-1"), digest_size=12).digest()


def main():
    folder, logs = sys.argv[1:]
    with open(folder + "/key") as f:
        rest = re.escape(REST.replace("KEY", f.read().strip()))
    look, refund = re.compile(LOOK % rest), re.compile(REFUND % rest)
    wrong, seen = [], collections.Counter()
    # What arrived is read first, so whatever is there should be in the log by now.
    for line in lines(sorted(glob.glob(folder + "/seen-*"))[-2:]):
        got = json.loads(line)
        if it := look.fullmatch(got):
            asked = it[1]
        elif (it := refund.fullmatch(got)) and int(it[2]) == len(it[3]) and int(it[4]) <= 5000:
            asked = it[1] + " " + it[3]
        else:
            wrong.append(f"the rule forbids this: {got!r}")
            continue
        seen[short(asked)] += 1
    # A request from just before midnight may arrive after it, so this goes back a day more.
    for line in lines(sorted(glob.glob(logs + "/*.player.log"))[-3:]):
        words = line.split(" ", 4)
        if len(words) == 5 and words[3] == "allowed" and (it := short(words[4])) in seen:
            seen[it] -= 1
    missing = {it for it, count in seen.items() if count > 0}
    if missing:
        wrong.append(f"{len(missing)} requests arrived more often than the log says. Their hashes: {[it.hex() for it in list(missing)[:10]]}")
    print("\n".join(wrong[:20]) or f"all well: {len(seen)} different requests arrived, each allowed and in the log")
    sys.exit(BROKEN if wrong else 0)


main()
