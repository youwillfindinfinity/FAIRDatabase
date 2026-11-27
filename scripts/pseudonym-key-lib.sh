#!/usr/bin/env bash
# Shared by make-pseudonym-key.sh and bootstrap.sh (sourced, not run). Nothing here prints a key.
#
# A usable key follows the application's rule (backend/src/privacy/pseudonym.py): after trimming white space, a
# trailing carriage return and one pair of surrounding quotes, at least 32 characters of which at least 8 are distinct.

PK_NAME="FAIRDB_PSEUDONYM_KEY"

# pk_clean VALUE: the value as the application sees it.
pk_clean() {
    local v="$1"
    v="${v//$'\r'/}"
    v="${v#"${v%%[![:space:]]*}"}"; v="${v%"${v##*[![:space:]]}"}"
    if [[ ${#v} -ge 2 && ( ( "${v:0:1}" == '"' && "${v: -1}" == '"' ) || ( "${v:0:1}" == "'" && "${v: -1}" == "'" ) ) ]]; then
        v="${v:1:${#v}-2}"
    fi
    printf '%s' "$v"
}

# pk_is_good VALUE: success when the cleaned value is a usable key.
pk_is_good() {
    local v distinct
    v="$(pk_clean "$1")"
    [[ ${#v} -ge 32 ]] || return 1
    distinct="$(printf '%s' "$v" | fold -w1 | LC_ALL=C sort -u | wc -l)"
    [[ "$distinct" -ge 8 ]]
}

# pk_read FILE: the value of the last (export )FAIRDB_PSEUDONYM_KEY= line, cleaned, or nothing.
pk_read() {
    local raw
    raw="$(grep -E "^(export[[:space:]]+)?${PK_NAME}=" "$1" 2>/dev/null | tail -1 | cut -d= -f2- || true)"
    pk_clean "$raw"
}

# pk_read_raw FILE: the last key line's value exactly as written (only a trailing carriage return removed).
pk_read_raw() {
    local raw
    raw="$(grep -E "^(export[[:space:]]+)?${PK_NAME}=" "$1" 2>/dev/null | tail -1 | cut -d= -f2- || true)"
    printf '%s' "${raw//$'\r'/}"
}

# pk_prepare_env_file FILE: create a missing file private (mode 600); an existing file keeps its mode.
pk_prepare_env_file() {
    [[ -e "$1" ]] || ( umask 077; : > "$1" )
}

# pk_resolve FILE: set FAIRDB_PSEUDONYM_KEY to the file's key when usable, else a new one; say which, never the value.
pk_resolve() {
    local v
    v="$(pk_read "$1")"
    if pk_is_good "$v"; then
        # Write a kept key back exactly as it was read (quotes included): run.sh sources the file in bash, where a bare
        # ; ' \ & | ( ) or backtick would cut the value short and the application would silently fall back to SHA-256.
        FAIRDB_PSEUDONYM_KEY="$(pk_read_raw "$1")"
        echo "  ${PK_NAME}: kept (value not shown)"
        local raw="$FAIRDB_PSEUDONYM_KEY"
        if [[ "${raw:0:1}" != "'" && "$raw" == *[\$\`]* ]]; then       # anything but single quotes lets the shell expand it
            echo "[WARN] ${PK_NAME} is not single-quoted and contains \$ or a backtick; the shell may change it. Use single quotes." >&2
        fi
    else
        FAIRDB_PSEUDONYM_KEY="$(openssl rand -hex 32)"
        echo "  ${PK_NAME}: generated (value not shown)"
    fi
}
