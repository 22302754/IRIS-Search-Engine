"""Result pictures served from IRIS's own address.

A results page used to load each picture straight from the website it came from (ciu.edu.tr, upload.wikimedia.org
...). On a network where such a website has a local address (the university's own network for ciu.edu.tr), Chrome
then asks "iris-engine.com wants to connect to devices on your local network: Allow / Block", and with Block the
pictures disappear. Now the page only loads /img/<page id> and /icon/<page id> from IRIS itself; the server fetches
the picture once (the address comes from the database, never from the visitor), keeps it in memory and sends it.

Safety: only http(s) addresses that resolve to public IP addresses are fetched (no requests into Render's own
network), at most MAX_BYTES, only image/* answers, and SVG is sent with a policy that blocks scripts.
"""

import ipaddress
import socket
import threading
import time
import urllib.request
from collections import OrderedDict
from urllib.parse import urlsplit

MAX_BYTES = 3 * 1024 * 1024
TIMEOUT = 4                      # seconds for the website to answer
CACHE_BYTES = 40 * 1024 * 1024   # pictures kept in memory, the least recently used are dropped first
FAILED_SECONDS = 3600            # an address that failed is not tried again for an hour
USER_AGENT = "IRIS-image-proxy/1.0 (+https://iris-engine.com)"

_cache = OrderedDict()           # url -> (content type, bytes)
_cache_size = 0
_failed = {}                     # url -> time of the failure
_lock = threading.Lock()


def _public_host(host, allow_private=False):
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    for info in infos:
        address = ipaddress.ip_address(info[4][0].split("%")[0])
        if not allow_private and (address.is_private or address.is_loopback or address.is_link_local
                                  or address.is_reserved or address.is_multicast or address.is_unspecified):
            return False
    return bool(infos)


class _NoPrivateRedirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, allow_private):
        self.allow_private = allow_private

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parts = urlsplit(newurl)
        if parts.scheme not in ("http", "https") or not _public_host(parts.hostname or "", self.allow_private):
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url, allow_private=False):
    """(content type, bytes) of the picture at url, or None. Cached."""
    global _cache_size
    if not url:
        return None
    with _lock:
        if url in _cache:
            _cache.move_to_end(url)
            return _cache[url]
        if time.time() - _failed.get(url, 0) < FAILED_SECONDS:
            return None
    picture = _download(url, allow_private)
    with _lock:
        if picture is None:
            _failed[url] = time.time()
            if len(_failed) > 5000:
                _failed.clear()
            return None
        _cache[url] = picture
        _cache_size += len(picture[1])
        while _cache_size > CACHE_BYTES and _cache:
            _, (_, old) = _cache.popitem(last=False)
            _cache_size -= len(old)
    return picture


def _download(url, allow_private):
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    if not _public_host(parts.hostname, allow_private):
        return None
    opener = urllib.request.build_opener(_NoPrivateRedirects(allow_private))
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "image/*"})
    try:
        with opener.open(request, timeout=TIMEOUT) as answer:
            kind = (answer.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if not kind.startswith("image/"):
                return None
            data = answer.read(MAX_BYTES + 1)
    except Exception:
        return None
    if not data or len(data) > MAX_BYTES:
        return None
    return kind, data


def clear():
    global _cache_size
    with _lock:
        _cache.clear()
        _failed.clear()
        _cache_size = 0
