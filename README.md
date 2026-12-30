# Tellerslot

**Let an AI agent use an API key without giving it the key, or everything the key can do.**

Many API keys are all or nothing. A Hetzner Cloud token, for example, is ["Read" or "Read & Write"](https://docs.hetzner.com/cloud/api/getting-started/generating-api-token), and the second one can delete every server. In April 2026, a coding agent [wiped a startup's database and its newest backups](https://www.techspot.com/news/112207-ai-coding-agent-running-claude-wiped-startup-database.html) with a single API call.

With Tellerslot, you write down what the agent may do:

```
# See how a server is doing
allow GET /v1/servers/{id}
# Restart a server
allow POST /v1/servers/{id}/actions/reboot
show "status": "running"
```

The agent can ask for anything. Only what fits a line is sent, with your key added on the way. Each request is in a log before it leaves. The agent never sees the key.

The part that decides is written in [Rattle](https://github.com/anthropics/rattle) and has a **machine-checked proof** that it keeps to the rule. If the proof doesn't check, it doesn't build.

![In the demo, an agent with the key deletes a database. Behind Tellerslot, the same request is refused.](demo/demo.svg)

## Try it

All you need is Docker, on Linux or on a Mac:

```sh
docker run --rm -it --name tellerslot ghcr.io/christopherkarani/tellerslot-demo
```

It runs everything against a pretend cloud company, shows you the above, and then lets you be the agent. While it is open, you can also let Claude Code try, from another terminal:

```sh
claude mcp add tellerslot -- docker exec -i -u agent tellerslot tellerslot-mcp /run/tellerslot/gate/gate.sock
```

For a real server, there is [a guide](GUIDE.md). It needs x86-64 Linux with systemd.

## Early release

**Don't put a key that matters behind it yet.** What you should know:

- Claude, an AI, wrote the code and the proof. Nobody outside the project has reviewed them.
- It has been tried with a pretend payment service, a pretend cloud company, and two public services that need no key. It has not been used with a real account.
- The demo has run on x86-64 Linux, and as its arm64 version in an emulator. Nobody has reported from a real Mac yet.
- Groups of AI agents attacked it in five rounds. None got the key or a forbidden request through, but the later rounds still found smaller problems. [All of them are listed](SECURITY.md).

## Is it for you?

It is for agents that **do** things: restart, retry, cancel, refund up to a limit, set a label. It is not for:

- **Reading.** The agent gets the status, and only words and numbers that you picked from a reply.
- **Free text.** A request can have ids and numbers where you allow them, and nothing else that varies.
- **Totals.** You can limit how many requests an agent makes in a day, and the amount in each, but not the sum.
- **Asking a person first.** Some services have that built in. Stripe, for one, can [hold what an agent does until someone approves it](https://docs.stripe.com/account/approvals).

[OneCLI](https://github.com/onecli/onecli), [Agent Vault](https://github.com/Infisical/agent-vault) and [OpenShell](https://github.com/ai-openshell/openshell) also keep keys away from agents, and are further along. We looked for one where the part that applies the rule is proved to obey it, and found none.

## How it works

```
 agent ──> gate ──> core ──> pipe ──> the service
            │        │        └ has the key, and knows nothing of the rule
            │        └ applies the rule, writes the log. Proved. Never has the key
            └ knows the agent by its Linux user, counts, and starts a new core for each request
```

Each box is its own program. The gate and the pipe run as two Linux users of their own, and the agent as a third, so the agent can't read the key, the log or the memory of the others. Only the pipe uses the network, for an encrypted connection to the one service you named (and to look up its address).

The agent asks through MCP, with one tool for each `allow` line. It could also write to the gate's socket itself, and would get no further that way: the rule as a whole is the limit, and not the tool. An agent's requests run one at a time.

## What is proved, and what isn't

**Proved, for the core.** Whatever the agent, the rule file, the service or the operating system's answers are:

- It sends only requests that fit the rule, exactly as the agent wrote them. For a rule that allows refunds of up to $50.00 there is a [proof about the amount](core/proofs/Meaning.antt) (`refund_is_within`): any refund that this line lets through has an amount of 5,000 or less.
- It writes its whole line to the log before it sends the request or answers. The line has the request in full, unless it is `unreadable`: too long, or not one line of plain text with a newline at its end.
- Its answer is exactly what [RULE.md](RULE.md) says, and depends on nothing but the request, the rule and the reply.
- It opens no files and no connections, and starts no programs.

The statements are in [`core/specs`](core/specs). What ties them to the program are the two clauses above `main` in [`core/src/main.rt`](core/src/main.rt) and [`core/proofs/Guarantee.antt`](core/proofs/Guarantee.antt). Those are what you have to read and trust, along with Rattle itself.

**Not proved:**

- The gate, the pipe and the MCP front. They are about 1,600 lines of Rust, with comments and tests. The pipe has the key, so a mistake there could leak it. These parts are tested by running them, and by [attacks on them](SECURITY.md).
- How long the core takes, how much memory it uses, or that it always ends. The gate stops it after 25 seconds, and then tells the agent only that it could not finish.
- The daily limits. The gate counts, not the core.
- Linux. Whoever is root on the machine can read the key.
- That your rule is what you want. `tellerslot-gate check` explains a rule with examples, and points out some traps. If the service itself repeats secrets after words that you `show`, digits of them can be seen.

## Check it yourself

```sh
cd dist && sudo python3 ../check/system.py ./tellerslot-core .    # the whole system, as separate users
python3 ../check/core.py ./tellerslot-core                        # the core: random requests, kills, failures
sudo python3 ../check/attack.py ./tellerslot-core .               # tries to guess the key
python3 ../check/bugs.py                                          # plants bugs in the core, which the proof must refuse
```

These need `python3`, `strace` and `openssl`, and a `/tmp` that programs can run from (or another folder in `TMPDIR`). `attack.py` can also show that it does find a key where there is a leak: build a second set of programs with `check/leaky-pipe.patch` applied to `gateway`, and give their folder as a third argument.

## Licence

Apache 2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
