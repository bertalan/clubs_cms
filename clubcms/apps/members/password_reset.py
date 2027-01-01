"""
The emails to choose a new password, for the members and for who works in the admin.

The request does not look for the account: it counts, leaves a job to the worker and
answers. So neither the answer nor its time tells whether an address has an account. The
worker writes only to an address that has one: otherwise a stranger could send an email of
the club to anybody.
"""

from allauth.account.forms import ResetPasswordForm
from django.core.mail import EmailMessage
from django.template.loader import render_to_string
from django.utils.translation import get_language, override
from django_q.tasks import async_task
from wagtail.admin.forms.auth import PasswordResetForm
from wagtail.admin.views.account import PasswordResetView

from apps.notifications.services import get_email_language
from apps.website.services_contact import mail_errors_logged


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


def send_to_member(email, language):
    form = ResetPasswordForm({"email": email})
    if not form.is_valid():
        return
    for user in list(form.users):
        form.users = [user]
        with (
            override(get_email_language(user, language)),
            mail_errors_logged("The email for a new password"),
        ):
            form.save(None)


class _StaffEmail(PasswordResetForm):
    """The form as the worker uses it."""

    def send_mail(
        self, subject_template_name, email_template_name, context, from_email, to_email, **options
    ):
        """Django would log an error with its traceback, and a mail server can repeat the address."""
        with (
            override(get_email_language(context["user"], get_language())),
            mail_errors_logged("The email for a new password"),
        ):
            subject = "".join(render_to_string(subject_template_name, context).splitlines())
            body = render_to_string(email_template_name, context)
            EmailMessage(subject, body, from_email, [to_email]).send()


def send_to_staff(email, language):
    form = _StaffEmail({"email": email})
    with override(language):
        if form.is_valid():
            form.save(
                subject_template_name=PasswordResetView.subject_template_name,
                email_template_name=PasswordResetView.email_template_name,
            )
