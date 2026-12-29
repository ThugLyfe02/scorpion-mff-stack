#!/usr/bin/env bash
# Install from immutable Git trees only. No remote shell access or authorized_keys changes.
set -euo pipefail
umask 022
test "$(id -u)" = 0
rev=${1:?exact Scorpion MFF revision}
[[ "$rev" =~ ^[a-f0-9]{40}$ ]]
pin=822260ee4dae09a2b7743841d15a823b119bb40e
unit=scorpion-iex
root=/opt/$unit
exec 9>/run/scorpion-iex-install.lock
flock -n 9
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
git init -q "$work/src"
git init -q "$work/lab"
git -C "$work/src" fetch -q --depth=1 https://github.com/ThugLyfe02/scorpion-mff-stack.git "$rev"
git -C "$work/lab" fetch -q --depth=1 https://github.com/ThugLyfe02/rsi.git "$pin"
test "$(git -C "$work/src" rev-parse FETCH_HEAD)" = "$rev"
test "$(git -C "$work/lab" rev-parse FETCH_HEAD)" = "$pin"
mkdir -p "$work/build/lab"
git -C "$work/src" archive "$rev" observer | tar -xf - -C "$work/build"
git -C "$work/lab" archive "$pin" paper_shadow.py | tar -xf - -C "$work/build/lab"
cd "$work/build"
export PYTHONPATH="$PWD/lab"
python=(/usr/bin/python3 -B -s)
"${python[@]}" -m observer.setup host
for service in scorpion-evidence scorpion-shadow; do
    if systemctl is-active --quiet "$service"; then
        echo "Existing observer is active: $service. Refusing duplicate collection." >&2
        exit 1
    fi
done
"${python[@]}" -m unittest observer.test_store observer.test_runtime observer.test_proof
"${python[@]}" -m observer.qualification verify
systemd-analyze verify observer/scorpion-iex*.service observer/scorpion-iex-proof.timer
id "$unit" >/dev/null 2>&1 || useradd --system --user-group --no-create-home --shell /usr/sbin/nologin "$unit"
install -d -m 0750 -o root -g "$unit" "/etc/$unit"
install -d -m 0755 -o root -g root "$root"
"${python[@]}" -m observer.setup configure
if ! test -e "$root/$rev"; then
    install -d -m 0755 "$root/$rev"
    cp -a "$work/build/." "$root/$rev/"
else
    diff -qr -- "$work/build" "$root/$rev"
fi
previous=$(readlink "$root/current" || true)
old_running=no
if systemctl is-active --quiet "$unit"; then
    old_running=yes
fi
activate() {
    local target="$1"
    ln -sfn "$target" "$root/.next"
    mv -Tf "$root/.next" "$root/current"
    install -m 0644 "$target"/observer/scorpion-iex*.service "$target"/observer/scorpion-iex-proof.timer /etc/systemd/system/
    systemctl daemon-reload
}
rollback() {
    trap - ERR
    if test -n "$previous" && test "$old_running" = yes; then
        echo 'Restoring prior running revision.' >&2
        activate "$previous"
        systemctl restart "$unit" "$unit-proof.timer"
    else
        systemctl disable --now "$unit-proof.timer" "$unit" || true
        echo 'Qualification failed. Journal retained for diagnosis.' >&2
    fi
    exit 1
}
trap rollback ERR
started=$(date +%s%6N)
activate "$root/$rev"
systemctl enable "$unit" "$unit-proof.timer"
systemctl restart "$unit"
systemctl restart "$unit-proof.timer"
"${python[@]}" -m observer.setup wait --since "$started"
systemctl is-active --quiet "$unit"
systemctl is-active --quiet "$unit-proof.timer"
trap - ERR
echo "Verified paper observer $rev"
