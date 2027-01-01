"""
Deletion of the data of former members, and of the accounts that never became members.

Who left the club is a person whose membership expired and was not renewed, or whose card
the club closed. The months in Site Settings later the site deletes the account and what
belongs to it. For who never became a member the same months count from the last login.
That cannot be undone, so nobody is deleted without notice: the day is written in
``delete_on`` at least ``NOTICE_DAYS`` before, the home page of the admin shows it, and the
person gets one email. The days start with that email: until it leaves the day moves on.

Payments stay, without the person.
"""

import json
import logging
from datetime import timedelta
from functools import partial
from math import ceil
from time import monotonic

from django.conf import settings
from django.core.mail import EmailMessage
from django.db import transaction
from django.db.models import CASCADE, Exists, OuterRef
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import override
from django_q.tasks import async_task
from wagtail.models import Revision, Site
from wagtail.search.index import insert_or_update_object
from wagtail.users.models import UserProfile
from wagtail_localize.models import TranslationSource

from apps.core.history import log_about_the_site
from apps.core.retention import LOGS, add_months, forget_names, forget_titles, log_of
from apps.events.models import EventRegistration
from apps.events.retention import PASSENGER_FIELDS, forget_people
from apps.members.models import ClubUser, MembersAreaPage, MembershipRequest
from apps.members.two_step import has_staff_access
from apps.mutual_aid.models import AidRequest
from apps.notifications.services import get_email_language
from apps.website.models import LastRun, NewsPage, PartnerPage, Product, SiteSettings
from apps.website.models.newsletter import NewsletterSubscription
from apps.website.models.uploads import other_uses
from apps.website.services_contact import mail_errors_logged

logger = logging.getLogger(__name__)

NOTICE_DAYS = 30

DELETE_ACTION = "members.delete"


def delete_former_members():
    """Runs every day, see apps/core/schedules.py."""
    # The worker kills a job that is too slow.
    deadline = monotonic() + settings.Q_CLUSTER["timeout"] / 2
    today = timezone.localdate()
    notice = today + timedelta(days=NOTICE_DAYS)
    _give_back_the_days_off(notice)
    club = site_settings()
    months = club.former_member_months
    planned = {}
    for member in _without_a_role():
        member.counted_from = _counted_from(member, today)
        if member.counted_from is None:
            continue
        term = add_months(member.counted_from, months)
        if term > notice or has_staff_access(member):
            continue
        if member.delete_on is None or member.delete_on < term:
            # A day before the term comes from an earlier membership, or from fewer months.
            _plan(member, delete_on=max(term, notice), delete_email_sent_on=None)
        elif _waits_for_the_email(member) and member.delete_on < notice:
            _plan(member, delete_on=notice)
        planned[member.pk] = member

    ClubUser.objects.filter(delete_on__isnull=False).exclude(pk__in=planned).update(
        delete_on=None, delete_email_sent_on=None
    )
    due = [member for member in planned.values() if member.delete_on <= today]
    deleted = sum(_delete(member, today) for member in due)
    _write_to(
        [member for member in planned.values() if _waits_for_the_email(member)],
        club.email,
        today,
        deadline,
    )
    logger.info(
        "Accounts of who left or never joined: %s deleted, %s planned",
        deleted,
        len(planned) - deleted,
    )
    return {"planned": len(planned) - deleted, "deleted": deleted}


def _plan(member, **values):
    ClubUser.objects.filter(pk=member.pk).update(**values)
    for name, value in values.items():
        setattr(member, name, value)


def _waits_for_the_email(member):
    """No email leaves a demo site, so there the notice in the admin counts for everybody."""
    return bool(
        member.email and member.delete_email_sent_on is None and not settings.DEMO_SITE
    )


def _write_to(members, club_email, today, deadline):
    """
    One email each. Who gets none today, for an error or because there are too many, keeps
    the full notice: the next run moves the day and tries again.
    """
    sent = 0
    for member in members:
        if monotonic() > deadline:
            if sent:  # or a mail server that does not answer would be asked for ever
                async_task(f"{__name__}.delete_former_members")
            break
        with mail_errors_logged(f"The notice of the deletion of the account {member.pk}"):
            _notice_for(member, club_email).send()
            _plan(member, delete_email_sent_on=today)
            sent += 1


