#!/usr/bin/env bash
# make-pseudonym-key.sh - give an existing install its patient-identifier pseudonymisation key.
#
# Adds FAIRDB_PSEUDONYM_KEY=<64 random hex characters> to backend/.env when it is missing or too short, keeping
# everything else in the file. The key is generated here with openssl and written straight to the file (mode kept, or
# 600 for a new file); it is NEVER printed, echoed or put on a command line, so it cannot end up in a terminal log,
# a chat or the shell history. Back the file up like any secret: patient hashes written with this key cannot be
# recomputed without it.
#
#   bash scripts/make-pseudonym-key.sh            # then restart the Flask server
#
# Set FAIRDB_ENV_FILE to point at a different env file (the tests do).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ENV_FILE="${FAIRDB_ENV_FILE:-$REPO_ROOT/backend/.env}"

if [[ ! -f "$ENV_FILE" ]]; then
    echo "[ERROR] No env file at $ENV_FILE (copy backend/.env.example to backend/.env first)." >&2
    exit 1
fi
if ! command -v openssl >/dev/null 2>&1; then
    echo "[ERROR] openssl is needed to generate the key." >&2
    exit 1
fi

# A usable key has at least 32 characters (the application refuses shorter ones).
if grep -Eq '^FAIRDB_PSEUDONYM_KEY=[^[:space:]]{32,}[[:space:]]*$' "$ENV_FILE"; then
    echo "FAIRDB_PSEUDONYM_KEY is already set in $ENV_FILE (value not shown). Nothing changed."
    exit 0
fi

umask 077
tmp="$(mktemp "${ENV_FILE}.XXXXXX")"
trap 'rm -f "$tmp"' EXIT
grep -v '^FAIRDB_PSEUDONYM_KEY=' "$ENV_FILE" > "$tmp" || true
{ printf 'FAIRDB_PSEUDONYM_KEY='; openssl rand -hex 32; } >> "$tmp"
chmod --reference="$ENV_FILE" "$tmp" 2>/dev/null || chmod 600 "$tmp"
mv "$tmp" "$ENV_FILE"
trap - EXIT
echo "FAIRDB_PSEUDONYM_KEY created in $ENV_FILE (value not shown). Restart the server so it takes effect."
echo "New uploads are pseudonymised with it; tables uploaded earlier keep the hashes they have."
