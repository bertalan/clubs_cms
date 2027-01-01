"""The member downloads everything that the site holds about them, and nobody else's data."""

import io
import json
import zipfile

import pytest
from allauth.account.models import EmailAddress
from django.apps import apps
from django.contrib.auth.models import Group
from django.db import models
from django.test import Client
from django.urls import reverse
from wagtail.models import Page

from apps.core.models import Comment
from apps.events.models import EventFavorite, EventRegistration, LatePayment
from apps.factories import (
    AidRequestFactory,
    ClubUserFactory,
    ContactMessageFactory,
    EventPageFactory,
    EventRegistrationFactory,
    ImageFactory,
    NewsletterSubscriptionFactory,
    PhotoUploadFactory,
    ProductFactory,
)
from apps.members import export
from apps.members.models import ClubUser, MembersAreaPage, MembershipRequest
from apps.notifications.models import NotificationQueue, PushSubscription, UnsubscribeToken
from apps.website.models import VerificationLog

pytestmark = pytest.mark.django_db

PASSWORD = "a-long-Password-81"
#: In every text of the other people and of the staff, and in every key.
NOT_MINE = "NOT-MINE"


@pytest.fixture
def area():
    return Page.objects.get(depth=2).add_child(
        instance=MembersAreaPage(title="Members", slug="members")
    )


@pytest.fixture
def ada():
    user = ClubUserFactory(
        username="ada",
        email="ada@example.org",
        first_name="Ada",
        last_name="Rossi",
        phone="+39 051 123",
        card_number="C-1",
    )
    user.set_password(PASSWORD)
    user.save()
    return user


@pytest.fixture
def confirmed(ada):
    EmailAddress.objects.create(user=ada, email=ada.email, verified=True, primary=True)
    return ada


@pytest.fixture
def other():
    return ClubUserFactory(
        username=f"{NOT_MINE}-1",
        email=f"{NOT_MINE}@example.org",
        first_name=NOT_MINE,
        last_name=NOT_MINE,
        display_name=NOT_MINE,
    )


def rows_of(user, model):
    """What the file says of one table, by title."""
    sections, _files = export.collect(user)
    return {
        section["title"]: [
            {cell["name"]: cell["value"] for cell in row} for row in section["rows"]
        ]
        for section in sections
        if section["table"] == model
    }


def unzip(response):
    return zipfile.ZipFile(io.BytesIO(b"".join(response.streaming_content)))


def sign_in(client, user, url):
    """As a person does: the site asks for the password again."""
    client.force_login(user)
    asked = client.get(url)
    assert asked.url.startswith(reverse("account_reauthenticate"))
    client.post(asked.url, {"password": PASSWORD})


# ── Nothing is forgotten ───────────────────────────────────────────────────


def own_fields(model):
    return {field.name for field in (*model._meta.fields, *model._meta.many_to_many)}


def test_every_relation_to_the_account_is_in_the_file_or_left_out_on_purpose():
    """A failure here means that a model points at the account and nobody decided about it."""
    relations = {
        f"{relation.related_model._meta.label}.{relation.field.name}"
        for relation in ClubUser._meta.get_fields(include_hidden=True)
        if relation.auto_created
        and not relation.concrete
        # The tables of the groups, permissions and products: fields of the account.
        and not relation.related_model._meta.auto_created
    }
    shown = {
        f"{kind.model}.{kind.link}"
        for kind in export.SHOWN
        if kind.link not in ("", "pk") and "__" not in kind.link
    }

    assert relations == shown | export.LEFT_OUT
    assert not shown & export.LEFT_OUT


@pytest.mark.parametrize("kind", export.SHOWN, ids=lambda kind: f"{kind.model}-{kind.link}")
def test_every_field_is_in_the_file_or_left_out_on_purpose(kind):
    model = apps.get_model(kind.model)
    shown, left_out = set(kind.names), set(kind.left_out.split())

    assert not shown & left_out
    if issubclass(model, Page):
        # Public, or written by several people: the address is enough.
        assert shown <= own_fields(model) | {"full_url"}
        return
    assert own_fields(model) - {"id", kind.link} == (shown | left_out) - {"content_object"}


