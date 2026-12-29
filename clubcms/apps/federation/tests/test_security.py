"""
Tests for federation API security (HMAC signing/verification, v2),
HTML sanitization, and API key generation.

These are unit tests — no Django database required.
"""

import re
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from urllib.parse import urlsplit

import pytest

from apps.federation.api.security import build_signed_request, sign_request, verify_request
from apps.federation.utils import (
    _ALLOWED_ATTRIBUTES,
    _ALLOWED_TAGS,
    generate_public_key,
    generate_secret_key,
    sanitize_html,
)

PATH = "/api/federation/events/?from_date=2026-01-01"
NONCE = "n" * 24


def _ts(seconds=0):
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()


# ──────────────────────────────────────────────────────────────────────
# 1. sign_request
# ──────────────────────────────────────────────────────────────────────


class TestSignRequest:
    """Tests for HMAC-SHA256 request signing."""

    def test_produces_sha256_prefix(self):
        assert sign_request("secret", "GET", PATH, _ts(), NONCE).startswith("sha256=")

    def test_deterministic(self):
        ts = _ts()
        assert sign_request("k", "POST", PATH, ts, NONCE, b"x") == sign_request(
            "k", "POST", PATH, ts, NONCE, b"x"
        )

    @pytest.mark.parametrize(
        "changed",
        [
            {"secret": "other"},
            {"method": "POST"},
            {"path": "/api/federation/interest/"},
            {"path": "/api/federation/events/?from_date=2020-01-01"},
            {"nonce": "m" * 24},
            {"body": b"{}"},
        ],
    )
    def test_every_part_is_signed(self, changed):
        ts = _ts()
        base = {"secret": "k", "method": "GET", "path": PATH, "nonce": NONCE, "body": b""}
        other = {**base, **changed}
        assert sign_request(timestamp=ts, **base) != sign_request(timestamp=ts, **other)


# ──────────────────────────────────────────────────────────────────────
# 2. verify_request
# ──────────────────────────────────────────────────────────────────────


class TestVerifyRequest:
    """Tests for HMAC-SHA256 request verification."""

    def _verify(self, secret="secret", method="GET", path=PATH, ts=None, nonce=NONCE,
                body=b"", sig=None, **kwargs):
        ts = ts or _ts()
        sig = sig or sign_request("secret", "GET", PATH, ts, NONCE, b"")
        return verify_request(secret, method, path, ts, nonce, sig, body, **kwargs)

    def test_valid(self):
        assert self._verify() is True

    def test_wrong_secret(self):
        assert self._verify(secret="wrong") is False

    def test_wrong_signature(self):
        assert self._verify(sig="sha256=0000bad") is False

    def test_signature_bound_to_path(self):
        assert self._verify(path="/api/federation/interest/") is False

    def test_signature_bound_to_method(self):
        assert self._verify(method="POST") is False

    def test_tampered_body(self):
        assert self._verify(body=b'{"ok":false}') is False

    def test_expired_timestamp(self):
        ts = _ts(-600)
        sig = sign_request("secret", "GET", PATH, ts, NONCE)
        assert self._verify(ts=ts, sig=sig) is False

    def test_future_timestamp(self):
        ts = _ts(600)
        sig = sign_request("secret", "GET", PATH, ts, NONCE)
        assert self._verify(ts=ts, sig=sig) is False

    def test_invalid_timestamp_format(self):
        assert self._verify(ts="not-a-date") is False

    @pytest.mark.parametrize("nonce", ["", "short", "x" * 65, "bad nonce with spaces!"])
    def test_malformed_nonce(self, nonce):
        ts = _ts()
        sig = sign_request("secret", "GET", PATH, ts, nonce)
        assert self._verify(ts=ts, nonce=nonce, sig=sig) is False

    @pytest.mark.parametrize("secret", ["", "   "])
    def test_empty_secret_never_authenticates(self, secret):
        ts = _ts()
        sig = sign_request(secret, "GET", PATH, ts, NONCE)
        assert verify_request(secret, "GET", PATH, ts, NONCE, sig) is False

    def test_custom_max_age(self):
        ts = _ts(-10)
        sig = sign_request("secret", "GET", PATH, ts, NONCE)
        assert self._verify(ts=ts, sig=sig, max_age=60) is True
        assert self._verify(ts=ts, sig=sig, max_age=1) is False


