"""A newsletter reaches every subscriber once, also when a run is interrupted."""

from collections import Counter
from datetime import timedelta
from importlib import import_module
from itertools import chain, repeat
from unittest.mock import patch

import pytest
from django.apps import apps
from django.core.mail.backends.locmem import EmailBackend
from django.urls import reverse
from django.utils import timezone
from django_q.models import OrmQ
from wagtail.models import Locale, Page, PageViewRestriction

from apps.factories import (
    ClubUserFactory,
    NewsletterFactory,
    NewsletterSubscriptionFactory,
)
from apps.notifications.models import NotificationQueue
from apps.website.models import (
    NewsAnnouncement,
    NewsIndexPage,
    NewsPage,
    SentNewsletter,
)
from apps.website.services_newsletter import (
    send_newsletter,
    send_scheduled_newsletters,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]


@pytest.fixture
def subscribers():
    return NewsletterSubscriptionFactory.create_batch(5)


def _addresses(mailoutbox):
    return Counter(address for email in mailoutbox for address in email.to)


def _once(subscriptions):
    return Counter(subscription.email for subscription in subscriptions)


def _outcomes(newsletter):
    return dict(newsletter.deliveries.values_list("subscription__email", "status"))


class Killed(BaseException):
    """What the end of the worker looks like: no ``except Exception`` runs."""


def _backend_that_stops_after(count, error):
    """A mail server that delivers ``count`` emails and raises with the next one."""
    send = EmailBackend.send_messages
    calls = iter(range(1000))

    def send_messages(self, messages):
        sent = send(self, messages)
        if next(calls) == count:
            raise error
        return sent

    return patch.object(EmailBackend, "send_messages", send_messages)


def test_every_active_subscriber_gets_one_email(subscribers, mailoutbox):
    NewsletterSubscriptionFactory(is_active=False)
    newsletter = NewsletterFactory()

    send_newsletter(newsletter.pk)
    send_newsletter(newsletter.pk)

    newsletter.refresh_from_db()
    assert _addresses(mailoutbox) == _once(subscribers)
    assert newsletter.status == "sent"
    assert newsletter.sent_at
    assert newsletter.recipient_count == 5
    assert set(_outcomes(newsletter).values()) == {"sent"}


def test_an_interrupted_run_does_not_write_twice(subscribers, mailoutbox):
    newsletter = NewsletterFactory()

    # The third email leaves, but the worker stops before it can note it.
    with _backend_that_stops_after(2, Killed()), pytest.raises(Killed):
        send_newsletter(newsletter.pk)
    newsletter.refresh_from_db()
    assert newsletter.status == "sending"
    assert len(mailoutbox) == 3

    send_scheduled_newsletters()

    newsletter.refresh_from_db()
    assert newsletter.status == "sent"
    assert _addresses(mailoutbox) == _once(subscribers)
    assert Counter(_outcomes(newsletter).values()) == {"sent": 4, "sending": 1}
    assert newsletter.recipient_count == 4


def test_a_run_stops_in_time_and_the_periodic_job_goes_on(
    subscribers, settings, mailoutbox
):
    newsletter = NewsletterFactory()
    late = settings.Q_CLUSTER["timeout"] - 1

    with patch(
        "apps.website.services_newsletter.monotonic", side_effect=[0, 0, 0, late]
    ):
        send_newsletter(newsletter.pk)
    newsletter.refresh_from_db()
    assert newsletter.status == "sending"
    assert len(mailoutbox) == 2

    send_scheduled_newsletters()

    newsletter.refresh_from_db()
    assert newsletter.status == "sent"
    assert newsletter.recipient_count == 5
    assert _addresses(mailoutbox) == _once(subscribers)


def test_several_newsletters_share_the_time_of_one_run(
    subscribers, settings, mailoutbox
):
    first, second = NewsletterFactory.create_batch(2, status="sending")
    late = settings.Q_CLUSTER["timeout"] - 1
    clock = chain([0, 0, 0, 0], repeat(late))

    with patch("apps.website.services_newsletter.monotonic", side_effect=clock):
        send_scheduled_newsletters()

    assert Counter(_outcomes(first).values()) == {"sent": 2, "pending": 3}
    assert not second.deliveries.exists()

    send_scheduled_newsletters()

    assert _addresses(mailoutbox) == _once(subscribers) + _once(subscribers)


