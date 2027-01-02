"""
django-allauth adapters.
"""

import base64
import logging
import secrets
from urllib.parse import quote

from allauth.account.adapter import DefaultAccountAdapter
from allauth.account.models import EmailAddress
from allauth.core.internal import ratelimit
from allauth.mfa.adapter import DefaultMFAAdapter
from allauth.mfa.adapter import get_adapter as get_mfa_adapter
from allauth.mfa.models import Authenticator
from allauth.mfa.utils import is_mfa_enabled
from cryptography.fernet import InvalidToken
from django.contrib.sites.models import Site
from django.contrib.sites.shortcuts import get_current_site
from django.urls import reverse
from django.utils.translation import get_language, gettext_lazy, override
from django.utils.translation import gettext as _

from apps.core.email_links import complete_address
from apps.core.encryption import decrypt, encrypt
from apps.core.http import get_client_ip
from apps.members import two_step
from apps.notifications.services import get_email_language

logger = logging.getLogger(__name__)

# What changed, for the templates of allauth that the site replaces with one of its own.
CHANGES = {
    "mfa/email/totp_activated": gettext_lazy(
        "An authenticator app was set up: its codes are now a second step at login."
    ),
    "mfa/email/totp_deactivated": gettext_lazy("The authenticator app was removed."),
    "mfa/email/webauthn_added": gettext_lazy(
        "A passkey was added: it is now a second step at login."
    ),
    "mfa/email/webauthn_removed": gettext_lazy("A passkey was removed."),
    "mfa/email/recovery_codes_generated": gettext_lazy(
        "New recovery codes were made. The earlier ones do not work any more."
    ),
}


# The use of the encryption. Another name would lock out who has a second step.
TWO_STEP = "apps.members.two_step"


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

    def is_safe_url(self, url):
        try:
            return super().is_safe_url(url)
        except ValueError:  # not an address: the page goes on as without it
            return False

    def post_login(self, request, user, **kwargs):
        """Staff who still have to set up the second step go there first."""
        response = super().post_login(request, user, **kwargs)
        return two_step.redirect_to_missing_step(request, then=response.url) or response

    def get_reauthentication_methods(self, user):
        """
        A session opened before the second step was turned on has only given the
        password: it cannot use it again to turn the second step off.
        """
        methods = super().get_reauthentication_methods(user)
        if not two_step.is_on(user) or two_step.has_passed(self.request):
            return methods
        methods = [method for method in methods if method["id"].startswith("mfa_")]
        if not is_mfa_enabled(user, [two_step.APP]):
            # The passkey first, then the recovery codes.
            methods.reverse()
        return methods

    def format_email_subject(self, subject):
        return f"[{get_mfa_adapter()._get_site_name()}] {subject}"

    def send_mail(self, template_prefix, email, context):
        """
        The templates of allauth read the name of the club in ``current_site``, a table of
        Django that no page of the admin shows.
        """
        site = Site(
            domain=get_current_site(self.request).domain,
            name=get_mfa_adapter()._get_site_name(),
        )
        # Also the emails that leave during a request, such as the one for a new address.
        with override(get_email_language(context.get("user"), get_language())):
            super().send_mail(template_prefix, email, {"current_site": site, **context})

    def get_reset_password_from_key_url(self, key):
        """The worker writes that email: it has no request with the address of the site."""
        path = reverse(
            "account_reset_password_from_key", kwargs={"uidb36": "UID", "key": "KEY"}
        )
        return complete_address(path.replace("UID-KEY", quote(key)))

    def get_email_confirmation_url(self, request, emailconfirmation):
        return complete_address(reverse("account_confirm_email", args=[emailconfirmation.key]))

    def send_account_already_exists_mail(self, email):
        """As in allauth, with the address of the site from the settings."""
        context = {
            "signup_url": complete_address(reverse("account_signup")),
            "password_reset_url": complete_address(reverse("account_reset_password")),
        }
        self.send_mail("account/email/account_already_exists", email, context)

    def send_notification_mail(self, template_prefix, user, context=None, email=None):
        """
        Only the emails about two-step verification: the site does not send the others,
        such as the one for a new password.
        """
        if template_prefix not in CHANGES:
            return
        # Accounts made by an administrator have no address in allauth.
        email = email or EmailAddress.objects.get_primary_email(user) or user.email
        context = {
            "username": user.username,
            "club": get_mfa_adapter()._get_site_name(),
            "change": CHANGES[template_prefix],
            **(context or {}),
        }
        try:
            super().send_notification_mail("mfa/email/change", user, context, email)
        except Exception as error:
            # The change is already saved. Without the text of the error: a mail server
            # can repeat the address in it.
            logger.error(
                "The email about two-step verification was not sent to user %s: %s",
                user.pk,
                type(error).__name__,
            )


class MFAAdapter(DefaultMFAAdapter):
    def _get_site_name(self):
        """The name that the person reads in the emails, in the app and next to the passkey."""
        from apps.website.models.settings import club_name

        # Without a request in the worker, see password_reset.py.
        return club_name(self.request)

    def generate_authenticator_name(self, user, type):
        count = Authenticator.objects.filter(user=user, type=type).count()
        return _("Passkey %(number)s") % {"number": count + 1}

    def get_public_key_credential_rp_entity(self):
        """A passkey made at www.example.org also works at example.org, and vice versa."""
        entity = super().get_public_key_credential_rp_entity()
        return {**entity, "id": entity["id"].removeprefix("www.")}

    # allauth would store the secret of the app and the seed of the recovery codes as
    # they are. Passkeys have no secret here: the site only knows their public key.

    def encrypt(self, text):
        return encrypt(text, TWO_STEP)

    def decrypt(self, encrypted_text):
        try:
            return decrypt(encrypted_text, TWO_STEP)
        except InvalidToken:
            logger.error(
                "A secret of two-step verification cannot be read: has SECRET_KEY changed? "
                "See SECRET_KEY_FALLBACKS."
            )
            # In place of an error page. No code matches a secret that nobody knows.
            return base64.b32encode(secrets.token_bytes(20)).decode()
