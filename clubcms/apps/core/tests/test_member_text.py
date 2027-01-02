"""The formatted text of the contribution forms: what is stored, and what the panel does with it."""

import json
import random
from time import perf_counter

import nh3
import pytest
from bs4 import BeautifulSoup
from wagtail.rich_text import features, get_text_for_indexing

from apps.core.member_text import MAX_LENGTH, RULES, clean_member_html
from apps.core.models import ContributionPage
from apps.website.models import EventDetailPage, NewsPage

ADDRESS = "https://club.example/rides?a=1&b=2#top"
LINK = '<a href="https://club.example/rides?a=1&amp;b=2#top">rides</a>'

# What the editor sends, and it is stored as it is.
FORMATS = {
    "paragraphs": "<p>One</p><p>Two</p>",
    "new line": "<p>One<br/>two<br/><br/>three</p>",
    "bold": "<p>A <b>bold</b> word</p>",
    "italic": "<p>An <i>italic</i> word</p>",
    "bold and italic": "<p><b>One </b><b><i>two</i></b> <i>three</i></p>",
    "subheading": "<h3>Where we go</h3><p>To the lake</p>",
    "bullet list": "<ul><li>One</li><li>Two</li></ul>",
    "numbered list": "<ol><li>One</li><li>Two</li></ol>",
    "two lists": "<ul><li>One</li></ul><ol><li>Two</li></ol><ul><li>Three</li></ul>",
    "new line in a list": "<ul><li>One<br/>two</li></ul>",
    "link": f"<p>Our {LINK}.</p>",
    "link in a list": f"<ul><li>{LINK}</li></ul>",
    "link in a subheading": f"<h3>{LINK}</h3>",
    "formats in a link": '<p><a href="http://a.example">One <b>two </b><b><i>three</i></b></a></p>',
    "two links": '<p><a href="http://a.example">One</a><a href="http://b.example">two</a></p>',
    "signs": "<p>1 &lt; 2 &amp; 3 &gt; 2, \"quoted\" 'text', &amp;lt;b&amp;gt;</p>",
    "letters and emoji": "<p>Größe, naïve, città, 東京, 👩\u200d🔧</p>",
    "non-breaking space": "<p>10&nbsp;km <b>12&nbsp;&nbsp;kg</b>&nbsp;<i>a</i></p>",
    "mixed": (
        f"<h3>The <i>tour</i></h3><p>We meet at <b>9:00</b>.<br/>Bring water &amp; food.</p>"
        f"<ul><li><b>Helmet</b></li><li>See {LINK}</li></ul>"
        "<p>Then:</p><ol><li>Ride</li><li>Eat <i>well</i></li></ol><p>See you!</p>"
    ),
}


@pytest.mark.parametrize("html", FORMATS.values(), ids=FORMATS)
def test_what_the_editor_sends_is_stored_as_it_is(html):
    assert clean_member_html(html) == html


def meaning(html):
    """
    The letters of each block with their formats, whatever the notation.

    Wagtail can take a space at the end of a bold word out of the bold: nobody sees that.
    """
    blocks = []
    for block in BeautifulSoup(html, "html.parser").find_all(["p", "h3", "li"]):
        letters = []
        for piece in block.descendants:
            if piece.name == "br":
                letters.append("new line")
            elif isinstance(piece, str):
                parents = [tag for tag in piece.parents if tag.name in ("b", "i", "a")]
                formats = {tag.get("href") or tag.name for tag in parents}
                letters += [(sign, formats if sign != " " else None) for sign in piece]
        blocks.append((block.name, block.parent.name, letters))
    return blocks


def through_the_panel(html, page=NewsPage):
    """What the panel saves if somebody opens the text and changes nothing."""
    widget = page.body.field.stream_block.child_blocks["rich_text"].field.widget
    return widget.value_from_datadict({"body": widget.format_value(html)}, {}, "body")


@pytest.mark.parametrize("html", FORMATS.values(), ids=FORMATS)
@pytest.mark.parametrize("page", [ContributionPage, EventDetailPage, NewsPage])
def test_the_panel_opens_the_text_and_saves_it_again_without_a_loss(page, html):
    """A new version of Wagtail must not lose anything of the texts of the members."""
    assert meaning(through_the_panel(clean_member_html(html), page)) == meaning(html) != []


