"""
django-allauth account adapter.
"""

from allauth.account.adapter import DefaultAccountAdapter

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
