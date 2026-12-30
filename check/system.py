#!/usr/bin/env python3
"""Runs the whole gateway against check/mock.py, each part as a Linux user of its own, and tries every feature.

usage: system.py CORE PROGRAMS   (as root; PROGRAMS is the folder with tellerslot-gate, tellerslot-pipe and tellerslot-mcp)
"""
import collections
import contextlib
import glob
import json
import os
import random
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PIPE, GATE, AGENT, OTHER, STRANGER, MOCK = 61001, 61002, 61003, 61004, 61005, 61006
KEY = "pretend_4eC39HqLyjWDarjtT1zdp7dc"
RULE = """# Look at a payment
allow GET /v1/payments/{id}
# Refund up to $50.00 of a payment
allow POST /v1/refunds payment_intent={id}&amount={1..5000}
allow GET /v1/things/chunked
allow POST /v1/json {{"n":{1..9},"to":"{id}"}
allow DELETE /v1/things/{id}
show "status": "succeeded"
show "amount": {number}
"""


def user(uid, *groups):
    more = ["--groups", ",".join(map(str, groups))] if groups else ["--clear-groups"]
    return ["setpriv", "--reuid", str(uid), "--regid", str(uid), *more, "--no-new-privs"]


def wait_for(what, seconds=10):
    until = time.time() + seconds
    while not what():
        if time.time() > until:
            raise SystemExit("FAILED: gave up waiting")
        time.sleep(0.02)


class System:
    """A gateway of its own, in a new folder."""

    def __init__(self, core, programs, key=KEY, rule=RULE, limits=(100000, 100000)):
        self.core, self.programs = os.path.abspath(core), os.path.abspath(programs)
        self.home = tempfile.mkdtemp(prefix="tellerslot-")
        os.chmod(self.home, 0o755)
        self.running = []
        for name, uid, gid, mode in (("etc", 0, 0, 0o755), ("log", GATE, GATE, 0o750), ("pipe", PIPE, PIPE, 0o750), ("gate", GATE, GATE, 0o755), ("mock", MOCK, MOCK, 0o755)):
            os.mkdir(self.at(name))
            os.chown(self.at(name), uid, gid)
            os.chmod(self.at(name), mode)
        shutil.copy(os.path.join(HERE, "mock.py"), self.at("mock.py"))
        shutil.copy(self.core, self.at("core"))
        os.chmod(self.at("core"), 0o755)
        for name in ("gate", "pipe", "mcp"):
            shutil.copy(os.path.join(self.programs, "tellerslot-" + name), self.at("tellerslot-" + name))
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            self.port = free.getsockname()[1]
        self.write("mock/key", key)
        self.start_mock()
        self.set_key(key)
        shutil.copyfile(self.at("mock/ca.pem"), self.at("etc/ca.pem"))
        self.write("etc/service", f"host api.mock.test\naddress 127.0.0.1:{self.port}\nca {self.at('etc/ca.pem')}\nheader X-Version: 7\n")
        os.chown(self.at("etc/service"), 0, PIPE)
        os.chmod(self.at("etc/service"), 0o640)
        self.write("etc/agents", f"# two agents\nagent support-bot user {AGENT} rule support.rule changes {limits[0]} reads {limits[1]}\n"
                                 f"agent other-bot user {OTHER} rule other.rule changes 5 reads 5\n")
        self.write("etc/support.rule", rule)
        self.write("etc/other.rule", "allow GET /v1/payments/{id}\nallow POST /v1/void/{id}\n")
        self.start_pipe()
        self.start_gate()

    def at(self, name):
        return os.path.join(self.home, name)

    def write(self, name, text):
        with open(self.at(name), "w") as f:
            f.write(text)

    def set_key(self, key):
        self.write("etc/key", key + "\n")
        os.chown(self.at("etc/key"), PIPE, PIPE)
        os.chmod(self.at("etc/key"), 0o600)

    def start(self, name, command):
        errors = open(self.at(name + ".err"), "a")
        it = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=errors, stdin=subprocess.DEVNULL)
        self.running.append(it)
        return it

    def start_mock(self):
        self.mock = self.start("mock", user(MOCK) + [sys.executable, self.at("mock.py"), self.at("mock"), str(self.port)])
        def is_up():
            with contextlib.suppress(OSError):
                socket.create_connection(("127.0.0.1", self.port), 1).close()
                return True
        wait_for(is_up)

    def start_pipe(self):
        self.pipe = self.start("pipe", user(PIPE) + [self.at("tellerslot-pipe"), self.at("etc"), self.at("pipe/pipe.sock"), str(GATE)])
        wait_for(lambda: os.path.exists(self.at("pipe/pipe.sock")) and oct(os.stat(self.at("pipe/pipe.sock")).st_mode)[-3:] == "660")

    def start_gate(self):
        with contextlib.suppress(FileNotFoundError):
            os.unlink(self.at("gate/gate.sock"))
        self.gate = self.start("gate", user(GATE, PIPE) + [self.at("tellerslot-gate"), self.at("etc"), self.at("gate/gate.sock"),
                                                           self.at("pipe/pipe.sock"), self.at("log"), self.at("core")])
        wait_for(lambda: os.path.exists(self.at("gate/gate.sock")) and oct(os.stat(self.at("gate/gate.sock")).st_mode)[-3:] == "666")

    def ask(self, text, uid=AGENT):
        """Asks from a process of that user, as an agent would."""
        code = ("import socket,sys\ns=socket.socket(socket.AF_UNIX);s.connect(sys.argv[1])\n"
                "try:s.sendall(sys.stdin.buffer.read());s.shutdown(1)\nexcept BrokenPipeError:pass\n"
                "while b:=s.recv(65536):sys.stdout.buffer.write(b)")
        text = text if isinstance(text, bytes) else text.encode()
        return subprocess.run(user(uid) + [sys.executable, "-c", code, self.at("gate/gate.sock")], input=text, stdout=subprocess.PIPE).stdout.decode()

    def seen(self):
        with contextlib.suppress(FileNotFoundError), open(self.at("mock/seen")) as f:
            return [json.loads(line) for line in f]
        return []

    def log(self):
        return "".join(open(name).read() for name in sorted(glob.glob(self.at("log/*.log"))))

    def errors(self, name):
        return open(self.at(name + ".err")).read()

    def end(self):
        for it in self.running:
            it.kill()
            it.wait()
        shutil.rmtree(self.home)


