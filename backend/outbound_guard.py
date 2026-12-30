"""Keeps downloads from URLs that a user typed away from the server's own network (SSRF).

The check sits where the socket is created, on the address that is about to be connected. So it covers
IP addresses in the URL, names that resolve to an internal address and every redirect, and the name
cannot resolve to something else between the check and the connection.

Only public addresses are allowed, plus the networks in `REPO_CACHE_ALLOWED_NETWORKS` (comma-separated
addresses or networks, e.g. `10.0.0.5,192.168.10.0/24`; empty = none) for an internal package server.
"""
import errno
import ipaddress
import logging
import os
import socket
from typing import Optional

import aiohttp

log = logging.getLogger(__name__)


def parse_networks(value: Optional[str]) -> tuple:
    """`REPO_CACHE_ALLOWED_NETWORKS` as networks; an entry that is no address or network is logged and skipped."""
    networks = []
    for item in (value or "").split(","):
        item = item.strip()
        if not item:
            continue
        try:
            networks.append(ipaddress.ip_network(item, strict=False))
        except ValueError:
            log.warning("REPO_CACHE_ALLOWED_NETWORKS: %r is no IP address or network - ignored", item)
    return tuple(networks)


ALLOWED_NETWORKS = parse_networks(os.environ.get("REPO_CACHE_ALLOWED_NETWORKS"))


def is_allowed(value: str, networks: tuple) -> bool:
    address = ipaddress.ip_address(value)
    if isinstance(address, ipaddress.IPv6Address):
        address = address.ipv4_mapped or address
    return address.is_global or any(address in network for network in networks)


def _guarded_socket(addr_info) -> socket.socket:
    family, kind, proto, _, sockaddr = addr_info
    if not is_allowed(sockaddr[0], ALLOWED_NETWORKS):
        # an OSError: aiohttp reports it as a failed connection (ClientConnectorError)
        raise PermissionError(errno.EACCES, "internal addresses are not allowed (REPO_CACHE_ALLOWED_NETWORKS)")
    return socket.socket(family, kind, proto)


def guarded_connector() -> aiohttp.TCPConnector:
    return aiohttp.TCPConnector(socket_factory=_guarded_socket)
