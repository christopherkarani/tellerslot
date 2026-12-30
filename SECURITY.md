# Security

## What counts as a break

Any of these, by an agent that can do all that its own Linux user can, or by a service that sends whatever it likes:

1. A request reaches the service that no line of the agent's rule allows.
2. A request reaches the service, and the log doesn't have it in full.
3. The agent learns something about the key.
4. The agent learns more of a reply than its rule shows.
5. The agent gets past its daily limits, or stops another agent's requests.

Please report one privately, through "Report a vulnerability" on the repository's Security page.

## Known limits

- The proof covers the core. The gate, the pipe and the MCP front are tested, and not proved.
- The contract says nothing of time or memory. A core that never ends, or runs out of memory, after some replies would meet it, and that would tell the agent something. The core in this repository does neither, but the proof doesn't say so. It does take longer when a reply has many places that nearly match a `show` line: up to about two seconds with the longest rule and reply that are accepted.
- Root on the machine can read the key. So can the user `tellerslot-pipe`, for all services.
- A limit is on the number of requests, and not on their total amount.
- A request that ran into a time limit may have reached the service. The log says so, but Tellerslot can't tell.
- There is no way yet to send an `Idempotency-Key` header with a value of its own for each request.
- If the service repeats a secret right after words that a rule shows, the agent can see its digits, full stops and minus signs.
- Linux shows every user of a network namespace how many bytes each connection carried. An agent in the same one as the pipe can work out the length of the key, and of replies. README.md says how to keep it apart.
- When the disk that has the log is full, nothing is sent for anyone. An agent that can write to that disk can fill it. README.md says how to keep it apart.
- An agent's requests run one at a time, so a slow service holds up that agent, and only that one.

## Attacks so far

Before the first release, groups of AI agents (Claude) attacked it from different sides, in rounds. Each could read all the code and had a machine to try things on. No person outside the project has reviewed it yet.

| Round | What it found | What was done |
|---|---|---|
| 1 | The contract accepted a core that reads past the limits in RULE.md. | The contract has upper limits now. |
| | One MCP tool could send what another was for, if the rule allows both. | A tool only sends what fits its own line. |
| | A number such as `1e-05` was shown as `1`. | A number is shown only if no letter follows it. |
| | A reply that was cut off at 1 MB and had no length counted as whole. | It counts as no reply. |
| | A rule file with a mistake gave the agent the wrong explanation, and an upgrade left the old programs running. | Fixed, with a dozen smaller things in the installer, the front and the README. |
| 2 | Nothing serious. A second checker, written from RULE.md alone, agreed with the core in 104,000 cases. | |
| | A call that the client had cancelled was still sent if it was waiting. | It is dropped. |
| | When the gate stopped in the middle of a request, the agent wasn't told that the request may have arrived. | It is told. |
| | A reply in chunks that was cut off in its last line counted as whole. | It counts as no reply. |
| | A mistake in one agent's rule kept the gate from starting for all. | It only stops that agent. |
| 3 | An attacker with a shell as the agent's user reached none of the five. | |
| | A log line that was cut short, by a full disk or a power cut, ran into the next one. After a restart, that request wasn't counted against the limit. | The next line starts on its own. |
| | The lengths of the key and of replies can be seen, and an agent can fill a disk that it shares with the log. | Listed above, with how to avoid it. |
| | A request that waited in the gate was still sent after its client had gone. | It isn't sent. |
| 4 | An administrator who put the agent in the pipe's Linux group would have let it around everything, with no warning. | The pipe only listens to the gate's user, and the gate refuses such an agent. |
| | (One of the two agents of this round was stopped by its own safety filter before it had run anything. In its place, `check/system.py mixed` kills the parts at random moments of 240 requests, fills the disk, and changes the rule while a request waits.) | |
| 5 | Nothing got past the gateway. | |
| | Some rules allow more than their author may have meant, such as a refund line with no amount, and nothing said so. | RULE.md explains them, and `check` has a note for the most likely ones. |
| | The log named only the first limit that an agent went over, and README.md was wrong or silent in a few places. | Fixed. |
| | The servers for the public challenge had a dozen faults, such as a referee that took its own crash for a win. | Fixed. |
