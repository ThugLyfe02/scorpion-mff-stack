# Scorpion private observer

Each repository carries the same self-contained Python bridge and a source-specific
profile. The runtime imports RSI at commit 822260ee4dae09a2b7743841d15a823b119bb40e.
CI checks the file manifest, the pinned checkout, native depth tests and the local
application contract. Compare all three downloaded evidence directories using
`python -m shadow05.review PIN output.json MFF STOCK HIVE` after checking the
GitHub artifact digests. File digests detect drift, they do not authenticate a
malicious maintainer. Never put account records in workflow artifacts.

## Continuous operation

Use one observer per paper account. From a reviewed, clean checkout on Ubuntu
24.04 with python3-cryptography, stage using
`sudo bash shadow05/stage.sh SCORPION_SHA /absolute/path/to/pinned/rsi`.
The host needs read access to both repositories. No new broker permissions are
needed. Do not start a second recorder against a shared state directory.
Use /etc/scorpion-evidence/config.json (root:scorpion-evidence, 0640) and two
root-only files APCA_API_KEY_ID and APCA_API_SECRET_KEY in that directory.
The service receives these using systemd credentials. A chat app connection
does not transfer credentials to this process. Use the system identifier in
profile.json. Example for the Stock Finder checkout follows.

```json
{"system":"stock","state":"/var/lib/scorpion-evidence","shadow":true,
 "feed":"iex","account":"PAPER-ACCOUNT-UUID","start":"2026-12-29T00:00:00Z",
 "stocks":["QQQ","SPY"],"options":[],"discord":false}
```

Use a flat-start timestamp with complete paper activity. IEX observations stay
separate from SIP. RSI 0.5.0's equity replay requires SIP. Options require OPRA.
For authorized Discord ingestion provide mff (trusted checkout), channel,
author, after_message and optionally book (private decision mapping path).
Set discord true and install a systemd drop-in with LoadCredential for
SCORPION_DISCORD_BOT_TOKEN. The parser rejects other channels. No user tokens.
Repeat staging with --start. Inspect systemctl status scorpion-evidence and
/var/lib/scorpion-evidence/health.json. Verify an advancing last_quote_us while
the market is open, feed counts, fresh heartbeat, open_incidents and the pinned
account. Closed sessions skip new market quotes. Daily local backups rotate
after seven days. Copy checkpoints off-host independently. Provision storage
for the growing primary journal. Stop via systemctl disable --now scorpion-evidence.
Leave the original Scorpion services and order kill switches untouched.

## Private analytics

From a checkout set PYTHONPATH to the pinned RSI directory. Use
`python -m shadow05.cli MODE CONFIG` with a JSON object containing system,
ledger (observations.db) and output (private report path). Modes are:

* forecast takes forecasts, a path to an order-id keyed JSON map. Values contain
  symbol, strategy, side, quantity, benchmark, forecast_usd and multiplier.
  Record before fills. The worker never submits orders. Late predictions are
  rejected. Forecasts assume proportional costs for partially executed orders.
* sync takes journal (paper.db). Optional execution contains paths to completions
  (order to status, filled, at) and fees (activity to USD). Optional fold contains
  strategy, baseline, cohort, cap in spread basis points, begin, split, until and
  the arena model. Freeze before observing the holdout. The reference mix must
  have at least five samples on each side in each reference stratum.
* Optional sync tournament contains report (arena tournament JSON path), start,
  stop and donors indexed by name with system, pin and cutoff. Optional receipts
  is a JSON file of experiment records following metrics.FIELDS and BASE.
  Use metrics.evidence_key(card) as outcome for accepted experiments. Provide
  operator-verified compute costs including failures. Gains are modeled USD.
  No metric is a realized return or evidence of causality.
* report takes start and stop as integer UTC epoch seconds. Absent evidence
  produces empty cohorts or null estimates. A complete roster and independent
  weekly signs are assumed for the Holm-adjusted screen. Reference and holdout
  data must lie in the report window. Include every failed trial.
* send takes after and through sequence numbers, generation starting at one,
  parent (64 zeros initially, then previous packet fingerprint) and a raw
  Ed25519 private key path. receive takes origin, packet and trusted public key
  paths. Use a private transport as signatures do not encrypt the material.
  No raw broker credentials or Discord message text are in this schema.
* export takes destination for a new SQLite backup. verify takes expected,
  the independently stored record chain head. The record chain does not cover
  auxiliary tables. Keep separate protected copies of plans and signed receipts.

The local collector records activity and recovery automatically. Experiment
spend, decision mappings, forecasts and cross-system policies must come from
their owners. Running CI does not manufacture this evidence.
