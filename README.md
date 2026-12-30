# Tellerslot

Let an AI agent use a web API without giving it the key.

You write a short rule, such as "it may refund up to $50.00 of one payment". The agent can ask for anything. Only requests that fit the rule are sent, with your key added on the way. Each is in a log before it leaves. The agent never sees the key, and sees only the parts of each reply that you picked.

The part that decides is written in [Rattle](https://github.com/anthropics/rattle) and comes with a machine-checked proof that it keeps to the rule. The build fails if the proof doesn't check.

```
# Look at a refund
allow GET /v1/refunds/{id}
# Refund up to $50.00 of a payment. The amount is in cents
allow POST /v1/refunds payment_intent={id}&amount={1..5000}
show "status": "succeeded"
show "amount": {number}
```

**Status: new, and not yet reviewed by anyone outside the project.** Read [what is proved and what isn't](#what-is-proved-and-what-isnt) before you trust it with a key that matters.

## How it works

```
 agent ──> gate ──> core ──> pipe ──> the service
            │        │        └ has the key, and knows nothing of the rule
            │        └ applies the rule, writes the log. Proved. Never has the key
            └ knows the agent by its Linux user, counts, and starts a new core for each request
```

Each box is its own program. The gate and the pipe run as two Linux users of their own, and the agent as a third, so the agent can't read the key, the log or the memory of the others. Only the pipe uses the network, for an encrypted connection to the one service you named (and to look up its address).

The agent asks through MCP, with one tool for each `allow` line. It could also write to the gate's socket itself, and would get no further that way: the rule as a whole is the limit, and not the tool. An agent's requests run one at a time.

## Set it up

You need an x86-64 Linux machine (with AVX2) that runs systemd, and `gcc`, `cmake`, `curl` and `git`. On Debian or Ubuntu:

```sh
sudo apt-get install -y gcc g++ make cmake curl git xz-utils zstd
```

**1. Get the compilers.** Rust comes from [rustup.rs](https://rustup.rs). For Rattle, use the exact version that the proof was checked with:

```sh
curl -fsSL https://raw.githubusercontent.com/mikamika06/rattleup/4a52a8fb6d66212dd0d000d50a9e5f5e97e5d1b9/install.sh | RATTLEUP_VERSION=rattle-3237c1496 sh
export PATH="$HOME/.rattle/bin:$PATH"
```

**2. Build.** This checks the proof, and takes about a minute:

```sh
./build.sh
```

**3. Install.** The `dist` folder has all it needs, so you can also build on one machine and install on another, if the other's Linux isn't older.

```sh
sudo dist/install.sh
sudo dist/install.sh add stripe      # asks for the host, and for the key
```

**4. Give the agent a Linux user of its own**, if it doesn't have one. This is what keeps the key away from it, so never run it as root, as your own user, or with `sudo` rights:

```sh
sudo useradd --create-home support
```

Never put that user in the groups `tellerslot-pipe`, `tellerslot-gate`, `sudo` or `docker` either.

Two more things for a machine that matters:

- Before you start, give `/var/log/tellerslot` a disk partition of its own. Nothing is sent when it is full, and an agent that shares it could fill it.
- Run the agent in a container, or another network namespace. Linux tells every user how many bytes each connection on the machine carried, and so the length of the key and of each reply. Share the gate's folder with it, use the number of the agent's user, and give it no way to root, since root in the container could be any agent: `docker run --user "$(id -u support)" --cap-drop ALL --security-opt no-new-privileges -v /run/tellerslot-stripe:/run/tellerslot-stripe:ro ...`. The agent needs `tellerslot-mcp` in there too. It runs on images with glibc, such as Debian and Ubuntu, if they aren't older than the machine it was built on.

**5. Write the rule.** Edit `/etc/tellerslot/stripe/support.rule`, and remove the `#` before the example in `/etc/tellerslot/stripe/agents`. Then check both, and start:

```sh
tellerslot-gate check /etc/tellerslot/stripe/support.rule
sudo tellerslot-gate check /etc/tellerslot/stripe
sudo systemctl enable --now tellerslot-pipe@stripe tellerslot-gate@stripe
systemctl status tellerslot-pipe@stripe tellerslot-gate@stripe
```

If one of them isn't running, `sudo journalctl -u tellerslot-gate@stripe -u tellerslot-pipe@stripe` says why.

The `service` file says where requests go. It has notes on how to add headers, and on services that want their key in another header. Two more lines are for tests, or a service on your own network: `address 10.0.0.5:8443` connects there and still checks the certificate for `host`, and `ca /etc/tellerslot/stripe/ca.pem` trusts that certificate file and no other.

**6. Connect the agent.** Add this to the MCP settings of an agent that runs as that user:

```json
{ "mcpServers": { "stripe": { "command": "tellerslot-mcp", "args": ["/run/tellerslot-stripe/gate.sock"] } } }
```

To try it by hand:

```sh
sudo -u support python3 -c '
import socket
s = socket.socket(socket.AF_UNIX); s.connect("/run/tellerslot-stripe/gate.sock")
s.sendall(b"POST /v1/refunds payment_intent=pi_3ABC&amount=5001\n"); print(s.recv(9999).decode())'
```

**Later:**

- To install a newer build, run `sudo dist/install.sh` again. It restarts what is running.
- `sudo dist/install.sh key stripe` changes the key, and `sudo dist/install.sh remove stripe` deletes the key and the settings, and keeps the log.
- A change to a rule holds from the next request on. An agent that is connected may have to list its tools again. After a change to `agents`, run `sudo tellerslot-gate check /etc/tellerslot/stripe` and then restart the gate. A mistake in that file, or a user in it that doesn't exist, stops all agents of the service. Take an agent out of that file, and restart, before you delete its Linux user, as Linux gives the number to the next one. After a change to `service`, restart the pipe.
- For another service, use `add` with another name. All pipes run as the same Linux user.

## Rules

A rule is a list of `allow` and `show` lines. The comment above an `allow` line is what the agent reads about it.

| In an `allow` line | |
|---|---|
| `{id}` | Letters, digits, `_` and `-` |
| `{1..5000}` | A whole number in that range |
| anything else | Itself |

| A `show` line | What the agent gets |
|---|---|
| `show "status": "succeeded"` | Those words, if the reply has them |
| `show "amount": {number}` | Those words, and the number that follows them |

The agent also gets the three-digit status. Agents can read all rule files, with their comments, so keep secrets out of them. [RULE.md](RULE.md) has every detail. A rule file with a mistake lets nothing through, and the agent is told `not sent`.

Think about what a rule adds up to. "Refund up to $50.00" allows many refunds of $50.00, so set `changes` in the `agents` file to how many requests that change something you can live with in a day. A GET counts as one that only reads, and the agent is told that it does. So if a GET of this service changes something, `changes` doesn't limit it. There is no limit on the total amount, and the amount is in whatever currency the payment has. After 1,000 refused requests in a day, an agent gets nothing more until midnight UTC. (Put `refusals 5000` at the end of its line in `agents` for another number.)

## The log

`/var/log/tellerslot/stripe/2026-12-30.support-bot.log` has two lines for a request that was let through, and one for a request that was refused:

```
95cbf0f06b7df6ab support-bot 2026-12-30T17:20:11Z allowed POST /v1/refunds payment_intent=pi_3ABC&amount=500
95cbf0f06b7df6ab support-bot 2026-12-30T17:20:12Z done status 200
4b52c0ef6077d9a6 support-bot 2026-12-30T17:21:40Z refused POST /v1/refunds payment_intent=pi_3ABC&amount=5001
```

The first is on disk before anything is sent. If the disk is full, nothing is sent. Look for these:

- `allowed` with no `done` line, `done could not finish`, or `done no status`: the service may or may not have got the request. Look there before you try again. Tellerslot never sends anything twice by itself.
- `over-limit changes`, `reads` or `refusals`: the agent has used up that limit for the day. Later requests that it stops aren't sent, and not logged either.

Why a request got `no status` is in the pipe's journal (`journalctl -u tellerslot-pipe@stripe`). A misspelled host looks like that too. What stopped a request before that, such as a mistake in the rule, is in the gate's journal. The log isn't deleted by itself. The day's counts are read from it, so don't move or delete today's file, or rename an agent, unless you want its count to start again, which it does once the gate is restarted.

## What is proved, and what isn't

**Proved, for the core.** Whatever the agent, the rule file, the service or the operating system's answers are:

- It sends only requests that fit the rule, exactly as the agent wrote them. For the refund rule above there is a [proof about the amount](core/proofs/Meaning.antt) (`refund_is_within`): any refund that this line lets through has an amount of 5,000 or less.
- It writes its whole line to the log before it sends the request or answers. The line has the request in full, unless it is `unreadable`: too long, or not one line of plain text with a newline at its end.
- Its answer is exactly what [RULE.md](RULE.md) says, and depends on nothing but the request, the rule and the reply.
- It opens no files and no connections, and starts no programs.

The statements are in [`core/specs`](core/specs). What ties them to the program are the two clauses above `main` in [`core/src/main.rt`](core/src/main.rt) and [`core/proofs/Guarantee.antt`](core/proofs/Guarantee.antt). Those are what you have to read and trust, along with Rattle itself.

**Not proved:**

- The gate, the pipe and the MCP front. They are about 1,600 lines of Rust, with comments and tests. The pipe has the key, so a mistake there could leak it. These parts are tested by running them, and by [attacks on them](SECURITY.md).
- How long the core takes, how much memory it uses, or that it always ends. The gate stops it after 25 seconds, and then tells the agent only that it could not finish.
- The daily limits. The gate counts, not the core.
- Linux. Whoever is root on the machine can read the key.
- That your rule is what you want. If the service itself repeats secrets after words that you `show`, digits of them can be seen.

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
