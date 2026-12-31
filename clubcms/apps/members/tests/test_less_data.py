"""The site does not ask for, or keep, the data that a club does not need online."""

import re
from pathlib import Path

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.urls import reverse
from django.utils import timezone
from wagtail.models import Page

from apps.core.demo import data_en, data_it
from apps.events.admin import event_registration_viewset
from apps.events.models import EventRegistration
from apps.members.admin import clubuser_viewset
from apps.members.forms import ProfileForm
from apps.members.models import ClubUser, MembersAreaPage
from apps.website.models import EventDetailPage, Product

pytestmark = pytest.mark.django_db

REMOVED = [
    (
        ClubUser,
        ["fiscal_code", "document_type", "document_number", "document_expiry", "birth_date"],
    ),
    (ClubUser, ["birth_place"]),
    (EventRegistration, ["passenger_fiscal_code", "passenger_birth_date"]),
    (Product, ["grants_vote"]),
]


@pytest.fixture()
def staff_client(client, user_factory):
    client.force_login(user_factory(is_staff=True, is_superuser=True))
    return client


@pytest.mark.parametrize(("model", "names"), REMOVED)
def test_the_fields_are_gone(model, names):
    assert not {field.name for field in model._meta.get_fields()} & set(names)


@pytest.mark.parametrize("module", [data_en, data_it], ids=["en", "it"])
def test_no_text_of_the_demo_asks_for_them(module):
    asked = re.compile(
        r"\b(?:photo ID|(?:identity|ID) (?:card|document)|tax code|(?:date|place) of birth"
        r"|voting right|documento (?:di identità|valido)|carta d.identità"
        r"|codice fiscale|(?:data|luogo) di nascita|birth_place|diritto di voto)",
        re.IGNORECASE,
    )

    assert asked.findall(Path(module.__file__).read_text(encoding="utf-8")) == []


@pytest.mark.parametrize(
    ("app", "before", "model", "values"),
    [
        (
            "members",
            "0013_directory_help_text",
            "ClubUser",
            {"fiscal_code": "", "document_number": "", "birth_date": None},
        ),
        ("members", "0016_delete_former_members", "ClubUser", {"birth_place": ""}),
        (
            "events",
            "0008_late_payments",
            "EventRegistration",
            {"passenger_fiscal_code": "", "passenger_birth_date": None},
        ),
        ("website", "0046_encrypt_saved_keys", "Product", {"grants_vote": False}),
    ],
)
def test_the_migrations_run_backwards_with_rows(
    app, before, model, values, active_member, product_factory
):
    home = Page.objects.filter(depth=2).first()
    event = home.add_child(
        instance=EventDetailPage(title="Rally", slug="rally", start_date=timezone.now())
    )
    EventRegistration.objects.create(event=event, user=active_member)
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")

    executor = MigrationExecutor(connection)
    executor.migrate([(app, before)])

    old = MigrationExecutor(connection).loader.project_state([(app, before)]).apps
    row = old.get_model(app, model).objects.values(*values).first()
    assert row == values


def test_the_profile_does_not_ask_for_the_birth(client, active_member):
    home = Page.objects.filter(depth=2).first()
    area = home.add_child(instance=MembersAreaPage(title="Members", slug="members"))
    client.force_login(active_member)

    html = client.get(area.url + "profile/").content.decode()

    assert 'name="mobile"' in html
    assert "birth" not in html
    assert not {"birth_date", "birth_place"} & set(ProfileForm().fields)


def test_the_panel_has_no_tab_for_identity_documents(staff_client):
    html = staff_client.get(
        reverse(clubuser_viewset.get_url_name("add"))
    ).content.decode()

    assert 'name="mobile"' in html
    assert not re.search(r'name="(fiscal_code|document_\w+|birth_\w+)"', html)
    assert 'id="tab-label-identity"' not in html
    assert "voting" not in html


def test_the_panel_of_a_registration_has_no_removed_field(staff_client):
    html = staff_client.get(
        reverse(event_registration_viewset.get_url_name("add"))
    ).content.decode()

    assert 'name="passenger_phone"' in html
    assert not re.search(r'name="passenger_(fiscal_code|birth_date)"', html)
