"""Every form that collects personal data leads to the privacy page."""

import re
from pathlib import Path

import pytest
from django.conf import settings
from wagtail.models import Page, Site

from apps.factories import ClubUserFactory, EventPageFactory, PrivacyPageFactory
from apps.members.models import MembersAreaPage
from apps.mutual_aid.models import MutualAidPage
from apps.website.models import AboutPage, NewsletterPage, SiteSettings

TEMPLATES = Path(settings.BASE_DIR) / "templates"
POST_FORM = re.compile(r"""<form\b[^>]*\bmethod=["']?post\b""", re.IGNORECASE)
INCLUDE = re.compile(r"""\{%\s*include\s+["']([^"']+)["']""")
LINK = re.compile(r"\{%\s*privacy_link\s*%\}|\{\{\s*privacy_url\s*\}\}")

#: Forms for the staff, in the admin.
STAFF = ("admin/", "core/admin/", "events/admin/", "website/admin/")

#: The other forms without the link, and why they need none. A new form is either here or has
#: {% privacy_link %} next to its button.
WITHOUT = {
    # A button about something that the site already has: nothing is typed.
    "account/aid_off.html": "deletes the details of the roadside help",
    "account/includes/deletion_state.html": "asks for the deletion, or takes the request back",
    "account/logout.html": "ends the login",
    "account/my_data.html": "downloads the data, and the page speaks only about them",
    "account/request_detail.html": "takes a membership request back",
    "events/guest_cancel.html": "cancels a registration",
    "events/my_events.html": "takes an event out of the list",
    "events/my_events_archive.html": "takes an event out of the list",
    "events/my_registrations.html": "cancels a registration",
    "events/includes/choose_payment.html": "how to pay, after the form of the registration",
    "federation/includes/interest_buttons.html": "interest in an event; the comments below have it",
    "mutual_aid/includes/open_requests.html": "who can ask for help: yes or no",
    "website/newsletter_confirm.html": "confirms the address of the form that has the link",
    "website/newsletter_unsubscribe_link.html": "leaves the newsletter",
    "website/pages/event_detail_page.html": "saves an event in the list",
    "website/uploads/my_uploads.html": "keeps or deletes the place of a photo sent before",
    # A choice about what to show or to receive.
    "account/privacy.html": "what the other members see",
    "notifications/unsubscribe.html": "receives fewer emails",
    # Only to know who it is: the same data that the site already has.
    "account/login.html": "login",
    "account/password_reset.html": "a new password",
    "account/reauthenticate.html": "the password again",
    "mfa/authenticate.html": "the second step of the login",
    "mfa/reauthenticate.html": "the second step again",
    "website/newsletter_unsubscribe.html": "the address to take out",
    # The second step: a key of the device, nothing about the person.
    "mfa/includes/passkey_form.html": "a passkey",
    "mfa/recovery_codes/generate.html": "new codes",
    "mfa/totp/activate_form.html": "turns the second step on",
    "mfa/totp/deactivate_form.html": "turns the second step off",
    "mfa/webauthn/add_form.html": "a passkey",
    "mfa/webauthn/authenticator_confirm_delete.html": "deletes a passkey",
    "mfa/webauthn/edit_form.html": "the name of a passkey",
    # A search: nothing is kept.
    "mutual_aid/mutual_aid_page.html": "a search, and a line says where the words go",
    "search/search_results.html": "a search",
    # For the staff, or for who tries a demo site.
    "includes/demo_enter.html": "enters a demo site with a shared account",
    "includes/theme_trial_bar.html": "the staff try a theme",
    "website/uploads/moderation_queue.html": "the staff publish or refuse a photo",
}


def _text(name):
    path = TEMPLATES / name
    return path.read_text() if path.exists() else ""


def _has_link(name):
    """In the template, or in one that it includes."""
    text = _text(name)
    return bool(LINK.search(text)) or any(_has_link(other) for other in INCLUDE.findall(text))


def _forms():
    """The templates of the site that send data."""
    names = {str(path.relative_to(TEMPLATES)) for path in TEMPLATES.rglob("*.html")}
    return {
        name for name in names if not name.startswith(STAFF) and POST_FORM.search(_text(name))
    }


# ── Every template ─────────────────────────────────────────────────────────


def test_every_form_has_the_link_or_a_reason():
    without = {name for name in _forms() if not _has_link(name)}

    assert without == set(WITHOUT), (
        "A form that collects personal data needs {% privacy_link %} next to its button. "
        "The others go in WITHOUT, with the reason."
    )


def test_the_forms_that_collect_personal_data_are_found():
    """So that the test above cannot pass because it reads nothing."""
    assert {
        "account/signup.html",
        "account/profile.html",
        "account/membership_request.html",
        "account/submit_contribution.html",
        "account/aid.html",
        "account/notifications.html",
        "events/register.html",
        "federation/includes/comments_section.html",
        "mutual_aid/ask_for_help.html",
        "mutual_aid/contact_form.html",
        "website/blocks/newsletter_signup_block.html",
        "website/newsletter_subscribe.html",
        "website/pages/contact_page.html",
        "website/uploads/upload_photo.html",
        "website/verification/verify_member.html",
    } <= {name for name in _forms() if _has_link(name)}


# ── What the person sees ───────────────────────────────────────────────────


@pytest.fixture
def addresses():
    """The pages with a form, by name."""
    club = SiteSettings.for_site(Site.objects.get(is_default_site=True))
    club.newsletter_enabled = club.mutual_aid_enabled = True
    club.save()
    home = Page.objects.get(depth=2)
    area = home.add_child(instance=MembersAreaPage(title="Members", slug="members")).url
    letters = home.add_child(instance=NewsletterPage(title="Letters", slug="letters")).url
    home.add_child(instance=MutualAidPage(title="Help", slug="help"))
    return {
        "signup": "/en/account/signup/",
        "profile": f"{area}profile/",
        "aid": f"{area}aid/",
        "notifications": f"{area}notifications/preferences/",
        "registration": f"{EventPageFactory().url}register/",
        "newsletter": f"{letters}subscribe/",
        "newsletter block": home.add_child(
            instance=AboutPage(title="About", slug="about", body=[("newsletter_signup", {})])
        ).url,
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    "name",
    ["signup", "newsletter", "newsletter block", "registration", "profile", "aid", "notifications"],
)
def test_the_form_leads_to_the_page(client, addresses, name):
    if name in ("profile", "aid", "notifications"):
        client.force_login(ClubUserFactory(is_active=True))
    assert 'class="privacy-link"' not in client.get(addresses[name]).text

    page = PrivacyPageFactory()
    answer = client.get(addresses[name])

    assert answer.status_code == 200
    assert f'How we handle your data: <a href="{page.url}">privacy policy</a>.' in answer.text


@pytest.mark.django_db
def test_a_page_in_the_drafts_gets_no_link(client, addresses):
    PrivacyPageFactory().unpublish()

    assert 'class="privacy-link"' not in client.get(addresses["signup"]).text
