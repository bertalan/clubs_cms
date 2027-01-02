"""The contribution forms with a formatted text, and where that text is read."""

import pytest
from bs4 import BeautifulSoup
from django.urls import reverse
from wagtail.models import Page
from wagtail.rich_text import get_text_for_indexing

from apps.core.member_text import MAX_LENGTH
from apps.core.models import ContributionPage, ContributionsPage
from apps.website.models import EventDetailPage, EventsPage, NewsIndexPage, NewsPage

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

LINK = '<a href="https://club.example/?a=1&amp;b=2">map</a>'
SENT = (
    "<h2 onclick='alert(1)'>Tour</h2><div>At <strong>nine</strong> &amp; <em>sharp</em><br>"
    f"see {LINK}</div><script>alert(1)</script><ul><li>Helmet<li>Water</ul><p><br></p>"
)
STORED = (
    f"<h3>Tour</h3><p>At <b>nine</b> &amp; <i>sharp</i><br/>see {LINK}</p>"
    "<ul><li>Helmet</li><li>Water</li></ul>"
)
PLAIN = "  One <b>two</b> & 3 < 4\r\nfive\r\n\r\n\r\n<p>six</p> https://a.example \r\n"
PLAIN_STORED = (
    "<p>One &lt;b&gt;two&lt;/b&gt; &amp; 3 &lt; 4<br/>five</p>\n\n"
    "<p>&lt;p&gt;six&lt;/p&gt; https://a.example</p>"
)
FORMS = {
    "story": (ContributionPage, {"title": "A", "contribution_type": "story"}),
    "news": (NewsPage, {"title": "A", "intro": "B"}),
    "event": (EventDetailPage, {"title": "A", "intro": "B", "start_date": "2027-06-15T10:00"}),
}


@pytest.fixture(params=FORMS)
def send(request, client, active_member):
    """Sends one of the three forms, and returns the answer and the page, if there is one."""
    home = Page.objects.get(depth=2)
    contributions = home.add_child(instance=ContributionsPage(title="C", slug="contributions"))
    home.add_child(instance=NewsIndexPage(title="N", slug="news"))
    home.add_child(instance=EventsPage(title="E", slug="events"))
    client.force_login(active_member)
    model, fields = FORMS[request.param]

    def send(**data):
        response = client.post(f"{contributions.url}submit/{request.param}/", fields | data)
        return response, model.objects.first()

    return send


def html_of(page):
    [block] = page.body
    assert block.block_type == "rich_text"
    return block.value.source


def test_formatted_text_is_stored_clean(send):
    response, page = send(body=SENT, body_format="html")

    assert response.status_code == 302
    assert html_of(page) == html_of(page.get_latest_revision_as_object()) == STORED


def test_a_form_that_does_not_clean_cannot_store_it_either():
    [block] = ContributionsPage._text_to_streamfield(SENT, "html")

    assert block == {"type": "rich_text", "value": STORED}


@pytest.mark.parametrize(
    ("body", "body_format"), [("one\r\ntwo", ""), ("<p>one<br>two</p>", "html")]
)
def test_the_search_reads_two_words_around_a_line_end(body, body_format):
    [block] = ContributionsPage._text_to_streamfield(body, body_format)

    assert get_text_for_indexing(block["value"]).split() == ["one", "two"]


@pytest.mark.parametrize(
    "mark",
    [{}]
    + [{"body_format": value} for value in ("", "HTML", "html ", "text", "1", "\x00", ["html", "x"])],
    ids=str,
)
def test_without_the_mark_the_text_is_plain(send, mark):
    response, page = send(body=PLAIN, **mark)

    assert response.status_code == 302
    assert html_of(page) == PLAIN_STORED


def test_plain_text_with_the_mark_is_one_paragraph(send):
    _, page = send(body="One & two\r\n\r\nthree <3", body_format=["x", "html"])

    assert html_of(page) == "<p>One &amp; two three &lt;3</p>"


