"""What is wrong in a form, at the top of the page: ``includes/form_errors.html``."""

import pytest
from bs4 import BeautifulSoup
from django import forms
from django.template.loader import render_to_string
from django.utils.safestring import mark_safe

from apps.factories import EventPageFactory, PageFactory, SaleConditionsPageFactory
from apps.members.models import MembersAreaPage


class SampleForm(forms.Form):
    first_name = forms.CharField(label="First name")
    terms = forms.BooleanField(label=mark_safe('I accept the <a href="/terms/">terms</a>'))
    stamp = forms.CharField(widget=forms.HiddenInput, required=False)

    def __init__(self, *args, problem=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.problem = problem

    def clean(self):
        if self.problem:
            self.add_error(*self.problem)


def summary(form):
    html = render_to_string("includes/form_errors.html", {"form": form})
    return BeautifulSoup(html, "html.parser")


def test_without_errors_there_is_nothing():
    assert not summary(SampleForm()).find()
    assert not summary(SampleForm({"first_name": "Anna", "terms": "on"})).find()


def test_each_error_links_to_its_field():
    box = summary(SampleForm({})).div

    links = {link["href"]: link.get_text(strip=True) for link in box.select("a")}
    assert links == {
        "#id_first_name": "First name: This field is required.",
        # The link in the label does not end up inside this one.
        "#id_terms": "I accept the terms: This field is required.",
    }


def test_the_focus_goes_to_the_box():
    box = summary(SampleForm({})).div

    assert box["role"] == "alert"
    assert box["tabindex"] == "-1"
    assert box.has_attr("autofocus")


def test_an_error_of_the_whole_form():
    form = SampleForm({"first_name": "Anna", "terms": "on"}, problem=(None, "The event is full."))
    box = summary(form)

    assert box.get_text(strip=True) == "The event is full."
    assert not box.ul


def test_both_kinds_together():
    box = summary(SampleForm({}, problem=(None, "The event is full.")))

    assert "The event is full." in box.get_text()
    assert len(box.select("li a")) == 2


def test_an_error_of_a_field_that_nobody_sees_has_no_link():
    form = SampleForm({"first_name": "Anna", "terms": "on"}, problem=("stamp", "Too old."))
    box = summary(form)

    assert "Too old." in box.get_text()
    assert not box.a


@pytest.mark.django_db
def test_the_links_never_lead_to_a_field_that_the_page_hides(client):
    """The fields of the passenger appear with the tick, also before JavaScript runs."""
    url = EventPageFactory().url + "register/"
    pages = [
        BeautifulSoup(client.post(url, data).content, "html.parser")
        for data in ({}, {"has_passenger": "on"})
    ]

    assert [page.find(id="passenger-fields").has_attr("hidden") for page in pages] == [True, False]
    links = [{link["href"] for link in page.select(".form-errors-box a")} for page in pages]
    assert links[1] - links[0] == {"#id_passenger_first_name", "#id_passenger_last_name"}


@pytest.mark.django_db
def test_the_registration_for_an_event(client):
    SaleConditionsPageFactory()
    event = EventPageFactory(base_fee=50)
    page = BeautifulSoup(
        client.post(event.url + "register/", {"has_passenger": "on"}).content, "html.parser"
    ).main

    box = page.select_one(".form-errors-box")
    linked = [link["href"][1:] for link in box.select("a")]
    assert "id_email" in linked and "id_accept_terms" in linked
    for name in linked:
        field = page.find(id=name)
        assert field["aria-invalid"] == "true"
        assert f"{name}_error" in field["aria-describedby"].split()
        assert page.find(id=f"{name}_error").get_text(strip=True)
    # It comes before what the page says about the event.
    assert box.sourceline < page.select_one(".register-summary").sourceline
    assert len(page.select("[autofocus]")) == 1


class MembersAreaPageFactory(PageFactory):
    class Meta:
        model = MembersAreaPage

    title = "Members"
    slug = "members-x"


@pytest.mark.parametrize(
    "address, wrong",
    [
        ("profile/", {"phone": "abc", "province": "Bergamo"}),
        ("notifications/preferences/", {"digest_frequency": "never"}),
        ("aid/", {"aid_radius_km": "-1"}),
        # The second form of the page, alone and after the first one
        ("aid/", {"aid_radius_km": "50", "show_whatsapp_on_aid": "on"}),
        ("aid/", {"aid_radius_km": "-1", "show_whatsapp_on_aid": "on"}),
    ],
)
def test_the_pages_of_the_member(client, active_member, all_functions_on, address, wrong):
    client.force_login(active_member)

    response = client.post(MembersAreaPageFactory().url + address, wrong)

    assert response.status_code == 200
    page = BeautifulSoup(response.content, "html.parser").main
    [box] = page.select("[autofocus]")
    assert box == page.select(".form-errors-box")[0]
    wrong = {name for name, value in wrong.items() if value != "50"}
    linked = {link["href"] for link in page.select(".form-errors-box a")}
    assert {f"#id_{name}" for name in wrong} <= linked
    for name in linked:
        assert page.select_one(f"{name}[aria-invalid=true]"), name
