"""System check for the setting of two-step verification."""

from datetime import date

from django.conf import settings
from django.core.checks import Error, register


@register()
def staff_two_step_is_known(app_configs, **kwargs):
    """With an unknown value the site requires the second step from now."""
    value = settings.STAFF_TWO_STEP.strip().lower()
    if value in ("required", "optional"):
        return []
    try:
        date.fromisoformat(value)
    except ValueError:
        return [
            Error(
                f'STAFF_TWO_STEP is "{settings.STAFF_TWO_STEP}".',
                hint='Use "required", "optional" or a date such as 2027-02-28.',
                id="members.E001",
            )
        ]
    return []