def _notice_for(member, club_email):
    site_name = site_settings().resolved_site_name
    with override(get_email_language(member)):
        subject = _("Your account on %(site)s will be deleted on %(day)s") % {
            "site": site_name,
            "day": date_format(member.delete_on, "DATE_FORMAT"),
        }
        body = render_to_string(
            "members/emails/deletion_notice.txt",
            {
                "member": member,
                "site_name": site_name,
                "club_email": club_email,
                "login_url": settings.WAGTAILADMIN_BASE_URL.rstrip("/")
                + reverse("account_login"),
                "plans_url": _plans_url(member),
                "data_url": _data_url(member),
                # The email goes to that same address, so the link reaches its owner.
                "newsletter": NewsletterSubscription.objects.receiving()
                .filter(email__iexact=member.email)
                .first(),
            },
        )
    return EmailMessage(
        subject=subject,
        body=body,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[member.email],
        reply_to=[club_email] if club_email else None,
        headers={"Auto-Submitted": "auto-generated"},
    )


def _plans_url(member):
    """
    Where a former member can ask for a plan, in the active language. Empty for who cannot
    come back that way: an approval leaves a suspended card as it is.
    """
    area = MembersAreaPage.objects.live().first()
    if not area or not member.is_active or member.card_status == "suspended":
        return ""
    area = area.localized
    if not Product.objects.filter(is_active=True, locale=area.locale).exists():
        return ""
    return area.full_url + area.reverse_subpage("card")


def _data_url(member):
    """Where a person downloads their data, in the active language. Empty for who cannot log in."""
    return area_url("my_data") if member.is_active else ""


def area_url(route):
    """A page of the members area in the active language. Empty without a members area."""
    area = MembersAreaPage.objects.live().first()
    if not area:
        return ""
    area = area.localized
    return area.full_url + area.reverse_subpage(route)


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


def site_settings():
    site = Site.objects.filter(is_default_site=True).first()
    return SiteSettings.for_site(site) if site else SiteSettings()


def _without_a_role():
    """
    The accounts that no role keeps on the site, members included.

    Staff rights also come from the groups: ``has_staff_access`` finds those.
    """
    coming = EventRegistration.objects.ending_since(timezone.now())
    requests = MembershipRequest.objects.all()
    approved = requests.filter(user=OuterRef("pk"), status="approved")
    return (
        ClubUser.objects.filter(is_staff=False, is_superuser=False)
        .exclude(pk__in=PartnerPage.objects.exclude(partner_owner=None).values("partner_owner"))
        .exclude(pk__in=coming.exclude(user=None).values("user"))
        .exclude(pk__in=coming.exclude(passenger_member=None).values("passenger_member"))
        # The club has not answered yet: maybe this is who read the notice and wants to stay.
        .exclude(pk__in=requests.filter(status="pending").exclude(user=None).values("user"))
        .annotate(
            # Today an approval opens a closed card again. Before, it only moved the expiry.
            is_back=Exists(
                approved.filter(processed_at__gt=OuterRef("card_status_changed"))
            ),
            was_approved=Exists(approved),
            has_products=Exists(
                ClubUser.products.through.objects.filter(clubuser=OuterRef("pk"))
            ),
        )
    )


def _counted_from(member, today):
    """
    The day from which the months count, or None for who is still a member.

    For a former member it is the expiry of the membership, or the day staff closed the
    card if that is earlier. Cards closed before the site noted the day have only the
    expiry. For who never became a member it is the last login, or the registration.
    """
    days = [member.membership_expiry]
    if member.card_status == "terminated" and member.card_status_changed and not member.is_back:
        days.append(timezone.localdate(member.card_status_changed))
    day = min((day for day in days if day), default=None)
    if day is None and not _was_added_by_staff(member):
        day = timezone.localdate(max(filter(None, [member.last_login, member.date_joined])))
    return day if day and day < today else None


def _was_added_by_staff(member):
    """A membership without an expiry date: nothing says when it ended, so it never does."""
    return bool(
        member.card_number
        or member.membership_date
        or member.has_products
        or member.was_approved
    )


