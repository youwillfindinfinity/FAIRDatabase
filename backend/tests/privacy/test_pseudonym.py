"""Keyed pseudonymisation of patient identifiers (no database)."""
import hashlib
import hmac
import os
import subprocess
from pathlib import Path

import pytest

from kernel import env as kernel_env
from src.dashboard import helpers
from src.privacy import pseudonym

KEY = "k" * 16 + "0123456789abcdef"            # 32 characters, 8+ distinct
SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "make-pseudonym-key.sh"


@pytest.fixture(autouse=True)
def _no_ambient_key(monkeypatch):
    monkeypatch.delenv(pseudonym.ENV_NAME, raising=False)


def test_without_a_key_the_hash_is_the_plain_sha256_it_always_was():
    assert pseudonym.pseudonymise("SE-00001") == hashlib.sha256(b"SE-00001").hexdigest()
    assert pseudonym.algorithm() == "SHA-256"
    assert pseudonym.key_status() == {"configured": False, "problem": "missing"}


def test_with_a_key_the_hash_is_hmac_sha256_of_the_identifier():
    env = {pseudonym.ENV_NAME: KEY}
    assert pseudonym.pseudonymise("SE-00001", env) == hmac.new(KEY.encode(), b"SE-00001", hashlib.sha256).hexdigest()
    assert pseudonym.pseudonymise("SE-00001", env) != hashlib.sha256(b"SE-00001").hexdigest()
    assert pseudonym.algorithm(env) == "HMAC-SHA256" and pseudonym.key_status(env) == {"configured": True, "problem": None}


def test_a_guessed_identifier_cannot_be_hashed_without_the_key():
    stored = pseudonym.pseudonymise("SE-00001", {pseudonym.ENV_NAME: KEY})
    assert pseudonym.pseudonymise("SE-00001") != stored                   # the attacker's plain SHA-256 does not match
    assert pseudonym.pseudonymise("SE-00001", {pseudonym.ENV_NAME: "z" * 40 + "abcdefgh"}) != stored


@pytest.mark.parametrize("weak", ["short", "a" * 40, "ab" * 10, "  " + KEY[:20] + "  ", "change-me"])
def test_a_short_or_repetitive_key_is_refused_and_plain_hashing_is_kept(weak):
    env = {pseudonym.ENV_NAME: weak}
    assert pseudonym.algorithm(env) == "SHA-256"
    assert pseudonym.key_status(env) == {"configured": False, "problem": "weak"}
    assert pseudonym.pseudonymise("x", env) == hashlib.sha256(b"x").hexdigest()


def test_the_key_is_read_on_every_call_so_a_restart_is_not_needed_to_notice_a_change(monkeypatch):
    assert pseudonym.algorithm() == "SHA-256"
    monkeypatch.setenv(pseudonym.ENV_NAME, KEY)
    assert pseudonym.algorithm() == "HMAC-SHA256"


def test_matches_says_which_algorithm_made_a_stored_value_or_none():
    env = {pseudonym.ENV_NAME: KEY}
    assert pseudonym.matches("a", pseudonym.pseudonymise("a", env), env) == "HMAC-SHA256"
    assert pseudonym.matches("a", hashlib.sha256(b"a").hexdigest(), env) == "SHA-256"
    assert pseudonym.matches("a", pseudonym.pseudonymise("b", env), env) is None
    assert pseudonym.matches("a", pseudonym.pseudonymise("a", env), {}) is None        # key not available now


def test_unicode_identifiers_are_encoded_as_utf8():
    assert pseudonym.pseudonymise("é-1") == hashlib.sha256("é-1".encode("utf-8")).hexdigest()


def test_the_key_is_a_core_secret_plugins_cannot_read(monkeypatch):
    monkeypatch.setenv(pseudonym.ENV_NAME, KEY)
    assert kernel_env.is_core_secret("fairdb_pseudonym_key")
    with pytest.raises(PermissionError):
        kernel_env.get(pseudonym.ENV_NAME)


