"""The staff hear that photos wait, and the authors what was decided, in few messages."""

from datetime import timedelta

import pytest
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone, translation
from wagtail.models import Page

from apps.factories import ClubUserFactory, PhotoUploadFactory, tagged_photo
from apps.notifications.models import NotificationQueue, UnsubscribeToken
from apps.notifications.services import (
    create_notification,
    get_unsubscribe_url,
    pause_notifications,
)
from apps.notifications.tasks import process_notification_queue, send_daily_digest
from apps.website import services_photo_notices
from apps.website.models import GalleryPage
from apps.website.models.uploads import PhotoUpload

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def english(settings):
    settings.MEMBER_EMAIL_LANGUAGE = "en"


@pytest.fixture()
def gallery():
    home = Page.objects.filter(depth=2).first()
    return home.add_child(instance=GalleryPage(title="Gallery", slug="gallery"))


@pytest.fixture()
def send(client, gallery, active_member):
    """A function that sends some photos together, as a member."""

    def post(number, member=active_member):
        client.force_login(member)
        photos = [
            SimpleUploadedFile(f"curve{n}.jpg", tagged_photo(), content_type="image/jpeg")
            for n in range(number)
        ]
        address = gallery.url + gallery.reverse_subpage("upload_photo")
        response = client.post(address, {"photos": photos})
        assert response.context["success"] is True

    return post


@pytest.fixture()
def immediate(active_member):
    """A member who does not want a digest."""
    active_member.digest_frequency = "immediate"
    active_member.save()
    return active_member


@pytest.fixture()
def decide(client, gallery, staff_user):
    """A function that approves or rejects a photo, as the staff."""

    def post(name, upload, moderator=staff_user, **data):
        client.force_login(moderator)
        route = gallery.reverse_subpage(f"{name}_photo", kwargs={"pk": upload.pk})
        return client.post(gallery.url + route, data)

    return post


STAFF_TASKS = {"notification_type": "staff_task"}


def waiting():
    return NotificationQueue.objects.filter(status="pending").order_by("pk")


def later(minutes):
    """The time passes for what is in the queue."""
    for notice in waiting().exclude(scheduled_for=None):
        notice.scheduled_for -= timedelta(minutes=minutes)
        notice.save()


# ── The staff ─────────────────────────────────────────────────────────────


def test_the_staff_get_one_notice_for_the_photos_sent_together(
    send, gallery, staff_user, mailoutbox
):
    send(3)
    process_notification_queue()

    [message] = mailoutbox
    assert message.to == [staff_user.email]
    assert message.subject == "Photos to check"
    assert message.body == (
        "3 photos sent by the members wait for your decision.\n\n"
        f"{gallery.full_url}moderation/"
    )
    [notice] = NotificationQueue.objects.all()
    assert notice.url == gallery.full_url + "moderation/"


def test_a_notice_that_has_not_left_is_replaced(send, staff_user, mailoutbox):
    send(1)
    assert waiting().get().body == "1 photo sent by the members waits for your decision."

    send(2)
    assert waiting().get().body == "3 photos sent by the members wait for your decision."
    process_notification_queue()
    send(1)

    assert waiting().count() == 1, "the first has left: the new photo has its own notice"
    process_notification_queue()
    assert len(mailoutbox) == 2


def test_the_author_and_who_cannot_decide_hear_nothing(send, staff_user, active_member):
    ClubUserFactory(is_staff=True, is_active=False)
    ClubUserFactory(is_staff=True, email="")
    ClubUserFactory()
    active_member.is_staff = True
    active_member.save()

    send(1)

    assert [notice.recipient for notice in waiting()] == [staff_user]


def test_without_staff_the_superusers_get_the_notice_and_can_decide(send, client, gallery):
    """The form for the accounts can make an administrator without the flag for the staff."""
    boss = ClubUserFactory(is_superuser=True, is_staff=False)
    ClubUserFactory(is_superuser=True, is_active=False)

    send(1)

    assert [notice.recipient for notice in waiting()] == [boss]
    client.force_login(boss)
    assert client.get(waiting().get().url).status_code == 200
    upload = PhotoUpload.objects.get()
    assert client.get(f"{gallery.url}uploads/{upload.pk}/preview/").status_code == 200
    client.post(f"{gallery.url}moderation/approve/{upload.pk}/")
    upload.refresh_from_db()
    assert upload.is_approved


