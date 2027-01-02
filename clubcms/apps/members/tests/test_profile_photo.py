"""The member adds, changes and removes the profile photo, and chooses where it appears."""

from datetime import timedelta
from pathlib import Path

import pytest
from bs4 import BeautifulSoup
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from wagtail.images import get_image_model
from wagtail.models import Collection, Page

from apps.core import image_metadata
from apps.core.images import has_gps
from apps.core.tests.css_page import declared
from apps.factories import ClubUserFactory, ImageFactory, tagged_animation, tagged_photo
from apps.members.models import MembersAreaPage
from apps.members.retention import erase
from apps.members.tests.test_lost_updates import open_the_member
from apps.mutual_aid.models import AidPrivacySettings, MutualAidPage
from apps.mutual_aid.tests.test_who_sees_helpers import aid_page

__all__ = ["aid_page", "open_the_member"]  # fixtures

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("all_functions_on")]

WagtailImage = get_image_model()
NEXT_YEAR = timezone.localdate() + timedelta(days=300)


@pytest.fixture(autouse=True)
def folders(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.PRIVATE_MEDIA_ROOT = tmp_path / "private"
    return tmp_path


@pytest.fixture()
def area():
    home = Page.objects.filter(depth=2).first()
    return home.add_child(instance=MembersAreaPage(title="Members", slug="members"))


@pytest.fixture()
def member():
    return ClubUserFactory(
        first_name="Ada", last_name="Rossi", card_status="active", membership_expiry=NEXT_YEAR
    )


@pytest.fixture()
def profile(client, area, member):
    client.force_login(member)
    return area.url + area.reverse_subpage("profile")


def send(client, url, content=None, name="me.jpg", **data):
    values = {"first_name": "Ada", "last_name": "Rossi", "country": "IT", **data}
    if content:
        values["new_photo"] = SimpleUploadedFile(name, content)
    return client.post(url, values)


def soup(response):
    return BeautifulSoup(response.content, "html.parser")


def on_disk(folders):
    return sorted(path.name for path in folders.rglob("*") if path.is_file())


def photo_of(member):
    member.refresh_from_db()
    return member.photo



# ---------------------------------------------------------------------------
# Adding
# ---------------------------------------------------------------------------


def test_the_member_adds_a_photo(client, profile, member, folders):
    assert soup(client.get(profile)).select_one("input[type=file][name=new_photo]")

    response = send(client, profile, tagged_photo(), city="Bergamo")

    assert response.status_code == 302
    photo = photo_of(member)
    assert (photo.uploaded_by_user, member.city) == (member, "Bergamo")
    # Nothing in the library of the staff says whose it is, and nothing where it was taken.
    assert "Ada" not in photo.title and "me" not in Path(photo.file.name).stem
    with photo.file.open("rb") as file:
        assert not has_gps(file)
    page = soup(client.get(profile))
    assert page.select_one(".page-account-profile__photo")
    assert page.select_one("[name=remove_photo]")


def test_the_page_says_that_the_photo_can_be_online_at_once(client, profile):
    """Who turned on the directory or the public profile before had no photo to show."""
    help_text = soup(client.get(profile)).select_one("#id_new_photo_helptext").text

    assert "only where you allow it" in help_text
    assert "If you have already turned them on, it appears there at once." in help_text


def test_the_page_sends_the_file(client, profile):
    form = soup(client.get(profile)).select_one(".page-account-profile__form")

    assert form["enctype"] == "multipart/form-data"


@pytest.mark.parametrize("content", [b"no picture at all", b"<svg xmlns='http://x'/>"])
def test_what_is_not_a_photo_is_an_error_of_the_field(client, profile, member, folders, content):
    response = send(client, profile, content)

    assert response.status_code == 200
    assert response.context["form"].errors["new_photo"]
    assert photo_of(member) is None
    assert not on_disk(folders)


def test_a_photo_too_large_is_refused(client, profile, member, settings):
    settings.PHOTO_MAX_PIXELS = 10

    assert send(client, profile, tagged_photo()).context["form"].errors["new_photo"]
    assert photo_of(member) is None


def test_an_animation_that_would_stop_asks_first(client, profile, member, folders, monkeypatch):
    monkeypatch.setattr(image_metadata, "MAX_PICTURES", 2)
    question = soup(send(client, profile, tagged_animation("WEBP"), name="wave.webp"))
    assert photo_of(member) is None

    token = question.select_one("[name=new_photo-held]")["value"]
    send(client, profile, **{"new_photo-held": token, "new_photo-choice-0": "go"})

    photo = photo_of(member)
    assert on_disk(folders) == [Path(photo.file.name).name]


@pytest.mark.parametrize(
    "fields, reason",
    [
        ({"membership_expiry": None}, "Your account has no membership."),
        ({"membership_expiry": timezone.localdate() - timedelta(days=2)}, "expired on"),
        ({"card_status": "suspended"}, "Your card is suspended"),
    ],
)
def test_only_an_active_member_adds_one(client, area, fields, reason):
    """The site shows it at once, and nobody checks it before. Removing is for everybody."""
    member = ClubUserFactory(
        **{"card_status": "active", "membership_expiry": NEXT_YEAR, **fields}, photo=ImageFactory()
    )
    before = member.photo
    client.force_login(member)
    url = area.url + area.reverse_subpage("profile")

    page = soup(client.get(url))
    assert not page.select_one("[name=new_photo]")
    assert reason in page.select_one(".refusal").text

    send(client, url, tagged_photo())
    assert photo_of(member) == before

    send(client, url, remove_photo="on")
    assert photo_of(member) is None


# ---------------------------------------------------------------------------
# Changing and removing
# ---------------------------------------------------------------------------


def test_saving_the_rest_leaves_the_photo(client, profile, member):
    send(client, profile, tagged_photo())
    before = photo_of(member)

    send(client, profile, city="Lecco")

    assert photo_of(member) == before


@pytest.mark.parametrize("content", [None, tagged_photo("PNG")], ids=["removed", "replaced"])
def test_the_old_photo_leaves_no_file(
    client, profile, member, folders, content, django_capture_on_commit_callbacks
):
    send(client, profile, tagged_photo())
    old = photo_of(member)
    old.get_rendition("fill-80x80")
    assert len(on_disk(folders)) == 2

    with django_capture_on_commit_callbacks(execute=True):
        send(client, profile, content, **({} if content else {"remove_photo": "on"}))

    new = photo_of(member)
    assert bool(new) == bool(content)
    assert on_disk(folders) == ([Path(new.file.name).name] if new else [])
    assert not WagtailImage.objects.filter(pk=old.pk).exists()


def _shown_by_somebody_else(photo):
    ClubUserFactory(photo=photo)


def _in_an_album(photo):
    photo.collection = Collection.get_first_root_node().add_child(name="Album")
    photo.save()


def remove(client, profile, member):
    send(client, profile, remove_photo="on")
    assert photo_of(member) is None


@pytest.mark.parametrize("use", [_shown_by_somebody_else, _in_an_album])
def test_a_photo_that_the_site_uses_elsewhere_stays(client, profile, member, use):
    send(client, profile, tagged_photo())
    photo = photo_of(member)
    use(photo)

    remove(client, profile, member)

    assert WagtailImage.objects.filter(pk=photo.pk).exists()


def test_a_photo_of_the_library_stays_in_the_library(client, profile, member):
    """Staff chose it, or the member uploaded it there as staff: a draft can use it too."""
    for photo in (ImageFactory(), ImageFactory(uploaded_by_user=member)):
        member.photo = photo
        member.save()

        remove(client, profile, member)

        assert WagtailImage.objects.filter(pk=photo.pk).exists()


@pytest.mark.parametrize("takes_another", [True, False])
def test_the_photo_that_staff_take_away_leaves_no_file(
    client, profile, member, folders, open_the_member, takes_another,
    django_capture_on_commit_callbacks,
):
    send(client, profile, tagged_photo())
    old = photo_of(member)
    other = ImageFactory() if takes_another else None
    save = open_the_member(member)

    with django_capture_on_commit_callbacks(execute=True):
        save(photo=other.pk if other else "")

    assert photo_of(member) == other
    assert not WagtailImage.objects.filter(pk=old.pk).exists()
    assert Path(old.file.name).name not in on_disk(folders)


def test_staff_who_save_something_else_leave_the_photo(client, profile, member, open_the_member):
    send(client, profile, tagged_photo())
    photo = photo_of(member)

    open_the_member(member)(city="Lecco")

    assert (photo_of(member), member.city) == (photo, "Lecco")


def test_a_photo_used_elsewhere_stays_when_staff_take_it_away(
    client, profile, member, open_the_member
):
    send(client, profile, tagged_photo())
    photo = photo_of(member)
    ClubUserFactory(photo=photo)

    open_the_member(member)(photo="")

    assert photo_of(member) is None
    assert WagtailImage.objects.filter(pk=photo.pk).exists()


def test_with_the_account_goes_what_the_member_sent_and_nothing_uses(
    client, profile, member, folders, django_capture_on_commit_callbacks
):
    photos = {}
    for name in ("left", "shown", "now"):
        send(client, profile, tagged_photo())
        photos[name] = photo_of(member)
        if name != "now":
            # Before, the photo stayed when staff changed it.
            type(member).objects.filter(pk=member.pk).update(photo=None)
    ClubUserFactory(photo=photos["shown"])
    library = ImageFactory(uploaded_by_user=member)

    with django_capture_on_commit_callbacks(execute=True):
        erase(type(member).objects.get(pk=member.pk))

    assert set(WagtailImage.objects.all()) == {photos["shown"], library}
    assert len(on_disk(folders)) == 2


def test_without_a_photo_there_is_nothing_to_remove(client, profile):
    assert not soup(client.get(profile)).select_one("[name=remove_photo]")


# ---------------------------------------------------------------------------
# Where it appears
# ---------------------------------------------------------------------------


def helper_with_photo():
    member = ClubUserFactory(
        display_name="Night Rider",
        card_status="active",
        membership_expiry=NEXT_YEAR,
        photo=ImageFactory(),
        aid_available=True,
        aid_location_city="Bergamo",
    )
    WagtailImage.objects.update(uploaded_by_user=member)
    member.photo.refresh_from_db()
    return member


def shown(client, url, photo):
    """Whether the page has the photo. None without the page."""
    response = client.get(url)
    if response.status_code != 200:
        return None
    sources = {image["src"] for image in soup(response).select("main img")}
    return bool(sources & {rendition.url for rendition in photo.renditions.all()})


def public_profile(area, member):
    return area.url + area.reverse_subpage("public_profile", args=[member.profile_code])


def directory(area, member):
    return area.url + area.reverse_subpage("directory")


def helper_page(area, member):
    page = MutualAidPage.objects.get()
    return page.url + page.reverse_subpage("helper_detail", kwargs={"pk": member.pk})


def in_directory(member):
    type(member).objects.filter(pk=member.pk).update(show_in_directory=True)


def in_public(member):
    type(member).objects.filter(pk=member.pk).update(public_profile=True)


def to_who_needs_help(member):
    AidPrivacySettings.objects.update_or_create(
        user=member, defaults={"show_photo_on_aid": True}
    )


@pytest.mark.parametrize(
    "place, choice",
    [
        (directory, in_directory),
        (public_profile, in_public),
        (helper_page, to_who_needs_help),
    ],
)
def test_each_place_follows_its_own_choice(client, area, aid_page, place, choice):
    member = helper_with_photo()
    url = place(area, member)
    client.force_login(ClubUserFactory(card_status="active", membership_expiry=NEXT_YEAR))

    assert shown(client, url, member.photo) is not True

    choice(member)
    assert shown(client, url, member.photo) is True


def test_a_photo_that_staff_chose_is_not_public(client, area, aid_page):
    """The member never said yes to that one: only who is signed in sees it."""
    member = helper_with_photo()
    WagtailImage.objects.update(uploaded_by_user=ClubUserFactory(is_staff=True))
    for choice in (in_directory, in_public, to_who_needs_help):
        choice(member)
    client.force_login(ClubUserFactory(card_status="active", membership_expiry=NEXT_YEAR))

    places = (public_profile, directory, helper_page)
    found = [shown(client, place(area, member), member.photo) for place in places]
    page = soup(client.get(public_profile(area, member)))

    assert found == [False, True, True]
    assert page.select_one(".page-profile__avatar--initials")


def test_who_has_no_photo_has_the_initials(client, area):
    member = ClubUserFactory(display_name="Night Rider", public_profile=True)

    page = soup(client.get(public_profile(area, member)))

    assert page.select_one(".page-profile__avatar--initials").get_text(strip=True) == "NI"


def test_the_privacy_page_names_the_photo(client, area, profile):
    page = soup(client.get(area.url + area.reverse_subpage("privacy")))

    directory, public = (
        page.select_one(f"#id_{name}_helptext").text
        for name in ("show_in_directory", "public_profile")
    )
    for words in ("name", "your photo", "city", "the day you became a member"):
        assert words in directory
    # Everything that account/public_profile.html shows.
    for words in (
        "name", "the photo that you added", "city", "province", "bio",
        "the day you became a member", "whether your membership is active",
    ):
        assert words in public


def test_only_the_photo_is_a_circle():
    circle = declared(".page-account-profile__photo", "velocity")
    assert (circle["width"], circle["height"]) == ("100px", "100px")
    # The section about the two-step verification follows it in the stylesheet.
    assert declared(".page-privacy__login", "velocity") == {"margin-top": "3rem"}