def test_the_kernel_facade_exposes_the_algorithm_and_the_owner_scoped_example_but_not_the_matcher_or_the_key():
    from kernel import privacy
    assert privacy.pseudonym_algorithm() == "SHA-256" and callable(privacy.pseudonym_example)
    assert not hasattr(privacy, "pseudonym_matches") and "pseudonym_matches" not in privacy.__all__    # a way to test guesses
    assert not hasattr(privacy, "pseudonym_key") and "KEY" not in " ".join(privacy.__all__)
    assert "matches" not in vars(privacy)


class ExampleCur:
    def __init__(self, stored): self.stored, self.sql, self.params = stored, [], []
    def execute(self, sql, params=()): self.sql.append(" ".join(sql.split())); self.params.append(params)
    def fetchone(self): return (self.stored,) if self.stored is not None else None


def test_the_owner_scoped_example_names_the_algorithm_only_when_the_stored_value_is_really_the_pseudonym(monkeypatch):
    from src.privacy.pseudonym_example import stored_example
    plain = hashlib.sha256(b"P-1").hexdigest()
    cur = ExampleCur(plain)
    assert stored_example(cur, "u1", "t_p1", "pat no", "P-1") == ("SHA-256", plain)
    assert cur.params[-1] == ("t_p1", "u1") and 'SELECT t."patno" FROM _fd."t_p1" t' in cur.sql[-1] and "m.owner_id = %s" in cur.sql[-1]
    assert stored_example(ExampleCur(plain), "u1", "t_p1", "pat_no", "P-2") is None            # not the pseudonym of that identifier
    assert stored_example(ExampleCur(None), "u1", "t_p1", "pat_no", "P-1") is None             # no row
    monkeypatch.setenv(pseudonym.ENV_NAME, KEY)
    keyed = pseudonym.pseudonymise("P-1")
    assert stored_example(ExampleCur(keyed), "u1", "t_p1", "pat_no", "P-1") == ("HMAC-SHA256", keyed)


def test_the_example_cleans_the_column_name_like_the_platform_and_refuses_an_unclean_table_name():
    from src.privacy.pseudonym_example import stored_example
    plain = hashlib.sha256(b"P-1").hexdigest()
    cur = ExampleCur(plain)
    assert stored_example(cur, "u1", "t_p1", 'Pät-ient "no"; DROP', "P-1") is not None
    assert 'SELECT t."PätientnoDROP"' in cur.sql[-1]                      # alphanumerics and underscores survive, as in the platform
    for bad in ('t"; DROP', "t p1", "", "t-p1"):
        cur = ExampleCur(plain)
        assert stored_example(cur, "u1", bad, "pat_no", "P-1") is None and not cur.sql, bad
    assert stored_example(ExampleCur(plain), "u1", "t_p1", "!!!", "P-1") is None


# ---- the upload path ----------------------------------------------------------------------------------------

class Recorder:
    def __init__(self): self.params = []
    def execute(self, query, params=()): self.params.append(list(params))


@pytest.mark.parametrize("key, expected", [
    (None, hashlib.sha256(b"abc").hexdigest()),
    (KEY, hmac.new(KEY.encode(), b"abc", hashlib.sha256).hexdigest()),
])
def test_new_uploads_use_the_key_when_there_is_one(monkeypatch, key, expected):
    if key:
        monkeypatch.setenv(pseudonym.ENV_NAME, key)
    cur = Recorder()
    helpers.pg_insert_data_rows(cur, "fd", "t_p1", "pid", [["abc", "1"]], ["a"], 0)
    assert cur.params == [[expected, "1"]]


def test_hash_ids_false_still_keeps_the_stored_key_exactly(monkeypatch):
    monkeypatch.setenv(pseudonym.ENV_NAME, KEY)
    cur = Recorder()
    helpers.pg_insert_data_rows(cur, "fd", "t_p1", "pid", [["stored-key", "1"]], ["a"], 0, hash_ids=False)
    assert cur.params == [["stored-key", "1"]]


# ---- the key script -----------------------------------------------------------------------------------------

def run_script(env_file):
    return subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True,
                          env={**os.environ, "FAIRDB_ENV_FILE": str(env_file)})


