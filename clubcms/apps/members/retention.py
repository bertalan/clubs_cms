"""
Deletion of the data of former members.

Who left the club is a person whose membership expired and was not renewed. The months in
Site Settings later the site deletes the account and what belongs to it. That cannot be
undone, so nobody is deleted without notice: the day is written in ``delete_on`` at least
``NOTICE_DAYS`` before, and the home page of the admin shows it.

Payments stay, without the person.
"""

import logging
from calendar import monthrange
from datetime import date, timedelta
from math import ceil

from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from wagtail.models import ModelLogEntry, Site

from apps.events.models import EventRegistration
from apps.members.models import ClubUser, MembershipRequest
from apps.members.two_step import has_staff_access
from apps.mutual_aid.models import AidRequest
from apps.website.models import LastRun, PartnerPage, SiteSettings
from apps.website.models.uploads import other_uses

logger = logging.getLogger(__name__)

NOTICE_DAYS = 30

PASSENGER_FIELDS = [
    "passenger_first_name",
    "passenger_last_name",
    "passenger_email",
    "passenger_phone",
    "passenger_emergency_contact",
]
PERSON_FIELDS = [
    "email",
    "first_name",
    "last_name",
    "guest_names",
    "notes",
    *PASSENGER_FIELDS,
]


def delete_former_members():
    """Runs every day, see apps/core/schedules.py."""
    today = timezone.localdate()
    notice = today + timedelta(days=NOTICE_DAYS)
    _give_back_the_days_off(notice)
    months = _months_to_keep()
    planned = {}
    for member in _former_members(today):
        term = add_months(member.membership_expiry, months)
        if term > notice or has_staff_access(member):
            continue
        if member.delete_on is None or member.delete_on < term:
            # A day before the term comes from an earlier membership, or from fewer months.
            member.delete_on = max(term, notice)
            ClubUser.objects.filter(pk=member.pk).update(delete_on=member.delete_on)
        planned[member.pk] = member

    ClubUser.objects.filter(delete_on__isnull=False).exclude(pk__in=planned).update(
        delete_on=None
    )
    due = [member for member in planned.values() if member.delete_on <= today]
    deleted = sum(_delete(member, today) for member in due)
    logger.info("Former members: %s deleted, %s planned", deleted, len(planned) - deleted)
    return {"planned": len(planned) - deleted, "deleted": deleted}


def _give_back_the_days_off(limit):
    """While the site was off nobody could read the notice, or renew."""
    with transaction.atomic():
        pause = LastRun.note("former-members")
        if not pause:
            return
        days = timedelta(days=ceil(pause / timedelta(days=1)))
        announced = list(ClubUser.objects.filter(delete_on__isnull=False))
        for member in announced:
            member.delete_on = min(member.delete_on + days, limit)
        ClubUser.objects.bulk_update(announced, ["delete_on"])


def add_months(day, months):
    """The same day some months later, or the last day of a shorter month."""
    years, month = divmod(day.month - 1 + months, 12)
    year, month = day.year + years, month + 1
    return date(year, month, min(day.day, monthrange(year, month)[1]))


def _months_to_keep():
    site = Site.objects.filter(is_default_site=True).first()
    settings = SiteSettings.for_site(site) if site else SiteSettings()
    return settings.former_member_months


def _former_members(today):
    """Without who still has a role on the site. Staff rights also come from the groups."""
    now = timezone.now()
    coming = EventRegistration.objects.filter(
        Q(event__start_date__gte=now) | Q(event__end_date__gte=now)
    )
    return (
        ClubUser.objects.filter(
            membership_expiry__lt=today, is_staff=False, is_superuser=False
        )
        .exclude(pk__in=PartnerPage.objects.exclude(partner_owner=None).values("partner_owner"))
        .exclude(pk__in=coming.exclude(user=None).values("user"))
        .exclude(pk__in=coming.exclude(passenger_member=None).values("passenger_member"))
    )


def _delete(planned, today):
    """Return whether it was deleted. An error must not stop the others."""
    try:
        with transaction.atomic():
            # In the meantime the person may have renewed, or staff changed something.
            member = (
                _former_members(today)
                .select_for_update()
                .filter(pk=planned.pk, membership_expiry=planned.membership_expiry)
                .first()
            )
            if member is None or has_staff_access(member):
                return False
            _erase(member)
    except Exception as error:
        # Not the text of the error: it can hold personal data.
        logger.error(
            "The data of the former member %s were not deleted: %s",
            planned.pk,
            type(error).__name__,
        )
        return False
    return True


def _erase(member):
    """Delete the account. The database deletes what belongs to it, except what is here."""
    registrations = EventRegistration.objects.filter(user=member)
    requests = MembershipRequest.objects.filter(user=member)
    asked_for_help = AidRequest.objects.filter(requester_user=member)
    for rows in (registrations, requests, asked_for_help):
        # The admin log keeps the name of the person in the title of each row.
        _log_of(rows).update(label="")
    _log_of(ClubUser.objects.filter(pk=member.pk)).delete()

    # What the accounts need. An update sends no email and frees no place at the event.
    registrations.filter(Q(payment_amount__gt=0) | ~Q(payment_id="")).update(
        user=None,
        passenger_member=None,
        **dict.fromkeys(PERSON_FIELDS, ""),
    )
    requests.filter(status="approved").update(user=None, notes="", admin_notes="")

    # Written by somebody else, or sent to somebody else.
    EventRegistration.objects.filter(passenger_member=member).update(
        **dict.fromkeys(PASSENGER_FIELDS, "")
    )
    asked_for_help.delete()

    # The portrait, unless the site shows it elsewhere or staff put it in a collection.
    photo = member.photo
    is_only_here = photo and not other_uses(photo, member)
    member.delete()
    if is_only_here:
        photo.delete()


def _log_of(rows):
    return ModelLogEntry.objects.filter(
        content_type=ContentType.objects.get_for_model(rows.model),
        object_id__in=[str(pk) for pk in rows.values_list("pk", flat=True)],
    )
