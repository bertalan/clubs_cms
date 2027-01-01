"""
The rows that have no link to an account, only an email address.

They are of a member if the member has confirmed that address, and it counts also when it is
no longer the main one of the account.
"""

from allauth.account.models import EmailAddress
from django.db.models import Q


def confirmed_addresses(member):
    found = EmailAddress.objects.filter(user=member, verified=True)
    return list(found.values_list("email", flat=True))


def sent_from(field, addresses):
    """The rows with one of these addresses, in any case. Without addresses no row."""
    rows = Q(pk__in=[])
    for address in addresses:
        rows |= Q(**{f"{field}__iexact": address})
    return rows