def test_the_script_adds_a_key_keeps_the_rest_and_never_prints_it(tmp_path):
    env = tmp_path / ".env"
    env.write_text("A=1\nFAIRDB_PSEUDONYM_KEY=\nB=2\n")
    env.chmod(0o640)
    done = run_script(env)
    text = env.read_text()
    assert done.returncode == 0 and "A=1\n" in text and "B=2\n" in text and text.count("FAIRDB_PSEUDONYM_KEY=") == 1
    key = [l for l in text.splitlines() if l.startswith("FAIRDB_PSEUDONYM_KEY=")][0].split("=", 1)[1]
    assert len(key) == 64 and all(c in "0123456789abcdef" for c in key)
    assert key not in done.stdout and key not in done.stderr and oct(env.stat().st_mode & 0o777) == "0o640"
    assert pseudonym.key_status({pseudonym.ENV_NAME: key})["configured"]


def test_the_script_does_not_replace_an_existing_key_and_refuses_a_missing_file(tmp_path):
    env = tmp_path / ".env"
    env.write_text("FAIRDB_PSEUDONYM_KEY=" + KEY + "\n")
    done = run_script(env)
    assert done.returncode == 0 and env.read_text() == "FAIRDB_PSEUDONYM_KEY=" + KEY + "\n" and KEY not in done.stdout
    assert run_script(tmp_path / "nope").returncode == 1


def test_the_script_replaces_a_too_short_key(tmp_path):
    env = tmp_path / ".env"
    env.write_text("FAIRDB_PSEUDONYM_KEY=short\n")
    assert run_script(env).returncode == 0
    assert len(env.read_text().strip().split("=", 1)[1]) == 64


def test_the_compose_file_passes_the_key_to_the_flask_container_and_keeps_its_windows_line_endings():
    raw = (SCRIPT.parents[1] / "backend" / "docker-compose.yml").read_bytes()
    assert b"FAIRDB_PSEUDONYM_KEY: ${FAIRDB_PSEUDONYM_KEY:-}" in raw
    assert raw.count(b"\r\n") == raw.count(b"\n") and b"\n" not in raw.replace(b"\r\n", b"")


def test_a_non_ascii_stored_value_is_no_match_and_raises_nothing(monkeypatch):
    from src.privacy.pseudonym_example import stored_example
    env = {pseudonym.ENV_NAME: KEY}
    assert pseudonym.matches("a", "pät-ient-é", env) is None and pseudonym.matches("a", "pät-ient-é") is None
    monkeypatch.setenv(pseudonym.ENV_NAME, KEY)
    assert stored_example(ExampleCur("pät-ient-é"), "u1", "t_p1", "pat_no", "P-1") is None


# ---- more key script cases (temporary copies only) -------------------------------------------------------------

def key_of(env):
    lines = [l for l in env.read_bytes().decode().splitlines() if l.startswith("FAIRDB_PSEUDONYM_KEY=")]
    assert len(lines) == 1
    return lines[0].split("=", 1)[1]


@pytest.mark.parametrize("old", ["a" * 40, "'" + "k" * 10 + "0123456789abcdefghij" + "'", '"' + "x" * 31 + '"'])
def test_the_script_regenerates_a_key_the_application_would_call_weak(tmp_path, old):
    env = tmp_path / ".env"
    env.write_text("FAIRDB_PSEUDONYM_KEY=" + old + "\n")
    done = run_script(env)
    assert done.returncode == 0 and "created" in done.stdout
    assert len(key_of(env)) == 64


def test_the_script_keeps_a_good_key_even_when_quoted(tmp_path):
    env = tmp_path / ".env"
    text = 'A=1\nFAIRDB_PSEUDONYM_KEY="' + KEY + '"\n'
    env.write_text(text)
    done = run_script(env)
    assert done.returncode == 0 and "Nothing changed" in done.stdout and env.read_text() == text


def test_the_script_keeps_windows_line_endings(tmp_path):
    env = tmp_path / ".env"
    env.write_bytes(b"A=1\r\nFAIRDB_PSEUDONYM_KEY=short\r\nB=2\r\n")
    assert run_script(env).returncode == 0
    raw = env.read_bytes()
    assert raw.count(b"\r\n") == raw.count(b"\n") == 3 and raw.startswith(b"A=1\r\n") and b"B=2\r\n" in raw
    assert len(key_of(env).rstrip("\r")) == 64


