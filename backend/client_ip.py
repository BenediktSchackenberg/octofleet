"""The client's address for the audit log, also behind a reverse proxy.

The direct peer of a request (`request.client.host`) is the client - or, behind a reverse proxy, the
proxy. The proxy names the real client in `X-Forwarded-For`, but anybody can send that header, so it
is read only when the direct peer is one of `TRUSTED_PROXIES` (comma-separated addresses or networks,
e.g. `10.0.0.5,172.16.0.0/12`; empty = trust no proxy, the header is ignored).

The header is read from the right: each trusted proxy appends the address it got the request from, so
the first address from the right that is not a trusted proxy is the client. Addresses further left were
written by the client itself and are not trusted. A malformed entry ends the walk at the last proxy.

A middleware (`ClientIpMiddleware`) stores the address of the current request or WebSocket for
`current()`, so code that writes the audit log needs no request object.
"""
import contextvars
import ipaddress
import logging
import os
from typing import Iterable, Optional, Union

log = logging.getLogger(__name__)

Network = Union[ipaddress.IPv4Network, ipaddress.IPv6Network]

_current: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar("client_ip", default=None)


def parse_trusted_proxies(value: Optional[str]) -> tuple:
    """`TRUSTED_PROXIES` as networks; an entry that is no address or network is logged and skipped."""
    networks = []
    for item in (value or "").split(","):
        item = item.strip()
        if not item:
            continue
        try:
            networks.append(ipaddress.ip_network(item, strict=False))
        except ValueError:
            log.warning("TRUSTED_PROXIES: %r is no IP address or network - ignored", item)
    return tuple(networks)


TRUSTED_PROXIES = parse_trusted_proxies(os.environ.get("TRUSTED_PROXIES"))


def _address(value: Optional[str]):
    if not value:
        return None
    value = value.strip()
    # "[2001:db8::1]:443" / "192.0.2.1:8080" as some proxies write them
    if value.startswith("[") and "]" in value:
        value = value[1:value.index("]")]
    elif value.count(":") == 1:
        value = value.split(":", 1)[0]
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return None
    return address.ipv4_mapped or address if isinstance(address, ipaddress.IPv6Address) else address


def _trusted(address, proxies: Iterable[Network]) -> bool:
    return any(address.version == net.version and address in net for net in proxies)


def resolve(peer: Optional[str], forwarded_for: Optional[str], proxies: Iterable[Network] = None) -> Optional[str]:
    """The client address for a request from `peer` with this `X-Forwarded-For` value, or None when the
    peer is no IP address (a test client, a Unix socket)."""
    proxies = TRUSTED_PROXIES if proxies is None else tuple(proxies)
    address = _address(peer)
    if address is None:
        return None
    if not forwarded_for or not _trusted(address, proxies):
        return str(address)
    for item in reversed(forwarded_for.split(",")):
        hop = _address(item)
        if hop is None:
            break
        address = hop
        if not _trusted(hop, proxies):
            break
    return str(address)


def from_scope(scope) -> Optional[str]:
    client = scope.get("client")
    forwarded = None
    for name, value in scope.get("headers") or ():
        if name == b"x-forwarded-for":
            # several headers count as one list, in order
            text = value.decode("latin-1")
            forwarded = text if forwarded is None else f"{forwarded},{text}"
    return resolve(client[0] if client else None, forwarded)


def of_request(request) -> Optional[str]:
    return from_scope(request.scope)


def current() -> Optional[str]:
    """The client address of the request or WebSocket being handled, None outside one."""
    return _current.get()


class ClientIpMiddleware:
    """Stores the client address of each HTTP request and WebSocket for `current()`."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        token = _current.set(from_scope(scope))
        try:
            await self.app(scope, receive, send)
        finally:
            _current.reset(token)
