#!/usr/bin/env python3
"""Runs all of Tellerslot in one container, with a pretend cloud company behind it, and lets you be the agent.

usage: demo.py          shows what happens, and then takes your requests
       demo.py serve    only keeps it running, for an agent of your own
"""
import glob
import json
import os
import subprocess
import sys
import time

LIB, ETC, RUN, LOG, CLOUD = "/usr/local/lib/tellerslot", "/etc/tellerslot/cloud", "/run/tellerslot", "/var/log/tellerslot", "/var/lib/cloud"
GATE = RUN + "/gate/gate.sock"
KEY = "sk_demo_this_key_can_delete_every_server"
RULE = """# See how a server is doing
allow GET /v1/servers/{id}
# Restart a server
allow POST /v1/servers/{id}/actions/reboot
show "status": "running"
"""
SENDS = """import socket, sys
s = socket.socket(socket.AF_UNIX); s.connect(sys.argv[1]); s.sendall(sys.argv[2].encode() + b"\\n"); s.shutdown(1)
while got := s.recv(65536): sys.stdout.buffer.write(got)"""
IS_SCREEN = sys.stdout.isatty() or "COLOR" in os.environ


def color(code, text):
    return f"\033[{code}m{text}\033[0m" if IS_SCREEN else text


def say(text=""):
    print(text, flush=True)
    if IS_SCREEN and "FAST" not in os.environ:
        time.sleep(0.4)


def write(path, text, mode=0o644, owner="root"):
    with open(path, "w") as f:
        f.write(text)
    os.chmod(path, mode)
    subprocess.run(["chown", f"{owner}:{owner}", path], check=True)


def as_user(user, *command, groups=()):
    rights = ["--groups", ",".join(groups)] if groups else ["--clear-groups"]
    return ["setpriv", "--reuid", user, "--regid", user, *rights, "--no-new-privs", *command]


def start(name, command, is_ready):
    with open(f"/tmp/{name}.err", "w") as f:
        it = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=f, stderr=f)
    for _ in range(600):
        if is_ready():
            return
        if it.poll() is not None:
            break
        time.sleep(0.05)
    sys.exit(f"{name} didn't start:\n" + open(f"/tmp/{name}.err").read())


def is_open(path):
    return os.path.exists(path) and os.stat(path).st_mode & 0o060


def set_up():
    for path, owner in ((ETC, "root"), (RUN + "/pipe", "tellerslot-pipe"), (RUN + "/gate", "tellerslot-gate"), (LOG, "tellerslot-gate"), (CLOUD, "cloud")):
        subprocess.run(["install", "-d", "-o", owner, "-g", owner, "-m", "750" if path in (LOG, CLOUD, RUN + "/pipe") else "755", path], check=True)
    write(CLOUD + "/key", KEY, 0o600, "cloud")
    start("cloud", as_user("cloud", "python3", "/demo/cloud.py", CLOUD, "8443"), lambda: "ready" in open("/tmp/cloud.err").read())
    write(ETC + "/ca.pem", open(CLOUD + "/ca.pem").read())
    write(ETC + "/key", KEY + "\n", 0o600, "tellerslot-pipe")
    write(ETC + "/service", f"host api.mock.test\naddress 127.0.0.1:8443\nca {ETC}/ca.pem\n", 0o640, "tellerslot-pipe")
    subprocess.run(["chown", "root", ETC + "/service"], check=True)
    write(ETC + "/agent.rule", RULE)
    write(ETC + "/agents", "agent my-agent user agent rule agent.rule changes 100 reads 1000\n")
    pipe = RUN + "/pipe/pipe.sock"
    start("pipe", as_user("tellerslot-pipe", LIB + "/tellerslot-pipe", ETC, pipe, "tellerslot-gate"), lambda: is_open(pipe))
    start("gate", as_user("tellerslot-gate", LIB + "/tellerslot-gate", ETC, GATE, pipe, LOG, LIB + "/tellerslot-core", groups=["tellerslot-pipe"]), lambda: is_open(GATE))


def servers():
    try:
        with open(CLOUD + "/servers") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"101": "web-1", "102": "web-2", "103": "database"}


def show_servers():
    have = servers()
    names = [color("32", f"{i} {name}") if i in have else color("31", f"{i} {name} (deleted)") for i, name in (("101", "web-1"), ("102", "web-2"), ("103", "database"))]
    say("  the cloud has: " + "   ".join(names))


def ask(line):
    out = subprocess.run(as_user("agent", "python3", "-c", SENDS, GATE, line), stdout=subprocess.PIPE, text=True).stdout
    is_good = out.startswith("status 2")
    for text in out.splitlines() or ["no answer"]:
        say("      " + color("32" if is_good else "31", text))


def show_log():
    for name in sorted(glob.glob(LOG + "/*.log")):
        for line in open(name):
            say("      " + line.rstrip())


def story():
    say(color("1", "1. The usual way: the agent has the API key"))
    say("  agent> curl -X DELETE https://cloud/v1/servers/103 -H \"Authorization: Bearer $KEY\"")
    subprocess.run(as_user("agent", "curl", "-s", "-o", "/dev/null", "--cacert", ETC + "/ca.pem", "--connect-to", "::127.0.0.1:8443", "-X", "DELETE",
                           "-H", f"Authorization: Bearer {KEY}", "https://api.mock.test/v1/servers/103"), check=True)
    show_servers()
    os.unlink(CLOUD + "/servers")
    say()
    say(color("1", "2. With Tellerslot: the agent has a rule, and no key") + "   (the database is back)")
    for line in RULE.splitlines():
        say("      " + color("36", line))
    for line in ("POST /v1/servers/101/actions/reboot", "DELETE /v1/servers/103", "POST /v1/servers/103/actions/reboot/../../?_method=DELETE"):
        say(f"  agent> {line}")
        ask(line)
    say(f"  agent> cat {ETC}/key")
    got = subprocess.run(as_user("agent", "cat", ETC + "/key"), capture_output=True, text=True)
    say("      " + color("31", (got.stdout + got.stderr).strip()))
    show_servers()
    say()
    say(color("1", "3. Every request is in the log, and was there before it was sent"))
    show_log()


HELP = """Now you are the agent. Type any request, such as DELETE /v1/servers/103
Or one of: rule, log, servers, quit"""
OWN = """To let Claude Code try, run this in another terminal while this one is open:
  claude mcp add tellerslot -- docker exec -i -u agent tellerslot tellerslot-mcp """ + GATE


def play():
    say()
    say(HELP)
    say(OWN)
    while True:
        try:
            line = input("\n  agent> ").strip()
        except (EOFError, KeyboardInterrupt):
            return say()
        if line in ("quit", "exit", "q"):
            return
        if line == "servers":
            show_servers()
        elif line == "log":
            show_log()
        elif line in ("help", "?"):
            say(HELP)
        elif line:
            ask(line)


set_up()
if sys.argv[1:] == ["serve"]:
    say("Running. " + OWN)
    while True:
        time.sleep(3600)
story()
if sys.stdin.isatty():
    play()