def test_the_script_handles_a_last_line_without_a_newline(tmp_path):
    env = tmp_path / ".env"
    env.write_text("A=1")
    assert run_script(env).returncode == 0
    assert env.read_text().startswith("A=1\nFAIRDB_PSEUDONYM_KEY=")


def test_the_script_updates_the_target_of_a_symlinked_env_and_drops_an_export_line(tmp_path):
    real = tmp_path / "real.env"
    real.write_text("A=1\nexport FAIRDB_PSEUDONYM_KEY=short\n")
    link = tmp_path / ".env"
    link.symlink_to(real)
    assert run_script(link).returncode == 0
    assert link.is_symlink() and "export" not in real.read_text() and len(key_of(real)) == 64


# ---- the bootstrap's key handling, run on temporary files -------------------------------------------------------

LIB = SCRIPT.parent / "pseudonym-key-lib.sh"


def lib(snippet, *args):
    return subprocess.run(["bash", "-c", f'set -euo pipefail; source "{LIB}"; {snippet}', "x", *map(str, args)],
                          capture_output=True, text=True)


def test_bootstrap_sources_the_shared_key_handling():
    text = (SCRIPT.parent / "bootstrap.sh").read_text()
    assert 'source "$REPO_ROOT/scripts/pseudonym-key-lib.sh"' in text and 'pk_resolve "$ENV_FILE"' in text
    assert 'FAIRDB_PSEUDONYM_KEY=$FAIRDB_PSEUDONYM_KEY' in text
    assert not any("echo" in l and "$FAIRDB_PSEUDONYM_KEY" in l for l in text.splitlines())


def test_bootstrap_generates_a_key_when_there_is_none_or_a_weak_one_and_keeps_a_good_one(tmp_path):
    check = ('pk_resolve "$1"; [[ ${#FAIRDB_PSEUDONYM_KEY} -eq ${2} ]] && echo LEN_OK; '
             '[[ "$FAIRDB_PSEUDONYM_KEY" == "$(pk_read "$1")" ]] && echo SAME')
    env = tmp_path / ".env"
    for body in ("A=1\n", "FAIRDB_PSEUDONYM_KEY=" + "a" * 40 + "\n", "FAIRDB_PSEUDONYM_KEY=short\n"):
        env.write_text(body)
        done = lib(check, env, 64)
        assert "generated" in done.stdout and "LEN_OK" in done.stdout and "SAME" not in done.stdout, body
    env.write_text("FAIRDB_PSEUDONYM_KEY=" + KEY + "\n")
    done = lib(check, env, len(KEY))
    assert "kept" in done.stdout and "LEN_OK" in done.stdout and "SAME" in done.stdout
    assert KEY not in done.stdout and KEY not in done.stderr


def test_bootstrap_keeps_a_quoted_good_key_exactly_as_written(tmp_path):
    env = tmp_path / ".env"
    env.write_text('FAIRDB_PSEUDONYM_KEY="' + KEY + '"\r\n')
    done = lib('pk_resolve "$1"; [[ "$FAIRDB_PSEUDONYM_KEY" == "$2" ]] && echo SAME', env, '"' + KEY + '"')
    assert "kept" in done.stdout and "SAME" in done.stdout


@pytest.mark.parametrize("special", [";", "'", "\\", "&", "|", "(", ")", "`", "#", " ", "$"])
def test_a_kept_quoted_key_is_written_back_byte_identical_and_survives_the_shell(tmp_path, special):
    body = "0123456789abcdefghij" + special + "KLMNOPQRSTUV"
    value = "'" + body + "'" if special != "'" else '"' + body + '"'
    env = tmp_path / ".env"
    env.write_text("FAIRDB_PSEUDONYM_KEY=" + value + "\n")
    out = tmp_path / "out.env"
    done = lib('pk_resolve "$1"; printf "FAIRDB_PSEUDONYM_KEY=%s\\n" "$FAIRDB_PSEUDONYM_KEY" > "$2"', env, out)
    assert "kept" in done.stdout and out.read_text() == "FAIRDB_PSEUDONYM_KEY=" + value + "\n"
    shell = subprocess.run(["bash", "-c", 'set -a; . "$1"; printf %s "$FAIRDB_PSEUDONYM_KEY"', "x", str(out)],
                           capture_output=True, text=True)
    assert shell.stdout == body


