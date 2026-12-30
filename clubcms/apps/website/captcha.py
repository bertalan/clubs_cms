"""
The extra check of Cloudflare Turnstile or hCaptcha on the public forms.

Both are external services, off by default. The browser of the visitor loads their
script, so they receive the visitor's address. The honeypot, the minimum time and the
limits of the forms stay on whatever is chosen here.

If the service gives no verdict, the form goes on with those protections alone. Without
the club, a visitor may have no other way to write, while the protections that stay
are the ones every site has with the option off. A visitor cannot cause this case: it
depends only on the service, on the network of the server and on the keys.

https://developers.cloudflare.com/turnstile/get-started/server-side-validation/
https://docs.hcaptcha.com/
"""

import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import httpx
from allauth.core.internal import ratelimit
from django import forms
from django.utils.translation import get_language, gettext_lazy as _

logger = logging.getLogger(__name__)

# Seconds for the whole request: the visitor waits, and so does a process of the site.
# httpx counts only the time of each step, so the request runs in a thread of its own.
TOTAL_SECONDS = 4
_threads = ThreadPoolExecutor(max_workers=4, thread_name_prefix="captcha")

# Requests to the service for the forms sent from one address.
RATE_LIMITS = {"captcha": "30/h/ip"}

# Longer than any real answer: Turnstile stops at 2048 characters, hCaptcha has no
# written limit.
MAX_TOKEN_LENGTH = 10_000

# Error codes, the same in both services, that say nothing about the visitor.
NO_VERDICT = {"internal-error", "missing-input-secret", "invalid-input-secret"}
WRONG_KEYS = {"invalid-input-secret", "sitekey-secret-mismatch"}


@dataclass(frozen=True)
class Provider:
    name: str
    css_class: str
    token_field: str
    script_url: str
    verify_url: str


PROVIDERS = {
    "turnstile": Provider(
        name="Cloudflare Turnstile",
        css_class="cf-turnstile",
        token_field="cf-turnstile-response",
        script_url="https://challenges.cloudflare.com/turnstile/v0/api.js",
        verify_url="https://challenges.cloudflare.com/turnstile/v0/siteverify",
    ),
    "hcaptcha": Provider(
        name="hCaptcha",
        css_class="h-captcha",
        token_field="h-captcha-response",
        script_url="https://js.hcaptcha.com/1/api.js?hl={language}",
        verify_url="https://api.hcaptcha.com/siteverify",
    ),
}


def for_request(request):
    """The check chosen in Site Settings, or None."""
    from apps.website.models.settings import SiteSettings

    site_settings = SiteSettings.for_request(request)
    if site_settings.captcha_provider not in PROVIDERS:
        return None
    if not (site_settings.captcha_site_key and site_settings.captcha_secret_key):
        logger.error(
            "The CAPTCHA of site %s is off: a key is missing in Site Settings, Forms.",
            site_settings.site_id,
        )
        return None
    return Captcha(site_settings, request)


class Captcha:
    def __init__(self, site_settings, request=None):
        self.request = request
        self.provider = PROVIDERS[site_settings.captcha_provider]
        self.site_key = site_settings.captcha_site_key
        self._secret_key = site_settings.captcha_secret_key

    @property
    def script_url(self):
        return self.provider.script_url.format(language=self.language)

    @property
    def language(self):
        return (get_language() or "en").split("-")[0]

    def within_limit(self):
        usage = ratelimit.consume(
            self.request, app="website", action="captcha", config=RATE_LIMITS
        )
        return usage is not None

    def accepts(self, form_data):
        """False if the service says that this visitor did not pass the check."""
        token = form_data.get(self.provider.token_field, "")
        if len(token) > MAX_TOKEN_LENGTH:
            return False
        # Also without a token: the answer tells a visitor who skipped the check from
        # a service that is down and could not show it.
        passed, codes = self._ask(token)
        if codes & (NO_VERDICT | WRONG_KEYS):
            logger.error("%s answered: %s", self.provider.name, ", ".join(sorted(codes)))
        return passed or passed is None or bool(codes & NO_VERDICT)

    def has_wrong_keys(self):
        """hCaptcha says it only with the answer of a real visitor, Turnstile always."""
        return bool(self._ask("key-check")[1] & WRONG_KEYS)

    def _ask(self, token):
        """If the visitor passed, with the error codes. None if there is no answer."""
        data = {"secret": self._secret_key, "response": token}
        if self.provider is PROVIDERS["hcaptcha"]:
            data["sitekey"] = self.site_key
        answer = _threads.submit(
            httpx.post, self.provider.verify_url, data=data, timeout=TOTAL_SECONDS
        )
        try:
            response = answer.result(timeout=TOTAL_SECONDS)
        except (httpx.HTTPError, TimeoutError) as error:
            answer.cancel()  # if it is still waiting for a thread
            logger.error("%s gave no answer: %s", self.provider.name, type(error).__name__)
            return None, set()
        if not response.is_server_error:
            try:
                answer = response.json()
                return answer["success"] is True, set(answer.get("error-codes", []))
            except (ValueError, KeyError, TypeError, AttributeError):
                pass
        logger.error(
            "%s gave no valid answer: HTTP %s", self.provider.name, response.status_code
        )
        # A refused request can depend on the token, which the visitor writes.
        return (False if response.is_client_error else None), set()


class CaptchaMixin:
    """
    Ask the external service too, if the view passes a ``captcha``.

    Goes before ``AntispamMixin``: that one comes first at run time, and a form with
    errors asks nothing, because an answer of the visitor is valid only once.
    """

    def __init__(self, *args, captcha=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.captcha = captcha

    def clean(self):
        cleaned = super().clean()
        if not self.captcha or self.errors:
            return cleaned
        if not self.captcha.within_limit():
            raise forms.ValidationError(
                _("Too many attempts. Please try again in an hour."),
                code="too_many",
            )
        if not self.captcha.accepts(self.data):
            raise forms.ValidationError(
                _(
                    "The anti-spam check was not passed or has expired. Please do it "
                    "again. If you do not see it, turn on JavaScript or contact us in "
                    "another way."
                ),
                code="captcha",
            )
        return cleaned
