"""The keys of outside services, encrypted in the database."""

import json
import logging
from importlib import import_module
from io import StringIO

import pytest
from cryptography.fernet import InvalidToken
from django import forms
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import connection
from django.db.migrations import RunPython
from django.db.migrations.loader import MigrationLoader
from modelcluster.models import get_serializable_data_for_fields
from wagtail.models import Site

from apps.core.encryption import decrypt, encrypt
from apps.core.secret_field import MARK, Secret, SecretField, UnreadableSecret
from apps.factories import FederatedClubFactory
from apps.federation.models import FederatedClub
from apps.members.adapter import MFAAdapter
from apps.website.models import PaymentSettings, SiteSettings

pytestmark = pytest.mark.django_db

KEY = "sk_live_51HfT-example-wxyz"

ENCRYPTED = {
    SiteSettings: {"captcha_secret_key", "map_api_key"},
    PaymentSettings: {
        "stripe_test_secret_key",
        "stripe_test_webhook_secret",
        "paypal_test_secret",
        "stripe_live_secret_key",
        "stripe_live_webhook_secret",
        "paypal_live_secret",
    },
    FederatedClub: {"inbound_secret", "outbound_secret"},
}


def column(model, name):
    """What a copy of the database shows."""
    with connection.cursor() as cursor:
        cursor.execute(f"SELECT {name} FROM {model._meta.db_table}")
        [(value,)] = cursor.fetchall()
    return value


def write_column(model, name, value):
    with connection.cursor() as cursor:
        cursor.execute(f"UPDATE {model._meta.db_table} SET {name} = %s", [value])


@pytest.fixture
def payments():
    site = Site.objects.get(is_default_site=True)
    return PaymentSettings.objects.create(site=site, stripe_live_secret_key=KEY)


def saved_key():
    return PaymentSettings.objects.get().stripe_live_secret_key


# ---------------------------------------------------------------------------
# The cipher
# ---------------------------------------------------------------------------


def test_each_use_has_its_own_key():
    token = encrypt(KEY, "apps.one")

    assert KEY not in token
    assert decrypt(token, "apps.one") == KEY
    with pytest.raises(InvalidToken):
        decrypt(token, "apps.two")


def test_the_secrets_of_two_step_verification_stay_readable(settings):
    """A token written before the cipher moved out of the adapter of allauth."""
    settings.SECRET_KEY = "the-key-of-the-site"
    token = (
        "gAAAAABrNRrGUoBLKtXNZz_rIbYuEAMBg7k4XAhpijuRUZ0Y0R6eNjkp-GeMa7T-014V8Y9K"
        "J-Nn5AQKJA3l44q6cIZ9Bl8_5ACAVYXFCIo1xtoqHs1-raQ="
    )

    assert MFAAdapter().decrypt(token) == "JBSWY3DPEHPK3PXP"


# ---------------------------------------------------------------------------
# The field
# ---------------------------------------------------------------------------


def test_these_columns_are_encrypted():
    for model, names in ENCRYPTED.items():
        fields = {f.name for f in model._meta.fields if isinstance(f, SecretField)}
        assert fields == names


def test_the_database_holds_no_key_in_clear(payments):
    stored = column(PaymentSettings, "stripe_live_secret_key")

    assert stored.startswith(MARK)
    assert KEY not in stored
    assert saved_key() == KEY
    assert PaymentSettings.objects.values_list("stripe_live_secret_key", flat=True)[0] == KEY


def test_an_empty_key_stays_empty(payments):
    assert column(PaymentSettings, "paypal_live_secret") == ""
    assert PaymentSettings.objects.filter(paypal_live_secret="").exists()


def test_an_update_of_the_table_encrypts_too(payments):
    PaymentSettings.objects.update(stripe_live_secret_key="another-key")

    assert "another-key" not in column(PaymentSettings, "stripe_live_secret_key")
    assert saved_key() == "another-key"


def test_a_key_written_by_hand_in_the_database_works_and_the_next_save_encrypts_it(payments):
    write_column(PaymentSettings, "stripe_live_secret_key", KEY)

    settings_of_site = PaymentSettings.objects.get()
    assert settings_of_site.stripe_live_secret_key == KEY
    settings_of_site.save()

    assert KEY not in column(PaymentSettings, "stripe_live_secret_key")


def test_a_key_does_not_show_in_a_repr(payments):
    key = saved_key()

    assert KEY not in repr(key) + repr({"key": key}) + f"{key!r}"
    assert str(key) == KEY


def test_a_required_key_can_stay_as_it_is_but_not_be_empty():
    """No model has one today. The browser asks for it only if nothing is saved."""
    field = SecretField("Token", context="apps.one")

    class TokenForm(forms.Form):
        token = field.formfield()

    assert "required" in str(TokenForm()["token"])
    saved = str(TokenForm(initial={"token": Secret(KEY)})["token"])
    assert "A key is saved" in saved
    assert "required" not in saved and "checkbox" not in saved
    with pytest.raises(ValidationError):
        field.clean("", None)


# ---------------------------------------------------------------------------
# A new SECRET_KEY
# ---------------------------------------------------------------------------


def test_the_earlier_key_of_the_server_still_reads(payments, settings):
    settings.SECRET_KEY_FALLBACKS = [settings.SECRET_KEY]
    settings.SECRET_KEY = "a-new-secret-key"
    assert saved_key() == KEY

    # One save, and the earlier key is not needed any more.
    PaymentSettings.objects.get().save()
    settings.SECRET_KEY_FALLBACKS = []

    assert saved_key() == KEY