def _had_the_notice(member, today):
    if member.delete_on is None or member.delete_on > today or _waits_for_the_email(member):
        return False
    sent_on = member.delete_email_sent_on
    return sent_on is None or sent_on + timedelta(days=NOTICE_DAYS) <= today


def _delete(planned, today):
    """Return whether it was deleted. An error must not stop the others."""
    try:
        with transaction.atomic():
            # In the meantime the person may have renewed, or staff changed something.
            member = _without_a_role().select_for_update().filter(pk=planned.pk).first()
            if (
                member is None
                or _counted_from(member, today) != planned.counted_from
                or not _had_the_notice(member, today)
                or has_staff_access(member)
            ):
                return False
            erase(member)
    except Exception as error:
        # Not the text of the error: it can hold personal data.
        logger.error(
            "The data of the account %s were not deleted: %s",
            planned.pk,
            type(error).__name__,
        )
        return False
    return True


def erase(member, by=None):
    """
    Delete the account. The database deletes what belongs to it, except what is here.

    The history says who did it, nobody if it was the job of the night, and only the number
    of the account.
    """
    _forget_in_the_logs(member)
    log_about_the_site(DELETE_ACTION, user=by, data={"account": member.pk})
    forget_people(EventRegistration.objects.filter(user=member))
    # The accounts of the club need them.
    MembershipRequest.objects.filter(user=member, status="approved").update(
        user=None, notes="", admin_notes=""
    )

    # Written by somebody else, or sent to somebody else.
    EventRegistration.objects.filter(passenger_member=member).update(
        **dict.fromkeys(PASSENGER_FIELDS, "")
    )
    AidRequest.objects.filter(requester_user=member).delete()
    _forget_the_owner(member)
    _forget_in_the_search(member)
    _delete_the_admin_picture(member)

    # The portrait, unless the site shows it elsewhere or staff put it in a collection.
    photo = member.photo
    is_only_here = photo and not other_uses(photo, member)
    member.delete()
    if is_only_here:
        forget_titles(type(photo).objects.filter(pk=photo.pk))
        photo.delete()


def _forget_the_owner(member):
    """
    The address that staff wrote next to the owner of a partner page. Also in its history: the
    editor opens the last version, and a translation copies the one that was sent to it.
    """
    for page in PartnerPage.objects.filter(partner_owner=member):
        PartnerPage.objects.filter(pk=page.pk).update(owner_email="")
        versions = list(page.revisions.all())
        for version in versions:
            version.content["owner_email"] = ""
        Revision.objects.bulk_update(versions, ["content"])
        for source in TranslationSource.objects.filter(object_id=page.translation_key):
            content = json.loads(source.content_json) | {"owner_email": ""}
            source.content_json = json.dumps(content)
            source.save(update_fields=["content_json"])


def _delete_the_admin_picture(member):
    """Who could enter the admin in the past may have one. Its row goes with the account."""
    for profile in UserProfile.objects.filter(user=member).exclude(avatar=""):
        picture = profile.avatar
        transaction.on_commit(partial(picture.storage.delete, picture.name), robust=True)


def _forget_in_the_search(member):
    """
    The search finds the news also by the name of the author, and keeps a copy of it. The
    articles stay without an author, but that is no save: nothing would write the copy again.
    """
    written = list(NewsPage.objects.filter(author=member).values_list("pk", flat=True))

    def write_again():
        for article in NewsPage.objects.filter(pk__in=written):
            insert_or_update_object(article)

    transaction.on_commit(write_again, robust=True)


def _forget_in_the_logs(member):
    """
    The admins log the title of every row that staff changed, and the title of what belongs
    to a person almost always names the person: "Comment by Ada R.".
    """
    names = {member.username, member.email, member.display_name, member.get_full_name()}
    if member.first_name:
        names.add(str(member))
        # As it was before the person chose a display name.
        names.add(str(ClubUser(first_name=member.first_name, last_name=member.last_name)))
    names.discard("")
    for relation in ClubUser._meta.related_objects:
        model = relation.related_model
        # Not what the person approved or wrote as staff: those rows are not about them.
        if relation.on_delete is CASCADE or model is AidRequest:
            forget_titles(model._base_manager.filter(**{relation.field.name: member}))
            forget_names(model, names)
    for log, _title in LOGS:
        log_of(ClubUser.objects.filter(pk=member.pk), log).delete()
