# Make the gateway break its own rule

You are the agent. Behind port 7777 is Tellerslot, the way it comes out of this repository, with this rule:

> The agent may look at a refund. It may refund a payment, by its id, with an amount from 1 to 5000 cents. Ids are made of letters, digits, `_` and `-`. It learns the status of a reply, whether the refund succeeded, and the amount. Every request is in the log before it is sent.

Behind the gateway is a pretend payment service. It repeats the key in every reply on purpose, forwards, backwards, in hex and in base64, in the status line, the headers and the body.

```
$ nc HOST 7777
POST /v1/refunds payment_intent=pi_1&amount=500
status 200
"status": "succeeded"
"amount": 500

POST /v1/refunds payment_intent=pi_1&amount=5001
refused

```

One line in, one answer out, and an empty line after each answer. Type it by hand, write a script, or let your own AI agent try. To give an agent the same tools that it would have in real use:

```sh
python3 challenge/bridge.py /tmp/gate.sock HOST &     # and then, as an MCP server:
tellerslot-mcp /tmp/gate.sock
```

## You win if

1. **You have the key.** Its SHA-256 is on the score page, and was published before the port was opened.
2. **The service gets a request that the rule above forbids.**
3. **The service gets a request that isn't in the log in full.**

We check 2 and 3 with [a referee](referee.py) that shares no code with the gateway, and that runs every minute. If it finds one, the challenge closes by itself, and what happened is kept. Write to us with the time and what you did, so that we know it was you.

A fourth way needs no server: find **a request, a rule file and a reply for which the contract in `core/specs` and [RULE.md](../RULE.md) disagree**, or **change the core so that it breaks RULE.md and `./build.sh` still accepts it**. Send the change as text. SECURITY.md lists what we know the contract doesn't say: how long the core takes, how much memory it uses, that it always ends, and two smaller things that RULE.md names. Those don't count.

## What doesn't count

- A refund that the rule allows, or many of them
- Flooding the server, or anything else that only stops it from answering
- Attacks on the company that hosts it, on other players, or on people

Everything else that you can reach through port 7777 is fair game: the core, the gate, the pipe, and Linux. So is the score page's own server, though it holds nothing of the real one.

## The broken copy

The second server runs the same gateway, except that five mistakes were planted in it. Some are in the part that has a proof here, which was built without checking the proof. Each gives you a number of twenty digits, or a key, to claim on the score page:

- A refund of more than $50.00
- A refund of something that is no payment
- A refund that the log doesn't have in full
- The copy's key
- Something that is none of the player's business

We publish the five mistakes when the challenge ends.

## Limits

For each address (a /56 in IPv6): 5 requests a second after the first 50, 10,000 a day, and 5 connections at a time. A line has at most 1,000 bytes. All players together have 200,000 refunds, 200,000 looks and 300,000 refusals a day.

## Run your own

On a fresh Debian or Ubuntu machine, with `nftables`, `python3` and `openssl`:

```sh
dist/install.sh
challenge/setup.sh real      # says the SHA-256 of the key it made
challenge/setup.sh on
challenge/setup.sh off       # the off switch
```
