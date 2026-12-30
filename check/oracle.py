"""Reference implementation of RULE.md, written from that document alone."""

REQUEST_READ = 4097      # channel 0
RULE_READ = 65536        # channel 3
REPLY_READ = 262144      # channel 5
REQUEST_MAX = 4096
N_MAX = 1_000_000_000_000_000

DIGITS = b"0123456789"
ID_LETTERS = (b"ABCDEFGHIJKLMNOPQRSTUVWXYZ"
              b"abcdefghijklmnopqrstuvwxyz" + DIGITS + b"_-")
NUMBER_BYTES = DIGITS + b".-"


def run_end(data, start, wanted):
    """The end of the longest run of `wanted` bytes that begins at `start`."""
    end = start
    while end < len(data) and data[end] in wanted:
        end += 1
    return end


def whole_number(digits):
    """The value of `digits`, or None if it isn't from 1 to N_MAX or has a leading zero."""
    if digits == b"" or run_end(digits, 0, DIGITS) != len(digits):
        return None
    if digits[0:1] == b"0" or len(digits) > len(str(N_MAX)):
        return None
    value = int(digits)
    return value if value <= N_MAX else None


def lines(given):
    """The stamp, and the list of the rule's lines."""
    parts = given[:RULE_READ].split(b"\n")
    parts.pop()  # What follows the last newline isn't a line.
    if not parts:
        return b"", []
    return parts[0], parts[1:]


def readable(ask: bytes) -> bool:
    ask = ask[:REQUEST_READ]
    if len(ask) > REQUEST_MAX or ask[-1:] != b"\n":
        return False
    return all(32 <= byte <= 126 for byte in ask[:-1])


def template_fits(template, ask):
    t = 0  # the place in the template
    a = 0  # the place in the request
    while t < len(template):
        if template[t:t + 1] != b"{" or template[t:t + 2] == b"{{":
            # One plain byte. "{{" is written with two bytes and fits one.
            if ask[a:a + 1] != template[t:t + 1]:
                return False
            t += 2 if template[t:t + 1] == b"{" else 1
            a += 1
            continue
        close = template.find(b"}", t + 1)
        if close < 0:
            return False
        hole = template[t + 1:close]
        t = close + 1
        if hole == b"id":
            end = run_end(ask, a, ID_LETTERS)
            if end == a:
                return False
        elif hole[:3] == b"1..":
            largest = whole_number(hole[3:])
            end = run_end(ask, a, DIGITS)
            value = whole_number(ask[a:end])
            if largest is None or value is None or value > largest:
                return False
        else:
            return False
        a = end
    return ask[a:] == b"\n"


def allowed(given: bytes, ask: bytes) -> bool:
    if not readable(ask):
        return False
    _, rule = lines(given)
    return any(template_fits(line[len(b"allow "):], ask)
               for line in rule if line.startswith(b"allow "))


def record(given: bytes, ask: bytes) -> bytes:
    stamp, _ = lines(given)
    if not readable(ask):
        return stamp + b" unreadable\n"
    if not allowed(given, ask):
        return stamp + b" refused " + ask
    return stamp + b" allowed " + ask


def message(given: bytes, ask: bytes) -> bytes:
    return ask if allowed(given, ask) else b""


def status_line(reply):
    start = b"HTTP/1.1 "
    code = reply[len(start):len(start) + 3]
    if reply.startswith(start) and run_end(code, 0, DIGITS) == 3:
        return b"status " + code + b"\n"
    return b"no status\n"


def show(text, reply):
    """What one `show` line gives, where `text` is what follows `show `."""
    brace = text.find(b"{")
    words = text if brace < 0 else text[:brace]
    place = reply.find(words)  # Empty words are found at 0.
    if place < 0:
        return b""
    if brace < 0:
        return words + b"\n"
    start = place + len(words)
    end = run_end(reply, start, NUMBER_BYTES)
    if 1 <= end - start <= 20 and end < len(reply) and reply[end] not in ID_LETTERS:
        return words + reply[start:end] + b"\n"
    return b""


def answer(given: bytes, ask: bytes, reply: bytes) -> bytes:
    if not readable(ask):
        return b"unreadable\n"
    if not allowed(given, ask):
        return b"refused\n"
    reply = reply[:REPLY_READ]
    _, rule = lines(given)
    out = status_line(reply)
    for line in rule:
        if line.startswith(b"show "):
            out += show(line[len(b"show "):], reply)
    return out


