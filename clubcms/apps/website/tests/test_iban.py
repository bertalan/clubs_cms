"""The IBAN of the club: a wrong digit is found before somebody sends money to it."""

import pytest
from wagtail.models import Site

from apps.website.iban import is_an_iban
from apps.website.models import PaymentSettings
from apps.website.tests.test_saved_keys import Page

ITALIAN = "IT60X0542811101000000123456"


@pytest.fixture
def payments(db):
    return PaymentSettings.objects.create(site=Site.objects.get(is_default_site=True))


@pytest.fixture
def page(admin_client, payments):
    return Page(admin_client, PaymentSettings, payments.site)


def saved():
    return PaymentSettings.objects.get().bank_iban


@pytest.mark.parametrize(
    "right",
    [ITALIAN, "DE89370400440532013000", "FR1420041010050500013M02606", "ES9121000418450200051332"],
)
def test_the_check_digits_are_right(right):
    assert is_an_iban(right)


@pytest.mark.parametrize(
    "wrong",
    [
        "IT00WRONG",
        "IT61X0542811101000000123456",  # the check digits of another account
        "IT60X0542811101000000123465",  # two digits changed places
        "IT60X054281110100000012345",  # one is missing
        "60ITX0542811101000000123456",
        "IT60X05428111010000001234é6",
        "IT60X0542811101000000１23456",
        "IT60",
    ],
)
def test_a_wrong_one_is_found(wrong):
    assert not is_an_iban(wrong)


def test_a_wrong_one_is_not_saved(page):
    answer = page.send(bank_iban="IT61X0542811101000000123456")

    assert "This is not a valid IBAN" in str(answer.context["form"].errors["bank_iban"])
    assert saved() == ""


@pytest.mark.parametrize("typed", [ITALIAN, "it60 x054 2811 1010 0000 0123 456", ""])
def test_a_right_one_is_saved_without_spaces(page, typed):
    assert page.send(bank_iban=typed).status_code == 302
    assert saved() == (ITALIAN if typed else "")


def test_an_old_wrong_one_does_not_stop_the_other_settings(page, payments):
    PaymentSettings.objects.filter(pk=payments.pk).update(bank_iban="IT00WRONG")

    assert page.send(bank_name="Bank").status_code == 302
    assert PaymentSettings.objects.get().bank_name == "Bank"
