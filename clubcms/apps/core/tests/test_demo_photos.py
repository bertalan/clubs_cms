"""The photos of the demo come with the code, replace the older ones and name their authors."""

import html
import re
import socket
from io import StringIO
from pathlib import Path

import pytest
from bs4 import BeautifulSoup
from django.conf import settings
from django.core.management import call_command
from django.utils import translation
from PIL import Image as PILImage
from wagtail.images.models import Image
from wagtail.images.tests.utils import get_test_image_file_jpeg
from wagtail.models import Collection, Page

from apps.core.demo import data_en, data_it, photos
from apps.core.models import ContributionPage
from apps.factories import ClubUserFactory, ImageFactory, PhotoUploadFactory
from apps.members.models import ClubUser
from apps.places.models import RoutePage
from apps.website.models import (
    AboutPage,
    BoardPage,
    ContactPage,
    EventDetailPage,
    Footer,
    GalleryPage,
    HomePage,
    NewsPage,
    PartnerPage,
    TransparencyPage,
)

LANGUAGES = {"en": data_en.DATA, "it": data_it.DATA}
CREDITS_PAGES = ["/en/photo-credits/", "/it/crediti-fotografici/"]


def load_demo(*options, lang="en"):
    out = StringIO()
    call_command("load_demo", f"--lang={lang}", *options, stdout=out)
    return out.getvalue()


def load_both(*options):
    load_demo("--primary", "--apply", *options)
    load_demo("--apply", lang="it")


def files():
    """Every file of the images on the disk, with its content."""
    return {
        str(path.relative_to(settings.MEDIA_ROOT)): path.read_bytes()
        for path in Path(settings.MEDIA_ROOT).rglob("*")
        if path.is_file()
    }


