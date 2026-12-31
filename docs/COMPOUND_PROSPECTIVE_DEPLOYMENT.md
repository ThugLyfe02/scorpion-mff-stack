# Scorpion prospective observation deployment

## Scope and authority

No broker API exists in these research services. The existing execution rules,
paper authority, risk settings and Stock Finder NO_TRADE are unaffected.
Installing or checking this repository does not make network subscriptions.
The configuration example is **deliberately blocked**: the entitled flag, authors,
instrument scope and source fingerprint must be set by an authorized operator.

The adapter implements the documented Databento Live OPRA.PILLAR CMBP-1 schema,
raw-symbol mapping, event/receive nanoseconds, subscription ACK and heartbeat.
SDK errors, unexpected schemas, missing symbol maps and slow-reader system
warnings fail closed. Vendor data rights, SDK compatibility, authentication,
network performance and entitlement require actual operator verification.
The test suite uses isolated fixtures, not data purchased from a vendor.

## Order of operations

1. Clone the reviewed branch into an isolated checkout and run
   `bash deploy/research/bootstrap.sh /opt/scorpion-research/venv --with-marketdata`.
   Bootstrap installs the chosen package set, runs lint/types/tests and captures
   exact installed source and dependency fingerprints. It does not enable services.
   Dependency resolution on a fresh host can differ; reproduce an existing
   environment from its independently retained installed-dependencies manifest.
2. Create a separate system identity, directories and ACLs. Mount the runtime
   SQLite database and its WAL/SHM read-only to this identity; do not copy brokerage
   environment variables. The shared spool needs both publisher and consumer
   read/write access and authenticated transport; restrict its ACL.
3. Copy `deploy/research/campaign.example.json` to the operator-owned config. Set
   the actual source fingerprint from `scorpion-compound-ops code-fingerprint`.
   Pin Options King and authorized author IDs, exact non-0DTE contracts, matching
   raw OCC symbols and per-contract tick sizes. The hypothetical quantity is not an
   order size. Static instrument scope is intentionally explicit; expired contracts,
   new subscriptions or policy/code revisions require a new reviewed config/pipeline.
4. Deliver DATABENTO_API_KEY through a protected secret store/environment file
   to the quote service only. Never place it in the config or evidence. Confirm
   market-data retention and research rights with the provider. Set entitled=true
   only when that scope is authorized.
5. Run preflight:
   `scorpion-compound-ops preflight --config /etc/scorpion-research/campaign.json --lake /var/lib/scorpion-research/evidence.sqlite --runtime-db /srv/scorpion/runtime/scorpion.db`.
   Preflight checks the installed source, scope and runtime schema without arming
   the feed, authenticating the vendor or submitting any order.
6. After approval, start the quote collector with explicit --connect and start the
   separate signal/research worker. The first signal poll seals the runtime tip,
   so historical rows cannot masquerade as prospective predictions. A replacement
   or mutated source anchor fails closed. Nonentry, unauthorized, stale, unresolved,
   non-subscribed and 0DTE signals are negative records, not enrollment.
7. Enable the systemd templates only after reviewing paths, identities, resource
   budgets and provider scope. The research worker has no internet socket access;
   quote feed does not receive broker credentials. The quote service deliberately
   does not auto-restart on provider errors. Heartbeat checks report terminal or
   stale state as unhealthy. Create STOP to halt on the next processing cycle.
   A stop file is not a hard real-time interrupt; systemd can terminate a hung feed.

## Independently auditable results

The certificate independently reconstructs the eligible signal denominator,
quote window, fixed shadow probabilities, earliest endpoint and paired losses
from the hash-verified ledger prefix. Missing cases and missing outcomes remain in
the denominator. The neutral baseline makes per-case improvement bounded between
-0.75 and +0.25; the missing-adjusted lower bound assigns every missing signal -0.75.
Day-weighted results use New York session dates. The default coverage requirements
are 1,000 eligible signals, 30 scored session-days, >=90% scored coverage and a
nonnegative worst-case missing-adjusted comparison. These are engineering
thresholds, not statistical significance or validated trading edge. An unrecorded
outage or untrusted upstream feed cannot be disproved by a local ledger.

    scorpion-compound-ops certify --config /etc/scorpion-research/campaign.json \
      --lake /var/lib/scorpion-research/evidence.sqlite \
      --start 2026-01-01T00:00:00+00:00 --end 2026-02-01T00:00:00+00:00

Choose the interval prospectively before observation; supplying a favorable
interval afterward risks selection bias. Certification does not promote models.

## Signed research transport

Use a dedicated random 32-byte exchange key injected through
SCORPION_EXCHANGE_KEY_HEX on both sides; not a brokerage or Databento credential.
The HMAC binds stream, direction and entire payload; the existing delta chain
binds the source sequence, and the ACK is emitted only after the consumer commits.
Use one publisher and one consumer for a stream. A lost ACK is reconstructed from
MFF's durable checkpoint. Copying an ACK from another stream or an ACK ahead of
durable state is rejected. Keep pending/accepted files for forensic recovery;
archive safely under operator control, never let an untrusted sender choose paths.
HMAC does not provide third-party nonrepudiation or permission to redistribute data.

## Recoverability

Run the backup timer or manually:

    scorpion-compound-ops backup --lake evidence.sqlite --destination backups
    scorpion-compound-ops verify-backup --destination backups/snapshot-SEQ-HEAD

Each bundle is written to temporary staging, SHA-256 checked, independently reopened
and ledger-replayed, then published as a directory. Preserve the manifest/ledger
anchor in separate controlled storage and supply both --anchor-seq and
--anchor-hash on later verification. Local hashes and clocks alone are not
independent timestamp authority. Keep operator-controlled off-host copies;
the templates only create local snapshots. Monitor disk space and backup age.
