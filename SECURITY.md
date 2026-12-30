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
- A core that never ends, or takes longer for some replies, would meet the contract. The gate stops it after 25 seconds. The core in this repository has no such behaviour, but the proof doesn't say so.
- Root on the machine can read the key. So can the user `tellerslot-pipe`, for all services.
- A limit is on the number of requests, and not on their total amount.
- A request that ran into a time limit may have reached the service. The log says so, but Tellerslot can't tell.
- There is no way yet to send an `Idempotency-Key` header with a value of its own for each request.
- If the service repeats a secret right after words that a rule shows, the agent can see its digits, full stops and minus signs.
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
