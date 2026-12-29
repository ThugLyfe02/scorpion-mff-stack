# IEX and paper activity on the existing Scorpion host

This is a separate minimal observer for DigitalOcean Droplet 634829326.
It uses the GET transport from pinned RSI 0.5.0. No Discord, SIP,
options market data, order methods, exposed ports, keys in Git or cloud
management credentials are required. IEX stock observations remain tagged
iex. The RSI consolidated equity simulator cannot use them as SIP quotes.

## Installation

Use the original authenticated SSH workspace for codex-crisp-flint-c10d.
On the host, use a clean checkout of the approved scorpion-mff-stack
commit and run the following from its root. The script checks the host
metadata, imports both pinned trees and runs offline tests before launch.

```sh
sudo bash observer/deploy.sh "$(git rev-parse HEAD)"
```

Required on the host: systemd, Git, Bash, flock, Python 3.11+ with sqlite3
and zoneinfo. Outbound connections must reach GitHub and Alpaca. The
installer uses the local DigitalOcean metadata service to verify the target.
It does not upload SSH keys, rotate credentials or rebuild the machine.
Do not launch a second recorder for the same paper account.

The first run uses root-owned files APCA_API_KEY_ID and APCA_API_SECRET_KEY
in /etc/scorpion-iex with mode 0600, or reads missing values from a hidden
terminal prompt on the host. Use only paper credentials. Never send these
through chat, CI or command-line arguments. No secrets are passed to the proof
timer. A first run pins the observed account ID, QQQ and SPY, a seven-day
initial activity window and a 15-second open-session quote cadence. A changed
account or scope requires a separate fresh journal. An existing position
opened before the initial history window can block reconciliation.

## Verification

After startup the installer waits for an independent polling interval.
During the open session, open_verified requires committed growth in each
symbol and an advancing paper activity watermark. closed_polling confirms
broker polling only. A successful empty response adds no fill. A quote with
an unchanged source timestamp adds no row. All local files are private.

```sh
sudo systemctl is-active scorpion-iex scorpion-iex-proof.timer
sudo cat /var/lib/scorpion-iex/proof.json
cd /opt/scorpion-iex/current
sudo -u scorpion-iex env PYTHONPATH="$PWD/lab" /usr/bin/python3 -B -s -m observer.proof audit /var/lib/scorpion-iex
sudo -u scorpion-iex env PYTHONPATH="$PWD/lab" /usr/bin/python3 -B -s -m observer.readiness /var/lib/scorpion-iex/paper.db /etc/scorpion-iex/config.json
```

The independent timer checks the committed journal every two minutes.
Evaluate full-day readiness after at least 24 hours including an open
market. Targets are 99% coverage of completed two-minute fill-poll windows,
99% market clock coverage, 95% per-symbol coverage of open minutes,
no account or fill polling gap above three minutes, recent inventory
agreement and no unresolved errors. A weekend with no open session cannot
certify the market-data feed. These are operator thresholds, not guarantees.
Annualized returns or estimated profits are not derived from this report.

## Recovery

Activity polling persists its frozen window and page token in the same
transaction as its fills. Windows overlap by one hour with a daily seven-day
recheck. Older corrections, corporate actions and external transfers need
independent reconciliation. Distinct broker IDs with different payloads
must be investigated if they describe the same fill. Conflicting versions
of a stored ID stop that page. A feed recovers after three successful polls.
Backups are local SQLite snapshots rotated after seven days. Primary records
are not pruned automatically. Monitor disk use and move verified backups
and trusted chain heads to a separate private retention location. A hash
chain stored solely with its data does not protect against full replacement.

To pause, stop the timer and observer together. Leave the data intact.

```sh
sudo systemctl disable --now scorpion-iex-proof.timer scorpion-iex.service
```

To upgrade or roll back, rerun the installer at the approved revision.
The initial installer retains a failed journal for investigation and
disables a first installation if the verification window fails. A failed
upgrade restores the previous active release. Do not delete or overwrite
the live SQLite files while the service is running.
