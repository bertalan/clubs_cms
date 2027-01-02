"""
Management command to sync events from federated partner clubs.

Usage:
    python manage.py sync_federation
    python manage.py sync_federation --club=partnercode
    python manage.py sync_federation --dry-run
    python manage.py sync_federation --cleanup            # counts the old events
    python manage.py sync_federation --cleanup --apply    # deletes them
    python manage.py sync_federation --interests
"""

from django.core.management.base import BaseCommand, CommandError
from django.template.defaultfilters import pluralize

from apps.federation.interest import clubs_to_tell
from apps.federation.models import FederatedClub
from apps.federation.sync.tasks import (
    cleanup_past_events,
    past_events,
    send_interest_counts,
    sync_aid_areas,
    sync_club_events,
    sync_partner,
)
from apps.website.functions import FEDERATION, is_on


class Command(BaseCommand):
    help = "Sync events from federated partner clubs"

    def add_arguments(self, parser):
        parser.add_argument(
            "--club",
            type=str,
            help="Sync only a specific partner club by short_code",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Show what would be synced without making changes",
        )
        parser.add_argument(
            "--cleanup",
            action="store_true",
            help=(
                "Delete the old events of the partners. Without --apply it only counts them"
            ),
        )
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Really do what --cleanup counts. Without --cleanup it has no effect",
        )
        parser.add_argument(
            "--interests",
            action="store_true",
            help=(
                "Send the partners the interest numbers of last night that they do not have "
                "yet. New choices wait for the next night"
            ),
        )
        parser.add_argument(
            "--cleanup-days",
            type=int,
            default=90,
            help="Number of days for cleanup cutoff (default: 90)",
        )

    def handle(self, *args, **options):
        club_code = options.get("club")
        dry_run = options.get("dry_run", False)
        do_cleanup = options.get("cleanup", False)
        do_interests = options.get("interests", False)
        cleanup_days = options.get("cleanup_days", 90)

        # Cleanup mode
        if do_cleanup:
            if dry_run or not options["apply"]:
                count = past_events(cleanup_days).count()
                self.stdout.write(
                    f"DRY RUN. With --apply it would delete {count} partner "
                    f"event{pluralize(count)} older than {cleanup_days} days.\n"
                    "Nothing was changed."
                )
            else:
                deleted = cleanup_past_events(days=cleanup_days)
                self.stdout.write(
                    self.style.SUCCESS(f"Cleaned up {deleted} past external events")
                )
            return

        if not is_on(FEDERATION):
            raise CommandError(
                "The exchange with other clubs is switched off in the site settings."
            )

        # Interest sync mode
        if do_interests:
            if dry_run:
                self.stdout.write("[DRY RUN] Would sync interest counts to partners")
            else:
                for club in clubs_to_tell():
                    send_interest_counts(club.pk)
                self.stdout.write(
                    self.style.SUCCESS("Interest counts synced to partners")
                )
            return

        # Event sync mode
        if club_code:
            # Sync a single club
            try:
                club = FederatedClub.objects.get(
                    short_code=club_code,
                    is_active=True,
                    is_approved=True,
                )
            except FederatedClub.DoesNotExist:
                self.stderr.write(
                    self.style.ERROR(
                        f"Club '{club_code}' not found or not active/approved"
                    )
                )
                return

            if dry_run:
                self.stdout.write(
                    f"[DRY RUN] Would sync events from: {club.name} ({club.short_code})\n"
                    f"  Base URL: {club.base_url}\n"
                    f"  Auto-import: {club.auto_import}\n"
                    f"  Last sync: {club.last_sync or 'never'}"
                )
            else:
                self.stdout.write(f"Syncing events from: {club.name} ({club.short_code})")
                try:
                    sync_club_events(str(club.pk))
                    self.stdout.write(
                        self.style.SUCCESS(f"Successfully synced {club.short_code}")
                    )
                except Exception as exc:
                    self.stderr.write(
                        self.style.ERROR(f"Failed to sync {club.short_code}: {exc}")
                    )
                sync_aid_areas(club)
        else:
            # Sync all clubs
            clubs = FederatedClub.objects.filter(is_active=True, is_approved=True)
            if not clubs.exists():
                self.stdout.write(
                    self.style.WARNING("No active, approved partner clubs found")
                )
                return

            if dry_run:
                self.stdout.write(
                    f"[DRY RUN] Would sync events from {clubs.count()} partner club(s):"
                )
                for club in clubs:
                    self.stdout.write(
                        f"  - {club.name} ({club.short_code}): "
                        f"last sync {club.last_sync or 'never'}"
                    )
            else:
                self.stdout.write(
                    f"Syncing events from {clubs.count()} active partner club(s)..."
                )
                arrived = [
                    sync_partner(str(club.pk)) for club in clubs if club.has_outbound_credential
                ]
                self.stdout.write(
                    self.style.SUCCESS(
                        f"Federation sync complete: "
                        f"{arrived.count(True)} succeeded, {arrived.count(False)} failed"
                    )
                )