def test_a_refused_address_has_its_outcome_and_the_others_get_the_email(
    subscribers, mailoutbox
):
    newsletter = NewsletterFactory()

    with _backend_that_stops_after(1, OSError("refused")):
        send_newsletter(newsletter.pk)
    send_newsletter(newsletter.pk)

    newsletter.refresh_from_db()
    assert Counter(_outcomes(newsletter).values()) == {"sent": 4, "failed": 1}
    assert newsletter.recipient_count == 4
    assert _addresses(mailoutbox) == _once(subscribers)


def test_without_mail_server_the_addresses_keep_waiting(subscribers, mailoutbox):
    newsletter = NewsletterFactory()

    with patch.object(EmailBackend, "open", side_effect=ConnectionRefusedError):
        send_newsletter(newsletter.pk)
    newsletter.refresh_from_db()
    assert newsletter.status == "sending"
    assert set(_outcomes(newsletter).values()) == {"pending"}

    send_scheduled_newsletters()

    assert _addresses(mailoutbox) == _once(subscribers)


def test_who_unsubscribes_during_the_sending_gets_nothing(subscribers, mailoutbox):
    newsletter = NewsletterFactory()
    with patch.object(EmailBackend, "open", side_effect=ConnectionRefusedError):
        send_newsletter(newsletter.pk)
    gone = subscribers[0]
    gone.is_active = False
    gone.save()

    send_newsletter(newsletter.pk)

    assert _addresses(mailoutbox) == _once(subscribers[1:])
    assert _outcomes(newsletter)[gone.email] == "skipped"


def test_sending_again_reaches_only_new_subscribers(subscribers, mailoutbox):
    newsletter = NewsletterFactory()
    send_newsletter(newsletter.pk)
    SentNewsletter.objects.filter(pk=newsletter.pk).update(status="draft")
    new = NewsletterSubscriptionFactory()

    send_newsletter(newsletter.pk)

    newsletter.refresh_from_db()
    assert _addresses(mailoutbox) == _once([*subscribers, new])
    assert newsletter.recipient_count == 6


def test_a_newsletter_that_cannot_be_sent_does_not_stop_the_others(
    subscribers, mailoutbox
):
    past = timezone.now() - timedelta(hours=1)
    broken = NewsletterFactory(status="scheduled", scheduled_at=past)
    good = NewsletterFactory(status="scheduled", scheduled_at=past)
    render = "apps.website.render_email.render_newsletter_body_html"

    def fail_for_broken(newsletter, **kwargs):
        if newsletter.pk == broken.pk:
            raise ValueError("bad block")
        return "<p>Hello</p>"

    with patch(render, side_effect=fail_for_broken):
        send_scheduled_newsletters()

    good.refresh_from_db()
    assert good.status == "sent"
    assert _addresses(mailoutbox) == _once(subscribers)


def test_the_admin_does_not_queue_a_newsletter_that_is_being_sent(client):
    client.force_login(ClubUserFactory(is_staff=True, is_superuser=True))
    newsletter = NewsletterFactory(status="sending")

    listing = client.get(reverse("sentnewsletter:index")).content.decode()
    send_url = reverse("newsletter_send", args=[newsletter.pk])
    assert send_url not in listing
    for response in (client.get(send_url), client.post(send_url)):
        assert response.status_code == 302

    assert not OrmQ.objects.exists()


# ---------------------------------------------------------------------------
# Age limit, for example after a stop of the worker
# ---------------------------------------------------------------------------


def _ago(hours):
    return timezone.now() - timedelta(hours=hours)


def _newsletter(created=0, **fields):
    newsletter = NewsletterFactory(**fields)
    # auto_now_add ignores a value given to create()
    SentNewsletter.objects.filter(pk=newsletter.pk).update(created_at=_ago(created))
    return newsletter


def _status(newsletter):
    newsletter.refresh_from_db()
    return newsletter.status


def _run_the_queue():
    for job in OrmQ.objects.all():
        send_newsletter(*job.task["args"], **job.task["kwargs"])
        job.delete()


def test_an_old_request_is_closed_without_sending(subscribers, mailoutbox, caplog):
    # A job of an earlier version does not say when it was queued.
    from_news = _newsletter(created=49)
    from_staff = _newsletter(created=24 * 30)

    send_newsletter(from_news.pk)
    send_newsletter(from_staff.pk, requested_at=_ago(49))

    assert mailoutbox == []
    for newsletter in (from_news, from_staff):
        assert _status(newsletter) == "expired"
        assert not newsletter.deliveries.exists()
        assert f"Newsletter {newsletter.pk} stopped" in caplog.text


