"""The update deletes the members of other clubs, and the way back works too."""

import pytest
from django.contrib.admin.models import LogEntry
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone
from wagtail.models import ModelLogEntry

from apps.factories import ClubUserFactory, FederatedClubFactory
from apps.notifications.models import NotificationQueue

BEFORE = [("mutual_aid", "0003_alter_aidprivacysettings_show_bio_on_aid_and_more")]
AFTER = [("mutual_aid", "0004_no_data_of_other_clubs")]
GONE = ("ContactUnlock", "FederatedAidAccess", "FederatedAidAccessRequest", "FederatedHelper")


def migrate(target):
    # The queued foreign key checks would block the ALTER TABLE; outside a test
    # they end with the request that saved the rows.
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    executor = MigrationExecutor(connection)
    executor.migrate(target)
    return MigrationExecutor(connection).loader.project_state(target).apps


@pytest.mark.django_db
def test_nothing_about_the_members_of_other_clubs_stays():
    helper = ClubUserFactory()
    club = FederatedClubFactory()
    AidRequest = migrate(AFTER).get_model("mutual_aid", "AidRequest")
    AidRequest.objects.create(requester_name="Nobody", description="Open", area="Bergamo")

    old = migrate(BEFORE)
    models = {name: old.get_model("mutual_aid", name) for name in GONE}
    # What the older version saves: the rows, the log of the admin, a notification.
    models["FederatedHelper"].objects.create(
        source_club_id=club.pk, external_id="1", display_name="Luca M."
    )
    access = models["FederatedAidAccess"].objects.create(
        source_club_id=club.pk, external_user_id="1", external_display_name="Luca M."
    )
    models["FederatedAidAccessRequest"].objects.create(federated_access=access)
    models["ContactUnlock"].objects.create(federated_access=access, helper_id=helper.pk)
    kept = old.get_model("mutual_aid", "AidRequest").objects.create(
        helper_id=helper.pk, requester_name="Ada", description="Flat tire",
        federation_access=access,
    )  # fmt: skip
    for name in ("federatedaidaccess", "aidrequest"):
        kind, _created = ContentType.objects.get_or_create(app_label="mutual_aid", model=name)
        Permission.objects.get_or_create(codename=f"old_{name}", content_type=kind, name=name)
        LogEntry.objects.create(
            user=helper, content_type=kind, object_repr="Luca M.", action_flag=2
        )
        ModelLogEntry.objects.create(
            content_type=kind, label="Luca M.", action="wagtail.edit", object_id="1",
            timestamp=timezone.now(),
        )  # fmt: skip
    for url in ("/admin/", "/en/mutual-aid/"):
        NotificationQueue.objects.create(
            notification_type="aid_request", url=url, recipient=helper,
            channel="in_app", title="Luca M.",
        )  # fmt: skip

    new = migrate(AFTER)

    tables = connection.introspection.table_names()
    assert not {model._meta.db_table for model in models.values()} & set(tables)
    assert new.get_model("mutual_aid", "AidRequest").objects.get().pk == kept.pk
    assert not ContentType.objects.filter(app_label="mutual_aid", model="federatedaidaccess")
    assert not Permission.objects.filter(codename="old_federatedaidaccess")
    assert Permission.objects.filter(codename="old_aidrequest")
    assert LogEntry.objects.get().object_repr == "Aid Request"
    assert ModelLogEntry.objects.get().label == "Aid Request"
    assert NotificationQueue.objects.get().url == "/en/mutual-aid/"