if __name__ == "__main__":
    # The document's example.
    G = (b"stamp\n# Support\nallow GET /v1/refunds/{id}\n"
         b"allow POST /v1/refunds payment_intent={id}&amount={1..5000}\n"
         b'show "status": "succeeded"\nshow "amount": {number}\n')
    ASK = b"POST /v1/refunds payment_intent=pi_3ABC&amount=500\n"
    REPLY = b'HTTP/1.1 200 OK\r\n\r\n{"amount": 500, "status": "succeeded"}'
    assert answer(G, ASK, REPLY) == b'status 200\n"status": "succeeded"\n"amount": 500\n'
    assert record(G, ASK) == b"stamp allowed " + ASK and message(G, ASK) == ASK
    OVER = ASK.replace(b"500\n", b"5001\n")
    assert answer(G, OVER, REPLY) == b"refused\n" and message(G, OVER) == b""
    assert record(G, OVER) == b"stamp refused " + OVER
    assert record(G, b"a\tb\n") == b"stamp unreadable\n"
    assert answer(G, b"", b"") == b"unreadable\n" and answer(G, ASK, b"") == b"no status\n"

    # Lines and limits.
    assert lines(b"") == (b"", []) and lines(b"abc") == (b"", [])
    assert lines(b"s\na\nb") == (b"s", [b"a"])
    assert readable(b"\n") and not readable(b"a\nb\n") and not readable(b"a")
    assert readable(b"a" * 4095 + b"\n") and not readable(b"a" * 4096 + b"\n")
    PAD = RULE_READ - len(b"s\nallow a\n")
    assert allowed(b"s" + b"s" * PAD + b"\nallow a\n", b"a\n")
    assert not allowed(b"ss" + b"s" * PAD + b"\nallow a\n", b"a\n")

    # Templates: (template, request without its newline, whether it fits).
    for template, ask, fits in [
            (b"", b"", True), (b"", b"a", False), (b"a", b"ab", False), (b"ab", b"a", False),
            (b"{id}", b"", False), (b"{id}/x", b"a-_9/x", True), (b"{id}-x", b"a-x", False),
            (b"{1..50}", b"50", True), (b"{1..50}", b"51", False), (b"{1..50}", b"0", False),
            (b"{1..50}", b"05", False), (b"{1..50}1", b"501", False), (b"{1..50}0", b"50", False),
            (b"{id}{id}", b"ab", False), (b"a\r", b"a", False), (b"{1..9}{id}", b"3a", True),
            (b"{1..1000000000000000}", b"1000000000000000", True),
            (b"{1..1000000000000000}", b"1000000000000001", False),
            (b"{1..1000000000000001}", b"1", False), (b"{1..05}", b"1", False),
            (b"{1..0}", b"1", False), (b"{1..}", b"1", False), (b"{2..5}", b"3", False),
            (b"{{id}", b"{id}", True), (b"{{{id}}", b"{ab}", True), (b"{", b"{", False),
            (b"{id", b"a", False), (b"{}", b"{}", False), (b"a}", b"a}", True)]:
        assert allowed(b"s\nallow " + template + b"\n", ask + b"\n") == fits, (template, ask)

    # What the agent sees.
    assert status_line(b"HTTP/1.1 20") == status_line(b"HTTP/1.0 200") == b"no status\n"
    assert show(b"n={number}", b"n=x n=5") == b"" and show(b"n={", b"n=-1.5e3") == b"n=-1.5\n"
    assert show(b"n={", b"n=5") == b"" and show(b"n={", b"n=5 ") == b"n=5\n"
    assert show(b"n={", b"n=" + b"1" * 20 + b",") == b"n=" + b"1" * 20 + b"\n"
    assert show(b"n={", b"n=" + b"1" * 21 + b",") == b"" and show(b"n", b"x") == b""
    assert show(b"", b"") == b"\n" and show(b"{", b"12 n") == b"12\n" and show(b"{", b"n") == b""
    assert show(b"a{{", b"a{1 a1 ") == b"" and show(b"a}", b"a}") == b"a}\n"
    # A byte beyond the limit doesn't count as the one that follows a number.
    CUT = b"n=5".rjust(REPLY_READ, b" ")
    assert answer(b"s\nallow a\nshow n={\n", b"a\n", CUT + b" ") == b"no status\n"
    assert answer(b"s\nallow a\nshow n={\n", b"a\n", CUT[1:] + b" ") == b"no status\nn=5\n"
    print("ok")