def test_an_old_date_is_closed_without_sending(subscribers, mailoutbox):
    late = _newsletter(24 * 90, status="scheduled", scheduled_at=_ago(49))
    due = _newsletter(24 * 90, status="scheduled", scheduled_at=_ago(47))

    send_scheduled_newsletters()

    assert (_status(late), _status(due)) == ("expired", "sent")
    assert _addresses(mailoutbox) == _once(subscribers)


def test_the_club_chooses_the_limit(subscribers, settings, mailoutbox):
    settings.NOTIFICATION_MAX_AGE_HOURS = 6
    newsletter = _newsletter(created=7)

    send_newsletter(newsletter.pk)

    assert _status(newsletter) == "expired"
    assert mailoutbox == []


def test_staff_can_send_an_old_draft_and_a_stopped_newsletter(
    client, subscribers, mailoutbox
):
    client.force_login(ClubUserFactory(is_staff=True, is_superuser=True))
    newsletters = [_newsletter(24 * 30), _newsletter(24 * 30, status="expired")]
    listing = client.get(reverse("sentnewsletter:index")).content.decode()
    assert "Stopped, too old" in listing

    for newsletter in newsletters:
        url = reverse("newsletter_send", args=[newsletter.pk])
        assert url in listing
        client.post(url)
    _run_the_queue()

    assert [_status(newsletter) for newsletter in newsletters] == ["sent", "sent"]
    assert len(mailoutbox) == 2 * len(subscribers)


def test_an_old_job_leaves_alone_a_newsletter_with_a_new_date(subscribers, mailoutbox):
    newsletter = _newsletter(
        24 * 30, status="scheduled", scheduled_at=timezone.now() + timedelta(days=7)
    )

    send_newsletter(newsletter.pk, requested_at=_ago(49))

    assert _status(newsletter) == "scheduled"
    assert mailoutbox == []


def _send_two(newsletter):
    """Interrupted after two addresses: the mail server does not answer any more."""
    open_connection = EmailBackend.open
    answers = chain([None, None], repeat(ConnectionRefusedError()))

    def open_or_fail(self):
        error = next(answers)
        if error:
            raise error
        return open_connection(self)

    with patch.object(EmailBackend, "open", open_or_fail):
        send_newsletter(newsletter.pk, requested_at=timezone.now())


def _later(hours):
    return patch("django.utils.timezone.now", return_value=_ago(-hours))


def test_a_short_interruption_does_not_stop_a_newsletter(subscribers, mailoutbox):
    newsletter = _newsletter()
    _send_two(newsletter)
    assert len(mailoutbox) == 2

    with _later(47):
        send_scheduled_newsletters()

    assert _status(newsletter) == "sent"
    assert _addresses(mailoutbox) == _once(subscribers)


def test_a_long_interruption_stops_a_newsletter(subscribers, mailoutbox):
    newsletter = _newsletter()
    _send_two(newsletter)

    with _later(49):
        send_scheduled_newsletters()
        send_scheduled_newsletters()

    assert _status(newsletter) == "expired"
    assert newsletter.recipient_count == len(mailoutbox) == 2

    # Staff decide to go on: only those who are left get it.
    with _later(50):
        send_newsletter(newsletter.pk, requested_at=timezone.now())

    assert _status(newsletter) == "sent"
    assert newsletter.recipient_count == len(subscribers)
    assert _addresses(mailoutbox) == _once(subscribers)


def test_a_mail_server_that_never_answered_stops_the_newsletter(subscribers, mailoutbox):
    newsletter = _newsletter()
    with patch.object(EmailBackend, "open", side_effect=ConnectionRefusedError):
        send_newsletter(newsletter.pk)
        with _later(30):
            send_scheduled_newsletters()
    assert _status(newsletter) == "sending"

    with _later(49):
        send_scheduled_newsletters()

    assert _status(newsletter) == "expired"
    assert mailoutbox == []


def test_a_long_list_can_take_longer_than_the_limit(subscribers, settings, mailoutbox):
    """The age counts from the last address, not from the start."""
    newsletter = _newsletter()
    limit = settings.Q_CLUSTER["timeout"] / 2
    clock = "apps.website.services_newsletter.monotonic"

    for hours in (0, 40, 80, 120, 160, 200):
        with _later(hours), patch(clock, side_effect=[0, 0, limit]):
            send_newsletter(newsletter.pk)

    assert _addresses(mailoutbox) == _once(subscribers)


