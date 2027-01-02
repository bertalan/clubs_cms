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


def both_questions(client, *pages):
    """What staff read before they delete these pages, one by one or in a list."""
    ways = [bulk(*pages)] if len(pages) > 1 else [address(*pages), bulk(*pages)]
    answers = [client.get(way) for way in ways]
    assert [answer.status_code for answer in answers] == [200] * len(ways)
    return [answer.text for answer in answers]


WARNING = "This also deletes"


def test_the_question_counts_the_registrations_that_go(client, event):
    EventRegistrationFactory(event=event, user=ClubUserFactory(first_name="Ada", last_name="Lovelace"))
    give_back(event)

    for text in both_questions(client, event):
        assert "This also deletes 2 registrations. You cannot get them back." in text
        assert "1 registration had a payment, since given back or corrected." in text
        assert "Lovelace" not in text
    assert exists(event)

    client.post(address(event))
    assert not exists(event)


def test_the_warning_is_not_there_after_the_answer(client, event):
    EventRegistrationFactory(event=event)

    answer = client.post(address(event), follow=True)

    assert not exists(event) and WARNING not in answer.text


@pytest.mark.parametrize("happens", [lambda event: None, try_the_site], ids=["nobody", "a test"])
def test_the_question_speaks_only_of_what_is_there(client, event, happens):
    happens(event)
    rows = EventRegistration.objects.count()

    for text in both_questions(client, event):
        assert (WARNING in text) == bool(rows)
        assert "had a payment" not in text, "no money has moved"


def test_the_question_counts_the_events_below_the_page(client, event, events):
    for page in (event, EventPageFactory(title="Lake", parent=events)):
        EventRegistrationFactory(event=page)

    for text in both_questions(client, events):
        assert "This also deletes 2 registrations." in text


def test_the_question_counts_all_the_languages_that_go(client, event):
    italian = translate(event, "it")
    for page in (event, italian):
        EventRegistrationFactory(event=page)

    for text in both_questions(client, event):
        assert WARNING not in text, "the registrations move to the other language"
    (text,) = both_questions(client, event, italian)
    assert "This also deletes 2 registrations." in text


def test_the_menu_button_of_a_phone_leaves_room_for_the_text(client, event):
    EventRegistrationFactory(event=event)
    page = client.get(address(event)).content.decode()

    assert page.index("wagtailadmin/css/core.css") < page.index("css/admin_messages.css")