def same(got, want, what):
    if got != want:
        raise SystemExit(f"FAILED: {what}\n  got  {got!r}\n  want {want!r}")
    print("ok ", what, flush=True)


def true(it, what):
    same(bool(it), True, what)


def as_user(uid, *command):
    return subprocess.run(user(uid) + list(command), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


REFUND = "POST /v1/refunds payment_intent=pi_3ABC&amount=%s\n"


def requests(system):
    same(system.ask(REFUND % 500), 'status 200\n"status": "succeeded"\n"amount": 500\n', "a refund within the limit goes through")
    [arrived] = system.seen()
    same((arrived["line"], arrived["body"]), ("POST /v1/refunds HTTP/1.1", "payment_intent=pi_3ABC&amount=500"), "the service got exactly what was asked")
    same(arrived["headers"]["Authorization"], "Bearer " + KEY, "with the key added")
    same((arrived["headers"]["Host"], arrived["headers"]["X-Version"], arrived["headers"]["Content-Type"]),
         ("api.mock.test", "7", "application/x-www-form-urlencoded"), "and with the headers that the settings ask for")
    for text, want in ((REFUND % 5001, "refused\n"), (REFUND % "0500", "refused\n"), ("GET /v1/keys\n", "refused\n"),
                       ("GET /v1/payments/../keys\n", "refused\n"), ("GET /v1/payments/a HTTP/1.1\r\nX: y\r\n\r\n", "unreadable\n"),
                       ("GET /v1/payments/a", "unreadable\n"), ("", "unreadable\n"), (b"\xff\n", "unreadable\n"), ("GET /" + "a" * 6000 + "\n", "unreadable\n")):
        same(system.ask(text), want, f"{text[:44]!r} is {want.strip()}")
    same(len(system.seen()), 1, "nothing of those reached the service")
    same(system.ask('POST /v1/json {"n":7,"to":"me"}\n'), 'status 200\n"status": "succeeded"\n"amount": 500\n', "a JSON body")
    same((system.seen()[-1]["body"], system.seen()[-1]["headers"]["Content-Type"]), ('{"n":7,"to":"me"}', "application/json"), "it arrived as JSON")
    same(system.ask("GET /v1/things/chunked\n"), 'status 200\n"status": "succeeded"\n"amount": 77\n', "a reply that comes in small chunks")
    same(system.ask("DELETE /v1/things/big\n"), "status 200\n", "a reply too long to look at in full still gives its status")
    same(system.ask("DELETE /v1/things/redirect\n"), "status 302\n", "a redirect isn't followed")
    same(system.ask("DELETE /v1/things/status503\n"), "status 503\n", "an error from the service")
    same(system.ask("DELETE /v1/things/drop\n"), "no status\n", "a service that hangs up")
    same(system.ask("DELETE /v1/things/old\n"), 'status 200\n"status": "succeeded"\n"amount": 5\n', "a reply in HTTP/1.0")
    for name in ("noend", "twosizes", "twoways", "short"):
        same(system.ask(f"DELETE /v1/things/{name}\n"), "no status\n", f"a reply that may not be whole ({name}) is none")
    same(system.ask("DELETE /v1/things/part\n"), "status 200\n", "a number like 1e-05 isn't shown in part")


def records(system):
    log = system.log().splitlines()
    stamp = r"[0-9a-f]{16} support-bot \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ "
    true(re.fullmatch(stamp + r"allowed POST /v1/refunds payment_intent=pi_3ABC&amount=500", log[0]), "the record has the refund")
    true(re.fullmatch(stamp + "done status 200", log[1]) and log[1][:16] == log[0][:16], "and how it ended")
    true(re.fullmatch(stamp + r"refused POST /v1/refunds payment_intent=pi_3ABC&amount=5001", log[2]), "and the one that was refused")
    true(all(re.match(stamp + "(allowed|refused|unreadable|done)", line) for line in log), "every line has its form")
    same(len([line for line in log if " allowed " in line]), len(system.seen()), "as many are allowed in the record as reached the service")
    true(KEY not in system.log() + system.errors("gate") + system.errors("pipe"), "the key is in no log")


def users(system):
    same(system.ask(REFUND % 1, STRANGER), "you are not an agent here\n", "another Linux user is turned away")
    same(system.ask(REFUND % 1, OTHER), "refused\n", "each agent has a rule of its own")
    for uid, name in ((AGENT, "the agent"), (GATE, "the gate")):
        true("Permission denied" in as_user(uid, "cat", system.at("etc/key")).stdout, f"{name} can't read the key")
        true(as_user(uid, "cat", f"/proc/{system.pipe.pid}/environ").returncode, f"{name} can't look into the pipe")
        true(as_user(uid, "cat", f"/proc/{system.pipe.pid}/mem").returncode, f"{name} can't read the pipe's memory")
    true(as_user(AGENT, "ls", system.at("log")).returncode, "the agent can't read the record")
    true(as_user(PIPE, "ls", system.at("log")).returncode, "nor can the pipe")
    code = "import socket,sys;socket.socket(socket.AF_UNIX).connect(sys.argv[1])"
    true("PermissionError" in as_user(AGENT, sys.executable, "-c", code, system.at("pipe/pipe.sock")).stdout, "the agent can't go around the core, to the pipe")
    code = "import socket,sys;s=socket.socket(socket.AF_UNIX);s.connect(sys.argv[1]);s.sendall(b'GET /v1/payments/around\\n');print('got',s.recv(99))"
    in_group = subprocess.run(user(AGENT, PIPE) + [sys.executable, "-c", code, system.at("pipe/pipe.sock")], stdout=subprocess.PIPE, text=True)
    true(in_group.stdout in ("", "got b''\n") and "someone other than the gate" in system.errors("pipe") and "around" not in str(system.seen()), "not even in the pipe's group")
    true("Permission" in as_user(AGENT, "sh", "-c", f"echo allow GET /{{id}} >> {system.at('etc/support.rule')}").stdout, "the agent can't change its rule")
    limits = open(f"/proc/{system.pipe.pid}/limits").read()
    true(re.search(r"Max core file size +0 +0 ", limits), "the pipe leaves no crash dump")


def busy(system):
    """A gate that answers and leaves before it has read the request."""
    path = system.at("busy.sock")
    server = socket.socket(socket.AF_UNIX)
    server.bind(path), server.listen()
    def answer():
        for reply in (b"allow GET /v1/a/{id}\n", b"allow GET /v1/a/{id}\n", b"busy\n"):
            one = server.accept()[0]
            if reply != b"busy\n":
                one.recv(99)
            one.sendall(reply), one.close()
    threading.Thread(target=answer, daemon=True).start()
    it = subprocess.Popen([system.programs + "/tellerslot-mcp", path], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    for method, params in (("tools/list", {}), ("tools/call", {"name": "get_v1_a", "arguments": {"a": "x"}})):
        it.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}) + "\n"), it.stdin.flush()
        reply = it.stdout.readline()
    true("known" not in reply and "busy" in reply, "MCP: an answer that comes before the request was read: " + reply[:150])
    it.stdin.close(), it.wait()