@pytest.mark.parametrize("body", ["<p><br></p>", "<script>alert(1)</script>", "<p>&nbsp;</p>", "", None])
def test_formatted_text_without_words_is_missing(send, body):
    response, page = send(body_format="html", **({} if body is None else {"body": body}))

    assert page is None
    form = response.context["form"]
    assert list(form.errors) == ["body"] and form.errors.as_data()["body"][0].code == "required"
    assert form["body"].value() == "" and form["body_format"].value() == "html"


def shown_again(response):
    """What the browser has in the two fields after an error."""
    soup = BeautifulSoup(response.content, "html.parser")
    [text] = soup.select("textarea[name=body]")
    [mark] = soup.select("input[type=hidden][name=body_format]")
    assert not text.find_all(True)
    return text.text.removeprefix("\n"), mark.get("value", "")


def test_after_an_error_the_formatted_text_is_clean_and_has_its_mark(send):
    response, page = send(title="", body=SENT, body_format="html")

    assert page is None and list(response.context["form"].errors) == ["title"]
    assert shown_again(response) == (STORED, "html")
    assert "alert(1)" not in response.content.decode()


@pytest.mark.parametrize("value", ["HTML", '"><script>alert(1)</script>', "text"])
def test_after_an_error_another_mark_does_not_come_back(send, value):
    response, _ = send(title="", body="One <b>two</b>", body_format=value)

    assert shown_again(response) == ("One <b>two</b>", "")


def test_a_text_can_be_sent_again_as_it_came_back(send):
    response, _ = send(title="", body=SENT, body_format="html")
    text, mark = shown_again(response)

    _, page = send(body=text, body_format=mark)

    assert html_of(page) == STORED


def test_a_formatted_text_has_a_longest_length(send):
    too_long = f"<p>{'a' * MAX_LENGTH}</p>"

    response, page = send(body=too_long, body_format="html")

    assert page is None
    [error] = response.context["form"].errors["body"]
    assert error == f"Ensure this value has at most {MAX_LENGTH} characters (it has {len(too_long)})."
    # Nothing is cut: the person shortens the text, and finds the end of it too
    assert shown_again(response) == (too_long, "html")
    _, page = send(body=too_long)
    assert html_of(page).startswith("<p>&lt;p&gt;aaa")


def test_a_too_long_text_comes_back_only_as_text(send):
    too_long = f"<p>{'a' * MAX_LENGTH}</p>{SENT}</textarea><script>alert(2)</script>"

    response, page = send(body=too_long, body_format="html")

    assert page is None and list(response.context["form"].errors) == ["body"]
    assert "body" not in response.context["form"].cleaned_data
    assert shown_again(response) == (too_long, "html")
    for script in BeautifulSoup(response.content, "html.parser").find_all("script"):
        assert "alert(" not in script.text


def test_a_too_long_text_is_stored_clean_when_it_comes_back_shorter(send):
    response, _ = send(body=f"{SENT}<p>{'a' * MAX_LENGTH}</p>", body_format="html")
    text, mark = shown_again(response)

    _, page = send(body=text.replace("a" * MAX_LENGTH, ""), body_format=mark)

    assert html_of(page) == STORED


def test_everybody_reads_the_formatted_text(send, client, admin_client):
    _, page = send(body=SENT, body_format="html")

    edit = admin_client.get(reverse("wagtailadmin_pages:edit", args=[page.pk]))
    assert edit.status_code == 200
    assert "BOLD" in edit.content.decode() and "unordered-list-item" in edit.content.decode()

    page.get_latest_revision().publish()
    page.refresh_from_db()
    text = BeautifulSoup(client.get(page.url).content, "html.parser").select_one("main")
    assert [tag.text for tag in text.select("h3, p b, p i, ul > li") if tag.text in STORED] == [
        "Tour", "nine", "sharp", "Helmet", "Water",
    ]
    assert text.select_one('a[href="https://club.example/?a=1&b=2"]').text == "map"

    [words] = page.body.stream_block.get_searchable_content(page.body)
    assert words.split() == "Tour At nine & sharp see map Helmet Water".split()