def test_the_editor_of_the_panel_has_a_button_for_every_format():
    needed = {"bold", "italic", "h3", "ul", "ol", "link"}
    for page in (ContributionPage, EventDetailPage, NewsPage):
        block = page.body.field.stream_block.child_blocks["rich_text"]
        assert needed <= set(block.features or features.get_default_features())


@pytest.mark.parametrize(
    "sent, stored",
    [
        ("<p><strong>a</strong> <em>b</em></p>", "<p><b>a</b> <i>b</i></p>"),
        ("<h1>a</h1><h2>b</h2><h4>c</h4><h6>d</h6>", "<h3>a</h3><h3>b</h3><h3>c</h3><h3>d</h3>"),
        ("<div>a</div><div><div>b</div>c</div>", "<p>a</p><p>b</p><p>c</p>"),
        ("<B>a</B><BR>b", "<p><b>a</b><br/>b</p>"),
        ("a<p>b</p>c", "<p>a</p><p>b</p><p>c</p>"),
        ("<i><b>a</b></i>", "<p><b><i>a</i></b></p>"),
        ('<b><a href="http://a.example">a</a></b>', '<p><a href="http://a.example"><b>a</b></a></p>'),
        ("<b>a</b><strong>b</strong>", "<p><b>ab</b></p>"),
        ("<table><tr><td>a</td><td>b</td></tr></table>", "<p>a</p><p>b</p>"),
        ("<blockquote>a</blockquote><pre>b\nc</pre>", "<p>a</p><p>b c</p>"),
        ("<u>a</u><span style='color:red'>b</span><font size=7>c</font>", "<p>abc</p>"),
    ],
)
def test_other_elements_become_the_allowed_ones(sent, stored):
    assert clean_member_html(sent) == stored


@pytest.mark.parametrize(
    "sent, stored",
    [
        ("<ul><li>a<ul><li>b</li></ul>c</li><li>d</li></ul>",
         "<ul><li>a</li><li>b</li><li>c</li><li>d</li></ul>"),
        ("<ol><li>a<ul><li>b</li></ul></li></ol>", "<ol><li>a</li><li>b</li></ol>"),
        ("<ul><li><p>a</p><p>b</p></li><li><p>c</p></li></ul>",
         "<ul><li>a<br/>b</li><li>c</li></ul>"),
        ("<ul><li><h2>a</h2>b</li></ul>", "<ul><li>a<br/>b</li></ul>"),
        ("<ul>a</ul><li>b</li>", "<ul><li>a</li></ul><p>b</p>"),
        ("<ul><li>a</li></ul><ul><li>b</li></ul>", "<ul><li>a</li><li>b</li></ul>"),
        ("<ul><li>a<li>b", "<ul><li>a</li><li>b</li></ul>"),
        ("<p>a<ul><li>b</ul>c", "<p>a</p><ul><li>b</li></ul><p>c</p>"),
    ],
)
def test_every_list_has_one_level(sent, stored):
    assert clean_member_html(sent) == stored


@pytest.mark.parametrize(
    "empty",
    [
        "", " \n ", "<p></p>", "<p><br></p>", "<p>&nbsp;</p>", "<p><b><i> </i></b></p>",
        "<div><br><br></div>", "<ul><li></li><li><br></li></ul>", "<h3></h3>", "&#8203;&#65279;",
        '<a href="http://a.example"></a>', '<a href="http://a.example"><br></a>', "<!-- a -->",
        "<script>a</script>", "<style>a</style>", "<img src=a alt=b>", "<hr>", "<svg><text>a</text></svg>",
        "<p>\u2003\u3000</p>",
    ],
)
def test_a_text_without_words_is_empty(empty):
    assert clean_member_html(empty) == ""


def test_empty_lines_and_spaces_around_the_text_are_left_out():
    sent = "\n<p> a  <b> b</b>\n c <br></p>\n<p><br></p><ul><li></li><li><br>d</li></ul><p></p>"
    assert clean_member_html(sent) == "<p>a <b>b</b> c</p><ul><li>d</li></ul>"

    # The panel can drop these, and nobody would see them go.
    sent = "<p>&nbsp; a&nbsp; <b>b </b><br>&nbsp;c&nbsp;<i> d</i>&nbsp;</p>"
    assert clean_member_html(sent) == "<p>a <b>b</b><br/>c&nbsp;<i>d</i></p>"


