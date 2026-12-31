# NOCA architecture review and HIVE permission interlock

NVIDIA Open Computer Agent (NOCA) provides sandboxed agent orchestration
with controllers for a linked target's desktop, browser and terminal.
The controller can cause real effects on the linked target, so sandboxing
alone is not a substitute for target authorization.

Sources:
- https://github.com/NVIDIA/NOCA
- https://docs.nvidia.com/noca/docs/architecture

NOCA is not integrated into the MFF receiver. It is not a permission grant,
and browser automation cannot confer access rights to a third-party
Discord server. Use Scorpion's official bot with explicit authorization,
or a permitted owner-approved publisher. Never use any computer-use
agent to bypass server permissions, automate a personal Discord session,
collect credentials or hide unauthorized collection.

A separately approved pilot could use NOCA only on Scorpion-owned
synthetic canary VMs for UI smoke testing, accessibility checks, replay
of synthetic incidents and sanitized diagnostic collection. Scope any
pilot to an isolated test target, no production credentials, no
third-party accounts, no order authority, no arbitrary network access,
and independently reviewed artifacts. Do not place a model or computer
controller in the signal hot path. Benchmark official event-to-receipt
latency separately from agent task time. NOCA is not a dependency of
this PR or an externally deployed service.

## Local crash/permission interlock

HIVE now checks prior health state while holding the local writer lease
before starting the receiver. An unclean or halted prior session and a
journal with missing or malformed health state refuse automatic launch.
Clean shutdown or genuinely new state can proceed through the existing
authorization and channel checks. On-process recovery remains bounded
to recorded disconnects; reboot is not a way to silently clear a fault.

This guard is local, not cryptographically attested, and is not a
substitute for provider authorization or externally witnessed custody.
Preserve prior journal and health evidence for independent review; do
not erase evidence to restart. A reviewed new campaign requires a new
private state directory and independently verified current grant.

## Testing

Synthetic tests cover clean shutdown, halt, interrupted startup/capture,
recovering state, missing prior health and malformed health. Existing
scope, permission, recovery and capture-only checks remain in place.
No real server was accessed, permission boundary changed or bot deployed.