class TestBuildSignedRequest:
    def test_round_trip(self):
        req = build_signed_request(
            "https://partner.example" + PATH, "pk_x", "sk_x", method="POST", body=b'{"a":1}'
        )
        assert req.get_header("X-federation-key") == "pk_x"
        assert req.get_header("Content-type") == "application/json"
        assert verify_request(
            "sk_x", "POST", PATH,
            req.get_header("X-timestamp"), req.get_header("X-nonce"),
            req.get_header("X-signature"), b'{"a":1}',
        )

    def test_nonce_changes_every_request(self):
        url = "https://partner.example" + PATH
        first = build_signed_request(url, "pk_x", "sk_x").get_header("X-nonce")
        second = build_signed_request(url, "pk_x", "sk_x").get_header("X-nonce")
        assert first != second


# ──────────────────────────────────────────────────────────────────────
# 3. sanitize_html
# ──────────────────────────────────────────────────────────────────────


class TestSanitizeHtml:
    """Tests for the HTML sanitization of federated content."""

    def test_strips_script(self):
        result = sanitize_html('<p>Hello</p><script>alert(1)</script>')
        assert "<script>" not in result
        assert "</script>" not in result
        assert "<p>Hello</p>" in result

    def test_strips_onerror(self):
        result = sanitize_html('<img onerror="alert(1)" src="x">')
        assert "onerror" not in result
        assert "alert" not in result

    def test_strips_iframe(self):
        result = sanitize_html('<iframe src="https://evil.com"></iframe>')
        assert "<iframe" not in result

    def test_strips_style(self):
        result = sanitize_html('<style>body{display:none}</style><p>Ok</p>')
        assert "<style>" not in result
        assert "<p>Ok</p>" in result

    def test_strips_svg(self):
        result = sanitize_html('<svg onload="alert(1)"><circle/></svg>')
        assert "<svg" not in result
        assert "onload" not in result

    def test_strips_javascript_uri(self):
        result = sanitize_html('<a href="javascript:alert(1)">Click</a>')
        assert "javascript:" not in result

    def test_preserves_allowed_tags(self):
        html = '<p>Hello <b>world</b></p><a href="https://example.com">link</a>'
        result = sanitize_html(html)
        assert "<p>" in result
        assert "<b>" in result
        assert '<a href="https://example.com">' in result

    def test_preserves_allowed_attributes(self):
        html = '<a href="https://ex.com" title="Example" rel="noopener">go</a>'
        result = sanitize_html(html)
        assert 'title="Example"' in result
        assert 'rel="noopener"' in result

    def test_strips_data_uri(self):
        result = sanitize_html('<a href="data:text/html,<script>alert(1)</script>">x</a>')
        assert "data:" not in result

    def test_empty_input(self):
        assert sanitize_html("") == ""

    def test_none_input(self):
        assert sanitize_html(None) == ""

    def test_nested_xss(self):
        # Nested / obfuscated XSS attempts
        payloads = [
            '<div onmouseover="alert(1)">hover</div>',
            '<img src=x onerror=alert(1)>',
            '<body onload="alert(1)">',
            '<object data="javascript:alert(1)">',
            '<embed src="javascript:alert(1)">',
            '<form action="javascript:alert(1)"><input type=submit></form>',
            '<math><mtext><table><mglyph><style><!--</style>'
            '<img title="--&gt;&lt;img src=1 onerror=alert(1)&gt;">',
        ]
        for payload in payloads:
            result = sanitize_html(payload)
            assert "alert(1)" not in result, f"XSS not stripped: {payload}"
            assert "javascript:" not in result, f"JS URI not stripped: {payload}"


