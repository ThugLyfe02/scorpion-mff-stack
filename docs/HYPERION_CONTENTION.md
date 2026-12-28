# Hyperion local contention evidence

Run `python -m scorpion aegis-hyperion --out /private/hyperion.json`.
The ABBA baseline/load/load/baseline experiment uses identical synthetic
parser/reducer and rejected-channel durable processing inputs, fresh SQLite
stores, and a separate Arena process. Raw samples and state fingerprints are
retained. p99.9 is withheld below 10,000 samples. The loaded process is
bounded, credential-free (except inherited Python import configuration), and
terminated after measurement. The benchmark tests local contention, not
reserved CPU or physical isolation, broker latency, or live execution.

Existing absolute p99 limits are 15 ms core and 150 ms durable. A twofold
relative p99 regression is flagged for investigation, not an approved SLO.
CI fails on behavior/durability disagreement or a failed benchmark; timing
blockers remain explicit because shared CI runners are not production hosts.
No research result authorizes orders. Production qualification requires
independent matched-host resource isolation and authenticated paper preflight.