@pytest.mark.parametrize(
    "sent, stored",
    [
        ("<p>a<b>b", "<p>a<b>b</b></p>"),
        ("<p><b>a<i>b</b>c</i>d</p>", "<p><b>a</b><b><i>b</i></b><i>c</i>d</p>"),
        ("</b></i></a></ul></p>a", "<p>a</p>"),
        ("<b><p>a</p><p>b</p></b>c", "<p><b>a</b></p><p><b>b</b></p><p>c</p>"),
        ("<h2>a<p>b</p>", "<h3>a</h3><p>b</p>"),
        ("a < b <3 & c &copy &lt;b&gt;", "<p>a &lt; b &lt;3 &amp; c © &lt;b&gt;</p>"),
        ("AT&T", "<p>AT&amp;T</p>"),
        ("a <", "<p>a &lt;</p>"),
        ("a<!-- b --><!-- > c -->d<!-- e", "<p>ad</p>"),
        ("a<![CDATA[b]]>c<!DOCTYPE html><![if x]>d<![x[y]]><?php e ?>f", "<p>acdf</p>"),
        ("a<b", "<p>a</p>"),
    ],
)
def test_broken_html_keeps_its_words(sent, stored):
    assert clean_member_html(sent) == stored


@pytest.mark.parametrize(
    "sent, stored",
    [
        ("<p><a href=http://a.example>a<br></a>b</p>", '<p><a href="http://a.example">a</a><br/>b</p>'),
        ("<p>a<a href=http://a.example><br>b</a></p>", '<p>a<br/><a href="http://a.example">b</a></p>'),
        ("<p><a href=http://a.example>a<br>b</a></p>", '<p><a href="http://a.example">a</a><br/>b</p>'),
        ("<a href=http://a.example><p>a</p><p>b</p></a>", '<p><a href="http://a.example">a</a></p><p>b</p>'),
    ],
)
def test_a_link_ends_with_its_line(sent, stored):
    """The panel loses a new line that is inside a link."""
    assert clean_member_html(sent) == stored


def test_a_link_has_an_address_and_nothing_else():
    sent = (
        f'<p><a class="x" id="y" title="z" rel="me" target="_blank" onclick="alert(1)" '
        f'style="color:red" href=" {ADDRESS} ">rides</a></p>'
    )

    assert clean_member_html(sent) == f"<p>{LINK}</p>"


@pytest.mark.parametrize(
    "address, stored",
    [
        ("HTTPS://Club.example/A", "HTTPS://Club.example/A"),
        ("https://club.example/a b", "https://club.example/a%20b"),
        ("https://città.example/è?q='x'", "https://città.example/è?q='x'"),
        ("http://[2001:db8::1]:8080/", "http://[2001:db8::1]:8080/"),
    ],
)
def test_the_addresses_that_a_link_can_have(address, stored):
    sent = f'<p><a href="{address}">a</a></p>'

    assert clean_member_html(sent) == f'<p><a href="{stored}">a</a></p>'


@pytest.mark.parametrize(
    "address",
    [
        "", "#top", "/en/", "../", "page.html", "//evil.example", "\\\\evil.example", "///evil.example",
        "javascript:alert(1)", "JaVaScRiPt:alert(1)", " javascript:alert(1)", "java\tscript:alert(1)",
        "java\nscript:alert(1)", "java\x00script:alert(1)", "\x01javascript:alert(1)",
        "&#106;avascript:alert(1)", "&#x6A;avascript&colon;alert(1)", "java&Tab;script:alert(1)",
        "javascript&#58;alert(1)", "javascript:https://a.example", "javascript://a.example/%0aalert(1)",
        "data:text/html,<script>alert(1)</script>", "data:text/html;base64,PHNjcmlwdD4=",
        "vbscript:msgbox(1)", "file:///etc/passwd", "mailto:a@a.example", "tel:123", "ftp://a.example",
        "blob:https://a.example/1", "view-source:https://a.example", "feed:https://a.example",
        "https:evil.example", "https:/evil.example", "https:///evil.example", "https:\\\\evil.example",
        "https://", "https://#a", "https://good.example\\@evil.example", "https://a.example\n/b",
        "https://a.example/\x00", "https://a.example/\x7f", "https://a.example/&#10;b",
        "https://a.example/&lt;b&gt;", "https://a.example/&quot;onclick=&quot;alert(1)",
        "https://a.example:port/", "https://a.example:99999/", "https://999.999.999.999/",
        "https://[::1", "https://%zz/", "ht\u200btps://a.example", "ｈttps://a.example",
    ],
)
def test_a_link_to_another_address_is_only_its_words(address):
    for quote in ('"', "'"):
        assert clean_member_html(f"<p><a href={quote}{address}{quote}>a</a></p>") == "<p>a</p>"


