# Tellerslot

Let an AI agent use a web API without giving it the key.

You write a short rule, such as "it may refund up to $50.00 of one payment". The agent can ask for anything. Only requests that fit the rule are sent, with your key added on the way, and every request is written to a log before anything happens. The agent never sees the key, and sees only the parts of each reply that you picked.

The part that decides is written in [Rattle](https://github.com/anthropics/rattle) and comes with a machine-checked proof that it keeps to the rule. The build fails if the proof doesn't check.

```
# Support may look at refunds, and refund up to $50.00 of a payment.
allow GET /v1/refunds/{id}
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

Each box is its own program. The gate and the pipe run as two Linux users of their own, and the agent as a third, so the agent can't read the key, the log or the memory of the others. Nothing goes over the network but the pipe's encrypted connection to the one service you named.

The agent asks through MCP, with one tool for each `allow` line. It could also write to the gate's socket itself, and would get no further that way.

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

**5. Write the rule.** Edit `/etc/tellerslot/stripe/support.rule`, and remove the `#` before the example in `/etc/tellerslot/stripe/agents`. Then check it, and start:

```sh
tellerslot-gate check /etc/tellerslot/stripe/support.rule
sudo systemctl enable --now tellerslot-pipe@stripe tellerslot-gate@stripe
```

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

The agent always gets the three-digit status. [RULE.md](RULE.md) has every detail. Changes to a rule hold from the next request on. A rule file with a mistake lets nothing through.

Think about what a rule adds up to. "Refund up to $50.00" allows many refunds of $50.00, so set `changes` in the `agents` file to how many requests that change something you can live with in a day. There is no limit on the total amount.

## The log

`/var/log/tellerslot/stripe/2026-12-30.log` has two lines for a request:

```
95cbf0f06b7df6ab support-bot 2026-12-30T17:20:11Z allowed POST /v1/refunds payment_intent=pi_3ABC&amount=500
95cbf0f06b7df6ab support-bot 2026-12-30T17:20:12Z done status 200
```

The first is on disk before anything is sent. If the disk is full, nothing is sent. Look for these:

- `allowed` without a `done` line, or with `could not finish`: the request may or may not have reached the service. Look there before you try again. Tellerslot never sends anything twice by itself.
- `over the daily limit`: the agent has used up its limit for the day (in UTC).

The log isn't deleted by itself.

## What is proved, and what isn't

**Proved, for the core.** Whatever the agent, the rule file, the service or the operating system's answers are:

- It sends only requests that fit the rule, exactly as the agent wrote them. For the refund rule above there is a [proof about money](core/proofs/Examples.antt): any refund that gets through is of 5,000 cents or less.
- It writes the whole request to the log before it sends it or answers.
- Its answer is exactly what [RULE.md](RULE.md) says, and depends on nothing but the request, the rule and the reply.
- It opens no files and no connections, and starts no programs.

The statements are in [`core/specs`](core/specs). They are what you have to read and trust, along with Rattle itself.

**Not proved:**

- The gate, the pipe and the MCP front. They are about 1,100 lines of Rust. The pipe has the key, so a mistake there could leak it. These parts are tested by running them, and by attacks on them.
- That the core always ends. The gate stops it after 25 seconds, and then tells the agent only that it could not finish.
- The daily limits. The gate counts, not the core.
- Linux. Whoever is root on the machine can read the key.
- That your rule is what you want. If the service itself repeats secrets after words that you `show`, digits of them can be seen.

## Check it yourself

```sh
cd dist && sudo python3 ../check/system.py ./tellerslot-core .    # the whole system, as separate users
python3 ../check/core.py ./tellerslot-core                        # the core: random requests, kills, failures
sudo python3 ../check/attack.py ./tellerslot-core .               # tries to guess the key
python3 ../check/bugs.py                                          # plants bugs in the core: the proof must refuse them
```

These need `python3`, `strace` and `openssl`.

## Licence

Apache 2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
