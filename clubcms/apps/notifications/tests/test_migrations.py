"""The way back of the migrations, with rows in the table."""

import uuid

import pytest
from django.db import connection
from django.db.migrations.loader import MigrationLoader

from apps.factories import ClubUserFactory
from apps.notifications.models import NotificationQueue

pytestmark = pytest.mark.django_db


def _object_ids():
    with connection.cursor() as cursor:
        cursor.execute("SELECT title, object_id FROM notifications_notificationqueue")
        return dict(cursor.fetchall())


def test_the_text_object_id_goes_back_with_a_uuid_in_the_table():
    member = ClubUserFactory()
    for title, object_id in (("news", "42"), ("partner", str(uuid.uuid4())), ("none", None)):
        NotificationQueue.objects.create(
            notification_type="news_published",
            recipient=member,
            channel="in_app",
            title=title,
            body="Body",
            object_id=object_id,
        )
    loader = MigrationLoader(connection)
    migration = loader.get_migration("notifications", "0007_notification_object_id_text")
    before = loader.project_state(("notifications", "0006_photo_position_type"))
    # The rows are new in the transaction of the test, so their foreign keys are still
    # to be checked, and PostgreSQL would refuse to change the table.
    with connection.cursor() as cursor:
        cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")

    with connection.schema_editor() as editor:
        migration.unapply(before.clone(), editor)
    assert _object_ids() == {"news": 42, "partner": None, "none": None}

    with connection.schema_editor() as editor:
        migration.apply(before.clone(), editor)
    assert _object_ids() == {"news": "42", "partner": None, "none": None}
