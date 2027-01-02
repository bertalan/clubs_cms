"""
Two-step verification at login: who needs it, every way in, and the way back in.

The pages and the codes are those of django-allauth; the rules are in two_step.py.
"""

import logging
import re
import time
from datetime import timedelta

import pytest
from allauth.account.models import EmailAddress
from allauth.mfa.models import Authenticator
from allauth.mfa.totp.internal.auth import TOTP, format_hotp_value, hotp_value
from django.contrib import admin
from django.contrib.auth import SESSION_KEY
from django.contrib.auth.models import Permission
from django.core.management import CommandError, call_command
from django.db import transaction
from django.urls import URLPattern, URLResolver, get_resolver, reverse
from django.utils import timezone

from apps.factories import ClubUserFactory
from apps.members import checks, two_step
from apps.members.tests.soft_passkey import SoftPasskey

pytestmark = pytest.mark.django_db

PASSWORD = "right-password"
SECRET = "JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP"
HOME = "/admin/"
# The logins that ask for a username and a password, with the name of the first field.
LOGINS = {
    "account_login": "login",
    "wagtailadmin_login": "username",
    "admin:login": "username",
    "wagtailcore_login": "username",
}
# The Django admin refuses ordinary members before any second step.
MEMBER_LOGINS = [view for view in LOGINS if view != "admin:login"]


@pytest.fixture(autouse=True)
def required(settings):
    settings.STAFF_TWO_STEP = "required"
    settings.DEMO_SITE = False


@pytest.fixture(autouse=True)
def commits(monkeypatch):
    """A test never commits: do at once what waits for the commit in the same request."""
    monkeypatch.setattr(transaction, "on_commit", lambda function, **options: function())


def make_user(username, **data):
    user = ClubUserFactory(username=username, email=f"{username}@example.com", **data)
    user.set_password(PASSWORD)
    user.save()
    EmailAddress.objects.create(user=user, email=user.email, verified=True, primary=True)
    return user


@pytest.fixture
def boss():
    return make_user("boss", is_staff=True, is_superuser=True)


@pytest.fixture
def ada():
    return make_user("ada")


