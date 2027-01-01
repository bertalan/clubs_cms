"""
Utility functions for the members app.

Handles card number generation and the QR code (vCard format) and barcode
images of membership cards. The images hold personal data: they are built in
memory for each request and never saved under MEDIA_ROOT, which is public.
"""

import re
from datetime import timedelta
from io import BytesIO

import barcode
import qrcode
from barcode.errors import BarcodeError
from barcode.writer import ImageWriter
from django.db import transaction
from django.utils import timezone


def whole_years(validity_days):
    """The years of a plan whose length is one or more years of 365 days, otherwise 0."""
    years, days = divmod(validity_days, 365)
    return years if years > 0 and not days else 0


def new_expiry(validity_days, current=None):
    """
    The expiry date after one more period: the only place that works it out.

    The period starts from the *current* expiry date, or from today if that is over. Whole
    years end on the same day of the year, so a leap year does not bring the date forward.
    """
    today = timezone.localdate()
    start = current if current and current > today else today
    years = whole_years(validity_days)
    if not years:
        return start + timedelta(days=validity_days)
    try:
        return start.replace(year=start.year + years)
    except ValueError:  # February 29
        return start.replace(year=start.year + years, day=28)


def card_number_prefix():
    """Return the prefix set in the settings of the default site."""
    from wagtail.models import Site

    from apps.website.models import SiteSettings

    site = Site.objects.filter(is_default_site=True).first()
    settings = SiteSettings.for_site(site) if site else SiteSettings()
    return settings.card_number_prefix


def generate_card_number(year=None):
    """
    Return a new card number, PREFIX-YYYY-NNNN: the only place that makes one.

    The row of the sequence stays locked while the number is chosen, so
    parallel requests get different numbers. A number is never given twice,
    even if the member who had it is deleted. Numbers written by hand or by
    the old generators are counted too, and so are those in the book of the
    money, where the accountant finds the member by the number.
    """
    from apps.events.models import MoneyMovement
    from apps.members.models import CardNumberSequence, ClubUser

    prefix = card_number_prefix()
    year = year or timezone.localdate().year
    stem = f"{prefix}-{year}-" if prefix else f"{year}-"

    with transaction.atomic():
        CardNumberSequence.objects.get_or_create(prefix=prefix, year=year)
        sequence = CardNumberSequence.objects.select_for_update().get(
            prefix=prefix, year=year
        )
        # Up to 9 digits: a longer number written by hand is not a sequence.
        ours = rf"^{re.escape(stem)}[0-9]{{1,9}}$"
        used = [
            *ClubUser.objects.filter(card_number__regex=ours).values_list("card_number", flat=True),
            *MoneyMovement.objects.filter(member_number__regex=ours).values_list(
                "member_number", flat=True
            ),
        ]
        highest = max((int(number.removeprefix(stem)) for number in used), default=0)
        sequence.last_number = max(sequence.last_number, highest) + 1
        sequence.save(update_fields=["last_number"])
    return f"{stem}{sequence.last_number:04d}"


def card_name(user):
    """
    Return the name on the card. Never the username: partner clubs see the card.
    """
    return user.get_full_name() or user.display_name or user.card_number or ""


def _vcard_escape(value):
    """Escape a vCard 3.0 value; line breaks would start a new property."""
    value = " ".join(str(value).split())
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")


def build_vcard(user, club_name):
    """
    Build a vCard 3.0 string with ONLY non-sensitive data.

    Includes: name, organisation (club name), card number, expiry date.
    Excludes: email, phone, address.

    Args:
        user: ClubUser instance.
        club_name: name of the club that issued the card.

    Returns:
        str: vCard formatted string.
    """
    first_name = _vcard_escape(user.first_name)
    last_name = _vcard_escape(user.last_name)
    lines = [
        "BEGIN:VCARD",
        "VERSION:3.0",
        f"FN:{_vcard_escape(card_name(user))}",
        f"N:{last_name};{first_name};;;",
        f"ORG:{_vcard_escape(club_name)}",
    ]
    if user.card_number:
        lines.append(f"NOTE:Card {_vcard_escape(user.card_number)}")
    if user.membership_expiry:
        exp = user.membership_expiry.strftime("%Y-%m-%d")
        lines.append(f"X-EXPIRY:{exp}")
    lines.append("END:VCARD")
    return "\n".join(lines)


def card_qr(user, club_name, *, border=4):
    """Return the QR code of the user's vCard. The page and the PDF draw the same one."""
    code = qrcode.QRCode(
        error_correction=qrcode.constants.ERROR_CORRECT_M, border=border
    )
    code.add_data(build_vcard(user, club_name))
    return code


def card_qr_png(user, club_name):
    """Return the QR code of the user's vCard as PNG bytes."""
    buffer = BytesIO()
    card_qr(user, club_name).make_image().save(buffer, format="PNG")
    return buffer.getvalue()


def has_barcode(user):
    """
    Tell whether ``card_barcode_png`` can draw the user's card number.

    Cheap: python-barcode checks the characters without drawing anything.
    """
    if not user.card_number:
        return False
    try:
        barcode.get("code128", user.card_number)
    except BarcodeError:
        return False
    return True


def card_barcode_png(user):
    """
    Return the Code128 barcode of the user's card number as PNG bytes.

    Raises ``BarcodeError`` if the card number holds characters that Code128
    cannot encode.
    """
    buffer = BytesIO()
    barcode.get("code128", user.card_number, writer=ImageWriter()).write(buffer)
    return buffer.getvalue()