@pytest.fixture()
def fixtures(db, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.MEDIA_ROOT.mkdir()
    call_command("build_demo_db", verbosity=0)


@pytest.fixture()
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("The demo must not open a connection")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


@pytest.fixture()
def old_site(fixtures, django_capture_on_commit_callbacks):
    """A demo site with photos of an earlier version, and with images that a person uploaded."""
    with django_capture_on_commit_callbacks(execute=True):
        load_both()
        # A photo that the demo has no more, on a page that has another one now
        ContactPage.objects.update(hero_image=image("Demo: old_garage", "demo_0a1b2c3d.jpg"))
        for key in ("hero_homepage", "event_pisa"):
            old = Image.objects.get(title=f"Demo: {key}")
            Path(old.file.path).unlink()
            old.file = get_test_image_file_jpeg(filename="demo_4e5f6a7b_Ab12Cd3.jpg")
            old.set_focal_point(None)
            old.save()
            old.get_rendition("width-100")
        # The file of one photo is lost, for example after a restore of the database only.
        Path(Image.objects.get(title="Demo: news_pisa").file.path).unlink()
    image("Demo: event_garda", "garda.jpg")
    image("Our bikes", "demo_ride.jpg")


def image(title, filename):
    return Image.objects.create(title=title, file=get_test_image_file_jpeg(filename=filename))


# ── The files and their credits ────────────────────────────────────────────


def test_every_photo_has_its_credits_and_every_credit_its_photo():
    assert {path.stem for path in photos.FOLDER.glob("*.jpg")} == set(photos.read_credits())
    assert {path.suffix for path in photos.FOLDER.iterdir()} == {".jpg", ".csv"}


@pytest.mark.parametrize("key, credit", photos.read_credits().items())
def test_the_credits_are_complete(key, credit):
    assert all(credit[name] for name in ("title", "author", "licence", "changes"))
    assert credit["licence_url"].startswith("https://")
    # Only what was made for this project has no source
    assert credit["source"].startswith("https://") or "drawing" in credit["title"]
    # No licence that says how others may share the site, such as CC BY-SA
    assert re.fullmatch(
        r"CC0 1\.0|CC BY \d\.\d|MIT|Public domain, released by the author", credit["licence"]
    )
    assert "-sa" not in credit["licence_url"]


def test_the_photos_have_no_metadata():
    for path in photos.FOLDER.glob("*.jpg"):
        with PILImage.open(path) as photo:
            assert photo.format == "JPEG"
            assert not photo.getexif()


@pytest.mark.parametrize("data", LANGUAGES.values(), ids=LANGUAGES)
def test_each_language_describes_every_photo(data):
    descriptions = {row["key"]: row["description"] for row in data["images"]}

    assert set(descriptions) == set(photos.read_credits())
    assert len(set(descriptions.values())) == len(descriptions)
    assert all(0 < len(text) <= 255 for text in descriptions.values())


# ── The load ───────────────────────────────────────────────────────────────


def test_a_load_from_scratch_needs_no_network(fixtures, no_network):
    load_both("--flush")

    images = Image.objects.all()
    assert {image.title for image in images} == {f"Demo: {key}" for key in photos.read_credits()}
    assert images.count() == len(photos.read_credits())
    described = {row["key"]: row["description"] for row in data_en.DATA["images"]}
    for photo in images:
        key = photo.title.removeprefix("Demo: ")
        assert photo.description == described[key]
        assert photo.file.open().read() == photos.photo_path(key).read_bytes()
        assert photo.file_hash and photo.file_size
    # Every page is public with its photo, and an editor who opens it finds the photo
    for model in (
        HomePage, AboutPage, ContactPage, NewsPage, EventDetailPage, PartnerPage, RoutePage
    ):
        field = "hero_image" if model in (HomePage, ContactPage) else "cover_image"
        pages = model.objects.all()
        assert {page.locale.language_code for page in pages} == {"en", "it"}
        for page in pages:
            assert page.live and not page.has_unpublished_changes, page
            for version in (page, page.get_latest_revision_as_object()):
                assert getattr(version, field), page
    members = ClubUser.objects.exclude(photo=None)
    assert len(members) == 5
    # The public profile shows only a photo that the member added.
    assert all(member.own_photo == member.photo for member in members)


def test_a_new_load_keeps_the_same_photos(fixtures, django_capture_on_commit_callbacks):
    def rows():
        # The accounts are new, and so is the number of the owner of a profile photo.
        return [
            row | {"uploaded_by_user_id": bool(row["uploaded_by_user_id"])}
            for row in Image.objects.order_by("pk").values()
        ]

    load_both()
    images, before = rows(), files()

    with django_capture_on_commit_callbacks(execute=True):
        load_both("--flush")

    assert rows() == images
    assert files() == before


@pytest.mark.parametrize("options", [[], ["--flush"]], ids=["load", "new load"])
def test_old_photos_are_replaced_and_uploads_are_not(
    old_site, options, django_capture_on_commit_callbacks
):
    ids = {image.title: image.pk for image in Image.objects.exclude(file__contains="garda")}
    uploads = [
        list(Image.objects.filter(file__endswith=name).values())
        for name in ("garda.jpg", "demo_ride.jpg")
    ]
    before = files()

    with django_capture_on_commit_callbacks(execute=True):
        load_both(*options)

    for key in photos.read_credits():
        photo = Image.objects.get(title=f"Demo: {key}", file__contains="/demo_")
        assert photo.file.open().read() == photos.photo_path(key).read_bytes()
        assert (photo.width, photo.height) == PILImage.open(photo.file).size
        # The same image: also the pages of the club that use it show the new photo
        assert photo.pk == ids[photo.title]
        assert not photo.renditions.exists()
    assert HomePage.objects.first().hero_image.title == "Demo: hero_homepage"
    # The photo that the demo no longer has gives its place to the right one
    assert not Image.objects.filter(title="Demo: old_garage").exists()
    assert {page.hero_image.title for page in ContactPage.objects.all()} == {"Demo: hero_contact"}
    # What people uploaded, also with a name like ours
    for upload in uploads:
        assert list(Image.objects.filter(pk=upload[0]["id"]).values()) == upload
        assert files()[upload[0]["file"]] == before[upload[0]["file"]]
    # Nothing is left of the old photos
    assert not [name for name in files() if "4e5f6a7b" in name or "0a1b2c3d" in name]
    assert len(files()) == len(photos.read_credits()) + 2


@pytest.mark.parametrize("options", [[], ["--primary", "--flush"]], ids=["load", "new load"])
def test_the_dry_run_says_which_photos_it_would_replace(old_site, options):
    images, before = list(Image.objects.order_by("pk").values()), files()

    output = load_demo(*options)

    _, plan = output.split("Photos: ")
    unchanged = len(photos.read_credits()) - 3
    assert plan.startswith(f"0 to add, 3 to replace, {unchanged} already there")
    listed = set(re.findall(r"^ +replace  (\w+)$", plan, re.M))
    assert listed == {"hero_homepage", "event_pisa", "news_pisa"}
    assert re.search(r"^ +1  wagtailimages\.Image$", output, re.M)  # old_garage
    assert list(Image.objects.order_by("pk").values()) == images
    assert files() == before


def test_the_dry_run_of_an_empty_site_adds_all_the_photos(fixtures):
    count = len(photos.read_credits())
    plan = load_demo("--primary", "--flush")
    assert f"Photos: {count} to add, 0 to replace, 0 already there" in plan
    assert not Image.objects.exists()


def test_a_load_brings_a_photo_to_a_site_that_had_none_for_that_page(fixtures):
    """An earlier version of the demo had no photo for the contact page, and removed the old one."""
    load_both()
    for page in ContactPage.objects.all():
        page.hero_image = None
        page.save_revision().publish()
    Image.objects.get(title="Demo: hero_contact").delete()

    unchanged = len(photos.read_credits()) - 1
    assert f"Photos: 1 to add, 0 to replace, {unchanged} already there" in load_demo()
    load_both()

    photo = Image.objects.get(title="Demo: hero_contact")
    assert photo.file.open().read() == photos.photo_path("hero_contact").read_bytes()
    assert ContactPage.objects.count() == 2
    for page in ContactPage.objects.all():
        assert page.live
        assert page.hero_image == page.get_latest_revision_as_object().hero_image == photo


# ── The page with the credits ──────────────────────────────────────────────


@pytest.mark.parametrize("data, url", zip(LANGUAGES.values(), CREDITS_PAGES), ids=LANGUAGES)
def test_the_credits_page_names_the_authors(fixtures, client, data, url):
    load_both("--flush")

    response = client.get(url)

    assert response.status_code == 200
    page = html.unescape(response.content.decode())
    descriptions = {row["key"]: row["description"] for row in data["images"]}
    asked = 0
    for key, credit in photos.read_credits().items():
        assert f'href="{credit["licence_url"]}"' in page
        if credit["source"]:
            assert credit["title"] in page
            assert credit["author"] in page
            assert f'href="{credit["source"]}"' in page
        if credit["licence"].startswith("CC BY"):
            asked += 1
        assert re.search(rf'<img src="/(?:media|images)/[^>]+ alt="{re.escape(descriptions[key])}"', page)
    assert asked == 6
    changed, plates, faces = {
        "en": ("Changes: cropped and resized", "number plates blurred", "faces blurred"),
        "it": ("Modifiche: ritagliata e ridimensionata", "targhe sfocate", "volti sfocati"),
    }[data["meta"]["language"]]
    assert page.count(changed) == 6
    assert page.count(plates) == 1
    assert page.count(faces) == 3


def test_the_footer_leads_to_the_credits(fixtures, client):
    load_both("--flush")

    for home, url in zip(("/en/", "/it/"), CREDITS_PAGES):
        footer = client.get(home).content.decode().split('<footer class="site-footer">')[1]
        assert f'href="{url}"' in footer


@pytest.mark.parametrize("first, second", [("en", "it"), ("it", "en")])
def test_the_footer_speaks_the_language_of_the_page(fixtures, client, first, second):
    """The languages share one footer, with the texts of the first load."""
    load_demo("--primary", "--flush", "--apply", lang=first)
    load_demo("--apply", lang=second)

    for language, data in LANGUAGES.items():
        texts = data["site_settings"]
        [home] = HomePage.objects.filter(locale__language_code=language)
        footer = BeautifulSoup(client.get(home.url).content, "html.parser").footer
        about = footer.select_one(".site-footer__about").decode_contents()
        assert about.strip() == texts["footer_description"]
        assert texts["copyright_text"] in footer.select_one(".site-footer__bottom").get_text()

    Footer.objects.update(description="<p>Written by the club</p>", copyright_text="Ours")
    footer = client.get(home.url).content.decode().split('<footer class="site-footer">')[1]
    assert "<p>Written by the club</p>" in footer and "Ours" in footer


def test_a_load_without_flush_brings_the_credits_to_an_older_site(fixtures, client):
    load_both()
    TransparencyPage.objects.get(slug="photo-credits").delete()
    TransparencyPage.objects.get(slug="crediti-fotografici").delete()
    footer = Footer.objects.get()
    links = footer.menu_items.exclude(link_page=None).count()

    load_both()

    assert footer.menu_items.exclude(link_page=None).count() == links + 1
    for home, url in zip(("/en/", "/it/"), CREDITS_PAGES):
        assert client.get(url).status_code == 200
        assert f'href="{url}"' in client.get(home).content.decode()


def test_a_load_corrects_the_credits_of_an_older_version(fixtures):
    load_both()
    page = TransparencyPage.objects.get(slug="crediti-fotografici")
    right = page.body[0].value.source
    page.body = [("rich_text", "<p>The author of an older photo</p>")]
    page.save_revision().publish()

    load_both()

    page = TransparencyPage.objects.get(pk=page.pk)
    for version in (page, page.get_latest_revision_as_object()):
        authors, gallery = version.body
        assert authors.value.source == right
        assert [item["image"] for item in gallery.value["images"]] == [
            Image.objects.get(title=f"Demo: {row['key']}") for row in data_it.IMAGES
        ]


# ── The pages with a photo ─────────────────────────────────────────────────


def test_the_pages_with_a_photo_are_online_in_both_languages(fixtures, client):
    load_both("--flush")

    # The contributions are the exception: one of them waits for the staff
    assert not Page.objects.filter(live=False).not_type(ContributionPage).exists()
    for url in ("/en/about-us/", "/it/chi-siamo/"):
        assert client.get(url).status_code == 200
    for model in (AboutPage, EventDetailPage, NewsPage, RoutePage):
        pages = model.objects.all()
        assert {page.locale.language_code for page in pages} == {"en", "it"}
        for page in pages:
            assert page.cover_image
            # An editor opens the revision: without the photo there, publishing would remove it
            assert page.get_latest_revision_as_object().cover_image == page.cover_image


def test_a_load_does_not_put_back_online_a_page_without_photo(fixtures):
    load_both()
    page = AboutPage.objects.get(slug="chi-siamo")
    page.cover_image = None
    page.save_revision().publish()
    page.unpublish()

    load_both()

    page.refresh_from_db()
    assert not page.live
    assert page.get_latest_revision_as_object().cover_image


# ── The contact page, with and without its photo ───────────────────────────


@pytest.mark.parametrize("photo", [True, False], ids=["photo", "no photo"])
@pytest.mark.parametrize("url", ["/en/contact/", "/it/contatti/"])
def test_the_contact_page_works_with_and_without_its_photo(fixtures, client, url, photo):
    load_both("--flush")
    if not photo:
        ContactPage.objects.update(hero_image=None)

    response = client.get(url)

    assert response.status_code == 200
    page = response.content.decode()
    assert 'class="page-contact__form"' in page
    main = page[page.index("<main") : page.index("</main>")]
    assert ("<img" in main) is photo
    assert 'src=""' not in page
    assert ("og:image" in page) is photo


def test_the_people_of_the_board_have_drawn_portraits(fixtures, no_network, client):
    """They are invented: nobody lends them a face."""
    load_both()
    credit = photos.read_credits()

    pages = list(BoardPage.objects.live())
    assert {page.locale.language_code for page in pages} == {"en", "it"}
    for page in pages:
        [team] = [block.value["members"] for block in page.body if block.block_type == "team_grid"]
        portraits = [member["photo"].title.removeprefix("Demo: ") for member in team]
        assert len(set(portraits)) == len(team) == 6
        assert all("drawing" in credit[key]["title"] for key in portraits)
        main = BeautifulSoup(client.get(page.url).content, "html.parser").main
        shown = [img["alt"] for img in main.select(".block-team-member__photo img")]
        assert shown == [member["name"] for member in team]


# ── The gallery ────────────────────────────────────────────────────────────


def galleries():
    """The gallery page of each language, as it is on the site and as an editor opens it."""
    pages = {page.locale.language_code: page for page in GalleryPage.objects.live()}
    assert set(pages) == {"en", "it"}
    for page in pages.values():
        assert not page.has_unpublished_changes
        assert page.get_latest_revision_as_object().root_collection == page.root_collection
    return pages


def albums():
    """The photos of each album, by its name. Both languages show the same ones."""
    [root] = {page.root_collection for page in galleries().values()}
    return {
        album.name: {
            image.title.removeprefix("Demo: ") for image in Image.objects.filter(collection=album)
        }
        for album in root.get_children()
    }


@pytest.mark.parametrize("data", LANGUAGES.values(), ids=LANGUAGES)
def test_the_albums_of_the_data_have_photos_of_the_demo(data):
    names = [album["name"] for album in data["gallery_albums"]]
    keys = [key for album in data["gallery_albums"] for key in album["photos"]]

    assert len(set(names)) == len(names)
    assert len(set(keys)) == len(keys)  # an image is in one collection only
    assert set(keys) <= set(photos.read_credits())
    # The portraits are drawings
    assert not [key for key in keys if key.startswith("member_")]
    # The same albums in both languages
    assert [album["photos"] for album in data["gallery_albums"]] == [
        album["photos"] for album in data_en.DATA["gallery_albums"]
    ]


@pytest.mark.parametrize("first, second", [("en", "it"), ("it", "en")])
def test_the_gallery_shows_its_albums_in_every_language(fixtures, client, first, second):
    load_demo("--primary", "--flush", "--apply", lang=first)
    load_demo("--apply", lang=second)

    # A collection has one name and a photo one description: in the main language of the site
    expected = {row["name"]: set(row["photos"]) for row in LANGUAGES[first]["gallery_albums"]}
    assert albums() == expected
    for language, page in galleries().items():
        data = LANGUAGES[language]
        names = {frozenset(row["photos"]): row["name"] for row in data["gallery_albums"]}
        described = {row["key"]: row["description"] for row in data["images"]}
        response = client.get(page.url)
        assert [album["name"] for album in response.context["albums"]] == sorted(expected)
        shown = BeautifulSoup(response.content, "html.parser").select(".album-card__title")
        assert sorted(title.get_text() for title in shown) == sorted(names.values())
        for album in response.context["albums"]:
            keys = expected[album["name"]]
            response = client.get(page.url, {"album": album["id"]})
            assert len(response.context["photos"]) == album["image_count"] == len(keys)
            main = BeautifulSoup(response.content, "html.parser").main
            assert main.h2.get_text() == names[frozenset(keys)]
            captions = {described[key] for key in keys}
            assert {img["alt"] for img in main.select("img")} == captions
            assert {caption.get_text() for caption in main.select("figcaption")} == captions
            links = main.select("a[data-lightbox-caption]")
            assert {link["data-lightbox-caption"] for link in links} == captions


def test_the_covers_are_described_in_the_language_of_the_page(fixtures, client):
    load_both()

    for language, data in LANGUAGES.items():
        described = {row["key"]: row["description"] for row in data["images"]}
        [page] = AboutPage.objects.filter(locale__language_code=language)
        main = BeautifulSoup(client.get(page.url).content, "html.parser").main
        assert main.select_one(".page-about__cover-image")["alt"] == described["hero_about"]


def test_the_texts_of_the_photos_fall_back(fixtures):
    english, italian = (LANGUAGES[code]["gallery_albums"][0]["name"] for code in ("en", "it"))

    with translation.override("de"):  # no demo data in German
        assert photos.in_current_language(italian) == english
    with translation.override("it"):
        assert photos.in_current_language(english) == italian
        assert photos.in_current_language("Photos of a member") == "Photos of a member"
        assert photos.in_current_language("") == ""


@pytest.mark.parametrize("options", [[], ["--flush"]], ids=["load", "new load"])
def test_a_new_load_makes_no_second_album(fixtures, options):
    load_both()
    before = list(Collection.objects.values("pk", "path", "name", "numchild")), albums()

    load_both(*options)

    after = list(Collection.objects.values("pk", "path", "name", "numchild")), albums()
    assert after == before


def test_a_demo_in_another_language_gives_its_names_to_the_albums(fixtures, client):
    load_both()

    load_demo("--primary", "--flush", "--apply", lang="it")

    page = GalleryPage.objects.get()
    assert [album["name"] for album in client.get(page.url).context["albums"]] == sorted(
        row["name"] for row in data_it.DATA["gallery_albums"]
    )


def test_a_load_gives_albums_to_the_pages_of_an_earlier_version(fixtures):
    load_both()
    expected = albums()
    for page in GalleryPage.objects.all():
        page.root_collection = None
        page.save_revision().publish()
    Image.objects.update(collection=Collection.get_first_root_node())

    load_both()

    assert albums() == expected


def test_the_collection_that_somebody_chose_stays(fixtures):
    load_both()
    chosen = Collection.get_first_root_node().add_child(name="Our photos")
    english, italian = [galleries()[language] for language in ("en", "it")]
    english.root_collection, italian.root_collection = chosen, None
    for page in (english, italian):
        page.save_revision().publish()
    before = Collection.objects.count()

    load_both()

    # Also for the translation that had none
    assert {page.root_collection for page in galleries().values()} == {chosen}
    assert Collection.objects.count() == before


def test_a_gallery_that_the_demo_did_not_make_is_not_touched(fixtures):
    load_demo("--primary", "--apply")
    GalleryPage.objects.get().delete()
    page = HomePage.objects.get().add_child(
        instance=GalleryPage(title="Our gallery", slug="gallery")
    )

    load_demo("--apply")

    assert GalleryPage.objects.get() == page
    assert GalleryPage.objects.get().root_collection is None
    assert not page.revisions.exists()


def test_a_photo_that_waits_for_approval_is_not_in_the_gallery(fixtures, client):
    load_both()
    shown = albums()
    waiting = PhotoUploadFactory(title="Waiting for the staff")
    # As the versions before the private storage kept them: with an image, in no album
    older = PhotoUploadFactory(title="Waiting since long", file=None, image=ImageFactory())

    load_both()

    assert albums() == shown
    assert not older.is_approved and older.image.collection.depth == 1

    waiting.approve(ClubUserFactory(is_staff=True))

    assert albums() == {**shown, "Member photos": {"Waiting for the staff"}}
    for page in galleries().values():
        assert "Member photos" in client.get(page.url).content.decode()


# ── What screen readers say ────────────────────────────────────────────────


def test_no_page_reads_out_the_technical_title(fixtures, client):
    load_both("--flush")

    for page in RoutePage.objects.live():
        for url in (page.url, page.get_parent().url):
            assert "Demo: " not in client.get(url).content.decode()
    for page in GalleryPage.objects.live():
        for album in page.root_collection.get_children():
            response = client.get(page.url, {"album": album.pk})
            assert "Demo: " not in response.content.decode()
            for photo in response.context["photos"]:
                with translation.override(page.locale.language_code):
                    description = photos.in_current_language(photo.description)
                assert f'alt="{html.escape(description)}"' in response.content.decode()


def test_the_photos_of_a_club_keep_their_title_in_an_album(fixtures, client):
    load_demo("--primary", "--apply")
    page = GalleryPage.objects.get()
    photo = image("The pass in July", "pass.jpg")
    photo.description = "Bikes in front of a refuge"
    photo.collection = page.root_collection.get_children()[0]
    photo.save()

    response = client.get(page.url, {"album": photo.collection.pk}).content.decode()

    assert 'alt="The pass in July"' in response
    assert "Bikes in front of a refuge" not in response