def test_who_works_in_the_admin_but_cannot_approve_hears_nothing(send, client, gallery, staff_user):
    editor = ClubUserFactory()
    editor.user_permissions.add(Permission.objects.get(codename="access_admin"))

    send(1)

    assert [notice.recipient for notice in waiting()] == [staff_user]
    client.force_login(editor)
    assert client.get(waiting().get().url).status_code == 403


@pytest.fixture()
def colleague(active_member):
    """Someone of the staff who also sends photos."""
    user = ClubUserFactory(is_staff=True, membership_expiry=active_member.membership_expiry)
    user.products.set(active_member.products.all())
    return user


def test_who_sends_photos_keeps_the_notice_about_those_of_the_others(
    send, staff_user, colleague, mailoutbox
):
    send(1)
    send(2, colleague)
    process_notification_queue()

    assert {message.to[0]: message.body.splitlines()[0] for message in mailoutbox} == {
        colleague.email: "1 photo sent by the members waits for your decision.",
        staff_user.email: "3 photos sent by the members wait for your decision.",
    }


def test_the_notice_says_how_many_photos_wait_when_it_leaves(
    send, decide, staff_user, colleague, mailoutbox
):
    send(1, colleague)
    send(3)
    mine, first, second, third = PhotoUpload.objects.order_by("pk")
    decide("approve", first)
    decide("reject", second)

    bodies = {notice.recipient: notice.body for notice in waiting().filter(**STAFF_TASKS)}
    assert bodies == {
        staff_user: "2 photos sent by the members wait for your decision.",
        colleague: "1 photo sent by the members waits for your decision.",
    }
    decide("approve", third)
    process_notification_queue()
    assert [message.to for message in mailoutbox] == [[staff_user.email]], "the other has none left"


def test_no_notice_leaves_when_all_the_photos_are_decided(send, decide, staff_user, mailoutbox):
    send(1)
    decide("approve", PhotoUpload.objects.get())
    process_notification_queue()

    assert not mailoutbox


def test_two_notices_to_the_same_person_become_one(send, decide, staff_user):
    """Two members who send photos in the same moment leave two."""
    send(2)
    twin = waiting().get()
    twin.pk = None
    twin.save()

    decide("approve", PhotoUpload.objects.first())

    notice = waiting().get(**STAFF_TASKS)
    assert notice.body == "1 photo sent by the members waits for your decision."


def test_a_decision_writes_no_new_notice_to_the_staff(send, decide, staff_user, mailoutbox):
    send(2)
    process_notification_queue()
    decide("approve", PhotoUpload.objects.first())

    assert not waiting().filter(**STAFF_TASKS).exists()


def test_a_cover_is_not_one_of_the_photos(send, staff_user, gallery):
    PhotoUploadFactory(page=gallery)
    send(1)

    assert waiting().get().body == "1 photo sent by the members waits for your decision."


def test_the_notice_of_the_staff_has_no_names(send, staff_user, active_member):
    send(1)

    notice = waiting().get()
    for name in (active_member.first_name, active_member.last_name, active_member.email):
        assert name not in notice.title + notice.body


def test_another_task_of_the_staff_stays_in_the_queue(send, staff_user):
    NotificationQueue.objects.create(
        notification_type="staff_task", recipient=staff_user, channel="email", title="A", body="B"
    )

    send(1)

    assert waiting().count() == 2


# ── The authors ───────────────────────────────────────────────────────────


def test_the_author_gets_all_the_decisions_in_one_message(
    decide, gallery, immediate, mailoutbox
):
    first, second, third, fourth = (
        PhotoUploadFactory(uploaded_by=immediate, title=title)
        for title in ("Curve", "Lake", "Lunch", "Road")
    )
    decide("approve", first)
    decide("reject", second, reason="It is out of focus")
    decide("reject", third)
    decide("approve", fourth)

    process_notification_queue()
    assert not mailoutbox, "it waits for the other decisions"
    later(31)
    process_notification_queue()

    [message] = mailoutbox
    assert message.to == [immediate.email]
    assert message.subject == "The staff have checked your photos"
    assert message.body.splitlines() == [
        "Not approved: Lunch.",
        "Not approved: Lake. Reason: It is out of focus",
        "Approved: Curve.",
        "Approved: Road.",
        "",
        f"{gallery.full_url}my-uploads/",
    ]
    notice = NotificationQueue.objects.get()
    assert (notice.notification_type, notice.url) == (
        "photo_approved",
        gallery.full_url + "my-uploads/",
    )


