"""
What the card says: who, whether it is valid, which club, which number.

Only the data that are printed. The email address, the phones and the home address of a
member never get here, nor does the reason of a suspension.
"""

from dataclasses import dataclass

import barcode
from barcode.errors import BarcodeError
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop, pgettext, pgettext_lazy

from apps.members.utils import card_name, card_qr

from .text import printable

# The address is a free text, usually in the language of the club. A country on its last
# line is the only part that has a name in every language.
COUNTRIES = {
    name.casefold(): name
    for name in (
        gettext_noop("Austria"),
        gettext_noop("Belgium"),
        gettext_noop("France"),
        gettext_noop("Germany"),
        gettext_noop("Italy"),
        gettext_noop("Spain"),
        gettext_noop("Switzerland"),
        gettext_noop("United Kingdom"),
    )
}


# The words of ``ClubUser.CARD_STATUS_CHOICES``, about a card: in some languages an
# adjective follows its noun.
NOT_ACTIVE = {
    "suspended": pgettext_lazy("membership card", "Suspended"),
    "terminated": pgettext_lazy("membership card", "Terminated"),
}


@dataclass(frozen=True)
class Validity:
    """``warning`` is a clear word, and empty while the card is valid."""

    warning: str
    label: str
    value: str


@dataclass(frozen=True)
class CardContent:
    name: str
    validity: Validity
    club: str
    number: str
    member_since: str
    # Rows of the QR code, True where it is dark.
    qr: list[list[bool]]
    qr_text: str
    # The bars as ones and the spaces as zeros, or empty if the number cannot be one.
    barcode: str
    address: list[str]
    contacts: list[str]


def card_content(user, site_settings) -> CardContent:
    club = site_settings.resolved_site_name
    number = printable(user.card_number)
    return CardContent(
        name=printable(card_name(user)) or number,
        validity=card_validity(user),
        club=printable(club),
        number=number,
        member_since=date_format(user.membership_date) if user.membership_date else "",
        qr=card_qr(user, club, border=0).get_matrix(),
        qr_text=qr_text(user),
        barcode=_bars(user.card_number),
        address=[line for line in map(printable, club_address(site_settings)) if line],
        contacts=[
            printable(contact)
            for contact in (site_settings.phone, site_settings.email)
            if contact
        ],
    )


def card_validity(user) -> Validity:
    """
    The same rule as ``ClubUser.is_active_member``, with the reason.

    For the PDF and for the page, so that they always say the same.
    """
    expiry = date_format(user.membership_expiry) if user.membership_expiry else ""
    if user.is_active_member:
        return Validity("", _("Valid until"), expiry)
    if user.card_status != "active":
        return Validity(
            str(NOT_ACTIVE[user.card_status]), "", _("This card is not valid")
        )
    if not expiry:
        return Validity(
            pgettext("membership card", "Not valid"),
            "",
            _("The expiry date is missing"),
        )
    return Validity(pgettext("membership card", "Expired"), _("Valid until"), expiry)


def qr_text(user) -> str:
    """What the QR code holds, for who cannot see it. For the PDF and for the page."""
    if user.membership_expiry:
        return _("QR code with the name, the club, the card number and the expiry date")
    return _("QR code with the name, the club and the card number")


def _bars(number):
    try:
        [pattern] = barcode.get("code128", number).build()
    except BarcodeError:
        return ""
    return pattern


def club_address(site_settings) -> list[str]:
    """The lines of the address, with the country in the language of the reader."""
    lines = (site_settings.address or "").splitlines()
    lines = [" ".join(line.split()) for line in lines if line.strip()]
    if lines and lines[-1].casefold() in COUNTRIES:
        lines[-1] = _(COUNTRIES[lines[-1].casefold()])
    return lines
