"""A newsletter with nothing to read does not leave: not from the panel, not from the worker."""

from datetime import timedelta
from unittest.mock import patch

import pytest
from django.contrib.messages import get_messages
from django.urls import reverse
from django.utils import timezone

from apps.factories import ImageFactory, NewsletterFactory, NewsletterSubscriptionFactory
from apps.website.services_newsletter import send_newsletter, send_scheduled_newsletters

pytestmark = pytest.mark.django_db

EMPTY = ["[]", '[{"type": "text", "value": "<p> </p>"}]', '[{"type": "divider", "value": {}}]']
SAYS = "This newsletter has no text yet"


@pytest.fixture(autouse=True)
def newsletter_on(switch):
    switch(newsletter_enabled=True)
    NewsletterSubscriptionFactory()


@pytest.fixture
def queue():
    with patch("django_q.tasks.async_task") as task:
        yield task


def send(client, letter, how="post"):
    return getattr(client, how)(reverse("newsletter_send", args=[letter.pk]))


@pytest.mark.parametrize("body", EMPTY)
@pytest.mark.parametrize("how", ["get", "post"])
def test_nothing_to_read_is_not_sent(admin_client, queue, body, how):
    letter = NewsletterFactory(body=body)

    answer = send(admin_client, letter, how)

    assert answer.url == reverse("sentnewsletter:edit", args=[letter.pk])
    assert SAYS in str(next(iter(get_messages(answer.wsgi_request))))
    queue.assert_not_called()


def test_a_text_or_a_picture_is_sent(admin_client, queue):
    picture = f'[{{"type": "image", "value": {{"image": {ImageFactory().pk}, "caption": ""}}}}]'
    for letter in (NewsletterFactory(), NewsletterFactory(body=picture)):
        assert send(admin_client, letter, "get").status_code == 200
        send(admin_client, letter)

    assert queue.call_count == 2


def test_one_that_left_can_still_be_read(admin_client):
    letter = NewsletterFactory(body="[]", status="sent", sent_at=timezone.now())

    assert send(admin_client, letter, "get").status_code == 200


# ---------------------------------------------------------------------------
# The states that the worker looks for
# ---------------------------------------------------------------------------

LEAVES = ["scheduled", "sending"]


def schedule(client, letter, *blocks, status="scheduled", page="edit"):
    later = timezone.localtime(timezone.now() + timedelta(days=1))
    data = {
        "subject": "Ride",
        "category": "",
        "status": status,
        "scheduled_at": later.strftime("%Y-%m-%d %H:%M"),
        "body-count": str(len(blocks)),
    }
    for number, (kind, value) in enumerate(blocks):
        data |= {
            f"body-{number}-deleted": "",
            f"body-{number}-order": str(number),
            f"body-{number}-type": kind,
            f"body-{number}-id": "",
            f"body-{number}-value": value,
        }
    answer = client.post(reverse(f"sentnewsletter:{page}", args=[letter.pk]), data)
    letter.refresh_from_db()
    return answer


@pytest.mark.parametrize("status", LEAVES)
@pytest.mark.parametrize("page", ["edit", "copy"])
def test_nothing_to_read_does_not_get_a_state_that_leaves(admin_client, status, page):
    letter = NewsletterFactory(body="[]")

    answer = schedule(admin_client, letter, status=status, page=page)

    assert SAYS in str(answer.context["form"].errors["status"])
    assert list(type(letter).objects.values_list("status", flat=True)) == ["draft"]


@pytest.mark.parametrize("status", LEAVES)
def test_a_text_gets_it(admin_client, status):
    letter = NewsletterFactory(body="[]")

    schedule(admin_client, letter, ("heading", "Sunday ride"), status=status)

    assert letter.status == status


def test_a_draft_can_be_saved_empty(admin_client):
    letter = NewsletterFactory()

    assert schedule(admin_client, letter, status="draft").status_code == 302
    assert letter.status == "draft" and not letter.body


# ---------------------------------------------------------------------------
# The worker
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("body", EMPTY)
@pytest.mark.parametrize("status", LEAVES)
def test_the_worker_puts_one_without_a_text_back_to_draft(mailoutbox, caplog, body, status):
    """One that was waiting before the panel refused them."""
    now = timezone.now()
    letter = NewsletterFactory(body=body, status=status, scheduled_at=now, progress_at=now)

    send_scheduled_newsletters()

    letter.refresh_from_db()
    assert letter.status == "draft"
    assert not mailoutbox and not letter.deliveries.exists()
    assert "not sent: no text and no picture" in caplog.text


def test_the_worker_stops_one_that_lost_its_text_halfway(mailoutbox):
    first, second = NewsletterSubscriptionFactory.create_batch(2)
    letter = NewsletterFactory(body="[]", status="sending", progress_at=timezone.now())
    letter.deliveries.create(subscription=first, status="sent")
    letter.deliveries.create(subscription=second)

    send_newsletter(letter.pk)

    letter.refresh_from_db()
    assert letter.status == "draft" and not mailoutbox
    assert sorted(letter.deliveries.values_list("status", flat=True)) == ["pending", "sent"]
    assert letter.recipient_count == 1  # who has it already


def test_the_worker_sends_one_with_a_text(mailoutbox):
    NewsletterFactory(status="scheduled", scheduled_at=timezone.now())

    send_scheduled_newsletters()

    assert len(mailoutbox) == 1
