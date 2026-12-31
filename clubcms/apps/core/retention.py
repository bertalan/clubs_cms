"""What the jobs that delete old personal data have in common."""

import re
from calendar import monthrange
from datetime import date

from django.contrib.admin.models import LogEntry
from django.contrib.contenttypes.models import ContentType
from wagtail.models import ModelLogEntry

# The logs of the two admins, and the field with the title that each row had.
LOGS = ((ModelLogEntry, "label"), (LogEntry, "object_repr"))


def add_months(day, months):
    """The same day some months later, or the last day of a shorter month."""
    years, month = divmod(day.month - 1 + months, 12)
    year, month = day.year + years, month + 1
    return date(year, month, min(day.day, monthrange(year, month)[1]))


def log_of(rows, log=ModelLogEntry):
    """The admin log of these rows. It keeps their names in the title of each entry."""
    return log.objects.filter(
        content_type=ContentType.objects.get_for_model(rows.model),
        object_id__in=[str(pk) for pk in rows.values_list("pk", flat=True)],
    )


def forget_titles(rows):
    """Empty the titles of these rows in both logs. The entries stay, without a name."""
    for log, title in LOGS:
        log_of(rows, log).update(**{title: ""})


def forget_names(model, names):
    """
    The same for the rows that staff had deleted before: nothing says any more whose they
    were, except the title. The titles of the rows still there stay.
    """
    named = "|".join(re.escape(name) for name in names)
    for log, title in LOGS:
        entries = log.objects.filter(
            content_type=ContentType.objects.get_for_model(model),
            **{f"{title}__regex": rf"(^|\W)({named})(\W|$)"},
        )
        pks = set(entries.values_list("object_id", flat=True))
        there = model._base_manager.filter(pk__in=pks).values_list("pk", flat=True)
        entries.filter(object_id__in=pks - {str(pk) for pk in there}).update(**{title: ""})
