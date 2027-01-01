"""A newsletter with nothing to read is neither sent nor scheduled from the panel."""

from datetime import timedelta
from unittest.mock import patch

import pytest
from django.contrib.messages import get_messages
from django.urls import reverse
from django.utils import timezone

from apps.factories import ImageFactory, NewsletterFactory, NewsletterSubscriptionFactory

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
# Scheduled
# ---------------------------------------------------------------------------


def schedule(client, letter, *blocks, status="scheduled"):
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
    answer = client.post(reverse("sentnewsletter:edit", args=[letter.pk]), data)
    letter.refresh_from_db()
    return answer


def test_nothing_to_read_is_not_scheduled(admin_client):
    letter = NewsletterFactory(body="[]")

    answer = schedule(admin_client, letter)

    assert SAYS in str(answer.context["form"].errors["status"])
    assert letter.status == "draft"


def test_a_text_is_scheduled(admin_client):
    letter = NewsletterFactory(body="[]")

    schedule(admin_client, letter, ("heading", "Sunday ride"))

    assert letter.status == "scheduled"


def test_a_draft_can_be_saved_empty(admin_client):
    letter = NewsletterFactory()

    assert schedule(admin_client, letter, status="draft").status_code == 302
    assert letter.status == "draft" and not letter.body