def test_a_link_cannot_be_one_of_wagtail():
    """Wagtail looks in the stored text for the pages, the documents and the images to show."""
    sent = (
        '<p><a linktype="page" id="1">a</a><a linktype="document" id="1" href="https://a.example">b</a>'
        '<embed embedtype="image" id="1" format="left"><embed embedtype="media" url="https://a.example">'
        "&lt;embed embedtype=\"image\" id=\"1\"&gt;</p>"
    )

    assert clean_member_html(sent) == (
        '<p>a<a href="https://a.example">b</a>&lt;embed embedtype="image" id="1"&gt;</p>'
    )


ATTACKS = [
    "<script>alert(1)</script>",
    "<SCRIPT SRC=//evil.example/x.js></SCRIPT>",
    "<scr<script>ipt>alert(1)</scr</script>ipt>",
    "<script/x>alert(1)</script/x>",
    "<img src=x onerror=alert(1)>",
    "<img src=x onerror=alert(1)//",
    "<p onclick=alert(1) onmouseover='alert(1)'>a</p>",
    "<b/onclick=alert(1)>a</b>",
    "<iframe src=javascript:alert(1)></iframe>",
    "<iframe srcdoc='<script>alert(1)</script>'></iframe>",
    "<object data=x></object><embed src=x>",
    "<form action=//evil.example><input name=password><button>a</button></form>",
    "<svg onload=alert(1)><script>alert(1)</script></svg>",
    "<svg><a xlink:href=javascript:alert(1)><text>a</text></a></svg>",
    "<svg></p><style><a id=\"</style><img src=1 onerror=alert(1)>\">",
    "<math><mtext><table><mglyph><style><!--</style><img title=\"--&gt;&lt;img src=1 onerror=alert(1)&gt;\">",
    "<math><annotation-xml encoding='text/html'><script>alert(1)</script></annotation-xml></math>",
    "<noscript><p title=\"</noscript><img src=x onerror=alert(1)>\">",
    "<textarea><img title=\"</textarea><img src=x onerror=alert(1)>\">",
    "<title><a title=\"</title><img src=x onerror=alert(1)>\">",
    "<template><script>alert(1)</script></template>",
    "<plaintext><script>alert(1)</script>",
    "<xmp><script>alert(1)</script></xmp><noembed><img src=x onerror=alert(1)></noembed>",
    "<style>@import '//evil.example';</style><link rel=stylesheet href=//evil.example>",
    "<base href=//evil.example><meta http-equiv=refresh content='0;url=//evil.example'>",
    "<!--><script>alert(1)</script>-->",
    "<!--!><img src=x onerror=alert(1)>--!><img src=x onerror=alert(1)>",
    "<![CDATA[><img src=x onerror=alert(1)>]]>",
    "<?xml ><img src=x onerror=alert(1)>?>",
    "<a href=\"https://a.example/' onclick='alert(1)\">a</a>",
    "<a href='https://a.example/\" onclick=\"alert(1)'>a</a>",
    "<a href=https://a.example/`onclick=alert(1)>a</a>",
    "<a href=https://a.example href=javascript:alert(1)>a</a>",
    "<a href=javascript:alert(1) href=https://a.example>a</a>",
    "&lt;script&gt;alert(1)&lt;/script&gt;",
    "&amp;lt;script&amp;gt;alert(1)",
    "<\x00script>alert(1)</\x00script>",
    "<scr\x00ipt>alert(1)</scr\x00ipt>",
    "<p style=\"background:url(javascript:alert(1))\" class=btn lang=x dir=rtl>a</p>",
    "<x-card onfocus=alert(1) tabindex=1 autofocus>a</x-card>",
]


@pytest.mark.parametrize("attack", ATTACKS)
@pytest.mark.parametrize("around", ["{}", "<p>before {} after</p>", "<ul><li><b>{}", "<svg>{}</svg>a"])
def test_nothing_else_can_be_stored(attack, around):
    stored = clean_member_html(around.format(attack))

    soup = BeautifulSoup(stored, "html.parser")
    for tag in soup.find_all(True):
        assert tag.name in RULES["tags"]
        assert set(tag.attrs) == ({"href"} if tag.name == "a" else set())
        assert tag.name != "a" or tag["href"].startswith("https://a.example")
    # A browser, which reads it in another way than Python, finds the same.
    assert nh3.clean(stored, **RULES).replace("<br>", "<br/>") == stored
    assert clean_member_html(stored) == stored


