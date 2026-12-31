# HIVE Sentinel: persistent capture and time-causal research foundations

This change extends the existing Options King PR. It is deliberately
capture/research-only. No live or paper order dispatch, bot installation,
market-data access, or external service deployment is implied.

## Authorization

The receiver needs an official application bot token belonging to Scorpion
and an independently verified server-owner-approved installation or grant.
It does **not** need the MFF administrator's credentials. A subscriber's
personal login, membership, old partnership conversation, or assumed
consent does not authorize software to access a private channel. If an
administrator has already enabled an official relay and authorized the
intended retention/use, use the existing signed publisher path instead.
No personal token, browser scraping, self-bot or permission bypass.

## Cloud service (Linux / systemd)

The two unit files and timer under `deploy/hive/` are deployment templates,
not a provisioned host. Use a dedicated non-root service account named
`scorpion-hive`, reviewed Git checkout and Python 3.13 virtual environment
at `/opt/scorpion-hive/.venv`; install the project and dependencies after
CI. Provision a root-owned 0600 environment file at
`/etc/scorpion-hive/receiver.env` with only official bot token, authorized
numeric caller IDs, verified approval reference, authorizing flag and
reviewed freshness policy (see OPTIONS_KING_RECEIVER.md). Never
store that file, secrets, private calls or customer account data in Git.

Use a local encrypted persistent volume for /var/lib/scorpion-hive.
Systemd creates the private state directory. Enable the service and health
timer only after verifying the grant, account privileges, unit paths and
private environment file on the provisioned host. The service has no
broker credentials or inbound listener. Monitor timer failures from an
independent alerting host; a local timer cannot report its own host outage.

The service reconnects only for a classified disconnect whose coverage
gap was successfully recorded, at most five attempts in a rolling hour,
with backoff. All other failures halt; no blind systemd crash restart.
The local single-writer flock is not cross-host fencing. The health check
requires a fresh CAPTURING heartbeat, not proof of complete capture, and
not evidence of trading readiness. A disconnect, shutdown, or prior host
outage cannot be considered covered; every journal reopen marks a gap.
The operator must investigate these gaps before any downstream dataset
admission. Recovery budget is process-local, and a new operator-launched
service starts a new budget. The bot never needs Ryan's laptop.

## Research and qualification

- CHRONOS / BLACKBOX foundation: read-only SQLite snapshot, exact
  receipt/hash checks, source-versus-receipt chronology, supersession,
  ambiguity quarantine and gap counts at an explicit cutoff. Snapshot
  digest is not independent signed custody or proof of authenticity.
- ORACLE / DECAY foundation: dual-clock quote availability, bounded
  freshness, ask-to-bid long quote marks, fee and displayed-size checks;
  unknown or conflicting quotes cause abstention. Marks are not fills,
  cannot prove executable size, and are not trading recommendations.
- SPECTRE / REGRET foundation: fixed matched observation roster, explicit
  unknown pairs, and no aggregate delta if any pair is missing. This is
  a paired descriptive comparison, not causal identification.
- AEGIS / IMMORTAL foundation: adversarial offline tests, explicit
  runtime fault classification, local single writer and independent
  heartbeat observer. No agent is granted production mutation authority.

Remaining work: independently authenticated Discord canary, permitted
market-data provider integration, empirical signal qualification, caller
profiles, APEX cross-asset transfer integration, full risk and position
lifecycle qualification, externally anchored custody, independent
operator approvals and a research factory with prespecified experiments.
The existing Options King rules are unchanged. Never pass this receiver
database into a generic order or shares queue.

Run synthetic unit tests under Python 3.13 and the existing repository
ruff/mypy/pytest gates. Validate systemd units and host-level heartbeat
and disconnect drills on the target Linux distribution before enabling
the service. Observe a read-only rehearsal and independently compare
authorized source receipts to captured revisions. No private calls or
credentials belong in test fixtures.
