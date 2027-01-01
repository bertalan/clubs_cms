"""After a deletion the logs of the two admins do not name the person any more."""

from datetime import timedelta

import pytest
from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.contenttypes.models import ContentType
from django.db.models import CASCADE
from django.utils import timezone
from wagtail.log_actions import log
from wagtail.models import ModelLogEntry, PageLogEntry

from apps.core.models import Activity, Comment, Contribution, Reaction
from apps.events.models import EventFavorite
from apps.factories import (
    ClubUserFactory,
    EventPageFactory,
    EventRegistrationFactory,
    ExternalEventFactory,
    ImageFactory,
    PhotoUploadFactory,
    ProductFactory,
)
from apps.federation.models import ExternalEventComment, ExternalEventInterest
from apps.members.models import ClubUser, DeletionRequest, MembershipRequest
from apps.members.tests.test_retention import (  # noqa: F401
    former,
    is_there,
    job_ran_yesterday,
    run,
)
from apps.mutual_aid.models import AidPrivacySettings, AidRequest
from apps.notifications.models import NotificationQueue, PushSubscription, UnsubscribeToken
from apps.website.models.verification import VerificationLog

pytestmark = pytest.mark.django_db

ADA = {
    "username": "adarossi",
    "first_name": "Ada",
    "last_name": "Rossi",
    "email": "ada@example.org",
}
NAMES = ["adarossi", "Ada R.", "Ada Rossi", "RiderAda", "ada@"]
BEA = {"username": "beaneri", "first_name": "Bea", "last_name": "Neri"}


def rows_of(member):
    """One row of every kind that belongs to a member. The test below says if one is missing."""
    event = EventPageFactory(start_date=timezone.now() - timedelta(days=500))
    target = {"content_type": ContentType.objects.get_for_model(event), "object_id": event.pk}
    abroad = ExternalEventFactory()
    name = member.get_full_name()
    return [
        member,
        Comment.objects.create(user=member, content="Hello", **target),
        Reaction.objects.create(user=member, **target),
        Activity.objects.create(user=member, action="login", target_title="Login"),
        Contribution.objects.create(user=member, title=f"The ride of {name}", body="x"),
        EventFavorite.objects.create(user=member, event=event),
        EventRegistrationFactory(user=member, event=event),
        EventRegistrationFactory(user=member, event=event, payment_status="paid"),
        ExternalEventInterest.objects.create(
            user=member, external_event=abroad, interest_level="going"
        ),
        ExternalEventComment.objects.create(user=member, external_event=abroad, content="Hello"),
        MembershipRequest.objects.create(user=member, product=ProductFactory(), status="approved"),
        MembershipRequest.objects.create(user=member, product=ProductFactory(), status="rejected"),
        DeletionRequest.objects.create(user=member),
        NotificationQueue.objects.create(
            recipient=member, notification_type="news_published", channel="email",
            title="News", body="x",
        ),
        PushSubscription.objects.create(user=member, endpoint=f"https://example.org/{name}"),
        UnsubscribeToken.objects.create(
            user=member, notification_type="news_published", token=member.username
        ),
        PhotoUploadFactory(uploaded_by=member),
        VerificationLog.objects.create(
            partner=member, card_number="CLUB-9", verification_type="city",
            result="success", ip_address="127.0.0.1",
        ),
        PhotoUploadFactory(
            uploaded_by=member, file=None, image=ImageFactory(), is_approved=True
        ),
        AidPrivacySettings.objects.create(user=member),
        AidRequest.objects.create(helper=member, requester_name="Luca"),
        AidRequest.objects.create(helper=None, requester_user=member, requester_name=name),
    ]  # fmt: skip


def write_in_both_logs(rows, by):
    for row in rows:
        log(row, "wagtail.edit", user=by)
        LogEntry.objects.create(
            user=by,
            content_type=ContentType.objects.get_for_model(row),
            object_id=str(row.pk),
            object_repr=str(row),
            action_flag=CHANGE,
        )


def titles():
    """Every row of every log, except the note of the deletion itself, about the site."""
    return sorted([
        *ModelLogEntry.objects.exclude(action="members.delete").values_list("label", flat=True),
        *PageLogEntry.objects.values_list("label", flat=True),
        *LogEntry.objects.values_list("object_repr", flat=True),
    ])


def with_a_name(names):
    return [title for title in titles() if any(name in title for name in names)]


@pytest.fixture
def staff():
    return ClubUserFactory(username="secretary", first_name="Clara", is_staff=True)


def test_the_list_above_has_every_kind_of_row():
    ours = {
        relation.related_model
        for relation in ClubUser._meta.related_objects
        if relation.on_delete is CASCADE and relation.related_model.__module__.startswith("apps.")
    }

    assert ours <= {type(row) for row in rows_of(former(**ADA))}


@pytest.mark.parametrize("display_name", ["", "RiderAda"])
def test_no_log_names_a_deleted_person(staff, display_name):
    member = former(**ADA, display_name=display_name)
    write_in_both_logs(rows_of(member), by=staff)
    assert len(with_a_name(NAMES)) > 20
    number = len(titles())

    run()

    assert not is_there(member)
    assert with_a_name(NAMES) == []
    # The entries stay, so staff still see who changed what: only the ones of the account go.
    assert len(titles()) == number - 2


def test_no_log_names_them_in_rows_that_staff_had_deleted(staff):
    """The usual end of a bad comment: only the log still knows it."""
    member = former(**ADA)
    rows = [row for row in rows_of(member) if row != member]
    write_in_both_logs(rows, by=staff)
    for row in rows:
        row.delete()
    assert len(with_a_name(NAMES)) > 20

    run()

    assert not is_there(member)
    assert with_a_name(NAMES) == []


def test_the_titles_of_the_others_stay(staff):
    other = ClubUserFactory(**BEA)
    rows = rows_of(other)
    write_in_both_logs(rows, by=staff)
    # Staff had deleted some of these too.
    for row in rows[1:6]:
        row.delete()
    # A person with the same name who is still here.
    namesake = Comment.objects.create(
        user=ClubUserFactory(first_name="Ada", last_name="Ricci"),
        content="Hello",
        content_type=ContentType.objects.get_for_model(ClubUser),
        object_id=other.pk,
    )
    write_in_both_logs([namesake], by=staff)
    # What the person had decided as staff is about somebody else.
    member = former(**ADA)
    decided = MembershipRequest.objects.create(
        user=other, product=ProductFactory(), processed_by=member, status="approved"
    )
    write_in_both_logs([decided], by=staff)
    before = titles()

    run()

    assert not is_there(member)
    assert titles() == before


def test_the_title_of_the_portrait_goes_with_it(staff):
    portrait = ImageFactory(title="Ada Rossi at the lake")
    member = former(**ADA, photo=portrait)
    write_in_both_logs([portrait], by=staff)

    run()

    assert not is_there(member)
    assert with_a_name(NAMES) == []


def test_a_person_without_a_name_empties_no_other_title(staff):
    """Their title is the word "Member", which is in many others."""
    gone = Comment.objects.create(
        user=ClubUserFactory(first_name="", last_name=""),
        content="Hello",
        content_type=ContentType.objects.get_for_model(ClubUser),
        object_id=staff.pk,
    )
    write_in_both_logs([gone], by=staff)
    gone.delete()
    member = former(first_name="", last_name="", username="nameless")
    before = titles()

    run()

    assert not is_there(member)
    assert titles() == before
