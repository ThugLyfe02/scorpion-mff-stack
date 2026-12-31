# HIVE authorized activation and operations lab

## Actual connection prerequisites

The MFF operator must authorize the official Scorpion application installation
or approve the publisher feed and its intended data use. No MFF administrator
password/token is needed. Scorpion's official bot must have View Channel
permission in the specifically approved Options King channel. Enable the
Message Content intent as appropriate in the official developer portal.
Use explicit channel permission overrides to deny send/manage capabilities;
the new preflight refuses excessive access. Configure the numeric bot user ID
(not a token) as SCORPION_OK_BOT_ID. Use a distinct official bot for this
capture-only campaign. Never use a human account or session as a bot.

Provision the existing SCORPION_OK_DISCORD_BOT_TOKEN, SCORPION_OK_AUTHOR_IDS,
SCORPION_OK_AUTHORIZED, SCORPION_OK_APPROVAL_REF and freshness policy
through a private runtime secret/config store. Verify the underlying approval;
the authorization environment variable is only an operator attestation.
Use the root-owned environment file on a dedicated Scorpion Linux VM.
No secrets, provider content or private account IDs in Git, CI or chat.

Before enabling the service, execute the official Gateway scope probe on
the authorized host, with the service environment securely injected:

    python -m scorpion.hive_discord_access

A SCOPE_OBSERVED result verifies the bot identity and effective permission
configuration exposed to the connected client. This is a bounded connection
test, not evidence of receipt completeness, permission to retain content,
successful content delivery or real trading readiness. The probe never
requests history or writes to Discord. Obtain a distinct approved canary
message and independently witness its receipt before qualifying the feed.
The receiver rechecks identity and effective permission on relevant events
and before admitting an authorized source message. Permission failure is
terminal, not a retryable network fault.

Use the existing HIVE systemd service and timer on the cloud target only
after deploying the reviewed version. An independent monitoring host and
its notification channel are still required. The process has no brokerage
keys or trading permissions.

## Offline validation and operations assets

    python -m scorpion.hive_canary

This exercises the actual private SQLite receipt journal with synthetic
messages, scope rejection, duplicate receipt suppression and corruption
detection, then measures local receipt-write timings. The result is not a
Discord Gateway latency benchmark, broker fill evidence or evidence of
live market-data connectivity.

The read-only diagnosis helper classifies unhealthy state and proposes
operator review actions, never restarts services or executes arbitrary
commands. The review-only lab proposal restricts recorded task intent to
explicitly approved synthetic targets with no network, credentials or broker
access. These are declarations, not proof of actual isolation. Invoking NOCA
or external agents requires a separate independently verified isolated target
and a reviewed execution adapter; this PR does not invoke NOCA or grant it
authority.

This wave maps foundations to PHANTOM LAB / MIRROR (synthetic canary),
AUTOPSY / WATCHTOWER (read-only diagnosis), REPAIR FOUNDRY (review-only lab
proposal), CANARY NETWORK (single local canary), LATENCY X-RAY (local
receipt timings), FORTRESS (exact official bot identity and channel
permissions), KNOWLEDGE GENOME / SOVEREIGN MEMORY (repeatable diagnostic
classification and reviewable evidence). Multi-host orchestration, persistent
incident custody and model-generated repair qualification remain future work.

The private capture database is for authorized evidence, not trading orders.
No live trading, user-token automation, external NOCA control, or third-party
permission changes are implemented here.