def test_a_new_env_file_is_private_and_an_existing_one_keeps_its_mode(tmp_path):
    new = tmp_path / "new.env"
    assert lib('pk_prepare_env_file "$1"', new).returncode == 0
    assert oct(new.stat().st_mode & 0o777) == "0o600"
    old = tmp_path / "old.env"
    old.write_text("A=1\n")
    old.chmod(0o640)
    assert lib('pk_prepare_env_file "$1"', old).returncode == 0
    assert oct(old.stat().st_mode & 0o777) == "0o640" and old.read_text() == "A=1\n"


def test_bootstrap_writes_back_a_hand_set_value_that_needs_its_quotes_exactly_as_it_was(tmp_path):
    env = tmp_path / ".env"
    value = '"' + "ab cd#ef$gh" + "0123456789xyzABCDEFGHIJKLM" + '"'
    env.write_text("FAIRDB_PSEUDONYM_KEY=" + value + "\r\n")
    done = lib('pk_resolve "$1"; [[ "$FAIRDB_PSEUDONYM_KEY" == "$2" ]] && echo SAME', env, value)
    assert "kept" in done.stdout and "SAME" in done.stdout


def shimmed_run(env_file, tmp_path):
    shim = tmp_path / "shim"
    shim.mkdir(exist_ok=True)
    for name in ("readlink", "realpath"):
        (shim / name).write_text("#!/bin/sh\nexit 1\n")
        (shim / name).chmod(0o755)
    return subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True,
                          env={**os.environ, "FAIRDB_ENV_FILE": str(env_file), "PATH": f"{shim}:{os.environ['PATH']}"})


def test_without_readlink_or_realpath_a_plain_file_is_still_updated(tmp_path):
    env = tmp_path / ".env"
    env.write_text("A=1\n")
    assert shimmed_run(env, tmp_path).returncode == 0 and len(key_of(env)) == 64


def test_without_readlink_or_realpath_a_symlinked_env_is_refused_and_the_link_is_kept(tmp_path):
    real = tmp_path / "real.env"
    real.write_text("A=1\n")
    link = tmp_path / ".env"
    link.symlink_to(real)
    done = shimmed_run(link, tmp_path)
    assert done.returncode == 1 and "symbolic link" in done.stderr
    assert link.is_symlink() and real.read_text() == "A=1\n"


@pytest.mark.parametrize("special", ["$", "`"])
def test_a_kept_double_quoted_key_with_a_dollar_or_backtick_gets_a_warning_without_the_value(tmp_path, special):
    body = "0123456789abcdefghij" + special + "KLMNOPQRSTUV"
    env = tmp_path / ".env"
    env.write_text('FAIRDB_PSEUDONYM_KEY="' + body + '"\n')
    done = lib('pk_resolve "$1"', env)
    assert "[WARN] FAIRDB_PSEUDONYM_KEY is not single-quoted and contains $ or a backtick; the shell may change it. Use single quotes." in done.stderr
    assert body not in done.stdout and body not in done.stderr and "0123456789abcdefghij" not in done.stderr


def test_no_warning_for_a_single_quoted_or_plain_key(tmp_path):
    env = tmp_path / ".env"
    for text in ("'" + "0123456789abcdefghij$KLMNOPQRSTUV" + "'", KEY, '"' + KEY + '"'):
        env.write_text("FAIRDB_PSEUDONYM_KEY=" + text + "\n")
        assert lib('pk_resolve "$1"', env).stderr == ""


@pytest.mark.parametrize("special", ["$", "`"])
def test_an_unquoted_kept_key_with_a_dollar_or_backtick_gets_the_same_warning_without_the_value(tmp_path, special):
    body = "0123456789abcdefghij" + special + "KLMNOPQRSTUV"
    env = tmp_path / ".env"
    env.write_text("FAIRDB_PSEUDONYM_KEY=" + body + "\n")
    done = lib('pk_resolve "$1"', env)
    assert "[WARN] FAIRDB_PSEUDONYM_KEY is not single-quoted and contains $ or a backtick; the shell may change it. Use single quotes." in done.stderr
    assert body not in done.stdout and body not in done.stderr
