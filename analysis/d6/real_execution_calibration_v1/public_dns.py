"""Resolve Polymarket public hosts through Cloudflare DoH when local DNS is stale.

The local hosts file pins gamma-api.polymarket.com to a Cloudflare address that
now answers 421 (the API moved to CloudFront). Only hosts listed in HOSTS are
intercepted; every other lookup keeps using the system resolver.
"""
import json
import socket
import threading
import time
import urllib.parse
import urllib.request

HOSTS = ('gamma-api.polymarket.com',)
TTL_SECONDS = 300.0
_cache = {}
_lock = threading.Lock()
_original = None
_cursor = 0


def _lookup(host):
    query = urllib.parse.urlencode({'name': host, 'type': 'A'})
    request = urllib.request.Request('https://cloudflare-dns.com/dns-query?' + query,
                                     headers={'Accept': 'application/dns-json'})
    with urllib.request.urlopen(request, timeout=5) as response:
        answers = json.load(response).get('Answer', [])
    addresses = [a['data'] for a in answers if a.get('type') == 1]
    if not addresses:
        raise OSError('DOH_EMPTY_' + host)
    return addresses


def _addresses(host):
    now = time.monotonic()
    with _lock:
        cached = _cache.get(host)
        if cached and cached[0] > now:
            return cached[1]
    addresses = _lookup(host)
    with _lock:
        _cache[host] = (now + TTL_SECONDS, addresses)
    return addresses


def _getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    global _cursor
    if isinstance(host, str) and host in HOSTS and family in (0, socket.AF_INET):
        try:
            addresses = _addresses(host)
        except Exception:
            return _original(host, port, family, type, proto, flags)
        with _lock:
            address = addresses[_cursor % len(addresses)]
            _cursor += 1
        return _original(address, port, family, type, proto, flags)
    return _original(host, port, family, type, proto, flags)


def install():
    """Idempotently install the resolver hook for the current process."""
    global _original
    if _original is None:
        _original = socket.getaddrinfo
        socket.getaddrinfo = _getaddrinfo


def reset():
    """Restore the system resolver (tests)."""
    global _original
    if _original is not None:
        socket.getaddrinfo = _original
        _original = None
        _cache.clear()
