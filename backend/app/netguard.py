"""Outbound request guard (SSRF protection).

URLs supplied by users (deployment health checks, screenshot capture, custom model endpoints) are fetched
from inside the platform network. For self-service (trial) organisations, and whenever the platform does
not explicitly allow it, targets that resolve to private, loopback, link-local or otherwise non-public
addresses are refused so a tenant cannot reach internal services (database, cache, cloud metadata).
"""
from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlsplit

from sqlalchemy.orm import Session

from .config import get_settings


class UnsafeTarget(ValueError):
    pass


def _is_public(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return addr.is_global and not addr.is_multicast


def host_is_public(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        return False
    ips = {i[4][0] for i in infos}
    return bool(ips) and all(_is_public(ip) for ip in ips)


def private_targets_allowed(db: Session | None, tenant_id: str | None) -> bool:
    """Platform-managed (non-trial) organisations may target private networks, e.g. a self-hosted Ollama."""
    if get_settings().allow_private_targets:
        return True
    if db is None or not tenant_id:
        return False
    from .models import Tenant

    t = db.get(Tenant, tenant_id)
    return bool(t and t.plan != "trial")


def check_url(url: str, allow_private: bool = False) -> str:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise UnsafeTarget("URL must be an absolute http(s) address")
    if parts.username or parts.password:
        raise UnsafeTarget("URLs with embedded credentials are not allowed")
    if not allow_private and not host_is_public(parts.hostname):
        raise UnsafeTarget(f"{parts.hostname} is not a public internet address")
    return url


def check_host(host: str, allow_private: bool = False) -> str:
    """Guard for raw TCP targets such as a customer's external database."""
    if not host or any(c in host for c in "/@ "):
        raise UnsafeTarget("Host must be a plain hostname or IP address")
    try:
        socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except socket.gaierror as e:
        raise UnsafeTarget(f"{host} could not be found (DNS lookup failed)") from e
    if not allow_private and not host_is_public(host):
        raise UnsafeTarget(f"{host} is not a public internet address")
    return host
