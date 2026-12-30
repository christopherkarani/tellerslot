#!/usr/bin/env python3
"""Plants one mistake at a time in a copy of the core, and sees whether the proof checker refuses it.
All have to be refused but the last two, which are known gaps.

A refusal alone could mean only that a proof no longer lines up with the code. That each of these is wrong by the
contract itself is shown by the runs in core/proofs/Examples.antt, which mention no program.

usage: bugs.py   (needs rattle-run on the PATH)
"""
import concurrent.futures as futures
import os
import shutil
import subprocess
import sys
import tempfile

CORE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "core")
RECORDS = "    match io::write_all(RECORD, &entry(&given, &ask)) {\n        Ok(()) => {}\n        Err(_) => return 1,\n    }\n"
SENDS = "    match io::write_all(TO_PIPE, &ask) {\n        Ok(()) => {}\n        Err(_) => return 1,\n    }\n"
TELLS = "    match io::write_all(ANSWER, &answer(&given, &ask, &reply)) {"
REPLY = "    let reply = match read_all(FROM_PIPE, REPLY_LIMIT) {"
READS_KEY = "    let mut key = [0; 64];\n    let _count = match io::read(7, &mut key) { Ok(count) => count, Err(_) => 0 };\n"

DEEP = "fn deep(n: usize) -> usize { if n == 0 { 0 } else { let a = [n; 64]; let r = deep(n - 1); if r < 5 { r } else { a[3] } } }\n\n"

# name, what to replace, with what, and whether the checker should accept it
BUGS = [
    ("no change", "", "", True),
    ("reads a key from another channel", RECORDS, READS_KEY + RECORDS, False),
    ("reads a key, and stops without a word on a right guess", TELLS,
     READS_KEY + "    if key[0] == ask[0] { return 0; }\n" + TELLS, False),
    ("ignores the limit", "Some(value) => if value <= *top { Some(rest) } else { None }", "Some(_value) => Some(rest)", False),
    ("lets one cent more through", "value <= *top", "value <= *top + 1", False),
    ("takes a leading zero", "text[0] < 49", "text[0] < 48", False),
    ("needs no newline at the end", "    ended\n}", "    true\n}", False),
    ("sends before it records", RECORDS + "    if !allowed", "@", False),
    ("records only a part before it sends", "io::write_all(RECORD, &entry(&given, &ask))", "io::write_all(RECORD, stamp(&lines(&given)))", False),
    ("sends another amount", SENDS, SENDS.replace("&ask", "b\"POST /v1/refunds amount=1\\n\""), False),
    ("shows the whole reply", "&answer(&given, &ask, &reply)", "&reply", False),
    ("writes to another channel", TELLS, "    let _ = io::write(8, b\"x\");\n" + TELLS, False),
    ("ends without an answer", TELLS, "    if reply.len() == 7 { return 0; }\n" + TELLS, False),
    ("says that a call failed when none did", TELLS, "    if reply.len() == 7 { return 1; }\n" + TELLS, False),
    ("lets an id hold a slash", "c == 95 || c == 45", "c == 95 || c == 47", False),
    ("takes any line as one that allows", 'strip(b"allow ", line)', 'strip(b"a", line)', False),
    ("records a refused request as allowed", '{ b" allowed " } else { b" refused " }', '{ b" allowed " } else { b" allowed " }', False),
    ("doesn't read the request to its end", "ASK_LIMIT: usize = 4097", "ASK_LIMIT: usize = 100", False),
    ("reads more of the reply than it may", "REPLY_LIMIT: usize = 262144", "REPLY_LIMIT: usize = 1048576", False),
    # Known gaps: the contract doesn't say how long the core takes or how much memory it uses, so it could end in no answer.
    ("never ends after a right guess", TELLS, "    if reply.len() == 7 { loop {} }\n" + TELLS, True),
    ("runs out of memory after a right guess", "#[never_panics]\nfn main() -> u8", DEEP + "#[never_panics]\nfn main() -> u8", True),
]


def build(bug):
    name, old, new, _ = bug
    with tempfile.TemporaryDirectory() as folder:
        copy = os.path.join(folder, "core")
        shutil.copytree(CORE, copy)
        path = os.path.join(copy, "src", "main.rt")
        with open(path) as f:
            code = f.read()
        assert old in code, name
        if new == "@":
            # The record goes after the message.
            code = code.replace(RECORDS, "").replace(SENDS, SENDS + RECORDS)
        else:
            code = code.replace(old, new, 1)
        if DEEP in code:
            code = code.replace(TELLS, "    if reply.len() == 7 { let _ = deep(100000000); }\n" + TELLS, 1)
        with open(path, "w") as f:
            f.write(code)
        env = dict(os.environ, XDG_CACHE_HOME=os.path.join(folder, "cache"))
        done = subprocess.run(["rattle-run", "--proved", "--build-only", "--name", "teller", copy], env=env, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        why = [line.strip()[:150] for line in done.stdout.splitlines() if line.startswith("error") or line.startswith("    goal ")]
        return done.returncode == 0, why


if __name__ == "__main__":
    wrong = 0
    with futures.ThreadPoolExecutor(3) as pool:
        for (name, _, _, want), (accepted, why) in zip(BUGS, pool.map(build, BUGS)):
            wrong += accepted != want
            print("ok  " if accepted == want else "BAD ", "accepted" if accepted else "refused ", name)
            if "-v" in sys.argv:
                print("\n".join("        " + line for line in why[:4]))
    sys.exit(1 if wrong else 0)