HOSTILE_HTML = {
    "script": "<script>alert(1)</script>",
    "script in upper case": "<SCRIPT SRC=//evil.example/x.js></SCRIPT>",
    "script split by a script": "<scr<script>ipt>alert(1)</scr</script>ipt>",
    "script never closed": "<script src=//evil.example/x.js",
    "handler with a slash": "<svg/onload=alert(1)>",
    "handler without spaces": '<p title="x"onclick="alert(1)">x</p>',
    "handler on an allowed tag": '<a href="https://ok.example" onfocus=alert(1) autofocus>x</a>',
    "quote inside an attribute": '<a href="https://ok.example" title="&quot; onclick=&quot;alert(1)">x</a>',
    "backtick quotes": "<a href=`javascript:alert(1)`>x</a>",
    "javascript in mixed case": '<a href="JaVaScRiPt:alert(1)">x</a>',
    "javascript with a tab": '<a href="java\tscript:alert(1)">x</a>',
    "javascript with entities": '<a href="&#106;avascript&colon;alert(1)">x</a>',
    "javascript with a long entity": '<a href="&#0000106avascript:alert(1)">x</a>',
    "javascript after a control character": '<a href="\x01javascript:alert(1)">x</a>',
    "javascript after a space": '<a href=" javascript:alert(1)">x</a>',
    "vbscript": '<a href="vbscript:msgbox(1)">x</a>',
    "data": '<a href="data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==">x</a>',
    "file": '<a href="file:///etc/passwd">x</a>',
    "style attribute": '<p style="position:fixed;inset:0;background:url(//evil.example)">x</p>',
    "class and id": '<div class="modal is-open" id="main-content">x</div>',
    "style tag": "<style>@import '//evil.example/x.css';</style>",
    "base": '<base href="//evil.example/">',
    "meta refresh": '<meta http-equiv="refresh" content="0;url=//evil.example">',
    "link": '<link rel="stylesheet" href="//evil.example/x.css">',
    "form": '<form action="//evil.example"><input name="password"><button>Log in</button></form>',
    "iframe with srcdoc": '<iframe srcdoc="<script>alert(1)</script>"></iframe>',
    "media": '<video src=x onerror=alert(1)><source onerror=alert(1)></video><audio src=x>',
    "template": "<template><script>alert(1)</script></template>",
    "comment": "<!--><script>alert(1)</script>-->",
    "conditional comment": "<!--[if IE]><script>alert(1)</script><![endif]-->",
    "cdata": "<![CDATA[<script>alert(1)</script>]]>",
    "mutation through noscript": '<noscript><p title="</noscript><img src=x onerror=alert(1)>"></noscript>',
    "mutation through svg": '<svg></p><style><a title="</style><img src=x onerror=alert(1)>">',
    "mutation through math": "<math><mi><mglyph><style><!--</style><img src=x onerror=alert(1)>--></mglyph></mi></math>",
    "mutation through title": '<title><p title="</title><img src=x onerror=alert(1)>">',
    "mutation through textarea": '<textarea><p title="</textarea><img src=x onerror=alert(1)>"></textarea>',
    "null byte": "<scr\x00ipt>alert(1)</scr\x00ipt>",
    "table": '<table background="javascript:alert(1)"><tr><td colspan="2" onclick="alert(1)">x</td></tr></table>',
}


def _tags(html):
    """Every tag in *html* with its attributes, as a browser reads them."""
    found = []

    class Reader(HTMLParser):
        def handle_starttag(self, tag, attrs):
            found.append((tag, dict(attrs)))

    reader = Reader()
    reader.feed(html)
    reader.close()
    return found


@pytest.mark.parametrize("payload", HOSTILE_HTML.values(), ids=HOSTILE_HTML)
def test_hostile_html_leaves_only_allowed_tags(payload):
    result = sanitize_html(f"<p>Before</p>{payload}<p>After</p>")
    # Clean the second time too: what a browser writes back cannot revive a tag.
    for html in (result, sanitize_html(result)):
        for tag, attributes in _tags(html):
            assert tag in _ALLOWED_TAGS
            assert set(attributes) <= set(_ALLOWED_ATTRIBUTES.get(tag, ())), html
            address = re.sub(r"[\x00-\x20]", "", attributes.get("href") or "")
            assert urlsplit(address).scheme in ("", "http", "https", "mailto"), html
        assert "<!--" not in html
    assert "<p>Before</p>" in result


@pytest.mark.parametrize(
    "html",
    [
        "<h2>Raduno</h2><p>Partenza alle <b>9</b>, <i>pranzo</i> &amp; rientro.</p>",
        "<ul><li>L'Aquila</li><li>Forlì – Cesena</li></ul><hr>",
        '<p>Info: <a href="mailto:info@club.example">scrivi</a>, <a href="/en/map/">map</a></p>',
        '<table><tbody><tr><td colspan="2">1 &lt; 2</td></tr></tbody></table>',
        "Plain text, 100% \"quoted\"",
    ],
)
def test_ordinary_html_is_not_changed(html):
    assert sanitize_html(html) == html


# ──────────────────────────────────────────────────────────────────────
# 4. Key generation
# ──────────────────────────────────────────────────────────────────────


class TestKeyGeneration:
    """Tests for federation API key generation."""

    def test_public_key_prefix(self):
        assert generate_public_key().startswith("pk_")

    def test_secret_key_prefix(self):
        assert generate_secret_key().startswith("sk_")

    def test_public_key_unique(self):
        k1 = generate_public_key()
        k2 = generate_public_key()
        assert k1 != k2

    def test_secret_key_longer_than_public(self):
        pk = generate_public_key()
        sk = generate_secret_key()
        assert len(sk) > len(pk)

    def test_generated_values_fit_the_model_fields(self):
        from apps.federation.models import FederatedClub

        for name, value in [
            ("inbound_key", generate_public_key()),
            ("outbound_key", generate_public_key()),
            ("inbound_secret", generate_secret_key()),
            ("outbound_secret", generate_secret_key()),
        ]:
            assert len(value) <= FederatedClub._meta.get_field(name).max_length, name
