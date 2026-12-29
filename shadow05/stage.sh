#!/bin/bash
# Stage from two reviewed local checkouts, never from a moving branch.
set -euo pipefail
cd "$(dirname "$0")/.."
test "$(id -u)" = 0
expected=${1:?expected Scorpion commit}
lab=${2:?RSI checkout}
pin=822260ee4dae09a2b7743841d15a823b119bb40e
[[ $expected =~ ^[0-9a-f]{40}$ ]]
test "$(git rev-parse HEAD)" = "$expected"
test "$(git -C "$lab" rev-parse HEAD)" = "$pin"
git diff --quiet HEAD -- shadow05
git -C "$lab" diff --quiet HEAD --
/usr/bin/python3 -I -c 'import cryptography'
unit=scorpion-evidence
root=/opt/$unit
id "$unit" >/dev/null 2>&1 || useradd --system --user-group --no-create-home --shell /usr/sbin/nologin "$unit"
install -d -m 0755 "$root"
install -d -m 0750 -g "$unit" "/etc/$unit"
stage=$(mktemp -d "$root/stage.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
mkdir "$stage/lab"
git archive "$expected" shadow05 | tar -x -C "$stage"
git -C "$lab" archive "$pin" arena.py campaign.py depth.py intelligence.py paper_shadow.py research.py scorpion_paper.py trust.py | tar -x -C "$stage/lab"
chmod 0755 "$stage"
(
    cd "$stage"
    runuser -u "$unit" -- env PYTHONPATH="$stage/lab" /usr/bin/python3 -B -s -m unittest shadow05.checks
)
if ! test -d "$root/$expected"; then
    mv "$stage" "$root/$expected"
fi
ln -sfn "$root/$expected" "$root/.next"
mv -Tf "$root/.next" "$root/current"
install -m 0644 "$root/current/shadow05/$unit.service" /etc/systemd/system/
systemctl daemon-reload
systemd-analyze verify "/etc/systemd/system/$unit.service"
if test "${3:-}" = --start; then
    for file in config.json APCA_API_KEY_ID APCA_API_SECRET_KEY; do
        test -s "/etc/$unit/$file"
    done
    systemctl enable "$unit"
    systemctl restart "$unit"
    for _ in {1..60}; do
        if /usr/bin/python3 -I - <<'PY'
import json
import time
from pathlib import Path
file = Path('/var/lib/scorpion-evidence/health.json')
if not file.is_file():
    raise SystemExit(1)
status = json.loads(file.read_bytes())
if not (status['shadow'] and status['state']=='polling'
        and 0 <= time.time()-status['heartbeat'] < 10):
    raise SystemExit(1)
PY
        then
            systemctl is-active "$unit"
            exit 0
        fi
        sleep 2
    done
    echo 'Worker has not reached a healthy heartbeat' >&2
    exit 1
fi