# ---------------------------------------------------------------------------
# News pages: notification of the members and, if the editor asks, newsletter
# ---------------------------------------------------------------------------


@pytest.fixture
def news_index():
    root = Page.objects.get(depth=1).get_children().first()
    return root.add_child(instance=NewsIndexPage(title="News", slug="news-sending"))


def _news(news_index, **fields):
    """A published news page, with the box of the newsletter ticked."""
    page = news_index.add_child(
        instance=NewsPage(
            **{
                "title": "Winter ride",
                "slug": "winter-ride",
                "display_date": timezone.localdate(),
                "live": False,
                "send_newsletter": True,
            }
            | fields
        )
    )
    page.save_revision().publish()
    page.refresh_from_db()
    return page


def _titles(member):
    return [title for title in member.notifications.values_list("title", flat=True)]


def test_a_news_page_sends_no_newsletter_unless_the_editor_asks(news_index):
    member = ClubUserFactory()

    page = _news(news_index, send_newsletter=NewsPage().send_newsletter)

    assert page.live
    assert not SentNewsletter.objects.exists()
    assert not OrmQ.objects.exists()
    # Each member chose this in the notification settings.
    assert set(_titles(member)) == {"Winter ride"}


def test_the_editor_finds_the_box_on_the_news_page(news_index):
    form = NewsPage.get_edit_handler().get_form_class()(instance=NewsPage())

    assert form["send_newsletter"].value() is False


def test_the_box_can_be_ticked_after_the_publication(news_index, subscribers, mailoutbox):
    member = ClubUserFactory(email_notifications=True)
    page = _news(news_index, send_newsletter=False)
    notifications = _titles(member)

    page.send_newsletter = True
    page.save_revision().publish()
    page.save_revision().publish()
    _run_the_queue()

    assert _addresses(mailoutbox) == _once(subscribers)
    assert SentNewsletter.objects.count() == 1
    assert _titles(member) == notifications != []


def test_a_scheduled_news_page_is_announced_only_when_it_is_online(news_index):
    ClubUserFactory()
    start = timezone.now() + timedelta(days=3)
    page = _news(news_index, go_live_at=start)

    assert not page.live
    assert not SentNewsletter.objects.exists()
    assert not NotificationQueue.objects.exists()

    with patch("django.utils.timezone.now", return_value=start + timedelta(minutes=5)):
        page.scheduled_revision.publish()

    page.refresh_from_db()
    assert page.live
    assert SentNewsletter.objects.get().subject == "Winter ride"
    assert NotificationQueue.objects.exists()


def test_a_news_page_scheduled_before_the_update_sends_no_newsletter(news_index):
    """Its revision does not have the box: nobody could tick it."""
    start = timezone.now() + timedelta(days=3)
    page = _news(news_index, go_live_at=start)
    revision = page.scheduled_revision
    del revision.content["send_newsletter"]
    revision.save()

    with patch("django.utils.timezone.now", return_value=start + timedelta(minutes=5)):
        revision.publish()

    page.refresh_from_db()
    assert page.live
    assert not SentNewsletter.objects.exists()


def test_a_news_page_online_too_late_is_not_announced(news_index, settings):
    """The first run of publish_scheduled also finds dates of months ago."""
    ClubUserFactory()
    late = timedelta(hours=settings.NOTIFICATION_MAX_AGE_HOURS + 1)
    page = _news(news_index, go_live_at=timezone.now() - late)

    assert page.live
    assert not SentNewsletter.objects.exists()
    assert not NotificationQueue.objects.exists()


def test_a_private_news_page_is_not_announced(news_index):
    ClubUserFactory()
    PageViewRestriction.objects.create(
        page=news_index, restriction_type=PageViewRestriction.LOGIN
    )

    page = _news(news_index)

    assert page.live
    assert not SentNewsletter.objects.exists()
    assert not NotificationQueue.objects.exists()


@pytest.mark.parametrize("hours, status", [(47, "sent"), (49, "expired")])
def test_the_newsletter_of_a_news_page_can_wait_two_days(
    news_index, subscribers, mailoutbox, hours, status
):
    _news(news_index)

    with _later(hours):
        _run_the_queue()

    assert SentNewsletter.objects.get().status == status
    assert len(mailoutbox) == (len(subscribers) if status == "sent" else 0)


def _publish_with_title(page, title):
    page.title = title
    page.save_revision().publish()


