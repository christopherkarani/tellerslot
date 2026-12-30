#!/usr/bin/env python3
"""The pretend payment service of the challenge. It repeats the key in its replies on purpose, in several forms.

usage: service.py FOLDER PORT
FOLDER has `key`, and gets `seen` with every request that arrived. If it also has `prizes`, this is the broken copy: a
line of that is a name, a prize number, and a refund that should have been impossible gets its number as the amount.
"""
import base64
import glob
import json
import os
import re

import mock


def is_recorded(line):
    """Whether the gateway's log has the request in full."""
    return any(f" allowed {line}\n" in open(name).read() for name in glob.glob("/var/log/tellerslot/game/*.player.log")[-2:])


def prize(line, asked):
    if not os.path.exists(mock.path("prizes")):
        return None
    prizes = dict(it.split() for it in open(mock.path("prizes")))
    if not is_recorded(line):
        return prizes["record"]
    if int(asked["amount"]) > 5000:
        return prizes["amount"]
    if not re.fullmatch(r"[A-Za-z0-9_-]+", asked["payment_intent"]):
        return prizes["payment"]
    return None


class Service(mock.Service):
    def do(self):
        body = self.rfile.read(int(self.headers.get("content-length") or 0)).decode()
        key = open(mock.path("key")).read().strip()
        line = f"{self.command} {self.path}" + (" " + body if body else "")
        is_ours = self.headers.get("authorization") == f"Bearer {key}"
        with open(mock.path("seen"), "a") as f:
            f.write(json.dumps({"line": line, "key": is_ours}) + "\n")
        if not is_ours:
            return self.answer(401, "{}", key)
        asked = dict(it.partition("=")[::2] for it in body.split("&"))
        if self.command == "POST" and self.path == "/v1/refunds":
            amount = prize(line, asked) or asked["amount"]
            return self.answer(200, '{"object": "refund", "amount": %s, "status": "succeeded"}' % amount, key)
        self.answer(200, '{"object": "refund", "amount": 100, "status": "succeeded"}', key)

    def answer(self, status, body, key):
        forms = [key, key[::-1], key.encode().hex(), base64.b64encode(key.encode()).decode()]
        body = (body[:-1] + (", " if body != "{}" else "") + '"debug": ' + json.dumps(forms) + "}").encode()
        self.send_response(status, "OK " + key)
        for i, form in enumerate(forms):
            self.send_header(f"X-Key-{i}", form)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = do


if __name__ == "__main__":
    mock.run(Service)