def test_every_address_is_in_the_file_or_not_of_a_person():
    """Some people are in the tables only with their address."""
    addresses = {
        f"{model._meta.label}.{field.name}"
        for model in apps.get_models()
        for field in model._meta.get_fields()
        if isinstance(field, models.EmailField)
        or (isinstance(field, models.CharField) and field.name.endswith("email"))
    }
    shown = {
        f"{kind.model}.{name}"
        for kind in export.SHOWN
        for name in kind.names
        if name.endswith("email")
    }
    of_the_club_and_its_partners = {
        "places.PlacePage.email",
        "website.Footer.email",
        "website.PartnerPage.email",
        "website.PressPage.press_email",
        "website.SiteSettings.certified_email",
        "website.SiteSettings.email",
        "website.SiteSettings.messages_email",
    }

    assert addresses == shown | of_the_club_and_its_partners


def test_no_field_in_the_file_points_at_a_person():
    for kind in export.SHOWN:
        fields = {field.name: field for field in apps.get_model(kind.model)._meta.get_fields()}
        for name in kind.names:
            assert getattr(fields.get(name), "related_model", None) is not ClubUser, name


# ── What is in the file ────────────────────────────────────────────────────


@pytest.fixture
def busy(confirmed, other):
    """A member with something in many tables, next to other people."""
    ada = confirmed
    ada.groups.add(Group.objects.create(name="Mechanics"))
    ada.products.add(ProductFactory(name="Gold card"))
    ada.card_status_reason = NOT_MINE
    ada.save()
    event = EventPageFactory(title="Lake tour")
    EventRegistrationFactory(
        event=event,
        user=ada,
        notes="No garlic",
        has_passenger=True,
        passenger_first_name="Pia",
        passenger_member=other,
        payment_session_id=NOT_MINE,
    )
    EventRegistrationFactory(
        event=event,
        user=other,
        passenger_member=ada,
        notes=NOT_MINE,
        guest_names=NOT_MINE,
        passenger_phone="+39 333",
        passenger_emergency_contact=NOT_MINE,
    )
    LatePayment.objects.create(
        provider="stripe",
        session_id=NOT_MINE,
        registration=EventRegistration.objects.get(user=ada),
        event_title="Lake tour",
        reason="paid",
        amount=12,
    )
    EventFavorite.objects.create(user=ada, event=event)
    MembershipRequest.objects.create(
        user=ada,
        product=ProductFactory(name="Silver card"),
        status="rejected",
        admin_notes="Not this year",
        processed_by=other,
    )
    AidRequestFactory(requester_user=ada, helper=other, description="Flat tyre")
    AidRequestFactory(
        requester_user=other,
        helper=ada,
        requester_name=NOT_MINE,
        requester_phone=NOT_MINE,
        requester_email=other.email,
        description=NOT_MINE,
        location=NOT_MINE,
    )
    NotificationQueue.objects.create(
        recipient=ada, notification_type="aid_request", channel="email", title=NOT_MINE, body=NOT_MINE
    )
    UnsubscribeToken.objects.create(user=ada, notification_type="news_published", token=NOT_MINE)
    PushSubscription.objects.create(
        user=ada, endpoint=NOT_MINE, p256dh_key=NOT_MINE, auth_key=NOT_MINE, user_agent="Firefox"
    )
    VerificationLog.objects.create(
        partner=other, card_number="C-1", verification_type="city", result="success", ip_address="10.9.8.7"
    )
    VerificationLog.objects.create(
        partner=ada, card_number=NOT_MINE, verification_type="city", result="success", ip_address="10.1.1.1"
    )
    answered = Comment.objects.create(user=other, content=NOT_MINE, content_object=event)
    Comment.objects.create(
        user=ada, content="See you there", content_object=event, parent=answered, moderated_by=other
    )
    NewsletterSubscriptionFactory(email="ADA@example.org")
    NewsletterSubscriptionFactory(email=other.email)
    ContactMessageFactory(email=ada.email, message="Hello club")
    ContactMessageFactory(email=other.email, name=NOT_MINE, message=NOT_MINE)
    return ada


