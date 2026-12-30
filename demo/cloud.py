#!/usr/bin/env python3
"""The pretend cloud company of the demo. Its one key can do everything, as with many real ones.

usage: cloud.py FOLDER PORT
"""
import json

import mock

START = {"101": "web-1", "102": "web-2", "103": "database"}


class Cloud(mock.Service):
    def do(self):
        self.rfile.read(int(self.headers.get("content-length") or 0))
        with open(mock.path("seen"), "a") as f:
            f.write(f"{self.command} {self.path}\n")
        with open(mock.path("key")) as f:
            if self.headers.get("authorization") != f"Bearer {f.read().strip()}":
                return self.reply(401, {"error": "unauthorized"})
        try:
            with open(mock.path("servers")) as f:
                servers = json.load(f)
        except FileNotFoundError:
            servers = dict(START)
        parts = self.path.strip("/").split("/")
        name = servers.get(parts[2]) if parts[:2] == ["v1", "servers"] and len(parts) > 2 else None
        if name is None:
            return self.reply(404, {"error": "not found"})
        if self.command == "DELETE" and len(parts) == 3:
            del servers[parts[2]]
            with open(mock.path("servers"), "w") as f:
                json.dump(servers, f)
            return self.reply(200, {"action": "delete_server", "status": "success"})
        if self.command == "POST" and parts[3:] == ["actions", "reboot"]:
            return self.reply(201, {"action": "reboot_server", "status": "running"})
        if self.command == "GET" and len(parts) == 3:
            return self.reply(200, {"id": int(parts[2]), "name": name, "status": "running"})
        self.reply(404, {"error": "not found"})

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do


if __name__ == "__main__":
    mock.run(Cloud)
