#!/usr/bin/env python3
"""Runs the core for real, many times, and compares it with check/oracle.py.

usage: core.py CORE [oracle] [bytewise] [killed] [failing] [calls]
"""
import collections
import concurrent.futures as futures
import os
import random
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import oracle

CORE = os.path.abspath(sys.argv[1])
DIGITS = b"0123456789"


# ---- Random cases. Most are close to a rule's line, since that is where mistakes would be.

def some(r, letters, low, high):
    return bytes(r.choice(letters) for _ in range(r.randint(low, high)))


def an_id(r):
    return some(r, b"abcXYZ019_-", 1, 12)


def a_template(r):
    """A template, and a function that makes a request for it."""
    parts, fill = [], []
    for _ in range(r.randint(1, 6)):
        kind = r.random()
        if kind < 0.45:
            text = r.choice([b"POST /v1/refunds ", b"GET /a/", b"&amount=", b"x=", b"}", b"/", b" ", some(r, b"aZ9 =&/.", 1, 4)])
            parts.append(text)
            fill.append(lambda text=text: text)
        elif kind < 0.65:
            parts.append(b"{id}")
            fill.append(lambda: an_id(r))
        elif kind < 0.9:
            top = r.choice([1, 9, 10, 50, 5000, 10**15 - 1, 10**15, r.randint(1, 10**6)])
            parts.append(b"{1..%d}" % top)
            fill.append(lambda top=top: b"%d" % r.choice([1, top, top, top + 1, max(1, top - 1), 0, r.randint(1, top), top * 10]))
        elif kind < 0.95:
            parts.append(b"{{")
            fill.append(lambda: b"{")
        else:
            parts.append(r.choice([b"{}", b"{ID}", b"{1..0}", b"{1..05}", b"{2..5}", b"{1..}", b"{1..%d}" % (10**15 + 1),
                                   b"{1..99999999999999999999999}", b"{id", b"{i{d}", b"{1.5}", b"{id }"]))
            fill.append(lambda: r.choice([b"a", b"3", b""]))
    return b"".join(parts), lambda: b"".join(f() for f in fill)


def spoiled(r, text):
    if not text or r.random() < 0.6:
        return text
    at = r.randrange(len(text))
    return r.choice([
        text[:at] + text[at + 1:], text[:at] + bytes([r.randrange(256)]) + text[at:], text[:at] + bytes([r.randrange(256)]) + text[at + 1:],
        text[:at], text + text, text + b"\n", text[:-1], text[:at] + b"0" + text[at:], text.replace(b"\n", b"\r\n")])


WORDS = [b'"status": "succeeded"', b'"amount": ', b"n=", b"ok", b"", b"aab", b"\r\n", b"}"]


def a_case(r):
    lines, makers = [], []
    for _ in range(r.randint(0, 5)):
        kind = r.random()
        if kind < 0.6:
            template, make = a_template(r)
            lines.append(b"allow " + template)
            makers.append(make)
        elif kind < 0.9:
            lines.append(b"show " + r.choice(WORDS) + r.choice([b"", b"", b"{number}", b"{"]))
        else:
            lines.append(r.choice([b"", b"# note", b"Allow GET /", b"allow", b"show", b" allow GET /", some(r, b"alow {}", 0, 9)]))
    given = b"".join(line + b"\n" for line in [r.choice([b"7f3a bot 2026-12-30T18:00:00Z", b"", b"s"])] + lines)
    ask = (r.choice(makers)() if makers and r.random() < 0.95 else some(r, b"GET /a0", 0, 8)) + b"\n"
    reply = r.choice([b"HTTP/1.1 200 OK\r\n", b"HTTP/1.1 40", b"HTTP/1.1 40x", b"HTTP/1.0 200 OK\r\n", b"", b"HTTP/1.1 2000"])
    for _ in range(r.randint(0, 5)):
        reply += r.choice(WORDS + [b"aaab", b'"status": "succ'])
        reply += r.choice([b"", b"5", b"500,", b"-12.50}", b"12345678901234567890,", b"123456789012345678901,", b" 7", b"1e-05,", b"5x", b"5_", b"5\xff"])
    if r.random() < 0.02:
        ask = b"GET /" + b"a" * r.choice([4089, 4090, 4091, 4092, 9000]) + b"\n"
        given += b"allow GET /{id}\n"
    if r.random() < 0.01:
        given += b"#" * r.choice([65500, 70000]) + b"\n" + given
    if r.random() < 0.01:
        reply += b"." * r.choice([5000, 262144 - len(reply) - 3, 300000]) + b"ok n=77 n=78"
    if r.random() < 0.15:
        given = spoiled(r, given)
    return given, spoiled(r, ask), spoiled(r, reply)


