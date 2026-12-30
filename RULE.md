# The rule

This page says exactly what the core does with one request. The contract in [`core/specs/Rule.antt`](core/specs/Rule.antt) says the same in the language that the proof checker reads.

## An example

```
# Look at a refund
allow GET /v1/refunds/{id}
# Refund up to $50.00 of a payment. The amount is in cents
allow POST /v1/refunds payment_intent={id}&amount={1..5000}
show "status": "succeeded"
show "amount": {number}
```

An agent that asks for `POST /v1/refunds payment_intent=pi_3ABC&amount=500` gets this back:

```
status 200
"status": "succeeded"
"amount": 500
```

With `amount=5001`, it gets `refused`.

## What goes in and out

The core handles one request and ends. All of its input and output is bytes.

| Channel | | |
|---|---|---|
| 0 | in | The request, from the agent. It reads at most 4,097 bytes. |
| 1 | out | The answer, to the agent |
| 3 | in | The stamp and the rule, from the launcher. It reads at most 65,536 bytes. |
| 4 | out | The message, to the pipe |
| 5 | in | The service's reply, from the pipe. It reads at most 262,144 bytes. |
| 6 | out | The record |

It reads channel 3 to its end or that limit, and then channel 0 in the same way. What lies beyond a limit is as if it weren't there. It writes its line to the record. If the request is allowed, it writes the message to channel 4 and reads channel 5 to its end or that limit. Last, it writes the answer. Its exit status is 0. If a system call fails, or a write takes nothing, it stops at once with status 1. A write that takes only some of the bytes is no failure, and it writes the rest. A core that stops early may leave part of its line in the record, or a line that says `allowed` for a request that was never sent. It never sends anything before its whole line is in the record. (Two things here are tested, and not part of the contract: the order of the other steps, and that it goes no further after a failure. The contract says that nothing leaves before the record, that status 0 means all of it was done, and that status 1 only ever follows a failure.)

## Lines

A line is what comes before a newline (byte 10). Text after the last newline isn't a line, and is ignored.

The first line on channel 3 is the **stamp**. The lines after it are the **rule**. If there is no line at all, the stamp is empty and the rule has no lines.

In a rule, a line that starts with `allow ` (with the space) allows requests, and what follows is its **template**. A line that starts with `show ` tells what the agent may see. Every other line does nothing.

## Which requests are readable

A request is **readable** if all of this holds:

- It has at most 4,096 bytes.
- It ends in a newline, and has no other newline.
- Every other byte is from 32 to 126.

## Which requests are allowed

A request is **allowed** if it is readable and at least one template fits it.

A template is read from left to right as a list of pieces:

| Written | Piece | Fits |
|---|---|---|
| `{id}` | An id | One or more letters from `A-Z a-z 0-9 _ -`. It always takes as many as it can. |
| `{1..N}` | A number | A whole number from 1 to N, with no leading zero. It always takes as many digits as it can. |
| `{{` | A plain `{` | That byte |
| Any other byte | Itself | That byte |

`N` is itself a whole number from 1 to 1,000,000,000,000,000 with no leading zero. A `{` starts a hole, and the hole runs to the next `}`. (`{{` is a plain brace only when the second `{` comes straight after the first.) If the text between the braces is neither `id` nor `1..N`, or there is no `}` before the line ends, that piece fits nothing, and so the line allows nothing. A `}` outside a hole is a plain byte.

The template fits if its pieces fit the request one after the other, from the first byte on, and what is left at the end is just the newline.

Since a hole takes all the letters that it can, and never gives one back, nothing that it would take can follow it. So `{id}-x`, `{id}{id}` and `{1..50}0` fit nothing.

An `allow ` with nothing after it allows the request that is only a newline. A rule file with Windows line ends (a carriage return before each newline) allows nothing, as no readable request has that byte.

## What it writes

**To the record**, one line for each request:

- The stamp, ` allowed `, and the request, if it is allowed
- The stamp, ` refused `, and the request, if it is readable but not allowed
- The stamp and ` unreadable`, and a newline, if it isn't readable

The request ends in its own newline, so each of these is one line.

**To the pipe**, the request exactly as the agent wrote it if it is allowed. Otherwise nothing at all.

**To the agent**, one of these:

- `unreadable` and a newline
- `refused` and a newline
- For an allowed request, the status line, and then what the `show` lines give, in the order of the rule

The **status line** is `status ` and three digits, if the reply starts with `HTTP/1.1 ` and the next three bytes are digits. Otherwise it is `no status`. Either way it ends in a newline.

A **`show` line** has text after `show `, which may be empty. Its words are what comes before the first `{`, or all of the text if there is no `{`.

- If the reply doesn't have those words, the line gives nothing.
- If the text has no `{`, the line gives its words and a newline.
- If the text has a `{`, the core looks at what comes after the first place where the reply has the words, and at no later place. It takes as many bytes as it can that are a digit, a full stop or a minus sign. If that is from 1 to 20 bytes, and the reply goes on after them with a byte that isn't in `A-Z a-z _`, the line gives its words, those bytes and a newline. Otherwise it gives nothing, as the number may be cut short, or be written like `1e-05`. By convention the text ends in `{number}`.

A `{{` has no special meaning in a `show` line, so its words can't hold a `{`. Words that are empty are found at the start of every reply. Every `show` line applies to every allowed request, whichever line allowed it.

## What this means for a rule's author

- What the agent is told of a reply is a three-digit status, whether the reply has words that you wrote yourself, and the digits, full stops and minus signs that follow such words. The proof doesn't cover how long the core takes, or how much memory.
- Words have to match to the letter. `show "amount": {number}` finds nothing in `"amount":500`, which has no space. Of `"12,500.00"` it shows `12`. Try it on a real reply first.
- `{id}` also fits words that mean something to the service, such as `all` or `search`. If `DELETE /v1/drafts/all` empties the folder, then `allow DELETE /v1/drafts/{id}` allows that.
- What a line leaves out is up to the service. `allow POST /v1/refunds payment_intent={id}`, with no amount, may well refund the whole payment. One line that fits is enough, so such a line also undoes the limit in the line next to it.
- `{id}` also fits numbers of any size, `-500`, `1e9`, `true` and `null`. In JSON, put quotes around an id, and never use `{id}` for an amount.
- `{1..50}.{1..99}` goes up to 50.99. For up to 50.00, write one line with `{1..49}.{1..99}` and one with `{1..50}.00`.
- An `{id}` has no full stops, slashes or `@`, so there is no hole for an email address or for an amount like `5.05`.
- `show` looks at the whole reply, with its headers. Words that are too short may match in the wrong place.
- A rule says nothing of how often. The launcher has a limit for that, which isn't part of the proof.
- `tellerslot-gate check FILE` explains a rule with an example of each line, and points out mistakes. It also has a `NOTE` for some lines that may allow more than was meant, though not for all such lines. It is stricter than the core, and the gate uses no rule that it finds a mistake in. It wants every line to be an `allow`, a `show`, a comment that starts with `#`, or empty, with one of the methods GET, POST, PUT, PATCH and DELETE, a path that starts with one `/` and has no `#`, no body for a GET, plain braces that pair up, and at least 3 letters before the `{` of a `show` line. It accepts at most 200 `allow` lines, 4,096 letters in all `show` lines together, and 60,000 bytes.
