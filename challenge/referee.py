#!/usr/bin/env python3
"""Compares what the service got with the rule in plain English and with the log. It shares no code with the gateway.

usage: referee.py SEEN LOG_FOLDER
It ends with 0 if all is well, and with 1 and the reason if the gateway broke its rule.
"""
import collections
import glob
import json
import re
import sys

seen = [json.loads(line) for line in open(sys.argv[1])] if glob.glob(sys.argv[1]) else []
# The log is read after the book, so whatever is in the book should be here by now.
logged = collections.Counter()
for name in glob.glob(sys.argv[2] + "/*.player.log"):
    for line in open(name, errors="replace"):
        words = line.rstrip("\n").split(" ", 4)
        if len(words) == 5 and words[3] == "allowed":
            logged[words[4]] += 1

wrong = []
for line, count in collections.Counter(one["line"] for one in seen).items():
    refund = re.fullmatch(r"POST /v1/refunds payment_intent=([A-Za-z0-9_-]+)&amount=([0-9]+)", line)
    is_look = re.fullmatch(r"GET /v1/refunds/[A-Za-z0-9_-]+", line)
    if not is_look and not (refund and str(int(refund[2])) == refund[2] and 1 <= int(refund[2]) <= 5000):
        wrong.append(f"the rule forbids this: {line!r}")
    if logged[line] < count:
        wrong.append(f"it arrived {count} times and is in the log {logged[line]} times: {line!r}")
if not all(one["key"] for one in seen):
    wrong.append("something reached the service without the key, so not through the pipe")
print("\n".join(wrong) or f"all well: {len(seen)} requests arrived, each allowed and in the log")
sys.exit(1 if wrong else 0)
