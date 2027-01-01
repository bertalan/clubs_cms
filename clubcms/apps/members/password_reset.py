"""
The emails to choose a new password, for the members and for who works in the admin.

The request does not look for the account: it counts, leaves a job to the worker and
answers. So neither the answer nor its time tells whether an address has an account. The
worker writes only to an address that has one: otherwise a stranger could send an email of
the club to anybody.
"""

from allauth.account.forms import ResetPasswordForm
from django.utils.translation import get_language, override
from django_q.tasks import async_task
from wagtail.admin.forms.auth import PasswordResetForm
from wagtail.admin.views.account import PasswordResetView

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
    with override(language), mail_errors_logged("The email for a new password"):
        if form.is_valid():
            form.save(None)


def send_to_staff(email, language):
    form = PasswordResetForm({"email": email})
    with override(language), mail_errors_logged("The email for a new password"):
        if form.is_valid():
            form.save(
                subject_template_name=PasswordResetView.subject_template_name,
                email_template_name=PasswordResetView.email_template_name,
            )