def expected(given, ask, reply):
    return oracle.record(given, ask), oracle.message(given, ask), oracle.answer(given, ask, reply)


# ---- One run

class Run:
    """One run of the core on files. `before` goes in front of the command, for strace."""

    def __init__(self, folder, given, ask, reply, before=(), full=None):
        names = {}
        for channel, text in ((3, given), (0, ask), (5, reply)):
            names[channel] = os.path.join(folder, str(channel))
            with open(names[channel], "wb") as f:
                f.write(text)
        for channel in (1, 4, 6):
            names[channel] = "/dev/full" if channel == full else os.path.join(folder, str(channel))
            if channel != full:
                open(names[channel], "wb").close()
        shell = 'exec "$@" 0<%s 1>%s 3<%s 4>%s 5<%s 6>>%s' % tuple(names[c] for c in (0, 1, 3, 4, 5, 6))
        done = subprocess.run(["/bin/sh", "-c", shell, "sh", *before, CORE], stderr=subprocess.PIPE, timeout=20)
        self.status, self.said = done.returncode, done.stderr
        out = [b"" if c == full else open(names[c], "rb").read() for c in (6, 4, 1)]
        self.record, self.message, self.answer = out


def in_parallel(job, count, size):
    chunks = [(seed, size) for seed in range(count // size)]
    total = collections.Counter()
    with futures.ProcessPoolExecutor(os.cpu_count()) as pool:
        for part in pool.map(job, chunks):
            total.update(part)
    return total


def check(holds, *what):
    if not holds:
        raise SystemExit("FAILED: " + " ".join(repr(w)[:600] for w in what))


def oracle_job(chunk):
    seed, size = chunk
    r, seen = random.Random(seed), collections.Counter()
    with tempfile.TemporaryDirectory() as folder:
        for _ in range(size):
            case = a_case(r)
            run, want = Run(folder, *case), expected(*case)
            check(run.status == 0, "status", run.status, *case)
            check((run.record, run.message, run.answer) == want, "differs", case, (run.record, run.message, run.answer), want)
            seen["allowed" if want[1] else "unreadable" if want[2] == b"unreadable\n" else "refused"] += 1
            seen["with something shown"] += want[2].count(b"\n") > 1
            seen["no status"] += want[2].startswith(b"no status")
    return seen


def bytewise_job(chunk):
    """Every input arrives a byte at a time, through real pipes."""
    seed, size = chunk
    r, seen = random.Random(10**6 + seed), collections.Counter()
    while seen["runs"] < size:
        case = a_case(r)
        if max(map(len, case)) > 600:
            continue
        ends = {c: os.pipe() for c in (0, 1, 3, 4, 5, 6)}
        pid = os.fork()
        if pid == 0:
            for c, (read, write) in ends.items():
                os.dup2(read if c in (0, 3, 5) else write, 100 + c)
            for c in ends:
                os.dup2(100 + c, c)
            os.closerange(7, 200)
            os.execv(CORE, ["core"])
        for c, (read, write) in ends.items():
            os.close(read if c in (0, 3, 5) else write)
        try:
            for c, text in ((3, case[0]), (0, case[1]), (5, case[2])):
                try:
                    for i in range(len(text)):
                        os.write(ends[c][1], text[i:i + 1])
                except BrokenPipeError:
                    check(c == 5, "stopped reading", c, case)
                os.close(ends[c][1])
            out = []
            for c in (6, 4, 1):
                with open(ends[c][0], "rb") as f:
                    out.append(f.read())
        finally:
            status = os.waitpid(pid, 0)[1]
        check(status == 0 and tuple(out) == expected(*case), "bytewise", status, case, out, expected(*case))
        seen["runs"] += 1
    return seen


def keeps_the_order(run, case):
    """What has to be true wherever the core stops."""
    record, message, answer = expected(*case)
    check(record.startswith(run.record), "record", case, run.record)
    check(message.startswith(run.message), "message", case, run.message)
    check(answer.startswith(run.answer), "answer", case, run.answer)
    if run.message or run.answer:
        check(run.record == record, "left before it was recorded", case)


def killed_job(chunk):
    """The core is killed at a system call of our choice."""
    seed, size = chunk
    r, seen = random.Random(2 * 10**6 + seed), collections.Counter()
    with tempfile.TemporaryDirectory() as folder:
        for _ in range(size):
            case = a_case(r)
            call, when = r.choice([("read", 1), ("read", 3), ("read", 5), ("read", 6), ("write", 1), ("write", 1), ("write", 2), ("write", 2), ("write", 3)])
            run = Run(folder, *case, before=["strace", "-qq", "-o", "/dev/null", "-e", "trace=read,write",
                                             "-e", f"inject={call}:signal=KILL:when={when}"])
            keeps_the_order(run, case)
            seen["killed" if run.status in (-9, 137) else "ended first"] += 1
            seen["killed after sending"] += run.status in (-9, 137) and bool(run.message)
            seen["killed after recording, before sending"] += run.status in (-9, 137) and bool(run.record) and not run.message
    return seen


def failing_job(chunk):
    """A system call of our choice fails, or an output is a full disk."""
    seed, size = chunk
    r, seen = random.Random(3 * 10**6 + seed), collections.Counter()
    with tempfile.TemporaryDirectory() as folder:
        for _ in range(size):
            case = a_case(r)
            if r.random() < 0.4:
                full = r.choice([1, 4, 6])
                run = Run(folder, *case, full=full)
                if full == 6:
                    check(run.status == 1 and not run.message and not run.answer, "full record", case, run.__dict__)
                elif full == 4:
                    check(run.status == (1 if expected(*case)[1] else 0), "full message", case, run.__dict__)
                    keeps_the_order(run, case)
                else:
                    check(run.status == 1, "full answer", case, run.__dict__)
                    keeps_the_order(run, case)
                seen[f"channel {full} full"] += 1
                continue
            # strace counts each call's name on its own.
            call, when = r.choice([("read", 1), ("read", 3), ("read", 5), ("read", 6), ("write", 1), ("write", 2), ("write", 3)])
            error = r.choice(["EIO", "EBADF", "ENOSPC", "EPIPE", "EAGAIN"])
            run = Run(folder, *case, before=["strace", "-qq", "-e", "trace=read,write",
                                             "-e", f"inject={call}:error={error}:when={when}"])
            keeps_the_order(run, case)
            failed = b"INJECTED" in run.said
            check(run.status == (1 if failed else 0), "status", failed, run.__dict__)
            if failed:
                calls = [line for line in run.said.splitlines() if re.match(rb"(read|write)\(", line)]
                check(b"INJECTED" in calls[-1], "went on after a failure", calls)
            seen["call failed" if failed else "ended first"] += 1
    return seen


def calls_job(chunk):
    """Every system call that the core makes."""
    seed, size = chunk
    r, seen = random.Random(4 * 10**6 + seed), collections.Counter()
    with tempfile.TemporaryDirectory() as folder:
        for _ in range(size):
            case = a_case(r)
            run = Run(folder, *case, before=["strace", "-qq", "-f"])
            for line in run.said.splitlines()[1:]:
                call = re.match(rb"(\w+)\((\d*)", line)
                if call:
                    name = call[1].decode()
                    seen[name + (" " + call[2].decode() if name in ("read", "write") else "")] += 1
    allowed = {"read 0", "read 3", "read 5", "write 1", "write 4", "write 6"}
    check({k for k in seen if k.startswith(("read", "write", "open", "socket", "send", "recv"))} <= allowed, "calls", seen)
    return seen


JOBS = {
    "oracle": (oracle_job, 20000, 250), "bytewise": (bytewise_job, 800, 50), "killed": (killed_job, 1000, 50),
    "failing": (failing_job, 1000, 50), "calls": (calls_job, 200, 50),
}

if __name__ == "__main__":
    for name in sys.argv[2:] or JOBS:
        job, count, size = JOBS[name]
        print(f"ok {name}: {count} runs,", ", ".join(f"{k} {v}" for k, v in sorted(in_parallel(job, count, size).items())), flush=True)
