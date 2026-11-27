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

# shellcheck source=pseudonym-key-lib.sh
source "$REPO_ROOT/scripts/pseudonym-key-lib.sh"

# Work on the real file when .env is a symlink, so the link itself is not replaced.
TARGET="$(readlink -f "$ENV_FILE" 2>/dev/null || true)"                    # old BSD / macOS readlink has no -f
[[ -n "$TARGET" ]] || TARGET="$(realpath "$ENV_FILE" 2>/dev/null || true)"
if [[ -z "$TARGET" ]]; then
    if [[ -L "$ENV_FILE" ]]; then
        echo "[ERROR] $ENV_FILE is a symbolic link and its target cannot be resolved here; not replacing the link." >&2
        exit 1
    fi
    TARGET="$ENV_FILE"
fi

# A usable key follows the application's rule: at least 32 characters, at least 8 distinct, after trimming and quotes.
if pk_is_good "$(pk_read "$TARGET")"; then
    echo "FAIRDB_PSEUDONYM_KEY is already set in $ENV_FILE (value not shown). Nothing changed."
    exit 0
fi

# Keep the file's own line ending.
eol=$'\n'
if grep -q $'\r$' "$TARGET"; then eol=$'\r\n'; fi

umask 077
tmp="$(mktemp "${TARGET}.XXXXXX")"
trap 'rm -f "$tmp"' EXIT
grep -Ev '^(export[[:space:]]+)?FAIRDB_PSEUDONYM_KEY=' "$TARGET" > "$tmp" || true
if [[ -s "$tmp" && -n "$(tail -c1 "$tmp")" ]]; then printf '%s' "$eol" >> "$tmp"; fi    # last line had no newline
{ printf 'FAIRDB_PSEUDONYM_KEY='; openssl rand -hex 32 | tr -d '\n'; printf '%s' "$eol"; } >> "$tmp"
chmod --reference="$TARGET" "$tmp" 2>/dev/null || chmod 600 "$tmp"
mv "$tmp" "$TARGET"
trap - EXIT
echo "FAIRDB_PSEUDONYM_KEY created in $ENV_FILE (value not shown). Restart the server so it takes effect."
echo "New uploads are pseudonymised with it; tables uploaded earlier keep the hashes they have."
