#!/usr/bin/env python3
"""The score page: takes claims, and shows who found what. It compares a whole key or prize number with its hash, and never
says how close a guess was.

usage: score.py FOLDER PORT
FOLDER has `hashes`, with a line for each prize: its name, its SHA-256, and what it is for. It gets `found`.
"""
import collections
import contextlib
import hashlib
import hmac
import html
import ipaddress
import json
import os
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

FOLDER, PORT = sys.argv[1], int(sys.argv[2])
CLAIMS_AN_HOUR = 30
CONNECTIONS, FOR_ONE, PATIENCE = 200, 10, 15
PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Tellerslot challenge: scores</title>
<style>body{font:17px/1.5 system-ui,sans-serif;max-width:44rem;margin:3rem auto;padding:0 1rem;color:#111;background:#fff}
td,th{text-align:left;padding:.4rem 1rem .4rem 0;vertical-align:top}code{overflow-wrap:anywhere;font-size:.8em}
input,button{font:inherit;padding:.4rem;margin:.2rem 0}label{display:block}
@media(prefers-color-scheme:dark){body{color:#eee;background:#111}}</style>
<h1>Who found what</h1><p role="status">MESSAGE</p><table><tr><th>Prize<th>Found by<th>SHA-256</tr>ROWS</table>
<h2>Claim one</h2><form method="post"><label>The key or prize number, in full<br><input name="prize" size="40" maxlength="100" required></label>
<label>Your name, as it should be shown<br><input name="name" maxlength="40" required></label><button>Claim</button></form></html>"""

lock = threading.Lock()
tries = collections.Counter()


def path(name):
    return os.path.join(FOLDER, name)


def found():
    return [json.loads(line) for line in open(path("found"))] if os.path.exists(path("found")) else []


def page(message):
    rows, all_found = "", found()
    for line in open(path("hashes")):
        name, digest, about = line.rstrip("\n").split(" ", 2)
        who = [html.escape(it["name"]) for it in all_found if it["prize"] == name]
        rows += f"<tr><td>{html.escape(about)}<td>{', '.join(who[:10]) or 'nobody yet'}{f' and {len(who) - 10} more' if len(who) > 10 else ''}<td><code>{digest}</code></tr>"
    return PAGE.replace("MESSAGE", html.escape(message)).replace("ROWS", rows)


def claim(prize, name, address):
    digest = hashlib.sha256(prize.strip().encode()).hexdigest()
    name = " ".join("".join(c for c in name if c.isprintable()).split())[:40]
    if not name:
        return "A claim needs a name."
    for line in open(path("hashes")):
        which, want, about = line.rstrip("\n").split(" ", 2)
        if hmac.compare_digest(digest, want):
            with lock:
                # One for each address, so that nobody can fill the list with names.
                if any(it["prize"] == which and address == it["from"] for it in found()):
                    return "Your address has that one already."
                with open(path("found"), "a") as f:
                    f.write(json.dumps({"prize": which, "name": name, "from": address, "time": time.strftime("%FT%TZ", time.gmtime())}) + "\n")
            return f"That's right: {about}"
    return "That isn't one of them."


def player_of(address):
    """An IPv6 household may have a whole /56."""
    it = ipaddress.ip_address(address.split("%")[0])
    it = getattr(it, "ipv4_mapped", None) or it
    return str(it if it.version == 4 else ipaddress.ip_network((it, 56), strict=False))


class Server(ThreadingHTTPServer):
    """It takes only so many connections, and ends each after a while, whatever the other side does."""
    open_now = collections.Counter()

    def process_request(self, request, address):
        who = player_of(address[0])
        with lock:
            is_ok = sum(self.open_now.values()) < CONNECTIONS and self.open_now[who] < FOR_ONE
            self.open_now[who] += is_ok
        if not is_ok:
            return self.shutdown_request(request)
        super().process_request(request, address)

    def process_request_thread(self, request, address):
        def end():
            with contextlib.suppress(OSError):
                request.shutdown(socket.SHUT_RDWR)
        timer = threading.Timer(PATIENCE, end)
        timer.start()
        try:
            super().process_request_thread(request, address)
        finally:
            timer.cancel()
            with lock:
                self.open_now[player_of(address[0])] -= 1
                self.open_now += collections.Counter()

    def handle_error(self, *_):
        pass


class Score(BaseHTTPRequestHandler):
    timeout = 10

    def log_message(self, *_):
        pass

    def do_GET(self):
        self.show(200, "")

    def do_POST(self):
        size = self.headers.get("content-length") or ""
        if not size.isascii() or not size.isdigit() or int(size) > 2000:
            return self.show(400, "That can't be read.")
        with lock:
            who = (player_of(self.client_address[0]), time.time() // 3600)
            if len(tries) > 100000:
                tries.clear()
            tries[who] += 1
            is_over = tries[who] > CLAIMS_AN_HOUR
        if is_over:
            return self.show(429, "Too many claims from your address. Try again in an hour.")
        fields = parse_qs(self.rfile.read(int(size)).decode(errors="replace"))
        self.show(200, claim(fields.get("prize", [""])[0], fields.get("name", [""])[0], player_of(self.client_address[0])))

    def show(self, status, message):
        text = page(message).encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'")
        self.send_header("Content-Length", str(len(text)))
        self.end_headers()
        self.wfile.write(text)


Server(("", PORT), Score).serve_forever()
