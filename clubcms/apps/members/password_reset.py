"""
The emails to choose a new password, for the members and for who works in the admin.

The request does not look for the account: it counts, leaves a job to the worker and
answers. So neither the answer nor its time tells whether an address has an account. The
worker writes only to an address that has one: otherwise a stranger could send an email of
the club to anybody.

Who knows an address can ask for it all day, so the worker also counts the emails. The limit
of the day is here and not in ACCOUNT_RATE_LIMITS, where it would close the page to the owner:
see ``_send_within_the_day``.
"""

import logging
import unicodedata
from time import time

from allauth.account.forms import ResetPasswordForm
from allauth.account.models import EmailAddress
from django.core.cache import cache
from django.core.mail import EmailMessage
from django.template.loader import render_to_string
from django.utils.crypto import salted_hmac
from django.utils.translation import get_language, override
from django_q.tasks import async_task
from wagtail.admin.forms.auth import PasswordResetForm
from wagtail.admin.views.account import PasswordResetView

from apps.notifications.services import get_email_language
from apps.website.services_contact import mail_errors_logged

logger = logging.getLogger(__name__)

# What one address gets in 24 hours. It must stay below PASSWORD_RESET_TIMEOUT, the time that
# a link lasts.
EMAILS_A_DAY = 5
DAY = 24 * 60 * 60


class MemberResetForm(ResetPasswordForm):
    def clean_email(self):
        """allauth looks for the account here."""
        return self.cleaned_data["email"]

    def save(self, request, **kwargs):
        email = self.cleaned_data["email"]
        _leave_to_worker(send_to_member, email)
        return email


class StaffResetForm(PasswordResetForm):
    def save(self, **options):
        _leave_to_worker(send_to_staff, self.cleaned_data["email"])


def _leave_to_worker(job, email):
    # Not saved: the list of the jobs done would keep the addresses that strangers wrote.
    async_task(f"{__name__}.{job.__name__}", email, get_language(), save=False)


def same_address(email):
    """One spelling for all those that find the same account, as in the forms of Django."""
    return unicodedata.normalize("NFKC", email).casefold()


def _send_within_the_day(user, email, send):
    """
    Call ``send``, unless the address got enough links in the last 24 hours.

    Whoever asks, the email goes to the owner. So a stranger can use up the emails of the day,
    but then the owner has as many links, and each of them works: an email counts only if it
    left, and only until its link stops working.
    """
    key = _count_of(user, email)
    now = time()
    sent = [moment for moment in cache.get(key, []) if moment > now - DAY]
    if len(sent) >= EMAILS_A_DAY:
        logger.info(
            "No email for a new password: the account %s got %s in a day.", user.pk, len(sent)
        )
        return
    with mail_errors_logged("The email for a new password"):
        send()
        cache.set(key, [*sent, now], DAY)


def _count_of(user, email):
    """
    The name of the count. It has all that ends the links sent before, so a login, a new
    password or a new address starts another count.
    """
    addresses = EmailAddress.objects.filter(user=user).values_list("email", flat=True)
    state = [
        user.pk,
        same_address(email),
        user.password,
        user.last_login and user.last_login.isoformat(),
        *sorted({user.email, *addresses}),
    ]
    return "password-emails:" + salted_hmac(__name__, repr(state), algorithm="sha256").hexdigest()


def send_to_member(email, language):
    form = ResetPasswordForm({"email": email})
    if not form.is_valid():
        return
    for user in list(form.users):
        form.users = [user]
        with override(get_email_language(user, language)):
            _send_within_the_day(user, email, lambda: form.save(None))


class _StaffEmail(PasswordResetForm):
    """The form as the worker uses it."""

    def send_mail(
        self, subject_template_name, email_template_name, context, from_email, to_email, **options
    ):
        """Django would log an error with its traceback, and a mail server can repeat the address."""

        def send():
            subject = "".join(render_to_string(subject_template_name, context).splitlines())
            body = render_to_string(email_template_name, context)
            EmailMessage(subject, body, from_email, [to_email]).send()

        with override(get_email_language(context["user"], get_language())):
            _send_within_the_day(context["user"], to_email, send)


def send_to_staff(email, language):
    form = _StaffEmail({"email": email})
    with override(language):
        if form.is_valid():
            form.save(
                subject_template_name=PasswordResetView.subject_template_name,
                email_template_name=PasswordResetView.email_template_name,
            )
