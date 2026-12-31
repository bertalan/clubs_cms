"""A phone number that somebody else has to call must look like one."""

import pytest
from django.core.exceptions import ValidationError

from apps.core.phones import phone_link, validate_phone

NUMBERS = {
    "+39 333 1234567": "tel:+393331234567",
    "333 1234567": "tel:3331234567",
    "0341.123456": "tel:0341123456",
    "0039 0341 123456": "tel:00390341123456",
    "(+39) 02 1234567": "tel:+39021234567",
    "+49 (30) 1234-5678": "tel:+493012345678",
    "030/123456": "tel:030123456",
    "+1 555 555 5555 ext. 12": "tel:+15555555555",
    "+1-555-555-5555 x12": "tel:+15555555555",
    "02 1234567 int. 12": "tel:021234567",
    "02 1234567 interno 12": "tel:021234567",
    "+33 1 23 45 67 89 poste 4": "tel:+33123456789",
    "+352 12345": "tel:+35212345",
}
NOT_NUMBERS = [
    "abc",
    "ask at the bar",
    "1234",
    "+",
    "39+3331234567",
    "+39 333 1234567 12345678",
    "333 1234567 after six",
    "https://example.org/3331234567",
    "ada@example.org",
    "٣٣٣١٢٣٤٥٦٧",
    "333\n1234567",
]


@pytest.mark.parametrize("text, link", NUMBERS.items())
def test_a_number_as_people_write_it(text, link):
    validate_phone(text)

    # The extension stays in the text: a phone would dial it at once, with the number.
    assert phone_link(text) == link


@pytest.mark.parametrize("text", NOT_NUMBERS)
def test_what_nobody_can_call(text):
    with pytest.raises(ValidationError, match="Write a phone number"):
        validate_phone(text)
    assert phone_link(text) == ""


def test_an_empty_number_has_no_link():
    assert phone_link("") == ""
