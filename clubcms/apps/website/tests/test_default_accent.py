"""The accent colour of a new colour scheme can be read on a white page."""

from importlib import import_module

import pytest
from django.apps import apps

from apps.core.theming.colour import TEXT_MINIMUM, WHITE, contrast
from apps.factories import ColorSchemeFactory
from apps.website.models import ColorScheme

pytestmark = pytest.mark.django_db


def test_the_default_accent_can_be_read_on_white():
    accent = ColorScheme(name="New").accent

    assert accent == "#8453ED"
    assert contrast(accent, WHITE) >= TEXT_MINIMUM


@pytest.mark.parametrize(
    ("saved", "after"),
    [("#8B5CF6", "#8453ED"), ("#8b5cf6", "#8453ED"), ("#1E40AF", "#1E40AF"), ("", "")],
)
def test_only_the_old_default_changes(saved, after):
    scheme = ColorSchemeFactory(accent=saved, primary="#8B5CF6")

    migration = import_module("apps.website.migrations.0060_readable_default_accent")
    migration.replace_the_old_default(apps, None)

    scheme.refresh_from_db()
    assert scheme.accent == after
    # Another colour with the same value is a choice of the club.
    assert scheme.primary == "#8B5CF6"