PIECES = [
    "a", " b ", " ", "\n", "&nbsp;", "&amp;", "&lt;", "<", "&", '"', "<br>", "</a>", "</", "<!--", "-->",
    '<a href="https://a.example/?b=1&c=2">', "<a href=javascript:alert(1)>", "<table><td>", "<svg>", "</svg>",
    *(f"<{end}{tag}>" for tag in "p div h2 h3 b strong i em ul ol li".split() for end in ("", "/")),
    *ATTACKS,
]


def test_any_order_of_the_pieces_gives_a_text_that_the_panel_keeps():
    chance = random.Random(1)
    for _ in range(3000):
        sent = "".join(chance.choices(PIECES, k=chance.randint(1, 30)))
        stored = clean_member_html(sent)

        assert nh3.clean(stored, **RULES).replace("<br>", "<br/>") == stored, sent
        assert meaning(clean_member_html(stored)) == meaning(stored), sent
        assert not stored or meaning(through_the_panel(stored)) == meaning(stored), sent


@pytest.mark.parametrize(
    ("number", "sign"),
    [("65", "A"), ("0" * 5000 + "65", "A"), ("9" * 5000, "\ufffd"), ("1114112", "\ufffd"), ("0", "\ufffd")],
    ids=["short", "zeros", "long", "too high", "zero"],
)
@pytest.mark.parametrize("end", [";", ""])
def test_a_character_can_be_written_as_a_number(number, sign, end):
    assert clean_member_html(f"<p>1&#{number}{end} 2</p>") == f"<p>1{sign} 2</p>"
    assert clean_member_html(f'<a href="https://a.example/&#{number}{end}">x</a>').endswith("x</a></p>")


def test_control_characters_are_left_out():
    assert clean_member_html("<p>a\x00b\x01c\x7fd\x85e&#0;&#1;</p>") == "<p>abcde\ufffd</p>"


LINK_START = '<a href="https://a.example/%s">' % ("x" * (MAX_LENGTH // 2))


@pytest.mark.parametrize(
    "start, repeated",
    [
        ("", "word "), ("", "<p>a"), ("", "<b><i>a"), ("", "<ul><li>a"), ("", "<ul>"), ("", "</ul>"),
        ("", "<div><b>"), ("", "<svg>"), ("", "<br>"), ("a", "<br>"), ("", "<"), ("", "</"), ("", "<a "),
        ("", "<a b='"), ("", "<!--"), ("", "<![x["), ("", "<?"), ("", "&"), ("", "&lt;"), ("", "<!-- -->"),
        ("", "<a href=https://a.example>a</a>"), ("", "<a href=https://a.example>"),
        (LINK_START, "<p>a"), ("<ul>" + LINK_START, "<li>a"), ("<ul><li>" + LINK_START, "<p>a"),
        ("<script>", "</"), ("<script>", "</script "), ("<textarea>", "</a>"), ("<a ", "a "), ("<a ", "a='"),
        ("<a ", "="), ("<a href='", "&#x20"), ("", "\x00"), ("", " "), ("<p>a", " &nbsp;"),
    ],
)
def test_a_very_long_text_takes_little_time_and_little_room(start, repeated):
    sent = (start + repeated * MAX_LENGTH)[:MAX_LENGTH]

    began = perf_counter()
    stored = clean_member_html(sent)

    assert perf_counter() - began < 10
    assert len(stored) < 10 * MAX_LENGTH


@pytest.mark.parametrize("html", ["<p>one<br>two</p>", "<p>one</p><p>two</p>", "<ul><li>one<li>two</ul>"])
def test_the_search_finds_every_word(html):
    assert get_text_for_indexing(clean_member_html(html)).split() == ["one", "two"]


def test_what_the_panel_keeps_is_json():
    """The widget above gives the text to the editor as JSON: if not, that test proves nothing."""
    widget = NewsPage.body.field.stream_block.child_blocks["rich_text"].field.widget

    content = json.loads(widget.format_value(FORMATS["bold"]))

    assert content["blocks"][0]["inlineStyleRanges"] == [{"offset": 2, "length": 4, "style": "BOLD"}]