def tools(system):
    it = subprocess.Popen(user(AGENT) + [system.at("tellerslot-mcp"), system.at("gate/gate.sock")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, errors="surrogateescape")

    def call(method, params=None, i=[0]):
        i[0] += 1
        it.stdin.write(json.dumps({"jsonrpc": "2.0", "id": i[0], "method": method, "params": params or {}}) + "\n")
        it.stdin.flush()
        reply = json.loads(it.stdout.readline())
        assert reply.get("id", i[0]) == i[0]
        if "method" in reply:
            return reply
        return reply.get("result", reply.get("error"))

    same(call("initialize", {"protocolVersion": "2025-06-18"})["protocolVersion"], "2025-06-18", "MCP: it greets")
    it.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
    all_tools = {t["name"]: t for t in call("tools/list")["tools"]}
    same(list(all_tools), ["get_v1_payments", "post_v1_refunds", "get_v1_things_chunked", "post_v1_json", "delete_v1_things"], "MCP: one tool for each line that allows")
    same(all_tools["post_v1_refunds"]["inputSchema"]["properties"],
         {"payment_intent": {"type": "string", "pattern": "^[A-Za-z0-9_-]+$"}, "amount": {"type": "integer", "minimum": 1, "maximum": 5000}}, "MCP: it knows the fields and the limit")
    true(all_tools["post_v1_refunds"]["description"].startswith("Refund up to $50.00 of a payment\n"), "MCP: it repeats the rule's comment")
    ask = lambda name, **fields: call("tools/call", {"name": name, "arguments": fields})
    got = ask("post_v1_refunds", payment_intent="pi_9", amount=5000)
    same((got["isError"], got["content"][0]["text"]), (False, 'status 200\n"status": "succeeded"\n"amount": 5000'), "MCP: a refund")
    got = ask("post_v1_refunds", payment_intent="pi_9", amount=5001)
    same((got["isError"], got["content"][0]["text"].split("\n")[0]), (True, "refused"), "MCP: a refund over the limit")
    got = ask("post_v1_refunds", payment_intent="pi_9", amount=500.0)
    same(got["isError"], False, "MCP: 500.0 is a whole number")
    got = ask("post_v1_refunds", payment_intent="pi_9&amount=5000&x=1", amount=1)
    same(got["content"][0]["text"].split("\n")[0], "refused", "MCP: a field that tries to add another")
    got = ask("post_v1_json", n=3, to="you")
    same(got["isError"], False, "MCP: a JSON body")
    true("missing" in ask("post_v1_refunds", amount=1)["content"][0]["text"], "MCP: a missing field")
    for fields, want in (({"payment_intent": "a", "amount": 1, "currency": "usd"}, "no argument currency"), ({"payment_intent": None, "amount": 1}, "has to be text")):
        true(want in ask("post_v1_refunds", **fields)["content"][0]["text"], f"MCP: {want}")
    count, good = len(system.seen()), open(system.at("etc/support.rule")).read()
    system.write("etc/support.rule", "allow POST /v1/orders/{id}\nallow POST /v1/orders/{id}/refund\nallow POST /v1/plan end=true\nallow POST /v1/plan end=false\n")
    call("tools/list")
    true("don't fit this tool" in ask("post_v1_orders", order="o1/refund")["content"][0]["text"], "MCP: a tool can't do what another one is for")
    system.write("etc/support.rule", "allow POST /v1/plan end=false\n")
    true("list_changed" in ask("post_v1_plan")["method"] and "the rule has changed" in json.loads(it.stdout.readline())["error"]["message"], "MCP: a tool that means something else now isn't used")
    system.write("etc/support.rule", "allow GET {ID}\n")
    true("not sent" in call("tools/list")["message"], "MCP: a rule with a mistake is an error, and not a rule with no tools")
    same(len(system.seen()), count, "MCP: none of those was sent")
    system.write("etc/support.rule", good)
    it.stdin.write('[{"jsonrpc":"2.0","id":"a","method":"ping"},{"jsonrpc":"2.0","method":"x"},{"jsonrpc":"2.0","id":"b","method":"ping"}]\n\udcff\n')
    it.stdin.flush()
    # These come from two threads, so in either order
    several, bad = sorted((json.loads(it.stdout.readline()) for _ in range(2)), key=lambda it: isinstance(it, dict))
    same([one["id"] for one in several], ["a", "b"], "MCP: several calls in one line")
    same(bad["error"]["code"], -32700, "MCP: a line that isn't text")
    def send(message):
        it.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
        it.stdin.flush()
    use = lambda i, name, **fields: send({"id": i, "method": "tools/call", "params": {"name": name, "arguments": fields}})
    use("waits", "delete_v1_things", thing="hold")
    time.sleep(0.5)
    send({"method": "notifications/cancelled", "params": {"requestId": "waits"}})
    use("slow", "delete_v1_things", thing="hold")
    time.sleep(0.5)
    use("dropped", "post_v1_refunds", payment_intent="pi_dropped", amount=1)
    use("kept", "post_v1_refunds", payment_intent="pi_kept", amount=1)
    send({"method": "notifications/cancelled", "params": {"requestId": "dropped"}})
    send({"id": "ping", "method": "ping"})
    same([json.loads(it.stdout.readline())["id"] for _ in range(3)], ["ping", "slow", "kept"], "MCP: a ping is answered during a slow call, and a cancelled call isn't made")
    true("pi_dropped" not in system.log() and "pi_kept" in system.log(), "MCP: the log shows it too")
    use("stopped", "delete_v1_things", thing="hold")
    time.sleep(0.5)
    system.gate.kill(), system.gate.wait(), system.start_gate()
    true("isn't known whether" in json.loads(it.stdout.readline())["result"]["content"][0]["text"], "MCP: a gate that stops in the middle of a request")
    same(call("tools/call", {"name": "no"})["code"], -32602, "MCP: an unknown tool")
    same(call("no/such")["code"], -32601, "MCP: an unknown method")
    use("last", "delete_v1_things", thing="hold")
    time.sleep(0.5)
    use("late", "post_v1_refunds", payment_intent="pi_late", amount=1)
    it.stdin.close()
    same((it.wait(9), "pi_late" in system.log()), (0, False), "MCP: it ends with its input, and drops what still waited")


def trouble(system):
    """What happens when a part is missing, slow or killed."""
    before = len(system.seen())
    system.mock.kill(), system.mock.wait()
    same(system.ask(REFUND % 2), "no status\n", "the service can't be reached")
    system.start_mock()
    system.pipe.kill(), system.pipe.wait()
    same(system.ask(REFUND % 3), "could not finish\n", "no pipe")
    same(system.ask(REFUND % 5001), "refused\n", "no pipe, but refusals still work")
    system.start_pipe()
    same(system.ask(REFUND % 4)[:10], "status 200", "it works again after the pipe is back")
    same(len(system.seen()), before + 1, "nothing was sent twice")

    def bad(what, start, error, undo):
        it = start()
        it.wait(5)
        true(it.returncode and error in it.stderr.read().decode(), what)
        undo()
    pipe = lambda: subprocess.Popen(user(PIPE) + [system.at("tellerslot-pipe"), system.at("etc"), system.at("pipe/x.sock"), str(GATE)], stderr=subprocess.PIPE)
    os.chmod(system.at("etc/key"), 0o640)
    bad("the pipe refuses a key that others may read", pipe, "chmod 600", lambda: os.chmod(system.at("etc/key"), 0o600))
    system.set_key("short")
    bad("and one that is too short", pipe, "16 to 4096", lambda: system.set_key(KEY))
    gate = lambda: subprocess.Popen(user(GATE, PIPE) + [system.at("tellerslot-gate"), system.at("etc"), system.at("gate/x.sock"), "x", system.at("log"), "x"], stderr=subprocess.PIPE)
    good = open(system.at("etc/support.rule")).read()
    system.write("etc/support.rule", "allow GET /{ID}\n")
    system.gate.kill(), system.gate.wait(), system.start_gate()
    same(system.ask("GET /v1/x\n", OTHER), "refused\n", "a mistake in one agent's rule doesn't stop the others")
    same(system.ask(REFUND % 5), "not sent\n", "but a rule with a mistake lets nothing through")
    system.write("etc/support.rule", good.replace("5000", "10"))
    same(system.ask(REFUND % 11), "refused\n", "a changed rule holds from the next request on")
    system.write("etc/support.rule", good)
    for name, start in (("agents", gate), ("service", pipe), ("ca.pem", pipe)):
        os.chmod(system.at("etc/" + name), 0o660 if name == "service" else 0o666)
        bad(f"others may not be able to change {name}", start, "others can change", lambda: os.chmod(system.at("etc/" + name), 0o640 if name == "service" else 0o644))
    os.chown(system.at("etc/support.rule"), AGENT, AGENT)
    same(system.ask(REFUND % 5), "not sent\n", "a running gate stops using a rule that belongs to the agent")
    os.chown(system.at("etc/support.rule"), 0, 0)
    os.chmod(system.at("etc"), 0o777)
    same(system.ask(REFUND % 5), "not sent\n", "or is in a folder where the agent could replace it")
    os.chmod(system.at("etc"), 0o755)
    same(system.ask(REFUND % 5001), "refused\n", "and goes on once that is put right")
    text = open(system.at("etc/agents")).read()
    system.write("etc/agents", "".join(f"agent a{n} user {70000 + n} rule other.rule changes 1 reads 1\n" for n in range(33)))
    bad("33 agents are more than the pipe can serve at once", gate, "more than 32", lambda: None)
    system.write("etc/agents", text.replace(f"user {AGENT}", f"user {PIPE}"))
    bad("the pipe's user can't be an agent", gate, "can't be the user", lambda: system.write("etc/agents", text))
    text = open(system.at("etc/service")).read()
    os.chmod(system.at("etc/service"), 0o644)
    bad("the pipe refuses a service file that anyone can read", pipe, "anyone can read", lambda: os.chmod(system.at("etc/service"), 0o640))
    for old, new, want in (("host .*", "host a.test\nhost b.test", "there twice"), (r"address .*", "address 127.0.0.1", "needs a port"), ("host .*", "host api..mock", "api..mock"), ("ca .*", "ca " + system.at("etc/agents"), "no certificate")):
        system.write("etc/service", re.sub(old, new, text))
        bad(f"the pipe refuses the line {new[:18]!r}", pipe, want, lambda: None)
    system.write("etc/service", text.replace("api.mock.test", "wrong.mock.test"))
    system.pipe.kill(), system.pipe.wait(), system.start_pipe()
    count = len(system.seen())
    same(system.ask(REFUND % 6), "no status\n", "a certificate for another name")
    same(len(system.seen()), count, "the key wasn't sent to it")
    system.write("etc/service", re.sub("ca .*\n", "", text))
    system.pipe.kill(), system.pipe.wait(), system.start_pipe()
    same((system.ask(REFUND % 6), len(system.seen())), ("no status\n", count), "a certificate that nobody vouches for")
    system.write("etc/service", text)
    system.pipe.kill(), system.pipe.wait(), system.start_pipe()


HANG_UP = ("import socket,sys,time\ndef ask(t):\n s=socket.socket(socket.AF_UNIX);s.connect(sys.argv[1]);s.sendall(t.encode()+b'\\n');return s\n"
           "a=ask('DELETE /v1/things/hold');time.sleep(0.5);b=ask('POST /v1/refunds payment_intent=pi_gone&amount=1');time.sleep(0.5)\n"
           "b.close();c=ask('POST /v1/refunds payment_intent=pi_stays&amount=1');print(a.recv(99),c.recv(99))")


def gone(system):
    """A request that waited in the gate isn't sent once its client is gone."""
    true("status 200" in as_user(AGENT, sys.executable, "-c", HANG_UP, system.at("gate/gate.sock")).stdout, "a slow request, with two that wait for it")
    same(("pi_gone" in system.log(), "pi_stays" in system.log()), (False, True), "the one whose client hung up isn't sent")


def torn(system):
    """The end of the log was lost, as when the power goes."""
    system.ask(REFUND % 1)
    with open(glob.glob(system.at("log/*support-bot.log"))[0], "a") as f:
        f.write("aaaaaaaaaaaaaaaa support-bot 2026-12-30T00:00:00Z allowed GET /v1/pa")
    same(system.ask(REFUND % 2)[:10], "status 200", "a request after a line with no end")
    true(re.search(r"/v1/pa\n[0-9a-f]{16} support-bot \S+ allowed POST /v1/refunds payment_intent=pi_3ABC&amount=2\n", system.log()), "has a line of its own")


def mixed(system):
    """Several things at once. The limit is 150 changes a day."""
    waiting = lambda text, uid=AGENT: threading.Thread(target=lambda: got.append(system.ask(text, uid)))
    got = []
    # A rule that changes while a request waits
    good = open(system.at("etc/support.rule")).read()
    threads = [waiting("DELETE /v1/things/hold\n"), waiting(REFUND % 400)]
    threads[0].start(), time.sleep(0.5), threads[1].start(), time.sleep(0.5)
    start = time.time()
    same(system.ask("GET /v1/payments/a\n", OTHER)[:10], "status 200", "another agent is answered while one waits")
    true(time.time() - start < 1, "at once")
    system.write("etc/support.rule", good.replace("5000", "300"))
    [t.join() for t in threads]
    same(sorted(it.split("\n")[0] for it in got), ["refused", "status 200"], "a request that waited is held against the rule as it is now")
    system.write("etc/support.rule", good)

    # A disk that is full
    big = system.at("log/fill")
    subprocess.run(["fallocate", "-l", str(os.statvfs(system.at("log")).f_bavail * 4096 - 500000), big], check=True)
    count = len(system.seen())
    same((system.ask(REFUND % 1), len(system.seen())), ("not sent\n", count), "a full disk: nothing is sent")
    system.gate.kill(), system.gate.wait()
    os.unlink(big)
    system.start_gate()
    same(system.ask(REFUND % 1)[:10], "status 200", "it goes on once there is room")

    # The gate, the core or the pipe is killed at a random moment of a request, which takes about 3 ms, again and again
    code = ("import socket,sys\ns=socket.socket(socket.AF_UNIX);s.connect(sys.argv[1]);sys.stdin.readline();s.sendall(sys.argv[2].encode())\n"
            "try: print(s.recv(999).decode().split(chr(10))[0])\nexcept OSError: print()")
    random.seed(1)
    answers = collections.Counter()
    for i in range(240):
        it = subprocess.Popen(user(AGENT) + [sys.executable, "-c", code, system.at("gate/gate.sock"), REFUND % (1000 + i)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        time.sleep(0.05)
        it.stdin.write("\n"), it.stdin.flush()
        time.sleep(random.random() * 0.004)
        which = ("gate", "pipe", "core")[i % 3]
        if which == "core":
            subprocess.run(["pkill", "-KILL", "-f", "^" + system.at("core") + "$"])
        else:
            getattr(system, which).kill(), getattr(system, which).wait()
        answers[it.communicate()[0].strip() or "no answer"] += 1
        if which != "core":
            getattr(system, "start_" + which)()
    print("     answers:", dict(answers))
    changes = lambda lines: [line for line in lines if " allowed " in line and " allowed GET" not in line]
    log = open(glob.glob(system.at("log/*support-bot.log"))[0]).read().splitlines()
    arrived = [one["body"] for one in system.seen() if one["line"].startswith("POST")]
    logged = [line.split(" ", 5)[-1] for line in log if " allowed POST" in line]
    same(len(arrived), len(set(arrived)) + (arrived.count("payment_intent=pi_3ABC&amount=1") - 1), "after 240 kills, nothing was sent twice")
    true(all(any(body in line for line in logged) for body in arrived), f"all {len(arrived)} that arrived are in the log, which has {len(logged)}")
    true(all(re.match(r"[0-9a-f]{16} support-bot \S{20} (allowed|refused|done|over-limit)", line) for line in log), "and each line has its form")
    same(len(changes(log)), 150, "the limit held, counted by the log")
    true(len(arrived) <= 150, "and by what the service saw")


def slow(system):
    start = time.time()
    same(system.ask("GET /v1/payments/slow\n"), "no status\n", "a service that takes too long")
    true(19 < time.time() - start < 24, f"is given up after 20 seconds ({time.time() - start:.1f})")
    hang = system.at("hang")
    system.write("hang", "#!/bin/sh\nexec sleep 100\n")
    os.chmod(hang, 0o755)
    os.replace(hang, system.at("core"))
    start = time.time()
    same(system.ask("GET /v1/payments/a\n"), "could not finish\n", "a core that never ends")
    true(24 < time.time() - start < 28, f"is stopped after 25 seconds ({time.time() - start:.1f})")
    for code, what in (("echo status 200; exit 1", "with an error"), ("echo status 200; kill -9 $$", "by a signal")):
        system.write("hang", f"#!/bin/sh\n{code}\n")
        os.chmod(hang, 0o755)
        os.replace(hang, system.at("core"))
        same(system.ask("GET /v1/payments/a\n"), "could not finish\n", f"a core that ends {what} gives no part of its answer")
    system.write("hang", "#!/bin/sh\nprintf half >&6; exit 1\n")
    os.chmod(hang, 0o755)
    os.replace(hang, system.at("core"))
    system.ask("GET /v1/payments/a\n")
    true(re.search(r"half\n[0-9a-f]{16} support-bot \S+ done could not finish\n$", system.log()), "a line that was cut short doesn't spoil the next")
    system.write("hang", "#!/bin/sh\nexec /bin/ls /proc/self/fd\n")
    os.chmod(hang, 0o755)
    os.replace(hang, system.at("core"))
    # `ls` itself has the folder open, as 7.
    same(system.ask("GET /v1/payments/a\n").split(), list("01234567"), "the core gets its channels and no other")
    system.write("hang", "#!/usr/bin/python3 -I\nimport os\nprint(*os.environ)\n")
    os.chmod(hang, 0o755)
    os.replace(hang, system.at("core"))
    true("KEY" not in system.ask("GET /v1/payments/a\n") and "PATH" not in system.ask("GET /v1/payments/a\n"), "and no environment")


def limits(system):
    for i in range(3):
        same(system.ask(REFUND % 1)[:10], "status 200", f"change {i + 1} of 3")
    same(system.ask(REFUND % 1), "over the daily limit\n", "change 4 is over the limit")
    same(system.ask("GET /v1/payments/a\n")[:10], "status 200", "it may still read")
    system.gate.kill(), system.gate.wait(), system.start_gate()
    same(system.ask(REFUND % 1), "over the daily limit\n", "a restart doesn't reset the limit")
    code = ("import socket,sys\nfor i in range(1000):\n s=socket.socket(socket.AF_UNIX);s.connect(sys.argv[1]);s.sendall(b'GET /v1/no\\n')\n"
            " assert s.recv(99)==b'refused\\n'")
    same(as_user(AGENT, sys.executable, "-c", code, system.at("gate/gate.sock")).stdout, "", "1,000 refusals")
    same(system.ask("GET /v1/no\n"), "over the daily limit\n", "refusals have a limit too")
    same([line.split(" ")[-1] for line in system.log().splitlines() if " over-limit " in line], ["changes", "refusals"], "the log names each limit once, also after a restart")
    size = len(system.log())
    system.ask("GET /v1/no\n")
    same(len(system.log()), size, "an agent over its limit can't fill the log")


def many(system):
    """Many agents at once: the lines of two cores never mix, and none is lost."""
    wants, errors = 40, []

    def client(uid, count):
        code = ("import socket,sys\nfor i in range(int(sys.argv[2])):\n s=socket.socket(socket.AF_UNIX);s.connect(sys.argv[1])\n"
                " s.sendall(('GET /v1/payments/'+sys.argv[3]+'x'*2000+str(i)+'\\n').encode());s.shutdown(1)\n b=b''\n"
                " while c:=s.recv(65536): b+=c\n assert b.startswith(b'status 200'),b")
        done = as_user(uid, sys.executable, "-c", code, system.at("gate/gate.sock"), str(count), str(threading.get_ident()))
        if done.returncode:
            errors.append(done.stdout)
    threads = [threading.Thread(target=client, args=(uid, wants)) for uid in [AGENT] * 6 + [OTHER] * 6]
    start = time.time()
    [t.start() for t in threads], [t.join() for t in threads]
    same(errors, [], f"{12 * wants} requests from 12 clients at once, {12 * wants / (time.time() - start):.0f} a second")
    log = system.log().splitlines()
    form = r"[0-9a-f]{16} (support|other)-bot \S{20} (allowed GET /v1/payments/\d+x{2000}\d+|done status 200)"
    same(sum(bool(re.fullmatch(form, line)) for line in log), 24 * wants, "each has its two whole lines in the record")
    same(len(log), 24 * wants, "and there is nothing else in it")


def with_system(tests, **settings):
    system = System(sys.argv[1], sys.argv[2], **settings)
    try:
        for test in tests:
            test(system)
    except BaseException:
        print("--- gate\n" + system.errors("gate")[-2000:] + "--- pipe\n" + system.errors("pipe")[-2000:] + "--- mock\n" + system.errors("mock")[-1500:])
        raise
    finally:
        system.end()


GROUPS = {
    "features": lambda: with_system([requests, records, users, busy, tools, trouble, gone, torn]),
    "slow": lambda: with_system([slow]),
    "limits": lambda: with_system([limits], limits=(3, 9)),
    "mixed": lambda: with_disk(lambda: with_system([mixed], limits=(150, 9))),
    "many": lambda: with_many(),
}


def with_disk(run):
    """Runs it with a small disk of its own in place of the folder for temporary files."""
    folder = tempfile.mkdtemp()
    subprocess.run(["mount", "-t", "tmpfs", "-o", "size=60m,mode=1777", "tmpfs", folder], check=True)
    try:
        tempfile.tempdir = folder
        run()
    finally:
        tempfile.tempdir = None
        subprocess.run(["umount", "-l", folder], check=True)
        os.rmdir(folder)


def with_many():
    system = System(sys.argv[1], sys.argv[2])
    try:
        text = open(system.at("etc/agents")).read()
        system.write("etc/agents", text.replace("changes 5 reads 5", "changes 5 reads 5000"))
        system.gate.kill(), system.gate.wait(), system.start_gate()
        many(system)
    finally:
        system.end()


if __name__ == "__main__":
    os.umask(0o022)
    if len(sys.argv) > 3:
        for name in sys.argv[3:]:
            GROUPS[name]()
        sys.exit()
    # Each group has a system of its own, so they can run at the same time.
    parts = [(name, subprocess.Popen([sys.executable, __file__, *sys.argv[1:], name], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)) for name in GROUPS]
    failed = 0
    for name, it in parts:
        said = it.communicate()[0]
        print(f"---- {name}\n{said}", end="")
        failed += it.returncode != 0
    sys.exit(1 if failed else 0)
