"""The platform's public address, for landing pages and identifiers.

A landing address only counts as *configured* (FAIR A1 full credit) when ``FAIRDB_PUBLIC_URL`` is set, well formed and
not a local address. Without it the address of the current request is used so that pages still work, but that is a
guess, not a promise, and earns half credit.
"""
from __future__ import annotations

import ipaddress
import os
import re
import socket
from urllib.parse import urlsplit

__all__ = ["configured_base", "is_local_host"]

_BASE = re.compile(r"https?://[A-Za-z0-9.-]{1,253}(:[0-9]{1,5})?(/[^\s?#]*)?", re.ASCII)
_LOCAL_NAMES = ("localhost", "localhost.localdomain", "host.docker.internal")


def is_local_host(host: str) -> bool:
    """True for an empty host, a local name, a single-label name and any address that is not globally routable."""
    host = (host or "").lower().rstrip(".")
    if not host:
        return True
    try:
        return not ipaddress.ip_address(host).is_global
    except ValueError:
        pass
    try:        # shorthand spellings that browsers and resolvers accept: 127.1, 0x7f.1, 0177.0.0.1, 2130706433
        return not ipaddress.ip_address(socket.inet_ntoa(socket.inet_aton(host))).is_global
    except (OSError, ValueError):
        pass
    return host in _LOCAL_NAMES or host.endswith((".localhost", ".local", ".internal")) or "." not in host


def configured_base(environ=None) -> str:
    """``FAIRDB_PUBLIC_URL`` without a trailing slash, or "" when unset, malformed or a local address."""
    value = ((environ if environ is not None else os.environ).get("FAIRDB_PUBLIC_URL") or "").strip()
    if not value or not _BASE.fullmatch(value):
        return ""
    host = urlsplit(value).hostname or ""
    if is_local_host(host):
        return ""
    return value.rstrip("/")