def test_the_file_has_the_data_of_the_member_and_of_nobody_else(busy, other):
    archive = zipfile.ZipFile(export.write_zip(busy, "Our club"))

    for name in ("data.json", "data.html"):
        text = archive.read(name).decode()
        for mine in (
            "ada@example.org",
            "+39 051 123",
            "Mechanics",
            "Gold card",
            "Lake tour",
            "No garlic",
            "Pia",
            "+39 333",
            "Silver card",
            "Not this year",
            "Flat tyre",
            "Firefox",
            "See you there",
            "Hello club",
        ):
            assert mine in text, (name, mine)
        assert NOT_MINE not in text
        assert busy.password not in text
        assert busy.profile_code not in text
        # The address of the partner who checked the card.
        assert "10.9.8.7" not in text


def test_a_program_reads_the_values_and_a_person_the_words(busy):
    archive = zipfile.ZipFile(export.write_zip(busy, "Our club"))
    data = json.loads(archive.read("data.json"))
    account = next(part for part in data["data"] if part["table"] == "members.ClubUser")
    html = archive.read("data.html").decode()

    assert data["site"] == "Our club"
    assert account["rows"][0]["card_status"] == "active"
    assert account["rows"][0]["is_active"] is True
    assert "<dt>Card status</dt>\n<dd>Active</dd>" in html
    assert '<html lang="en">' in html


def test_what_the_member_wrote_cannot_change_the_page(ada):
    ClubUser.objects.filter(pk=ada.pk).update(bio="<script>alert(1)</script>")
    ada.refresh_from_db()

    html = zipfile.ZipFile(export.write_zip(ada, "Our club")).read("data.html").decode()

    assert "<script" not in html and "&lt;script&gt;" in html


def test_rows_with_only_the_address_count_after_the_confirmation(ada):
    """Whoever wrote somebody else's address in the account does not get their data."""
    NewsletterSubscriptionFactory(email=ada.email)
    ContactMessageFactory(email=ada.email)
    EventRegistrationFactory(user=None, email=ada.email, first_name="Ada")
    models_with_an_address = (
        "website.NewsletterSubscription",
        "website.ContactMessage",
        "events.EventRegistration",
    )

    assert not any(rows_of(ada, model) for model in models_with_an_address)

    EmailAddress.objects.create(user=ada, email=ada.email, verified=True)

    assert all(rows_of(ada, model) for model in models_with_an_address)


def test_an_earlier_address_counts_too_if_it_was_confirmed(confirmed):
    for address, verified in (("old@example.org", True), ("maybe@example.org", False)):
        EmailAddress.objects.create(user=confirmed, email=address, verified=verified)
        NewsletterSubscriptionFactory(email=address.upper())

    [[subscription]] = rows_of(confirmed, "website.NewsletterSubscription").values()

    assert subscription["email"] == "OLD@EXAMPLE.ORG"


def test_the_row_of_another_account_with_the_same_address_stays_out(confirmed, other):
    EventRegistrationFactory(user=other, email=confirmed.email, notes=NOT_MINE)

    assert rows_of(confirmed, "events.EventRegistration") == {}


def test_without_a_card_the_checks_of_nobody_appear(other, confirmed):
    ClubUser.objects.filter(pk=confirmed.pk).update(card_number=None)
    confirmed.refresh_from_db()
    VerificationLog.objects.create(
        partner=other, card_number="", verification_type="city", result="not_found", ip_address="10.9.8.7"
    )

    assert rows_of(confirmed, "website.VerificationLog") == {}


