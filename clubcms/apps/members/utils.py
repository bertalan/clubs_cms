"""
Utility functions for the members app.

Handles card number generation and the QR code (vCard format) and barcode
images of membership cards. The images hold personal data: they are built in
memory for each request and never saved under MEDIA_ROOT, which is public.
"""

from io import BytesIO

import barcode
import qrcode
from barcode.errors import BarcodeError
from barcode.writer import ImageWriter
from django.utils import timezone


def generate_card_number(user):
    """
    Generate a card number in YYYY-NNNN format.

    Uses the membership_date year (or current year if not set)
    and a zero-padded sequential number based on existing cards
    in the same year.

    Args:
        user: ClubUser instance.

    Returns:
        str: Card number in 'YYYY-NNNN' format.
    """
    from apps.members.models import ClubUser

    year = user.membership_date.year if user.membership_date else timezone.now().year
    year_str = str(year)

    # Find the highest existing card number for this year
    existing = (
        ClubUser.objects.filter(card_number__startswith=f"{year_str}-")
        .exclude(pk=user.pk)
        .values_list("card_number", flat=True)
    )

    max_seq = 0
    for cn in existing:
        try:
            seq = int(cn.split("-")[1])
            if seq > max_seq:
                max_seq = seq
        except (IndexError, ValueError):
            continue

    new_seq = max_seq + 1
    return f"{year_str}-{new_seq:04d}"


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
    Excludes: email, phone, fiscal_code, address, birth_date.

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


def card_qr_png(user, club_name, *, border=4, **colors):
    """
    Return the QR code of the user's vCard as PNG bytes.

    ``colors`` takes the ``fill_color`` and ``back_color`` of the qrcode library.
    """
    code = qrcode.QRCode(
        error_correction=qrcode.constants.ERROR_CORRECT_M, border=border
    )
    code.add_data(build_vcard(user, club_name))
    buffer = BytesIO()
    code.make_image(**colors).save(buffer, format="PNG")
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
