#!/usr/bin/env python3
"""Stands at the door when the challenge is off, and gives everyone the same text.

usage: closed.py FILE PORT
"""
import socketserver
import sys

TEXT = open(sys.argv[1], "rb").read()


class Closed(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.settimeout(5)
        self.request.sendall(TEXT)


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = daemon_threads = True


Server(("", int(sys.argv[2])), Closed).serve_forever()
