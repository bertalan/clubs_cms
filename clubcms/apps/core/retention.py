"""What the jobs that delete old personal data have in common."""

from calendar import monthrange
from datetime import date

from django.contrib.contenttypes.models import ContentType
from wagtail.models import ModelLogEntry


def add_months(day, months):
    """The same day some months later, or the last day of a shorter month."""
    years, month = divmod(day.month - 1 + months, 12)
    year, month = day.year + years, month + 1
    return date(year, month, min(day.day, monthrange(year, month)[1]))


def log_of(rows):
    """The admin log of these rows. It keeps their names in the title of each entry."""
    return ModelLogEntry.objects.filter(
        content_type=ContentType.objects.get_for_model(rows.model),
        object_id__in=[str(pk) for pk in rows.values_list("pk", flat=True)],
    )
