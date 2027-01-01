"""
Factory Boy factories for ClubCMS models.

Usage in tests::

    from apps.factories import ClubUserFactory, ProductFactory

    user = ClubUserFactory(first_name="Mario")
    product = ProductFactory(grants_events=True, price=Decimal("99.00"))
"""

import io
from copy import copy
from datetime import date, timedelta
from decimal import Decimal

import factory
from django.contrib.auth import get_user_model
from django.utils import timezone
from PIL import ExifTags, Image, ImageCms, PngImagePlugin
from wagtail.images import get_image_model
from wagtail.models import Locale, Page, Site

from apps.events import ledger
from apps.events.conditions import digest_of
from apps.events.models import EventRegistration
from apps.federation.models import ExternalEvent, FederatedClub
from apps.mutual_aid.models import AidRequest
from apps.website.models.contact import ContactMessage
from apps.website.models.newsletter import NewsletterSubscription, SentNewsletter
from apps.website.models.pages import (
    ContactPage,
    EventDetailPage,
    EventsAreaPage,
    PrivacyPage,
    SaleConditionsPage,
)
from apps.website.models.snippets import (
    ColorScheme,
    Footer,
    FooterMenuItem,
    FooterSocialLink,
    Navbar,
    NavbarItem,
    Product,
)
from apps.website.models.uploads import PhotoUpload

User = get_user_model()


# ---------------------------------------------------------------------------
# User
# ---------------------------------------------------------------------------


class ClubUserFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = User
        skip_postgeneration_save = True

    username = factory.Sequence(lambda n: f"user_{n}")
    email = factory.LazyAttribute(lambda o: f"{o.username}@example.com")
    first_name = "Test"
    last_name = "User"
    is_active = True
    password = factory.PostGeneration(
        lambda obj, create, extracted, **kw: obj.set_password(
            extracted or "testpass123"
        )
    )

    @classmethod
    def _after_postgeneration(cls, instance, create, results=None):
        if create:
            instance.save()


# ---------------------------------------------------------------------------
# Product (membership tier)
# ---------------------------------------------------------------------------


class ProductFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Product

    name = factory.Sequence(lambda n: f"Product {n}")
    slug = factory.Sequence(lambda n: f"product-{n}")
    description = ""
    price = Decimal("50.00")
    is_active = True
    order = 0
    grants_upload = False
    grants_events = False
    grants_discount = False
    discount_percent = 0


# ---------------------------------------------------------------------------
# ColorScheme
# ---------------------------------------------------------------------------


class ColorSchemeFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = ColorScheme

    name = factory.Sequence(lambda n: f"Scheme {n}")
    primary = "#0F172A"
    secondary = "#F59E0B"
    accent = "#8453ED"
    surface = "#F8FAFC"
    surface_alt = "#FFFFFF"
    text_primary = "#111111"
    text_muted = "#666666"
    is_dark_mode = False


# ---------------------------------------------------------------------------
# Navbar + NavbarItem
# ---------------------------------------------------------------------------


class NavbarFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Navbar

    name = factory.Sequence(lambda n: f"Navbar {n}")
    logo = None
    show_search = True


class NavbarItemFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = NavbarItem

    navbar = factory.SubFactory(NavbarFactory)
    label = factory.Sequence(lambda n: f"Link {n}")
    link_url = "/"
    open_new_tab = False
    is_cta = False
    sort_order = factory.Sequence(lambda n: n)


# ---------------------------------------------------------------------------
# Footer + children
# ---------------------------------------------------------------------------


class FooterFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Footer

    name = factory.Sequence(lambda n: f"Footer {n}")
    description = ""
    copyright_text = ""
    phone = ""
    email = ""
    address = ""


class FooterMenuItemFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = FooterMenuItem

    footer = factory.SubFactory(FooterFactory)
    label = factory.Sequence(lambda n: f"Menu item {n}")
    link_url = "/"
    sort_order = factory.Sequence(lambda n: n)


class FooterSocialLinkFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = FooterSocialLink

    footer = factory.SubFactory(FooterFactory)
    platform = "facebook"
    url = "https://facebook.com/example"
    sort_order = factory.Sequence(lambda n: n)


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------


class PageFactory(factory.django.DjangoModelFactory):
    """A published page below ``parent``, by default below the home page."""

    class Meta:
        abstract = True

    @classmethod
    def _create(cls, model_class, *args, parent=None, **kwargs):
        parent = parent or Page.objects.filter(depth=2).first()
        return parent.add_child(instance=model_class(*args, **kwargs))


