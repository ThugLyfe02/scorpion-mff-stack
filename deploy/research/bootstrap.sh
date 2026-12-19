#!/usr/bin/env bash
# Install into an explicitly chosen local environment, verify, emit provenance.
# Does NOT enable services, connect to Databento, or activate brokerage paths.
set -euo pipefail
if [[ $# -lt 1 || $# -gt 2 ]]; then
  echo "usage: bash deploy/research/bootstrap.sh /absolute/new/venv [--with-marketdata]" >&2
  exit 2
fi
venv="$1"
[[ "$venv" = /* && ! -e "$venv" ]] || { echo "new absolute venv required" >&2; exit 2; }
extras="dev"
if [[ $# -eq 2 ]]; then
  [[ "$2" == "--with-marketdata" ]] || exit 2
  extras="dev,marketdata"
fi
cd "$(dirname "$0")/../.."
python3.13 -m venv "$venv"
"$venv/bin/python" -m pip install ".[${extras}]"
"$venv/bin/python" -m ruff check src tests
"$venv/bin/python" -m mypy src/scorpion
"$venv/bin/python" -m pytest
"$venv/bin/python" -m pip freeze > "$venv/installed-dependencies.txt"
"$venv/bin/scorpion-compound-ops" code-fingerprint > "$venv/code-fingerprint.json"
echo "Verified local install. No service enabled; complete operator preflight next."
