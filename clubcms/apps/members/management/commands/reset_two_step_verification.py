"""
Remove the second step at login of a person who has lost the phone and the recovery codes.

For the server, when no superuser can enter the admin to do it there. The person gets an
email, and sets up the second step again at the next login.

    python manage.py reset_two_step_verification <username>            # only tells
    python manage.py reset_two_step_verification <username> --apply
"""

from allauth.mfa.models import Authenticator
from django.core.management.base import BaseCommand, CommandError

from apps.members import two_step
from apps.members.models import ClubUser


class Command(BaseCommand):
    help = "Remove the app, the passkeys and the recovery codes of a person, with --apply."

    def add_arguments(self, parser):
        parser.add_argument("username")
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Remove them. Without it the command only tells what the person has.",
        )

    def handle(self, *args, username, apply, **options):
        try:
            user = ClubUser.objects.get(username=username)
        except ClubUser.DoesNotExist:
            raise CommandError(f"There is no account with the username {username}.")
        methods = Authenticator.objects.filter(user=user).order_by("type", "pk")
        if not methods:
            self.stdout.write(f"{username} has no second step: the password is enough to log in.")
            return
        for method in methods:
            used = f"{method.last_used_at:%Y-%m-%d}" if method.last_used_at else "never"
            self.stdout.write(
                f"{method.type}: added {method.created_at:%Y-%m-%d}, last used {used}"
            )
        if not apply:
            self.stdout.write("Nothing removed. Run with --apply to remove them.")
            return
        sent = two_step.reset(user)
        self.stdout.write(self.style.SUCCESS(f"Removed. {username} can log in with the password."))
        self.stdout.write(
            "The person gets an email about it."
            if sent
            else "The email to the person did not leave: tell them yourself."
        )