def translate(page, language):
    """Publish the version of *page* in *language*, like a copy made by code."""
    locale = Locale.objects.get_or_create(language_code=language)[0]
    translation = page.copy_for_translation(locale, copy_parents=True)
    translation.save_revision().publish()
    Site.clear_site_root_paths_cache()  # the home page of a new language
    translation.refresh_from_db()
    return translation


class ContactPageFactory(PageFactory):
    class Meta:
        model = ContactPage

    title = "Contact"


class PrivacyPageFactory(PageFactory):
    class Meta:
        model = PrivacyPage

    title = "Privacy"


class SaleConditionsPageFactory(PageFactory):
    class Meta:
        model = SaleConditionsPage

    title = "Conditions of sale"
    body = "<p>Who cancels two weeks before gets the money back.</p>"
    last_published_at = factory.LazyFunction(timezone.now)


def accepted_conditions():
    """
    What a form sends about the conditions of sale, which are published if there are none.

    Nobody can register for an event with a price without them.
    """
    page = SaleConditionsPage.objects.first() or SaleConditionsPageFactory()
    return {"accept_terms": "on", "conditions_shown": digest_of(page)}


class EventsAreaPageFactory(PageFactory):
    class Meta:
        model = EventsAreaPage

    title = "My registrations"


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------


class EventPageFactory(PageFactory):
    class Meta:
        model = EventDetailPage

    title = factory.Sequence(lambda n: f"Ride {n}")
    slug = factory.Sequence(lambda n: f"ride-{n}")
    start_date = factory.LazyFunction(lambda: timezone.now() + timedelta(days=30))
    registration_open = True


class EventRegistrationFactory(factory.django.DjangoModelFactory):
    """One that is paid or refunded has its rows in the book of the money too."""

    class Meta:
        model = EventRegistration

    event = factory.SubFactory(EventPageFactory)
    user = factory.SubFactory(ClubUserFactory)

    @classmethod
    def _create(cls, model_class, *args, **kwargs):
        registration = super()._create(model_class, *args, **kwargs)
        write_in_the_book(registration)
        return registration


def write_in_the_book(registration):
    """What the site writes when a registration gets this status, for tests that set it."""
    status, provider = registration.payment_status, registration.payment_provider
    if status not in ledger.PAID or provider == "free":
        return
    if registration.paid_amount is None:
        ledger.marked_as_received(registration)
    elif not registration.payment_session_id:
        amount = registration.paid_amount
        ledger.marked_as_received(copy_with(registration, payment_amount=amount))
    else:
        ledger.provider_received(
            provider,
            registration.payment_session_id,
            registration.payment_id,
            registration.paid_amount,
            registration=registration,
        )
    if status == "refunded":
        ledger.staff_changed(copy_with(registration, payment_status="paid"), registration)


def copy_with(instance, **fields):
    changed = copy(instance)
    for name, value in fields.items():
        setattr(changed, name, value)
    return changed


# ---------------------------------------------------------------------------
# Images
# ---------------------------------------------------------------------------


class ImageFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = get_image_model()

    title = factory.Sequence(lambda n: f"Image {n}")
    file = factory.django.ImageField(width=40, height=30, color="navy")


class PhotoUploadFactory(factory.django.DjangoModelFactory):
    """A photo waiting for approval. Older rows: ``file=None, image=ImageFactory()``."""

    class Meta:
        model = PhotoUpload

    title = factory.Sequence(lambda n: f"Photo {n}")
    uploaded_by = factory.SubFactory(ClubUserFactory)
    file = factory.django.ImageField(width=40, height=30, color="navy")


# ---------------------------------------------------------------------------
# Federation
# ---------------------------------------------------------------------------


class FederatedClubFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = FederatedClub

    name = factory.Sequence(lambda n: f"Partner {n}")
    short_code = factory.Sequence(lambda n: f"PARTNER{n}")
    base_url = "https://partner.example"
    is_active = True
    is_approved = True


class ExternalEventFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = ExternalEvent

    source_club = factory.SubFactory(FederatedClubFactory)
    external_id = factory.Sequence(lambda n: f"event-{n}")
    event_name = factory.Sequence(lambda n: f"Partner event {n}")
    start_date = factory.LazyFunction(lambda: timezone.now() + timedelta(days=7))


# ---------------------------------------------------------------------------
# Newsletter
# ---------------------------------------------------------------------------


class NewsletterSubscriptionFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = NewsletterSubscription

    email = factory.Sequence(lambda n: f"subscriber{n}@example.com")
    confirmed_at = factory.LazyFunction(timezone.now)


class NewsletterFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = SentNewsletter

    subject = factory.Sequence(lambda n: f"Newsletter {n}")
    body = '[{"type": "text", "value": "<p>Hello</p>"}]'


class ContactMessageFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = ContactMessage

    name = "Ada Rossi"
    email = "ada@example.org"
    subject = "Sunday ride"
    message = "Can I join you?"


class AidRequestFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = AidRequest

    requester_name = "Luca Bianchi"
    issue_type = "flat_tire"
    description = "The rear tire has a hole."


# ---------------------------------------------------------------------------
# Photo files
# ---------------------------------------------------------------------------


CAMERA_XMP = b'<x:xmpmeta xmlns:x="adobe:ns:meta/" exif:GPSLatitude="45,30.0N"/>'


def _camera_exif(orientation=None):
    exif = Image.Exif()
    if orientation:
        exif[ExifTags.Base.Orientation] = orientation
    exif[ExifTags.Base.Make] = "Tagged Camera"
    exif.get_ifd(ExifTags.IFD.GPSInfo).update(
        {
            ExifTags.GPS.GPSLatitudeRef: "N",
            ExifTags.GPS.GPSLatitude: (45.0, 30.0, 0.0),
            ExifTags.GPS.GPSLongitudeRef: "E",
            ExifTags.GPS.GPSLongitude: (9.0, 15.0, 0.0),
        }
    )
    return exif


def tagged_photo(fmt="JPEG"):
    """
    Return the bytes of a photo with everything a camera or an editor can add.

    40x20, red on the left and blue on the right, with orientation 6: shown the
    right way up it is 20x40, red at the top. It carries a GPS position, XMP, a
    comment and an ICC profile.
    """
    img = Image.new("RGB", (40, 20), "blue")
    img.paste("red", (0, 0, 20, 20))

    exif, xmp = _camera_exif(orientation=6), CAMERA_XMP
    options = {
        "exif": exif,
        "icc_profile": ImageCms.ImageCmsProfile(
            ImageCms.createProfile("sRGB")
        ).tobytes(),
    }
    if fmt == "PNG":
        options["pnginfo"] = PngImagePlugin.PngInfo()
        options["pnginfo"].add_itxt("XML:com.adobe.xmp", xmp.decode())
        options["pnginfo"].add_text("Comment", "tagged comment")
    else:
        options["xmp"] = xmp
        if fmt == "JPEG":
            options["comment"] = b"tagged comment"

    buf = io.BytesIO()
    img.save(buf, format=fmt, **options)
    return buf.getvalue()


ANIMATION_COLOURS = ("red", "lime", "blue")
ANIMATION_DURATIONS = [100, 200, 300]


def tagged_animation(fmt, colours=ANIMATION_COLOURS, size=(40, 20)):
    """
    Return the bytes of an animation with the metadata of ``tagged_photo``.

    One picture for each colour. Three of them last 100, 200 and 300 ms, and
    repeat three times (AVIF: without end, because Pillow writes no other). Without
    orientation, because Pillow 13.0.0 crashes when it writes an animated AVIF
    with one.
    """
    pictures = [Image.new("RGB", size, colour) for colour in colours]
    options = {"duration": (ANIMATION_DURATIONS * len(colours))[: len(colours)]}
    if fmt != "AVIF":
        options["loop"] = 3
    if fmt == "PNG":
        options["pnginfo"] = PngImagePlugin.PngInfo()
        options["pnginfo"].add_itxt("XML:com.adobe.xmp", CAMERA_XMP.decode())
        options["pnginfo"].add_text("Comment", "tagged comment")
    elif fmt == "GIF":
        options["comment"] = b"tagged comment"
    else:
        options["xmp"] = CAMERA_XMP
    if fmt != "GIF":
        options["exif"] = _camera_exif()
    buf = io.BytesIO()
    pictures[0].save(
        buf, format=fmt, save_all=True, append_images=pictures[1:], **options
    )
    if fmt != "GIF":
        return buf.getvalue()
    # The XMP text is not divided in blocks; these bytes bring a reader to the end.
    trailer = bytes([1, *range(255, -1, -1), 0])
    xmp = b"\x21\xff\x0bXMP DataXMP" + CAMERA_XMP + trailer
    return buf.getvalue()[:-1] + xmp + b";"
