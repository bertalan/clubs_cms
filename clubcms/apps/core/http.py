"""
HTTP helpers shared across apps.
"""

import ipaddress
from functools import lru_cache

from django.conf import settings
from django.urls import reverse


def with_filters(name, request):
    """
    The address of this name, with the filters, the search and the order of the list in the
    admin that the request shows.
    """
    chosen = request.GET.copy()
    for other in ("p", "_w_filter_fragment"):  # the page, and a detail of Wagtail
        chosen.pop(other, None)
    return f"{reverse(name)}?{chosen.urlencode()}"


def _valid_ip(value):
    try:
        return ipaddress.ip_address(value.strip())
    except (AttributeError, ValueError):
        return None


@lru_cache(maxsize=8)
def _networks(values):
    """Parsed once per value. A system check reports what is skipped here."""
    networks = []
    for value in values:
        try:
            networks.append(ipaddress.ip_network(value))
        except ValueError:
            pass
    return networks


def get_client_ip(request):
    """
    Return the client IP address.

    X-Real-IP is trusted only when the direct peer is a configured reverse
    proxy (settings.TRUSTED_PROXY_IPS), which overwrites it with the real
    peer address. X-Forwarded-For is never used: its first value is set by
    the client and can be spoofed.
    """
    remote_addr = _valid_ip(request.META.get("REMOTE_ADDR", ""))
    if remote_addr is None:
        return "0.0.0.0"
    proxies = _networks(tuple(getattr(settings, "TRUSTED_PROXY_IPS", [])))
    if any(remote_addr in network for network in proxies):
        real_ip = _valid_ip(request.META.get("HTTP_X_REAL_IP", ""))
        if real_ip:
            return str(real_ip)
    return str(remote_addr)
