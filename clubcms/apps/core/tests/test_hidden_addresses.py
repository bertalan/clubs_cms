"""The addresses that staff write in a text are hidden when the page is shown."""

import base64

import pytest
from bs4 import BeautifulSoup
from django.template import Context, Template

from apps.core.hidden_addresses import spell
from apps.factories import ContactPageFactory

pytestmark = pytest.mark.django_db


def shown(rf, html, **context):
    source = "{% load hidden_email_tags %}{% hide_addresses %}{{ html|safe }}{% endhide_addresses %}"
    context = Context({"request": rf.get("/en/"), "html": html, **context})
    return Template(source).render(context)


def links(html):
    return [
        (link.text, base64.b64decode(link["data-email"]).decode())
        for link in BeautifulSoup(html, "html.parser").select("a[data-email]")
    ]


@pytest.mark.parametrize(
    "html",
    [
        "<p>Nobody to write to, on 12/5 @ 9:30</p>",
        '<p><a href="https://social.example/@club">@club@social.example</a> follows us</p>',
        '<img src="/media/logo@2x.png" srcset="/media/logo@2x.png 2x" alt="Logo">',
        "<script>const at = 'ada@club.example';</script>",
        '<input type="email" value="ada@club.example"><textarea>ada@club.example</textarea>',
        '<a href="mailto:?subject=Look">Tell a friend</a>',
    ],
)
def test_what_is_not_an_address_of_the_text_stays_as_it_is(rf, html):
    assert shown(rf, html) == html


def test_an_address_in_the_text_becomes_a_link(rf):
    contact = ContactPageFactory()

    html = shown(rf, "<p>Write to ada@club.example. We answer.</p>")

    assert "ada@club.example" not in html
    assert links(html) == [("Show the email", "ada@club.example")]
    soup = BeautifulSoup(html, "html.parser")
    assert soup.p.text == "Write to Show the email. We answer."
    assert soup.a["href"] == f"{contact.url}#contact-form"
    # The text around it can be in another language.
    assert soup.a["lang"] == "en"


def test_a_link_with_the_address_as_its_text_shows_no_address(rf):
    html = shown(rf, '<a href="mailto:ada@club.example">ada@club.example</a>')

    assert "mailto:" not in html
    assert links(html) == [("Show the email", "ada@club.example")]


def test_a_link_keeps_the_words_of_who_wrote_it(rf):
    html = shown(
        rf, '<p><a class="btn" href="mailto:ada@club.example">Write to <b>the treasurer</b></a></p>'
    )

    (link,) = BeautifulSoup(html, "html.parser").select("a")
    assert str(link.b) == "<b>the treasurer</b>"
    assert link["class"] == ["btn"]
    assert links(html) == [("Write to the treasurer", "ada@club.example")]
    # The script adds the address after these words, instead of replacing them.
    assert link.has_attr("data-named")
    # Until then it is a button, and its words do not say what it does.
    assert link["title"] == "Show the email"
    assert not link.has_attr("lang")


def test_the_subject_of_a_link_is_kept(rf):
    html = shown(
        rf, '<a href="mailto:ada%40club.example?subject=Hi%20all&amp;cc=bo@club.example">Write</a>'
    )

    assert "bo@" not in html
    assert links(html) == [("Write", "ada@club.example?subject=Hi%20all&cc=bo@club.example")]


@pytest.mark.parametrize(
    "html",
    [
        '<a href="https://club.example">ada@club.example</a>',
        "<button>Copy ada@club.example</button>",
        "<summary>Write to ada@club.example</summary>",
        "<title>ada@club.example</title>",
        '<img alt="Poster, ada@club.example">',
        '<meta name="description" content="Write to ada@club.example">',
        '<a href="/photo" data-lightbox-caption="By ada@club.example">Photo</a>',
        '<script type="application/ld+json">{"description": "ada@club.example"}</script>',
    ],
)
def test_where_a_link_cannot_be_the_address_is_spelled(rf, html):
    assert shown(rf, html) == html.replace("ada@club.example", "ada [at] club [dot] example")


def test_after_a_link_or_a_button_a_link_can_be_there_again(rf):
    html = shown(rf, '<a href="/"><img alt="">Home</a> <button>Go</button> ada@club.example')

    assert links(html) == [("Show the email", "ada@club.example")]


def test_without_a_contact_page_who_has_no_javascript_reads_it_spelled(rf):
    soup = BeautifulSoup(shown(rf, "<p>ada@club.example</p>"), "html.parser")

    assert soup.noscript.text.strip() == "ada [at] club [dot] example"


def test_a_link_already_hidden_is_left_alone(rf):
    source = "{% load hidden_email_tags %}{% hidden_email 'ada@club.example' %}"
    html = Template(source).render(Context({"request": rf.get("/en/")}))

    assert shown(rf, html) == html


def test_spell():
    assert spell("Ada, ada.rossi@club.example!") == "Ada, ada [dot] rossi [at] club [dot] example!"
    assert spell("") == ""
