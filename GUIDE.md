# Guide

How to set Tellerslot up on a server, write rules and read the log. [README.md](README.md) says what it is, and [RULE.md](RULE.md) has every detail of the rules.

This guide sets up refunds at a payment company, as an example of a request with a number that has a limit. Any web API that takes its key in a header works the same way.

## Set it up

You need an x86-64 Linux machine (with AVX2) that runs systemd.

You can build Tellerslot, which also checks the proof on your machine, or use the programs that GitHub built. For the second, get `tellerslot-linux-x86_64.tar.gz` from the releases page, unpack it, and go on at step 3 with its folder instead of `dist`. They were built on Debian 12, and run on that or anything newer.

To build, on Debian or Ubuntu:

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