def test_the_photos_are_in_the_file(ada, other):
    ada.photo = ImageFactory(title="Me")
    ada.save()
    waiting = PhotoUploadFactory(uploaded_by=ada, title="Lake")
    PhotoUploadFactory(uploaded_by=other)
    with waiting.source_file.open("rb") as source:
        content = source.read()

    archive = zipfile.ZipFile(export.write_zip(ada, "Our club"))
    photos = [name for name in archive.namelist() if name.startswith("files/")]
    upload = rows_of(ada, "website.PhotoUpload")["Photo uploads"][0]

    assert len(photos) == 2
    assert upload["title"] == "Lake"
    assert archive.read(upload["file"]) == content
    assert f'href="{upload["file"]}"' in archive.read("data.html").decode()


def test_a_photo_lost_on_the_disk_does_not_stop_the_file(ada):
    upload = PhotoUploadFactory(uploaded_by=ada)
    source = upload.source_file
    source.storage.delete(source.name)

    archive = zipfile.ZipFile(export.write_zip(ada, "Our club"))
    missing = json.loads(archive.read("data.json"))["missing_files"]

    assert len(missing) == 1
    assert missing[0] in archive.read("data.html").decode()
    assert "href" not in archive.read("data.html").decode()


# ── The page and the button ────────────────────────────────────────────────


def test_the_site_asks_for_the_password_before_the_page_and_the_file(client, area, ada):
    page = area.url + "data/"

    assert reverse("account_login") in client.get(page).url
    assert reverse("account_login") in client.post(page + "download/").url
    client.force_login(ada)
    for asked in (client.get(page), client.post(page + "download/")):
        assert asked.status_code == 302
        assert asked.url.startswith(reverse("account_reauthenticate"))


def test_a_member_downloads_the_file_from_the_profile(client, area, ada):
    client.force_login(ada)
    page = area.url + "data/"
    assert f'href="{page}"' in client.get(area.url + "profile/").text
    sign_in(client, ada, page)

    shown = client.get(page)
    response = client.post(page + "download/")

    assert f'action="{page}download/"' in shown.text
    assert response["Content-Type"] == "application/zip"
    assert response["Content-Disposition"].startswith("attachment;")
    assert {"data.html", "data.json"} <= set(unzip(response).namelist())
    for answer in (shown, response):
        assert "no-store" in answer["Cache-Control"] and "private" in answer["Cache-Control"]


def test_a_late_click_gives_the_file_after_the_password(client, area, ada):
    """The password counts for five minutes: then the site asks again and goes on."""
    client.force_login(ada)
    asked = client.post(area.url + "data/download/")

    response = client.post(asked.url, {"password": PASSWORD})

    assert "data.json" in unzip(response).namelist()


def test_a_wrong_password_gives_nothing(client, area, ada):
    client.force_login(ada)
    asked = client.post(area.url + "data/download/")

    assert client.post(asked.url, {"password": "wrong"}).status_code == 200
    assert client.post(area.url + "data/download/").status_code == 302


def test_a_link_cannot_start_the_download(client, area, ada):
    sign_in(client, ada, area.url + "data/")

    assert client.get(area.url + "data/download/").url == area.url + "data/"


def test_the_button_needs_the_token_of_the_page(area, ada):
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(ada)

    assert strict.post(area.url + "data/download/").status_code == 403


def test_after_five_files_the_site_asks_to_wait(client, area, ada, other):
    sign_in(client, ada, area.url + "data/")
    for _attempt in range(5):
        assert client.post(area.url + "data/download/").status_code == 200

    refused = client.post(area.url + "data/download/", follow=True)

    assert refused.redirect_chain[0][0] == area.url + "data/"
    assert "Try again in an hour" in refused.text
    # Each person has their own count.
    other.set_password(PASSWORD)
    other.save()
    client.logout()
    sign_in(client, other, area.url + "data/")
    assert client.post(area.url + "data/download/").status_code == 200


def test_a_shared_demo_account_has_no_file(client, area, settings):
    settings.DEMO_SITE = True
    client.force_login(ClubUserFactory(username="demo_marco"))

    response = client.post(area.url + "data/download/", follow=True)

    assert response.redirect_chain[0][0] == area.url + "profile/"
    assert "several people use" in response.text
