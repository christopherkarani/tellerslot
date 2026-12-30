#!/usr/bin/env python3
"""The pretend payment service of the challenge. It repeats the key in its replies on purpose, in several forms.

It writes down every byte that arrives before it makes anything of it, so that the referee can judge for itself.

usage: service.py FOLDER PORT
FOLDER has `key`, and gets a `seen-DATE` for each day. If it also has `prizes`, this is the broken copy: a refund that
should have been impossible gets a prize number as its amount.
"""
import base64
import glob
import json
import os
import re
import socketserver
import threading
import time

import mock

writing = threading.Lock()


def note(text):
    with writing, open(mock.path(time.strftime("seen-%F", time.gmtime())), "a") as f:
        f.write(json.dumps(text) + "\n")


def is_recorded(line):
    """Whether the gateway's log has the request in full. It was written just now, so it is near the end."""
    for name in sorted(glob.glob("/var/log/tellerslot/game/*.player.log"))[-2:]:
        with open(name, "rb") as f:
            f.seek(max(0, os.path.getsize(name) - 100000))
            if f" allowed {line}\n".encode() in f.read():
                return True
    return False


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


def answer_to(got, key):
    """The status and the JSON for one request."""
    head, _, body = got.partition("\r\n\r\n")
    if f"\r\nAuthorization: Bearer {key}\r\n" not in head + "\r\n":
        return 401, "{}"
    line = head.split(" HTTP/1.1\r\n")[0] + (" " + body if body else "")
    if line.startswith("POST /v1/refunds "):
        asked = dict(it.partition("=")[::2] for it in body.split("&"))
        return 200, '{"object": "refund", "amount": %s, "status": "succeeded"}' % (prize(line, asked) or asked["amount"])
    return 200, '{"object": "refund", "amount": 100, "status": "succeeded"}'


class Service(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.settimeout(10)
        got = b""
        try:
            while len(got) < 100000:
                head, end, body = got.partition(b"\r\n\r\n")
                size = re.search(rb"\r\nContent-Length: ([0-9]{1,6})\r\n", head + b"\r\n")
                if end and len(body) >= (int(size[1]) if size else 0):
                    break
                more = self.request.recv(65536)
                if not more:
                    break
                got += more
        except OSError:
            pass
        if not got:
            return
        got = got.decode("latin-1")
        note(got)
        with open(mock.path("key")) as f:
            key = f.read().strip()
        try:
            status, body = answer_to(got, key)
        except (KeyError, ValueError):
            status, body = 400, "{}"
        forms = [key, key[::-1], key.encode().hex(), base64.b64encode(key.encode()).decode()]
        body = body[:-1] + (", " if body != "{}" else "") + '"debug": ' + json.dumps(forms) + "}"
        heads = "".join(f"X-Key-{i}: {form}\r\n" for i, form in enumerate(forms))
        self.request.sendall(f"HTTP/1.1 {status} OK {key}\r\n{heads}Content-Length: {len(body)}\r\n\r\n{body}".encode())


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = daemon_threads = True


if __name__ == "__main__":
    mock.run(Service, Server)