def test_a_notice_about_to_leave_is_not_changed(decide, immediate):
    """The job that sends it may have read it already."""
    decide("approve", PhotoUploadFactory(uploaded_by=immediate, title="Curve"))
    later(29.5)

    decide("approve", PhotoUploadFactory(uploaded_by=immediate, title="Lake"))

    assert [notice.body for notice in waiting()] == ["Approved: Curve.", "Approved: Lake."]


def test_each_author_hears_of_their_own_photos(decide):
    uploads = [PhotoUploadFactory(title=title) for title in ("Curve", "Lake")]
    for upload in uploads:
        decide("approve", upload)

    assert [(notice.recipient, notice.body) for notice in waiting()] == [
        (uploads[0].uploaded_by, "Approved: Curve."),
        (uploads[1].uploaded_by, "Approved: Lake."),
    ]


def test_the_message_is_in_the_language_of_the_author(
    decide, active_member, settings, monkeypatch
):
    settings.MEMBER_EMAIL_LANGUAGE = "de"
    seen = []

    def decision(upload, reason):
        seen.append(translation.get_language())
        return "x"

    monkeypatch.setattr(services_photo_notices, "_decision", decision)
    decide("approve", PhotoUploadFactory(uploaded_by=active_member))

    assert seen == ["de"]


def test_who_has_a_digest_finds_the_decisions_there(decide, active_member, mailoutbox):
    assert active_member.digest_frequency == "daily", "as every new account"
    for title in ("Curve", "Lake"):
        decide("approve", PhotoUploadFactory(uploaded_by=active_member, title=title))

    later(31)
    process_notification_queue()
    assert not mailoutbox
    send_daily_digest()

    [message] = mailoutbox
    html = message.alternatives[0].content
    assert "Approved: Curve. Approved: Lake." in html


def _already_sent(person, notification_type):
    for _ in range(5):
        NotificationQueue.objects.create(
            notification_type=notification_type,
            recipient=person,
            channel="email",
            status="sent",
            sent_at=timezone.now(),
            title="Sent",
            body="Before",
        )


def test_the_answer_arrives_after_many_other_messages(decide, immediate, mailoutbox):
    _already_sent(immediate, "news_published")
    photo = PhotoUploadFactory(uploaded_by=immediate, title="Lake")
    decide("reject", photo, reason="It is out of focus")

    later(31)
    process_notification_queue()

    [message] = mailoutbox
    assert message.body.splitlines()[0] == "Not approved: Lake. Reason: It is out of focus"


def test_the_answers_take_no_place_of_the_news(immediate, mailoutbox):
    _already_sent(immediate, "photo_approved")
    create_notification("news_published", "A ride", "On Sunday", recipients=[immediate])

    process_notification_queue()

    assert [message.subject for message in mailoutbox] == ["A ride"]


def test_no_message_about_ones_own_decision_or_to_a_closed_account(decide, staff_user):
    decide("approve", PhotoUploadFactory(uploaded_by=staff_user))
    decide("approve", PhotoUploadFactory(uploaded_by=ClubUserFactory(is_active=False)))

    assert not waiting().exists()


def test_the_author_can_stop_these_messages_and_keep_the_news(client, decide, active_member):
    client.post(get_unsubscribe_url(active_member, "photo_approved"))

    decide("approve", PhotoUploadFactory(uploaded_by=active_member))

    assert not waiting().exists()
    active_member.refresh_from_db()
    assert active_member.news_updates
    assert UnsubscribeToken.objects.exclude(unsubscribed_at=None).count() == 1


# ── Silence, and problems ─────────────────────────────────────────────────


def test_nobody_hears_while_the_notifications_are_paused(send, decide, staff_user, active_member):
    with pause_notifications():
        send(1)
        decide("approve", PhotoUpload.objects.get())
    assert not NotificationQueue.objects.exists()


def test_a_problem_with_the_messages_does_not_stop_the_work(
    send, decide, staff_user, active_member, monkeypatch
):
    def broken(**kwargs):
        raise RuntimeError("no queue")

    monkeypatch.setattr(services_photo_notices, "create_notification", broken)

    send(2)
    first, second = PhotoUpload.objects.order_by("pk")
    decide("approve", first)
    decide("reject", second, reason="Too dark")

    first.refresh_from_db()
    second.refresh_from_db()
    assert first.is_approved and second.rejection_reason == "Too dark"


def test_a_photo_that_could_not_be_approved_tells_nothing(decide, active_member):
    upload = PhotoUploadFactory(uploaded_by=active_member)
    upload.file.storage.delete(upload.file.name)

    decide("approve", upload)

    assert not waiting().exists()