def app_code(secret=SECRET, steps=0):
    """The code that an app shows now, or some steps of 30 seconds later."""
    return format_hotp_value(hotp_value(secret, int(time.time()) // 30 + steps))


def turn_on(user):
    """Two-step verification with an app that has SECRET."""
    return TOTP.activate(user, SECRET).instance


def log_in(client, user, view="account_login", **data):
    return client.post(
        reverse(view), {LOGINS[view]: user.username, "password": PASSWORD, **data}
    )


def is_in(client):
    return SESSION_KEY in client.session


def confirm_password(client, response):
    """Answer the page that asks for the password again, if there is one."""
    if response.status_code == 302 and reverse("account_reauthenticate") in response.url:
        response = client.post(response.url, {"password": PASSWORD})
    return response


def set_up_app(client):
    """Turn it on as a person does, and return the secret and the last answer."""
    address = reverse("mfa_activate_totp")
    confirm_password(client, client.get(address))
    page = client.get(address)
    assert page.status_code == 200
    secret = page.context["form"].secret
    return secret, client.post(address, {"code": app_code(secret)})


# ── Every way in ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("view", LOGINS)
def test_the_password_alone_does_not_log_in(client, boss, view):
    turn_on(boss)

    response = log_in(client, boss, view)

    assert response.url == reverse("mfa_authenticate")
    assert not is_in(client)
    assert client.get(HOME).url.startswith(reverse("wagtailadmin_login"))


@pytest.mark.parametrize("view", LOGINS)
def test_the_code_completes_the_login_and_opens_the_admin(client, boss, view):
    turn_on(boss)
    log_in(client, boss, view, next=HOME)
    before = client.session.session_key

    response = client.post(reverse("mfa_authenticate"), {"code": app_code()})

    assert response.url == HOME
    assert is_in(client)
    assert client.session.session_key != before
    assert client.get(HOME).status_code == 200


@pytest.mark.parametrize("view", LOGINS)
def test_a_wrong_code_does_not_log_in(client, boss, view):
    turn_on(boss)
    log_in(client, boss, view)

    response = client.post(reverse("mfa_authenticate"), {"code": "000000"})

    assert response.context["form"].errors["code"]
    assert not is_in(client)


@pytest.mark.parametrize("view", MEMBER_LOGINS)
def test_ordinary_members_who_turned_it_on_are_asked_everywhere(client, ada, view):
    turn_on(ada)

    assert log_in(client, ada, view).url == reverse("mfa_authenticate")
    assert not is_in(client)


@pytest.mark.parametrize("view", MEMBER_LOGINS)
def test_ordinary_members_are_never_forced(client, ada, view):
    response = log_in(client, ada, view)

    assert is_in(client)
    assert "/2fa/" not in response.url


def test_a_password_reset_by_email_asks_for_the_code(client, boss, run_jobs, mailoutbox):
    turn_on(boss)
    client.post(reverse("account_reset_password"), {"email": boss.email})
    run_jobs()
    link = re.search(r"https?://[^/]+(/\S+)", mailoutbox[0].body)[1]
    form = client.get(link).url
    new = "another-good-password"

    response = client.post(form, {"password1": new, "password2": new})

    assert response.url == reverse("mfa_authenticate")
    assert not is_in(client)


def test_the_password_reset_of_the_admin_does_not_log_in(
    client, boss, run_jobs, mailoutbox
):
    turn_on(boss)
    client.post("/admin/password_reset/", {"email": boss.email})
    run_jobs()
    link = re.search(r"https?://[^/]+(/\S+)", mailoutbox[0].body)[1]
    form = client.get(link).url
    new = "another-good-password"

    client.post(form, {"new_password1": new, "new_password2": new})

    boss.refresh_from_db()
    assert boss.check_password(new)
    assert not is_in(client)


@pytest.mark.parametrize("home", [HOME, "/django-admin/"])
def test_an_open_session_needs_the_code_for_the_admin(client, boss, home):
    """Opened before the person turned it on, or in another browser."""
    turn_on(boss)
    client.force_login(boss)
    before = client.session.session_key

    page = client.get(home).url
    assert page.startswith(reverse("mfa_reauthenticate"))
    response = client.post(page, {"code": app_code()})

    assert response.url == home
    assert client.session.session_key != before
    assert client.get(home).status_code == 200


@pytest.mark.parametrize(
    "view", ["mfa_deactivate_totp", "mfa_add_webauthn", "mfa_generate_recovery_codes"]
)
def test_an_open_session_cannot_use_the_password_in_place_of_the_code(client, boss, view):
    turn_on(boss)
    client.force_login(boss)

    asked = client.get(reverse(view)).url
    by_password = client.post(reverse("account_reauthenticate"), {"password": PASSWORD})

    assert asked.startswith(reverse("mfa_reauthenticate"))
    assert by_password.url.startswith(reverse("mfa_reauthenticate"))
    assert client.get(reverse(view)).status_code == 302


def test_a_removed_phone_closes_the_admin_in_its_sessions(client, boss):
    phone = turn_on(boss)
    log_in(client, boss)
    client.post(reverse("mfa_authenticate"), {"code": app_code()})
    assert client.get(HOME).status_code == 200

    phone.delete()
    turn_on(boss)

    assert client.get(HOME).url.startswith(reverse("mfa_reauthenticate"))


def test_who_is_logged_in_can_log_in_as_somebody_else(client, ada, boss):
    turn_on(boss)
    client.force_login(ada)

    log_in(client, boss, "wagtailadmin_login")
    client.post(reverse("mfa_authenticate"), {"code": app_code()})

    assert client.session[SESSION_KEY] == str(boss.pk)


def test_the_login_of_the_django_admin_still_refuses_members(client, ada):
    response = log_in(client, ada, "admin:login")

    assert response.context["form"].errors
    assert not is_in(client)


# The addresses that work before the login. The others belong to the admin.
OPEN = ("login/", "logout/", "password_reset/", "jsi18n/", "sprite/")


def admin_views():
    """Every address of the two admins that needs no argument, and one for the rest."""

    def walk(patterns, prefix):
        for pattern in patterns:
            route = prefix + str(pattern.pattern)
            if isinstance(pattern, URLResolver):
                yield from walk(pattern.url_patterns, route)
            elif isinstance(pattern, URLPattern) and not re.search(r"[<(^\\*]", route):
                yield "/" + route

    tops = [p for p in get_resolver().url_patterns if str(p.pattern) in ("admin/", "django-admin/")]
    assert len(tops) == 2
    found = {address for top in tops for address in walk(top.url_patterns, str(top.pattern))}
    found = {a for a in found if not a.split("admin/", 1)[1].startswith(OPEN)}
    return sorted(found | {"/admin/pages/1/edit/", "/django-admin/members/clubuser/1/change/"})


def test_every_page_of_the_admin_sends_to_the_set_up(client, boss):
    client.force_login(boss)
    addresses = admin_views()
    assert len(addresses) > 100

    passed = [
        address
        for address in addresses
        for response in [client.get(address)]
        if response.status_code != 302 or response.url != reverse("mfa_index")
    ]

    assert passed == []


@pytest.mark.parametrize("address", ["/admin/login/", "/admin/jsi18n/", "/admin/sprite/"])
def test_what_the_login_page_needs_stays_open(client, boss, address):
    client.force_login(boss)

    assert reverse("mfa_index") not in client.get(address).get("Location", "")


def test_a_person_can_log_out_before_the_second_step(client, boss):
    client.force_login(boss)

    client.post(reverse("wagtailadmin_logout"))

    assert not is_in(client)


def test_editors_without_the_staff_flag_need_it_too(client, wagtail_editor):
    client.force_login(wagtail_editor)

    assert not wagtail_editor.is_staff
    assert client.get(HOME).url == reverse("mfa_index")


@pytest.fixture
def wagtail_editor():
    from django.contrib.auth.models import Group

    user = make_user("editor")
    user.groups.add(Group.objects.get(name="Editors"))
    return user


# ── The functions of the staff on the public pages ─────────────────────────


@pytest.fixture
def staff_pages():
    """The pages with data of others that open to the staff, and a photo on hold."""
    from wagtail.models import Page

    from apps.website.models import GalleryPage

    home = Page.objects.get(depth=2)
    gallery = home.add_child(instance=GalleryPage(title="Gallery", slug="gallery"))
    return {
        "queue": gallery.url + gallery.reverse_subpage("moderation_queue"),
        "approve": gallery.url + gallery.reverse_subpage("approve_photo", kwargs={"pk": 1}),
        "reject": gallery.url + gallery.reverse_subpage("reject_photo", kwargs={"pk": 1}),
        "verify": reverse("website:verify_member"),
    }


@pytest.mark.parametrize("name", ["queue", "approve", "reject", "verify"])
def test_the_staff_pages_of_the_site_need_it_too(client, boss, staff_pages, name):
    client.force_login(boss)
    send = client.post if name in ("approve", "reject") else client.get
    back = staff_pages["queue" if name in ("approve", "reject") else name]

    assert send(staff_pages[name]).url == reverse("mfa_index")
    assert client.session[two_step.NEXT] == back

    turn_on(boss)
    assert send(staff_pages[name]).url.startswith(reverse("mfa_reauthenticate"))


def test_a_photo_on_hold_needs_it_too(client, boss, photo_on_hold):
    client.force_login(boss)
    assert client.get(photo_on_hold).url == reverse("mfa_index")

    enter(client, boss)
    assert client.get(photo_on_hold).status_code == 200


@pytest.fixture
def photo_on_hold(ada):
    from io import BytesIO

    from django.core.files.uploadedfile import SimpleUploadedFile
    from PIL import Image

    from apps.website.models.uploads import PhotoUpload

    data = BytesIO()
    Image.new("RGB", (4, 4)).save(data, format="JPEG")
    upload = PhotoUpload.objects.create(
        uploaded_by=ada, file=SimpleUploadedFile("a.jpg", data.getvalue())
    )
    return reverse("photo_upload_preview", args=[upload.pk])


# ── The set up ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("view", LOGINS)
def test_the_login_of_staff_leads_to_the_set_up(client, boss, view):
    response = log_in(client, boss, view, next="/admin/pages/")

    assert response.url == reverse("mfa_index")
    page = client.get(response.url).text
    assert reverse("mfa_activate_totp") in page
    assert reverse("mfa_add_webauthn") in page


def test_from_the_password_to_the_admin_with_an_app(client, boss, mailoutbox):
    log_in(client, boss, "wagtailadmin_login", next="/admin/pages/")
    before = client.session.session_key

    secret, response = set_up_app(client)

    assert response.url == reverse("mfa_view_recovery_codes")
    assert client.session.session_key != before
    page = client.get(response.url)
    assert 'href="/admin/pages/"' in page.text
    assert client.get("/admin/pages/").status_code in (200, 302)
    assert client.get(HOME).status_code == 200
    [email] = mailoutbox
    assert email.to == [boss.email]


def test_the_set_up_page_shows_the_secret_as_text_and_as_a_drawing_of_the_site(client, ada):
    client.force_login(ada)
    confirm_password(client, client.get(reverse("mfa_activate_totp")))

    page = client.get(reverse("mfa_activate_totp"))

    secret = page.context["form"].secret
    assert re.sub(r"\s", "", re.search(r'id="two-step-secret"[^>]*>(.*?)<', page.text, re.S)[1]) == secret
    assert 'src="data:image/svg+xml;base64,' in page.text


@pytest.mark.parametrize("address", ["mfa_activate_totp", "mfa_add_webauthn"])
def test_the_set_up_asks_for_the_password_again(client, ada, address):
    client.force_login(ada)

    assert client.get(reverse(address)).url.startswith(reverse("account_reauthenticate"))


def test_staff_with_an_address_never_confirmed_can_set_it_up(client, boss):
    """Like the first superuser of a site that cannot send emails yet."""
    EmailAddress.objects.filter(user=boss).update(verified=False)
    client.force_login(boss)

    _, response = set_up_app(client)

    assert response.url == reverse("mfa_view_recovery_codes")


@pytest.mark.parametrize("address", ["mfa_activate_totp", "mfa_add_webauthn"])
def test_members_with_an_address_never_confirmed_cannot(client, ada, address):
    """The owner of the address could no longer take the account back."""
    EmailAddress.objects.filter(user=ada).update(verified=False)
    client.force_login(ada)

    assert client.get(reverse(address)).url == reverse("mfa_index")
    assert reverse(address) not in client.get(reverse("mfa_index")).text


# ── The setting of the site ────────────────────────────────────────────────


def test_optional_forces_nobody_but_asks_who_turned_it_on(client, settings, boss):
    settings.STAFF_TWO_STEP = "optional"
    client.force_login(boss)
    assert client.get(HOME).status_code == 200

    turn_on(boss)

    assert client.get(HOME).url.startswith(reverse("mfa_reauthenticate"))


def test_before_the_date_the_admin_opens_and_says_what_is_coming(client, settings, boss):
    day = timezone.localdate() + timedelta(days=10)
    settings.STAFF_TWO_STEP = day.isoformat()
    client.force_login(boss)

    page = client.get(HOME)

    assert page.status_code == 200
    assert reverse("mfa_index") in page.text


def test_from_the_date_it_is_required(client, settings, boss):
    settings.STAFF_TWO_STEP = timezone.localdate().isoformat()
    client.force_login(boss)

    assert client.get(HOME).url == reverse("mfa_index")


def test_a_value_with_a_mistake_is_reported_and_does_not_open_the_admin(
    client, settings, boss
):
    settings.STAFF_TWO_STEP = "2027-02-31"
    client.force_login(boss)

    [error] = checks.staff_two_step_is_known(None)

    assert error.id == "members.E001"
    assert client.get(HOME).url == reverse("mfa_index")


@pytest.mark.parametrize("value", ["required", "optional", "2027-02-28"])
def test_the_good_values_have_no_error(settings, value):
    settings.STAFF_TWO_STEP = value

    assert checks.staff_two_step_is_known(None) == []


def test_new_sites_require_it():
    from clubcms.settings import base

    assert base.STAFF_TWO_STEP == "required"


def test_nobody_can_take_over_a_shared_demo_account(client, settings):
    """Several visitors know its password: the first phone would lock out the others."""
    settings.DEMO_SITE = True
    demo = make_user("demo_lucia", is_staff=True)
    demo.user_permissions.add(Permission.objects.get(codename="access_admin"))
    client.force_login(demo)

    assert client.get(HOME).status_code == 200
    assert client.get(reverse("mfa_activate_totp")).url == reverse("mfa_index")
    assert reverse("mfa_activate_totp") not in client.get(reverse("mfa_index")).text


def test_the_other_staff_of_a_demo_site_need_it(client, settings, boss):
    settings.DEMO_SITE = True
    client.force_login(boss)

    assert client.get(HOME).url == reverse("mfa_index")


def test_a_form_with_files_does_not_skip_it_on_a_demo_site(client, settings, boss):
    """The middleware of the demo runs the view of such a form by itself."""
    settings.DEMO_SITE = True
    client.force_login(boss)

    response = client.post(reverse("wagtailadmin_explore_root"), {"field": "text"})

    assert response.request["CONTENT_TYPE"].startswith("multipart")
    assert response.status_code == 302 and response.url == reverse("mfa_index")


# ── Recovery codes ─────────────────────────────────────────────────────────


@pytest.fixture
def codes(client, ada):
    """The recovery codes of Ada, read on the page that shows them."""
    client.force_login(ada)
    _, response = set_up_app(client)
    page = client.get(response.url)
    assert "no-store" in page["Cache-Control"]
    shown = re.findall(r"<li><code>([\d ]+)</code></li>", page.text)
    assert len(shown) == 10
    return shown


def test_recovery_codes_are_shown_once(client, codes):
    again = client.get(reverse("mfa_view_recovery_codes")).text

    assert not any(code in again for code in codes)
    assert reverse("mfa_generate_recovery_codes") in again


def test_a_recovery_code_works_once(client, ada, codes):
    for expected in [True, False]:
        client.logout()
        log_in(client, ada)
        client.post(reverse("mfa_authenticate"), {"code": codes[0]})
        assert is_in(client) is expected


def test_new_recovery_codes_replace_the_old_ones(client, ada, codes, mailoutbox):
    mailoutbox.clear()

    response = client.post(reverse("mfa_generate_recovery_codes"))

    new = re.findall(r"<li><code>([\d ]+)</code></li>", client.get(response.url).text)
    assert len(new) == 10 and not set(new) & set(codes)
    assert len(mailoutbox) == 1
    client.logout()
    log_in(client, ada)
    client.post(reverse("mfa_authenticate"), {"code": codes[0]})
    assert not is_in(client)


def test_who_entered_with_a_recovery_code_stays_in_after_making_new_ones(client, boss):
    client.force_login(boss)
    _, response = set_up_app(client)
    code = re.search(r"<li><code>([\d ]+)</code></li>", client.get(response.url).text)[1]
    client.logout()
    log_in(client, boss)
    client.post(reverse("mfa_authenticate"), {"code": code})
    confirm_password(client, client.get(reverse("mfa_generate_recovery_codes")))

    client.post(reverse("mfa_generate_recovery_codes"))

    assert client.get(HOME).status_code == 200


# ── Turning it off ─────────────────────────────────────────────────────────


def test_turning_it_off_needs_the_password_and_sends_an_email(client, boss, mailoutbox):
    turn_on(boss)
    log_in(client, boss)
    client.post(reverse("mfa_authenticate"), {"code": app_code()})
    address = reverse("mfa_deactivate_totp")

    asked = client.post(address)
    assert two_step.is_on(boss)
    confirm_password(client, asked)
    client.post(address)

    assert not two_step.is_on(boss)
    [email] = mailoutbox
    assert email.to == [boss.email]
    assert client.get(HOME).url == reverse("mfa_index")


def test_the_emails_reach_who_has_no_address_in_allauth(client, boss, mailoutbox):
    """Like createsuperuser, which writes only the address of the account."""
    EmailAddress.objects.filter(user=boss).delete()
    client.force_login(boss)

    set_up_app(client)

    assert [email.to for email in mailoutbox] == [[boss.email]]


def test_an_email_that_does_not_leave_does_not_stop_the_set_up(
    client, boss, settings, caplog
):
    settings.EMAIL_BACKEND = "apps.members.tests.test_two_step.BrokenEmail"
    client.force_login(boss)

    _, response = set_up_app(client)

    assert response.url == reverse("mfa_view_recovery_codes")
    assert boss.email not in caplog.text
    assert "OSError" in caplog.text


class BrokenEmail:
    def __init__(self, *args, **kwargs):
        pass

    def send_messages(self, messages):
        raise OSError(f"refused: {messages[0].to}")


def test_a_password_change_still_sends_no_email(client, ada, mailoutbox):
    client.force_login(ada)
    new = "another-good-password"

    client.post(
        reverse("account_change_password"),
        {"oldpassword": PASSWORD, "password1": new, "password2": new},
    )

    ada.refresh_from_db()
    assert ada.check_password(new)
    assert mailoutbox == []


# ── Limits, secrets and logs ───────────────────────────────────────────────


def test_wrong_codes_have_a_limit_from_any_address(client, boss, settings):
    settings.ACCOUNT_RATE_LIMITS = {"login_failed": "100/m/ip,3/m/key"}
    settings.TRUSTED_PROXY_IPS = ["127.0.0.1"]
    turn_on(boss)
    log_in(client, boss)
    address = reverse("mfa_authenticate")

    for n in range(3):
        client.post(address, {"code": "000000"}, HTTP_X_REAL_IP=f"203.0.113.{n}")
    client.post(address, {"code": app_code()}, HTTP_X_REAL_IP="203.0.113.9")

    assert not is_in(client)


def test_the_limit_holds_for_an_open_session_too(client, boss, settings):
    settings.ACCOUNT_RATE_LIMITS = {"login_failed": "100/m/ip,3/m/key"}
    turn_on(boss)
    client.force_login(boss)
    page = client.get(HOME).url

    for _ in range(3):
        client.post(page, {"code": "000000"})
    client.post(page, {"code": app_code()})

    assert client.get(HOME).status_code == 302


def test_a_code_works_once(client, boss):
    turn_on(boss)
    code = app_code()
    for expected in [True, False]:
        client.logout()
        log_in(client, boss)
        client.post(reverse("mfa_authenticate"), {"code": code})
        assert is_in(client) is expected


@pytest.mark.parametrize("steps, accepted", [(-1, True), (1, True), (-3, False), (3, False)])
def test_a_slow_person_or_clock_is_accepted_within_one_code(client, boss, steps, accepted):
    turn_on(boss)
    log_in(client, boss)

    client.post(reverse("mfa_authenticate"), {"code": app_code(steps=steps)})

    assert is_in(client) is accepted


def test_the_database_does_not_hold_the_secrets_in_clear(client, ada):
    client.force_login(ada)
    secret, _ = set_up_app(client)

    data = {a.type: a.data for a in Authenticator.objects.filter(user=ada)}

    assert secret not in str(data)
    assert data["totp"]["secret"].startswith("gAAAA")
    assert data["recovery_codes"]["seed"].startswith("gAAAA")


def test_a_secret_made_with_the_earlier_key_works_while_the_site_keeps_that_key(
    client, boss, settings
):
    turn_on(boss)
    settings.SECRET_KEY_FALLBACKS = [settings.SECRET_KEY]
    settings.SECRET_KEY = "a-new-secret-key"
    log_in(client, boss)

    client.post(reverse("mfa_authenticate"), {"code": app_code()})

    assert is_in(client)


def test_a_secret_that_cannot_be_read_accepts_no_code(client, boss, settings, caplog):
    turn_on(boss)
    settings.SECRET_KEY = "a-new-secret-key"
    log_in(client, boss)

    for code in [app_code(), format_hotp_value(hotp_value("", int(time.time()) // 30))]:
        response = client.post(reverse("mfa_authenticate"), {"code": code})
        assert response.status_code == 200

    assert not is_in(client)
    assert "SECRET_KEY" in caplog.text


def test_the_logs_hold_no_code_and_no_secret(client, boss, caplog):
    caplog.set_level(logging.DEBUG)
    client.force_login(boss)
    secret, response = set_up_app(client)
    shown = re.findall(r"<li><code>([\d ]+)</code></li>", client.get(response.url).text)
    client.logout()
    log_in(client, boss)
    client.post(reverse("mfa_authenticate"), {"code": "123987"})
    client.post(reverse("mfa_authenticate"), {"code": shown[0]})
    assert is_in(client)
    # The SQL of the tests is not a log of the site.
    text = "\n".join(
        r.getMessage() for r in caplog.records if r.name != "django.db.backends"
    )

    assert not [s for s in [secret, "123987", *shown, PASSWORD] if s in text]


def test_the_django_admin_does_not_show_the_methods_of_the_accounts():
    assert not admin.site.is_registered(Authenticator)


# ── Passkeys ───────────────────────────────────────────────────────────────

HOST = "club.example.org"


@pytest.fixture
def passkey(client, boss):
    """A passkey of the boss, added at HOST as a browser does."""
    client.defaults["HTTP_HOST"] = HOST
    client.force_login(boss)
    address = reverse("mfa_add_webauthn")
    confirm_password(client, client.get(address))
    key = SoftPasskey(HOST)

    response = client.post(
        address, {"name": "Phone", "credential": key.create(client.get(address).text)}
    )

    assert response.url == reverse("mfa_view_recovery_codes")
    assert client.get(HOME).status_code == 200
    client.logout()
    return key


def test_a_passkey_completes_the_login(client, boss, passkey):
    log_in(client, boss, "wagtailadmin_login")
    page = client.get(reverse("mfa_authenticate")).text

    client.post(reverse("mfa_authenticate"), {"credential": passkey.get(page)})

    assert is_in(client)
    assert client.get(HOME).status_code == 200


def test_an_open_session_can_use_the_passkey(client, boss, passkey):
    client.force_login(boss)
    address = client.get(HOME).url
    assert address.startswith(reverse("mfa_reauthenticate_webauthn"))

    response = client.post(address, {"credential": passkey.get(client.get(address).text)})

    assert response.url == HOME
    assert client.get(HOME).status_code == 200


def test_the_answer_of_a_passkey_works_once(client, boss, passkey):
    log_in(client, boss)
    answer = passkey.get(client.get(reverse("mfa_authenticate")).text)
    client.post(reverse("mfa_authenticate"), {"credential": answer})
    client.logout()
    log_in(client, boss)
    client.get(reverse("mfa_authenticate"))

    client.post(reverse("mfa_authenticate"), {"credential": answer})

    assert not is_in(client)


def test_another_passkey_does_not_log_in(client, boss, passkey):
    log_in(client, boss)
    stranger = SoftPasskey(HOST)
    stranger.id = passkey.id
    page = client.get(reverse("mfa_authenticate")).text

    client.post(reverse("mfa_authenticate"), {"credential": stranger.get(page)})

    assert not is_in(client)


def test_a_passkey_works_with_and_without_www(client, boss, passkey):
    client.logout()
    client.defaults["HTTP_HOST"] = f"www.{HOST}"
    passkey.origin = f"https://www.{HOST}"
    log_in(client, boss)
    address = reverse("mfa_authenticate")

    client.post(address, {"credential": passkey.get(client.get(address).text)})

    assert is_in(client)


def test_a_passkey_is_not_good_when_the_site_changes_address(client, boss, passkey):
    client.defaults["HTTP_HOST"] = "new.example.org"
    log_in(client, boss)
    page = client.get(reverse("mfa_authenticate")).text

    client.post(reverse("mfa_authenticate"), {"credential": passkey.get(page)})

    assert not is_in(client)


# ── The help of an administrator and of the server ─────────────────────────


def enter(client, user):
    """A session that passed both steps."""
    client.logout()
    turn_on(user)
    log_in(client, user)
    client.post(reverse("mfa_authenticate"), {"code": app_code()})
    assert is_in(client)


def test_a_superuser_resets_another_person(client, boss, ada, mailoutbox):
    from wagtail.models import ModelLogEntry

    turn_on(ada)
    enter(client, boss)
    address = reverse("members_reset_two_step", args=[ada.pk])
    assert address in client.get(reverse("clubusers:edit", args=[ada.pk])).text
    page = client.get(address).text
    assert ada.username in page[page.index('class="nice-padding"') :]
    assert '<button type="submit" class="button no">' in page
    assert two_step.is_on(ada)

    client.post(address)

    assert not Authenticator.objects.filter(user=ada).exists()
    [email] = mailoutbox
    assert email.to == [ada.email]
    entry = ModelLogEntry.objects.filter(action=two_step.RESET_ACTION).get()
    assert (entry.object_id, entry.user) == (str(ada.pk), boss)


def test_only_superusers_reset(client, ada):
    from django.contrib.auth.models import Permission

    editor = make_user("editor", is_staff=True)
    editor.user_permissions.add(
        *Permission.objects.filter(codename__in=["access_admin", "change_clubuser"])
    )
    turn_on(ada)
    enter(client, editor)
    address = reverse("members_reset_two_step", args=[ada.pk])

    client.post(address)

    assert two_step.is_on(ada)
    page = client.get(reverse("clubusers:edit", args=[ada.pk]))
    assert page.status_code == 200
    assert address not in page.text


def test_nobody_resets_oneself_without_a_confirmation(client, boss):
    enter(client, boss)

    client.post(reverse("members_reset_two_step", args=[boss.pk]))

    assert two_step.is_on(boss)


def test_the_command_only_tells_what_it_would_do(boss, capsys, mailoutbox):
    turn_on(boss)

    call_command("reset_two_step_verification", "boss")

    assert two_step.is_on(boss)
    assert mailoutbox == []
    assert "--apply" in capsys.readouterr().out


def test_the_command_lets_a_locked_out_superuser_in(client, boss, mailoutbox):
    turn_on(boss)

    call_command("reset_two_step_verification", "boss", "--apply")

    assert not two_step.is_on(boss)
    assert [email.to for email in mailoutbox] == [[boss.email]]
    assert log_in(client, boss, "wagtailadmin_login").url == reverse("mfa_index")


def test_the_command_refuses_an_unknown_username():
    with pytest.raises(CommandError, match="nobody"):
        call_command("reset_two_step_verification", "nobody", "--apply")


# ── The pages ──────────────────────────────────────────────────────────────


@pytest.fixture
def code_page(client, ada):
    turn_on(ada)
    log_in(client, ada)
    return client.get(reverse("mfa_authenticate")).text


def test_the_code_can_be_pasted_or_filled_in_by_the_browser(code_page):
    [field] = re.findall(r'<input[^>]*name="code"[^>]*>', code_page)

    assert 'autocomplete="one-time-code"' in field
    assert "maxlength" not in field
    assert "onpaste" not in code_page
    assert f'<label for="{re.search(r"id=.([^ >]+).[ >]", field)[1]}"' in code_page


def test_a_wrong_code_is_linked_to_its_field(client, ada):
    turn_on(ada)
    log_in(client, ada)

    page = client.post(reverse("mfa_authenticate"), {"code": "000000"}).text

    [field] = re.findall(r'<input[^>]*name="code"[^>]*>', page)
    assert 'aria-invalid="true"' in field
    described = re.search(r'aria-describedby="([^"]+)"', field)[1].split()
    assert all(f'id="{name}"' in page for name in described)
    assert "Incorrect code" in page


def test_members_find_it_in_their_settings(client, ada):
    from wagtail.models import Page

    from apps.members.models import MembersAreaPage

    home = Page.objects.get(depth=2)
    area = home.add_child(instance=MembersAreaPage(title="Members", slug="members"))
    client.force_login(ada)

    assert reverse("mfa_index") in client.get(area.url + "privacy/").text
    assert reverse("mfa_activate_totp") in client.get(reverse("mfa_index")).text


@pytest.mark.parametrize("language", ["en", "it", "de", "fr", "es"])
def test_the_pages_open_in_every_language(client, ada, language):
    from django.utils.translation import override

    with override(language):
        client.force_login(ada)
        _, response = set_up_app(client)
        for name in ["mfa_view_recovery_codes", "mfa_index", "mfa_list_webauthn",
                     "mfa_generate_recovery_codes", "mfa_deactivate_totp"]:
            assert client.get(reverse(name)).status_code == 200, name
