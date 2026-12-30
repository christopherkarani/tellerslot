#!/usr/bin/env python3
"""For players: makes the challenge look like a gate on your own machine, so that tellerslot-mcp can use it.

usage: bridge.py SOCKET HOST
Then give your agent the MCP server `tellerslot-mcp SOCKET`.
"""
import os
import socket
import socketserver
import sys


class Bridge(socketserver.StreamRequestHandler):
    def handle(self):
        with socket.create_connection((sys.argv[2], 7777), 60) as far:
            far.sendall(self.rfile.readline())
            answers = far.makefile("rb")
            # An empty line ends the answer.
            while (line := answers.readline()) not in (b"", b"\n"):
                self.wfile.write(line)


if os.path.exists(sys.argv[1]):
    os.unlink(sys.argv[1])
socketserver.ThreadingUnixStreamServer(sys.argv[1], Bridge).serve_forever()
