"""
The page of an event takes its registrations with it. Nobody could decide about their money any
more or write down a refund, so the admin keeps the page while the club has some.
"""

import pytest
from django.urls import reverse
from wagtail.models import Page

from apps.events.models import EventRegistration, MoneyMovement
from apps.events.payment import record_payment
from apps.factories import ClubUserFactory, EventPageFactory, EventRegistrationFactory, translate

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def boss(client):
    user = ClubUserFactory(is_superuser=True, is_staff=True)
    client.force_login(user)
    return user


@pytest.fixture()
def events(events_area_page):
    return events_area_page


@pytest.fixture()
def event(events):
    return EventPageFactory(title="Winter <b>ride</b>", parent=events)


def address(*pages):
    if len(pages) == 1:
        return reverse("wagtailadmin_pages:delete", args=[pages[0].pk])
    query = "&".join(f"id={page.pk}" for page in pages)
    return reverse("wagtail_bulk_action", args=["wagtailcore", "page", "delete"]) + f"?{query}"


def bulk(*pages):
    """Only one page too, as who ticks its box in the list."""
    return address(*pages) if len(pages) > 1 else address(*pages, *pages)


def exists(page):
    return Page.objects.filter(pk=page.pk).exists()


@pytest.mark.parametrize(
    "send",
    [
        lambda client, event: client.get(address(event), follow=True),
        lambda client, event: client.post(address(event), follow=True),
        lambda client, event: client.post(address(event.get_parent()), follow=True),
        lambda client, event: client.post(bulk(event), follow=True),
        lambda client, event: client.post(bulk(event.get_parent()), follow=True),
    ],
    ids=["question", "page", "page above", "list", "page above in the list"],
)
def test_an_event_with_money_stays(client, event, send):
    registration = EventRegistrationFactory(event=event, payment_amount=50, payment_status="paid")

    answer = send(client, event)

    assert [status for _url, status in answer.redirect_chain] == [302]
    assert "cannot be deleted: the club has received money for its registrations" in answer.text
    assert "Winter &lt;b&gt;ride&lt;/b&gt;" in answer.text
    assert exists(event)
    assert EventRegistration.objects.filter(pk=registration.pk).exists()


def test_the_answer_goes_back_where_staff_were(client, event, events):
    EventRegistrationFactory(event=event, payment_amount=50, payment_status="paid")
    here = reverse("wagtailadmin_explore_root")

    for question, back in [
        (address(event), reverse("wagtailadmin_explore", args=[events.pk])),
        (bulk(event), reverse("wagtailadmin_explore", args=[events.pk])),
        (f"{address(event)}?next={here}", here),
        (f"{bulk(event)}&next={here}", here),
        (f"{address(event)}?next=https://example.org/", reverse("wagtailadmin_explore", args=[events.pk])),
    ]:
        assert client.post(question).url == back


def test_one_event_with_money_stops_the_whole_list(client, event, events):
    other, third = (EventPageFactory(title=title, parent=events) for title in ("Lake", "Sea"))
    for page in (event, third):
        EventRegistrationFactory(event=page, payment_amount=50, payment_status="paid")

    answer = client.post(address(event, other, third), follow=True)

    assert "These events cannot be deleted" in answer.text
    assert "Winter &lt;b&gt;ride&lt;/b&gt;, Sea." in answer.text
    assert exists(event) and exists(other) and exists(third)


def give_back(event):
    registration = EventRegistrationFactory(event=event, payment_amount=50, payment_status="paid")
    registration.payment_status = "refunded"
    registration.save()
    record = MoneyMovement.objects.get(registration=registration)
    record.pk, record.kind, record.amount = None, "refunded", -50
    record.save()


def try_the_site(event):
    registration = EventRegistrationFactory(event=event, payment_amount=50)
    record_payment("stripe", "cs_1", "pi_1", registration_pk=registration.pk, amount=50, is_test=True)


@pytest.mark.parametrize(
    "happens",
    [
        lambda event: None,
        lambda event: EventRegistrationFactory(event=event, payment_amount=50),
        lambda event: EventRegistrationFactory(event=event, payment_status="paid", payment_amount=0),
        give_back,
        try_the_site,
    ],
    ids=["nobody", "not paid", "free", "refunded", "a test"],
)
@pytest.mark.parametrize("way", [address, bulk])
def test_an_event_without_money_can_go(client, event, happens, way):
    happens(event)
    rows = MoneyMovement.objects.count()

    assert client.post(way(event)).status_code == 302

    assert not exists(event)
    assert MoneyMovement.objects.count() == rows


def test_a_language_can_go_while_another_one_is_there(client, event):
    """The registrations move to the other page: nothing is lost."""
    registration = EventRegistrationFactory(event=event, payment_amount=50, payment_status="paid")
    italian = translate(event, "it")

    client.post(address(event))

    assert not exists(event)
    assert EventRegistration.objects.get(pk=registration.pk).event.pk == italian.pk

    client.post(address(italian))

    assert exists(italian)


def test_all_the_languages_together_stay(client, event):
    EventRegistrationFactory(event=event, payment_amount=50, payment_status="paid")
    italian = translate(event, "it")

    answer = client.post(address(event, italian), follow=True)

    assert "cannot be deleted" in answer.text
    assert exists(event) and exists(italian)


def test_other_pages_and_other_actions_are_as_before(client, event, events):
    EventRegistrationFactory(event=event, payment_amount=50, payment_status="paid")
    other = EventPageFactory(title="Lake", parent=events)

    client.post(address(other))
    client.post(bulk(event).replace("/delete/", "/unpublish/"))

    assert not exists(other)
    assert not Page.objects.get(pk=event.pk).live