def test_a_key_that_cannot_be_read_is_empty_and_is_not_lost(payments, settings, caplog):
    before = settings.SECRET_KEY
    settings.SECRET_KEY = "a-new-secret-key"

    settings_of_site = PaymentSettings.objects.get()
    assert isinstance(settings_of_site.stripe_live_secret_key, UnreadableSecret)
    assert not settings_of_site.stripe_live_secret_key
    settings_of_site.save()

    settings.SECRET_KEY = before
    assert saved_key() == KEY


def test_the_log_names_the_field_once_and_not_the_value(payments, settings, caplog, monkeypatch):
    field = PaymentSettings._meta.get_field("stripe_live_secret_key")
    monkeypatch.setattr(field, "warned", False)
    settings.SECRET_KEY = "a-new-secret-key"

    for _visit in range(3):
        saved_key()

    [record] = [r for r in caplog.records if r.name == "apps.core.secret_field"]
    assert record.levelno == logging.ERROR
    assert "website.PaymentSettings.stripe_live_secret_key" in record.getMessage()
    assert "SECRET_KEY_FALLBACKS" in record.getMessage()
    assert KEY not in caplog.text
    assert column(PaymentSettings, "stripe_live_secret_key") not in caplog.text


# ---------------------------------------------------------------------------
# Copies of a row
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["json", "xml"])
def test_dumpdata_writes_it_encrypted_and_loaddata_reads_it(payments, tmp_path, kind):
    out = StringIO()
    call_command("dumpdata", "website.PaymentSettings", format=kind, stdout=out)
    assert KEY not in out.getvalue()
    assert MARK in out.getvalue()

    file = tmp_path / f"payments.{kind}"
    file.write_text(out.getvalue())
    PaymentSettings.objects.all().delete()
    call_command("loaddata", str(file), verbosity=0)

    assert saved_key() == KEY
    assert KEY not in column(PaymentSettings, "stripe_live_secret_key")


def test_an_old_dump_with_the_key_in_clear_is_encrypted_when_it_is_loaded(payments, tmp_path):
    out = StringIO()
    call_command("dumpdata", "website.PaymentSettings", stdout=out)
    rows = json.loads(out.getvalue())
    rows[0]["fields"]["stripe_live_secret_key"] = KEY
    file = tmp_path / "old.json"
    file.write_text(json.dumps(rows))

    call_command("loaddata", str(file), verbosity=0)

    assert saved_key() == KEY
    assert KEY not in column(PaymentSettings, "stripe_live_secret_key")


def test_a_revision_would_hold_it_encrypted(payments):
    """No model with a key has revisions today: this is how Wagtail writes one."""
    data = get_serializable_data_for_fields(PaymentSettings.objects.get())

    assert KEY not in json.dumps(data, default=str)
    field = PaymentSettings._meta.get_field("stripe_live_secret_key")
    assert field.to_python(data["stripe_live_secret_key"]) == KEY


# ---------------------------------------------------------------------------
# The migrations
# ---------------------------------------------------------------------------

MIGRATIONS = [
    ("website", "0043_theme_from_the_table", "0044_encrypt_saved_keys"),
    ("federation", "0011_approval_after_a_change", "0012_encrypt_partner_secrets"),
]


@pytest.fixture
def rows(payments):
    PaymentSettings.objects.update(paypal_test_secret="p" * 255)
    SiteSettings.objects.create(
        site=payments.site, captcha_secret_key="captcha", map_api_key="map"
    )
    FederatedClubFactory(inbound_secret="sk_ours", outbound_secret="s" * 128)
    # The rows are new in the transaction of the test, so their foreign keys are still
    # to be checked, and PostgreSQL would refuse to change the table.
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")


CLEAR = {
    (PaymentSettings, "stripe_live_secret_key"): KEY,
    (PaymentSettings, "stripe_live_webhook_secret"): "",
    (PaymentSettings, "paypal_test_secret"): "p" * 255,
    (SiteSettings, "captcha_secret_key"): "captcha",
    (SiteSettings, "map_api_key"): "map",
    (FederatedClub, "inbound_secret"): "sk_ours",
    (FederatedClub, "outbound_secret"): "s" * 128,
}


def columns():
    return {(model, name): column(model, name) for model, name in CLEAR}


def migrate(direction, app, before, name):
    loader = MigrationLoader(connection)
    state = loader.project_state((app, before))
    with connection.schema_editor() as editor:
        getattr(loader.get_migration(app, name), direction)(state, editor)


def test_the_migrations_go_back_and_forward_with_rows_in_the_tables(rows):
    for step in MIGRATIONS:
        migrate("unapply", *step)
    assert columns() == CLEAR

    for step in MIGRATIONS:
        migrate("apply", *step)
    for place, stored in columns().items():
        assert stored.startswith(MARK) if CLEAR[place] else stored == ""
    for model, name in CLEAR:
        assert getattr(model.objects.get(), name) == CLEAR[model, name]


def test_the_migrations_can_run_twice(rows):
    for app, _before, name in MIGRATIONS:
        state = MigrationLoader(connection).project_state((app, name))
        steps = import_module(f"apps.{app}.migrations.{name}").Migration.operations
        with connection.schema_editor() as editor:
            for step in steps:
                if isinstance(step, RunPython):
                    step.code(state.apps, editor)

    for model, name in CLEAR:
        assert getattr(model.objects.get(), name) == CLEAR[model, name]


def test_the_way_back_stops_before_it_loses_a_key(rows, settings):
    stored = columns()
    settings.SECRET_KEY = "a-new-secret-key"

    for app, before, name in MIGRATIONS:
        with pytest.raises(RuntimeError, match="SECRET_KEY_FALLBACKS") as caught:
            migrate("unapply", app, before, name)
        assert KEY not in str(caught.value)

    assert columns() == stored