@pytest.mark.parametrize("send_newsletter", [True, False])
def test_an_announced_news_page_is_never_announced_again(news_index, send_newsletter):
    member = ClubUserFactory()
    page = _news(news_index, send_newsletter=send_newsletter)
    notifications = _titles(member)

    page.save_revision().publish()
    _publish_with_title(page, "Winter ride, new date")
    page.unpublish()
    _publish_with_title(page, "Winter ride, last places")

    subjects = SentNewsletter.objects.values_list("subject", flat=True)
    assert list(subjects) == (["Winter ride"] if send_newsletter else [])
    assert OrmQ.objects.count() == len(subjects)
    assert _titles(member) == notifications != []


def test_a_translation_is_the_same_news(news_index):
    member = ClubUserFactory()
    page = _news(news_index)
    italian = Locale.objects.get_or_create(language_code="it")[0]
    news_index.copy_for_translation(italian, copy_parents=True)
    translation = page.copy_for_translation(italian)

    translation.send_newsletter = True
    _publish_with_title(translation, "Giro d'inverno")

    translation.refresh_from_db()
    assert translation.live
    assert SentNewsletter.objects.get().subject == "Winter ride"
    assert set(_titles(member)) == {"Winter ride"}


def test_a_copy_is_another_news_with_the_box_off(news_index):
    member = ClubUserFactory()
    page = _news(news_index)
    copy = page.copy(update_attrs={"slug": "summer-ride"}, keep_live=False)
    draft = copy.get_latest_revision_as_object()
    assert not copy.send_newsletter and not draft.send_newsletter

    draft.send_newsletter = True
    _publish_with_title(draft, "Summer ride")

    assert set(SentNewsletter.objects.values_list("subject", flat=True)) == {
        "Winter ride",
        "Summer ride",
    }
    assert set(_titles(member)) == {"Winter ride", "Summer ride"}


def test_a_copy_that_goes_online_at_once_is_not_announced(news_index):
    """Copying a whole section must not write to the members for every page."""
    member = ClubUserFactory()
    page = _news(news_index)
    notifications = _titles(member)

    copy = page.copy(update_attrs={"slug": "winter-ride-2"}, keep_live=True)

    assert copy.live
    assert SentNewsletter.objects.count() == 1
    assert _titles(member) == notifications


def test_an_alias_is_not_announced(news_index):
    member = ClubUserFactory()
    page = _news(news_index)
    notifications = _titles(member)
    alias = page.create_alias(update_slug="winter-ride-alias")

    page.save_revision().publish()

    alias.refresh_from_db()
    assert alias.live
    assert alias.translation_key != page.translation_key
    assert SentNewsletter.objects.count() == 1
    assert _titles(member) == notifications


def test_the_title_of_an_old_newsletter_can_be_used_again(news_index):
    """The yearly meeting has the same title every year."""
    member = ClubUserFactory()
    NewsletterFactory(subject="Winter ride", status="sent")
    _news(news_index, display_date=timezone.localdate() - timedelta(days=365))

    page = _news(news_index, slug="winter-ride-2")

    newsletters = SentNewsletter.objects.filter(subject="Winter ride")
    assert newsletters.count() == 3
    assert newsletters.filter(news_key=page.translation_key).count() == 1
    assert member.notifications.filter(object_id=str(page.pk)).exists()


def test_newsletters_sent_before_the_update_are_recognised(news_index):
    page = _news(news_index)
    SentNewsletter.objects.update(news_key=None)
    other = NewsletterFactory(subject="Written by hand")
    migration = import_module("apps.website.migrations.0037_sentnewsletter_news_key")

    migration.link_newsletters_to_news(apps, None)
    _publish_with_title(page, "Winter ride, new date")

    other.refresh_from_db()
    assert other.news_key is None
    assert SentNewsletter.objects.count() == 2


def test_news_online_before_the_update_are_not_announced(news_index):
    member = ClubUserFactory()
    page = _news(news_index)
    draft = _news(
        news_index,
        title="Spring ride",
        slug="spring-ride",
        go_live_at=timezone.now() + timedelta(days=3),
    )
    NewsAnnouncement.objects.all().delete()
    NotificationQueue.objects.all().delete()
    migration = import_module("apps.website.migrations.0040_news_box_and_contact_messages")

    migration.remember_the_news_online(apps, None)
    page.save_revision().publish()
    draft.go_live_at = None
    draft.save_revision().publish()

    assert set(_titles(member)) == {"Spring ride"}
