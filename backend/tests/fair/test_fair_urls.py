"""The configured public address: only a set, well-formed, non-local FAIRDB_PUBLIC_URL counts for A1."""
import pytest

from src.fair import urls


@pytest.mark.parametrize("value, expected", [
    ("https://fair.example.org", "https://fair.example.org"),
    ("https://fair.example.org/", "https://fair.example.org"),
    ("http://fair.example.org:8080/base/", "http://fair.example.org:8080/base"),
    ("https://8.8.8.8", "https://8.8.8.8"),
    ("  https://fair.example.org  ", "https://fair.example.org"),
    ("", ""), ("javascript:alert(1)", ""), ("ftp://fair.example.org", ""), ("fair.example.org", ""),
    ("https://localhost", ""), ("http://localhost:5000", ""), ("https://127.0.0.1", ""), ("https://0.0.0.0", ""),
    ("https://10.1.2.3", ""), ("https://192.168.1.5", ""), ("https://[::1]/", ""), ("https://myserver", ""),
    ("https://app.localhost", ""), ("https://printer.local", ""), ("https://host.docker.internal", ""),
    ("https://user@fair.example.org", ""), ("https://fair.example.org?x=1", ""), ("https://fair example.org", ""),
])
def test_configured_base(value, expected):
    assert urls.configured_base({"FAIRDB_PUBLIC_URL": value}) == expected


def test_unset_is_not_configured_and_the_real_environment_is_read_by_default(monkeypatch):
    assert urls.configured_base({}) == ""
    monkeypatch.setenv("FAIRDB_PUBLIC_URL", "https://fair.example.org/")
    assert urls.configured_base() == "https://fair.example.org"
    monkeypatch.delenv("FAIRDB_PUBLIC_URL")
    assert urls.configured_base() == ""


def test_is_local_host():
    for host in ("localhost", "127.0.0.1", "10.0.0.1", "", "server", "a.local"):
        assert urls.is_local_host(host)
    for host in ("fair.example.org", "8.8.8.8"):
        assert not urls.is_local_host(host)


import pytest as _pytest


@_pytest.mark.parametrize("host", ["127.1", "0x7f.1", "0x7f.0.0.1", "0177.0.0.1", "2130706433", "10.1", "192.168.1", "0"])
def test_shorthand_and_odd_spellings_of_local_addresses_count_as_local(host):
    from src.fair.urls import configured_base, is_local_host
    assert is_local_host(host) is True
    assert configured_base({"FAIRDB_PUBLIC_URL": f"https://{host}/"}) == ""


def test_a_public_numeric_address_and_a_real_name_are_not_local():
    from src.fair.urls import is_local_host
    assert is_local_host("8.8.8.8") is False and is_local_host("data.example.org") is False
