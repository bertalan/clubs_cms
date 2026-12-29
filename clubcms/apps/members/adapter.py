"""
django-allauth account adapter.
"""

from allauth.account.adapter import DefaultAccountAdapter
from allauth.core.internal import ratelimit

from apps.core.http import get_client_ip


class AccountAdapter(DefaultAccountAdapter):
    def get_client_ip(self, request):
        """
        Address counted by the login, signup and password reset limits.

        By default allauth reads REMOTE_ADDR, which behind nginx is the same
        for every visitor. ALLAUTH_TRUSTED_CLIENT_IP_HEADER would trust
        X-Real-IP from any peer, so the project rule is used instead.
        """
        return get_client_ip(request)

    def _get_login_attempts_cache_key(self, request, **credentials):
        """
        Count the failures on one account per address, for every login form.

        allauth counts them from any address, so a stranger who knows a username
        could lock its owner out. No setting changes that: a limit is per address
        or per account, not both.
        """
        key = super()._get_login_attempts_cache_key(request, **credentials)
        return f"{key}:{ratelimit.get_ip(request)}"
