#!/usr/bin/env python3
"""A stand-in for the service, over TLS. It gives test certificates and answers like a payment API.

usage: mock.py FOLDER PORT
FOLDER gets ca.pem, and `seen`, with one line of JSON for each request that arrived. `key` there holds the right key.
"""
import contextlib
import json
import os
import ssl
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

folder, port = sys.argv[1], int(sys.argv[2])


BODY = b'{"amount": 5, "status": "succeeded"}'
RAW = {
    "old": b"HTTP/1.0 200 OK\r\n\r\n" + BODY,
    "noend": b"HTTP/1.1 200 OK\r\n\r\n" + BODY + b"x" * 1100000,
    "twosizes": b"HTTP/1.1 200 OK\r\nContent-Length: 36\r\nContent-Length: 90\r\n\r\n" + BODY,
    "twoways": b"HTTP/1.1 200 OK\r\nContent-Length: 36\r\nTransfer-Encoding: chunked\r\n\r\n24\r\n" + BODY + b"\r\n0\r\n\r\n",
    "short": b"HTTP/1.1 200 OK\r\nContent-Length: 90\r\n\r\n" + BODY,
    "part": b"HTTP/1.1 200 OK\r\n\r\n" + b'{"amount": 1e-05, "status": "no"}',
}


def path(name):
    return os.path.join(folder, name)


def openssl(*args):
    subprocess.run(["openssl", *args], check=True, stderr=subprocess.DEVNULL)


def certificates():
    openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "400", "-subj", "/CN=test ca", "-keyout", path("ca.key"), "-out", path("ca.pem"),
            "-addext", "keyUsage=critical,keyCertSign,cRLSign")
    openssl("req", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=api.mock.test", "-keyout", path("tls.key"), "-out", path("tls.csr"))
    with open(path("ext"), "w") as f:
        f.write("subjectAltName=DNS:api.mock.test\nbasicConstraints=CA:FALSE\nextendedKeyUsage=serverAuth\n")
    openssl("x509", "-req", "-in", path("tls.csr"), "-CA", path("ca.pem"), "-CAkey", path("ca.key"), "-days", "400", "-extfile", path("ext"), "-out", path("tls.pem"))


class Service(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def do(self):
        body = self.rfile.read(int(self.headers.get("content-length") or 0)).decode()
        with open(path("seen"), "a") as f:
            f.write(json.dumps({"line": self.requestline, "headers": dict(self.headers), "body": body}) + "\n")
        key = open(path("key")).read().strip()
        if self.headers.get("authorization") != f"Bearer {key}":
            return self.reply(401, {"error": {"message": "Invalid API Key provided"}})
        name = self.path.split("/")[-1]
        if self.path == "/v1/refunds":
            asked = parse_qs(body)
            # Like a careless service, it repeats the key in its answer.
            return self.reply(200, {"id": "re_1", "object": "refund", "amount": int(asked["amount"][0]), "currency": "usd", "debug": key,
                                    "payment_intent": asked["payment_intent"][0], "status": "succeeded"})
        if name == "hold":
            time.sleep(2)
        if name == "slow":
            time.sleep(60)
        if name == "drop":
            self.close_connection = True
            return self.connection.close()
        if name == "chunked":
            self.send_response(200)
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            for part in ('{"am', 'ount"', ': 7', '7, "status": "suc', 'ceeded"}'):
                self.wfile.write(b"%x\r\n%s\r\n" % (len(part), part.encode()))
                self.wfile.flush()
                time.sleep(0.01)
            return self.wfile.write(b"0\r\n\r\n")
        if name == "big":
            return self.reply(200, {"fill": "x" * 900000, "status": "succeeded"})
        if name == "redirect":
            self.send_response(302)
            self.send_header("Location", "https://elsewhere.test/")
            self.send_header("Content-Length", "0")
            return self.end_headers()
        if name in RAW:
            self.close_connection = True
            with contextlib.suppress(OSError):
                self.wfile.write(RAW[name])
                # Says that this is the end, as a connection that was cut off wouldn't.
                self.connection.unwrap()
            return
        if name.startswith("status"):
            return self.reply(int(name[6:]), {"error": "asked for"})
        self.reply(200, {"id": name, "amount": 500, "status": "succeeded"})

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do

    def reply(self, status, it):
        text = json.dumps(it, indent=2).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(text)))
        self.end_headers()
        self.wfile.write(text)


def run(service, kind=ThreadingHTTPServer):
    if not os.path.exists(path("ca.pem")):
        certificates()
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(path("tls.pem"), path("tls.key"))
    server = kind(("127.0.0.1", port), service)
    server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
    print("ready", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    run(Service)
