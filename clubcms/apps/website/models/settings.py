"""
Wagtail Site Settings for the Club CMS.

Uses ``BaseSiteSetting`` so each Wagtail Site can have its own configuration.
Access in templates via ``{{ settings.website.SiteSettings }}``.
"""

from django import forms
from django.conf import settings as django_settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.utils.translation import gettext_lazy as _

from wagtail.admin.forms import WagtailAdminModelForm
from wagtail.admin.panels import (
    FieldPanel,
    MultiFieldPanel,
    ObjectList,
    TabbedInterface,
)
from wagtail.contrib.settings.models import BaseSiteSetting, register_setting
from wagtail.fields import RichTextField
from wagtail.models import Site

from apps.core.positions import clean_position
from apps.core.secret_field import SecretField, is_unreadable
from apps.core.theming.colour import check_typed_colours
from apps.core.theming.models import theme_choices
from apps.website.iban import is_an_iban, tidy_iban


CAPTCHA_PROVIDER_CHOICES = [
    ("honeypot", _("Honeypot (no external service)")),
    ("turnstile", _("Cloudflare Turnstile")),
    ("hcaptcha", _("hCaptcha")),
]

APPEARANCE_CHOICES = [
    ("light", _("Light")),
    ("dark", _("Dark")),
    ("auto", _("Automatic")),
]

MAP_ROUTING_CHOICES = [
    ("openstreetmap", _("OpenStreetMap")),
    ("google", _("Google Maps")),
    ("mapbox", _("Mapbox")),
]


def club_name(request=None, site=None, legal=False):
    """
    The name that people read in the emails. The jobs of the worker have no request: then
    the default site decides, or the one that they name.

    With ``legal`` the one that the club is registered with, if somebody has written it.
    """
    if request:
        site = Site.find_for_request(request)
    elif site is None:
        site = Site.objects.filter(is_default_site=True).first()
    club = SiteSettings.for_site(site) if site else SiteSettings()
    return (legal and club.legal_name.strip()) or club.resolved_site_name


class SiteSettingsForm(WagtailAdminModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # The model has no list: it would freeze the themes in a migration.
        field = self.fields["theme"]
        self.fields["theme"] = forms.ChoiceField(
            choices=theme_choices(self.instance.theme),
            label=field.label,
            help_text=field.help_text,
        )

    def clean_map_default_center(self):
        return clean_position(self, "map_default_center")


@register_setting
class SiteSettings(BaseSiteSetting):
    """
    Per-site configuration panel available under Settings -> Site Settings
    in the Wagtail admin.

    Organised into tabs: General, Theme, Branding, Contact, Social,
    Navigation, PWA, Forms, Map.
    """

    # -- General tab --------------------------------------------------------
    site_name = models.CharField(
        max_length=200, blank=True, verbose_name=_("Site name"),
        help_text=_(
            "Shown in the browser tab after each page title, in the footer "
            "and in search engine results."
        ),
    )
    tagline = models.CharField(
        max_length=255, blank=True, verbose_name=_("Tagline"),
        help_text=_(
            "Shown in the footer when the footer has no description of its own."
        ),
    )
    description = models.TextField(
        blank=True, verbose_name=_("Site description"),
        help_text=_(
            "Used by search engines for pages that have no search "
            "description of their own."
        ),
    )

    card_number_prefix = models.CharField(
        max_length=10, blank=True, default="AQR",
        validators=[RegexValidator(r"^[A-Za-z0-9]*\Z", _("Use only letters and digits."))],
        verbose_name=_("Card number prefix"),
        help_text=_(
            "First part of the numbers of new membership cards. Example: AQR "
            "gives AQR-2026-0001. Leave empty to have only year and number. "
            "Cards already issued keep their number."
        ),
    )
    former_member_months = models.PositiveSmallIntegerField(
        default=12,
        validators=[MinValueValidator(1), MaxValueValidator(120)],
        verbose_name=_("Months to keep the data of a former member"),
        help_text=_(
            "They count from the day the membership expired, or from the day you terminated "
            "the card if that came first. For an account that never became a member they "
            "count from the last login. Then the site deletes the account and the data. At "
            "least 30 days before, the home page of the admin says who and when, and the "
            "person gets an email. Payments stay, without the name. Staff, partners and "
            "people with a coming event are never deleted."
        ),
    )

    # -- Theme tab ----------------------------------------------------------
    theme = models.CharField(
        max_length=20,
        default="velocity",
        verbose_name=_("Theme"),
        help_text=_(
            "Visual style of the public site. The admin keeps its own look. "
            "Only the themes that are on are here: see Settings > Themes."
        ),
    )
    appearance = models.CharField(
        max_length=5,
        choices=APPEARANCE_CHOICES,
        default="light",
        verbose_name=_("Light or dark"),
        help_text=_(
            "“Automatic” follows the phone or the computer of each visitor. With a "
            "colour scheme, the other two choices follow the “Dark mode” of the scheme. "
            "The theme “Clubs” is always dark without a light colour scheme."
        ),
    )
    color_scheme = models.ForeignKey(
        "website.ColorScheme",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name=_("Colour scheme"),
        help_text=_(
            "Replaces the theme colours with your own palette. "
            "Leave empty to keep the theme's default colours."
        ),
    )
    color_scheme_dark = models.ForeignKey(
        "website.ColorScheme",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name=_("Colour scheme of the dark version"),
        help_text=_(
            "Only for “Automatic”: the colours for visitors in dark mode. "
            "Leave empty to keep the dark colours of the theme."
        ),
    )

    # -- Branding tab -------------------------------------------------------
    logo = models.ForeignKey(
        "wagtailimages.Image",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name=_("Logo"),
        help_text=_(
            "Shown in the navigation bar, on the home page and in search "
            "engine data. A logo set on the navbar takes priority in the "
            "navigation bar."
        ),
    )
    logo_dark = models.ForeignKey(
        "wagtailimages.Image",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name=_("Logo (dark variant)"),
    )
    favicon = models.ForeignKey(
        "wagtailimages.Image",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name=_("Favicon"),
        help_text=_(
            "Small icon shown in the browser tab. Ignored when a PWA name "
            "is set, because the app icons are used instead."
        ),
    )
    logo_text = models.TextField(
        blank=True,
        default="",
        verbose_name=_("Logo text"),
        help_text=_(
            "Shown next to the logo in the navigation bar. Line breaks are kept."
        ),
    )

    # -- Contact tab --------------------------------------------------------
    phone = models.CharField(max_length=30, blank=True, verbose_name=_("Phone"))
    email = models.EmailField(blank=True, verbose_name=_("Email"))
    certified_email = models.EmailField(
        blank=True, default="", verbose_name=_("Certified email (PEC)"),
        help_text=_("Shown on the contact page only. Leave empty if the club has none."),
    )
    address = models.TextField(blank=True, verbose_name=_("Address"))
    hours = models.CharField(
        max_length=255, blank=True, verbose_name=_("Opening hours"),
        help_text=_("Shown on the contact page only, for example Mon-Fri 9:00-18:00."),
    )
    legal_name = models.CharField(
        max_length=255, blank=True, default="", verbose_name=_("Legal name"),
        help_text=_(
            "The full name of the club as it is registered. It is also in the confirmation of a "
            "payment. If you leave it empty, the confirmation has the name of the site."
        ),
    )
    # As the club writes it: the site does not know which countries have which numbers.
    tax_number = models.CharField(
        max_length=100, blank=True, default="", verbose_name=_("Tax number"),
        help_text=_(
            "Shown as you write it. If the club has two numbers, write both with their names."
        ),
    )

    # -- Social tab ---------------------------------------------------------
    facebook_url = models.URLField(blank=True, verbose_name=_("Facebook URL"))
    instagram_url = models.URLField(blank=True, verbose_name=_("Instagram URL"))
    twitter_url = models.URLField(blank=True, verbose_name=_("Twitter / X URL"))
    youtube_url = models.URLField(blank=True, verbose_name=_("YouTube URL"))
    linkedin_url = models.URLField(blank=True, verbose_name=_("LinkedIn URL"))
    tiktok_url = models.URLField(blank=True, verbose_name=_("TikTok URL"))

    # -- Navigation tab -----------------------------------------------------
    navbar = models.ForeignKey(
        "website.Navbar",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name=_("Navbar"),
        help_text=_(
            "Menu shown at the top of every page. Menus are edited under Snippets."
        ),
    )
    footer = models.ForeignKey(
        "website.Footer",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name=_("Footer"),
        help_text=_(
            "Shown at the bottom of every page. Footers are edited under Snippets."
        ),
    )

    # -- PWA tab ------------------------------------------------------------
    pwa_name = models.CharField(
        max_length=200, blank=True, verbose_name=_("PWA name"),
        help_text=_(
            "If filled, visitors can install the site as an app on their "
            "phone. Example: Moto Club Aquile Rosse."
        ),
    )
    pwa_short_name = models.CharField(
        max_length=50, blank=True, verbose_name=_("PWA short name"),
        help_text=_(
            "Shown under the app icon on the home screen; keep it within "
            "12 characters. If empty, the PWA name is used."
        ),
    )
    pwa_description = models.TextField(
        blank=True, verbose_name=_("PWA description"),
        help_text=_(
            "Included in the app manifest; some phones show it while installing."
        ),
    )
    pwa_icon_192 = models.ForeignKey(
        "wagtailimages.Image",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name=_("PWA icon 192x192"),
        help_text=_("Square PNG of 192 x 192 pixels with a transparent background."),
    )
    pwa_icon_512 = models.ForeignKey(
        "wagtailimages.Image",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name=_("PWA icon 512x512"),
        help_text=_("Square PNG of 512 x 512 pixels with a transparent background."),
    )
    pwa_icon_180 = models.ForeignKey(
        "wagtailimages.Image",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name=_("Apple touch icon 180x180"),
        help_text=_("Square PNG of 180 x 180 pixels, the size Apple devices expect."),
    )
    pwa_theme_color = models.CharField(
        max_length=7, blank=True, default="", verbose_name=_("PWA theme colour"),
        help_text=_(
            "Colour of the browser bar on phones, as a hex code like #0F172A. "
            "Leave empty for the colour of the theme."
        ),
    )
    pwa_background_color = models.CharField(
        max_length=7, blank=True, default="", verbose_name=_("PWA background colour"),
        help_text=_(
            "Colour of the splash screen while the installed app opens, "
            "as a hex code like #FFFFFF. Leave empty for the colour of the theme."
        ),
    )

    # -- Forms tab ----------------------------------------------------------
    # Only receives. The address that the site shows is "email": read "inbox" to write here.
    messages_email = models.EmailField(
        blank=True, default="", verbose_name=_("Email for messages from the site"),
        help_text=_(
            "Receives the messages of the contact form and the requests to translate a page. "
            "The site never shows it, but people who ask for a translation see it in their "
            "email program. While it is empty the messages go to the public address, “Email” "
            "in the Contact tab. If that is empty too, the contact form is not shown."
        ),
    )
    captcha_provider = models.CharField(
        max_length=20,
        choices=CAPTCHA_PROVIDER_CHOICES,
        default="honeypot",
        verbose_name=_("CAPTCHA provider"),
        help_text=_(
            "An extra check on the contact form and on the newsletter subscription. "
            "Turnstile and hCaptcha are external services: they receive the IP address "
            "of everyone who opens one of these two pages, and the privacy page says it. "
            "If the service does not answer, the protections of the site decide alone. "
            "They are always on: a hidden field, a minimum time and, on the contact form, "
            "a limit of messages."
        ),
    )
    captcha_site_key = models.CharField(
        max_length=255, blank=True, verbose_name=_("CAPTCHA site key"),
        help_text=_(
            "Copy it from the Cloudflare Turnstile or hCaptcha dashboard "
            "after adding this site there."
        ),
    )
    captcha_secret_key = SecretField(
        context="apps.website.captcha",
        max_length=255, blank=True, verbose_name=_("CAPTCHA secret key"),
        help_text=_(
            "Found in the same Turnstile or hCaptcha dashboard as the site "
            "key. Never share it."
        ),
    )

    # -- Functions tab (see apps/website/functions.py) -----------------------
    newsletter_enabled = models.BooleanField(
        default=False, verbose_name=_("Newsletter"),
        help_text=_(
            "If on, visitors can subscribe and the club can send them "
            "newsletters. Ask the club's own adviser before switching it on."
        ),
    )
    mutual_aid_enabled = models.BooleanField(
        default=False, verbose_name=_("Roadside assistance"),
        help_text=_(
            "If on, members can offer help on the road and ask for it. It also opens a "
            "public form without login: anybody can write to the members who accept "
            "requests from strangers, and reads in which areas they help, never who they "
            "are. A partner club can read these areas, and how many members help there, "
            "if you allow it on the page of that club. "
            "Ask the club's own adviser before switching it on."
        ),
    )
    federation_enabled = models.BooleanField(
        default=False, verbose_name=_("Exchange with other clubs"),
        help_text=_(
            "If on, the site exchanges public events with the partner clubs and tells them "
            "how many members are interested in their events. A partner club can also read "
            "where members help on the road, and how many they are, if you allow it on the "
            "page of that club. No member's name leaves the site. "
            "Ask the club's own adviser before switching it on."
        ),
    )

    # -- SEO tab ------------------------------------------------------------
    seo_indexing = models.BooleanField(
        default=True, verbose_name=_("Allow search engine indexing"),
        help_text=_(
            "If off, every page gets a noindex tag and robots.txt blocks all "
            "crawlers. Useful for test or preview sites."
        ),
    )
    allow_ai_bots = models.BooleanField(
        default=False, verbose_name=_("Allow AI bot crawling"),
        help_text=_(
            "If off, robots.txt asks AI crawlers (GPTBot, ChatGPT-User, "
            "Google-Extended, CCBot, Anthropic, Meta, Bytespider, "
            "PerplexityBot) to stay away."
        ),
    )
    robots_txt_extra = models.TextField(
        blank=True, verbose_name=_("Additional robots.txt rules"),
        help_text=_(
            "Added after the standard rules. For example, Disallow: /private/ "
            "asks search engines to skip that folder."
        ),
    )
    canonical_domain = models.URLField(
        blank=True, verbose_name=_("Canonical domain"),
        help_text=_(
            "Main address of the site, like https://www.example.com, used in "
            "the canonical link of every page. If empty, the address the "
            "visitor typed is used."
        ),
    )

    # -- GitHub tab ---------------------------------------------------------
    github_url = models.URLField(
        blank=True, verbose_name=_("GitHub repository URL"),
        help_text=_(
            "If filled, a 'Fork me on GitHub' ribbon appears in the top right "
            "corner and a GitHub link appears in the footer."
        ),
    )

    # -- Map tab ------------------------------------------------------------
    map_routing_service = models.CharField(
        max_length=20,
        choices=MAP_ROUTING_CHOICES,
        default="openstreetmap",
        verbose_name=_("Map routing service"),
    )
    map_api_key = SecretField(
        context="apps.website.map",
        max_length=255, blank=True, verbose_name=_("Map API key"),
    )
    map_default_center = models.CharField(
        max_length=100, blank=True, verbose_name=_("Default map centre"),
        help_text=_(
            "Club location for the map on the contact page, as "
            "latitude,longitude. Example: 45.4642,9.1900."
        ),
    )
    map_default_zoom = models.IntegerField(
        default=10, verbose_name=_("Default map zoom"),
    )

    # -- Computed helpers ---------------------------------------------------

    @property
    def resolved_site_name(self):
        return self.site_name or getattr(django_settings, "WAGTAIL_SITE_NAME", "Club CMS")

    @property
    def inbox(self):
        """Where the contact form and the requests for a translation arrive."""
        return self.messages_email or self.email

    @property
    def resolved_pwa_name(self):
        return self.pwa_name or self.resolved_site_name

    @property
    def resolved_pwa_short_name(self):
        return self.pwa_short_name or self.resolved_pwa_name

    @property
    def map_latitude(self):
        """Return latitude from map_default_center, or empty string."""
        if self.map_default_center and "," in self.map_default_center:
            return self.map_default_center.split(",")[0].strip()
        return ""

    @property
    def map_longitude(self):
        """Return longitude from map_default_center, or empty string."""
        if self.map_default_center and "," in self.map_default_center:
            return self.map_default_center.split(",")[1].strip()
        return ""

    @property
    def map_embed_url(self):
        """Return an OpenStreetMap embed URL centred on map_default_center."""
        lat = self.map_latitude
        lng = self.map_longitude
        if not lat or not lng:
            return ""
        try:
            flat, flng = float(lat), float(lng)
        except (ValueError, TypeError):
            return ""
        offset = 0.007  # ~500 m
        bbox = f"{flng - offset:.4f},{flat - offset:.4f},{flng + offset:.4f},{flat + offset:.4f}"
        return (
            f"https://www.openstreetmap.org/export/embed.html"
            f"?bbox={bbox}&layer=mapnik&marker={flat},{flng}"
        )

    @property
    def map_link_url(self):
        """Return an OpenStreetMap link URL for the 'view larger' anchor."""
        lat = self.map_latitude
        lng = self.map_longitude
        if not lat or not lng:
            return ""
        return f"https://www.openstreetmap.org/?mlat={lat}&mlon={lng}#map=16/{lat}/{lng}"

    # -- Tabbed admin interface ---------------------------------------------

    base_form_class = SiteSettingsForm

    general_panels = ObjectList(
        [
            MultiFieldPanel(
                [
                    FieldPanel("site_name"),
                    FieldPanel("tagline"),
                    FieldPanel("description"),
                    FieldPanel("card_number_prefix"),
                ],
                heading=_("General"),
            ),
            MultiFieldPanel(
                [FieldPanel("former_member_months")],
                heading=_("Former members"),
            ),
        ],
        heading=_("General"),
    )

    functions_panels = ObjectList(
        [
            MultiFieldPanel(
                [
                    FieldPanel("newsletter_enabled"),
                    FieldPanel("mutual_aid_enabled"),
                    FieldPanel("federation_enabled"),
                ],
                heading=_("Functions"),
                help_text=_(
                    "A function that is off disappears from the site, and what "
                    "it has saved stays. Online payments are switched on in the "
                    "payment settings, for Stripe and for PayPal."
                ),
            ),
        ],
        heading=_("Functions"),
    )

    theme_panels = ObjectList(
        [
            MultiFieldPanel(
                [
                    FieldPanel("theme"),
                    FieldPanel("appearance"),
                    FieldPanel("color_scheme"),
                    FieldPanel("color_scheme_dark"),
                ],
                heading=_("Theme"),
            ),
        ],
        heading=_("Theme"),
    )

    branding_panels = ObjectList(
        [
            MultiFieldPanel(
                [
                    FieldPanel("logo"),
                    FieldPanel("logo_dark"),
                    FieldPanel("favicon"),
                    FieldPanel("logo_text"),
                ],
                heading=_("Branding"),
                help_text=_(
                    "The membership card in PDF shows the first of the two logos that "
                    "can be read on white. Use a PNG or a JPEG."
                ),
            ),
        ],
        heading=_("Branding"),
    )

    contact_panels = ObjectList(
        [
            MultiFieldPanel(
                [
                    FieldPanel("phone"),
                    FieldPanel(
                        "email",
                        help_text=_(
                            "The public address of the club: the site shows it to everybody. "
                            "The messages of the contact form go to “Email for messages from "
                            "the site”, in the Forms tab. They come here only while that "
                            "one is empty."
                        ),
                    ),
                    FieldPanel("certified_email"),
                    FieldPanel("address"),
                    FieldPanel("hours"),
                ],
                heading=_("Contact"),
                help_text=_(
                    "Phone, email and address appear on the contact page and "
                    "the membership card, and in the footer unless the footer "
                    "has its own contact details."
                ),
            ),
            MultiFieldPanel(
                [FieldPanel("legal_name"), FieldPanel("tax_number")],
                heading=_("Legal details"),
                help_text=_("Shown at the bottom of every page, if you write them here."),
            ),
        ],
        heading=_("Contact"),
    )

    social_panels = ObjectList(
        [
            MultiFieldPanel(
                [
                    FieldPanel("facebook_url"),
                    FieldPanel("instagram_url"),
                    FieldPanel("twitter_url"),
                    FieldPanel("youtube_url"),
                    FieldPanel("linkedin_url"),
                    FieldPanel("tiktok_url"),
                ],
                heading=_("Social media"),
                help_text=_(
                    "Full profile addresses starting with https://. Search "
                    "engines use them to link the profiles to the club; the "
                    "footer icons are set in the footer snippet."
                ),
            ),
        ],
        heading=_("Social"),
    )

    navigation_panels = ObjectList(
        [
            MultiFieldPanel(
                [
                    FieldPanel("navbar"),
                    FieldPanel("footer"),
                ],
                heading=_("Navigation"),
            ),
        ],
        heading=_("Navigation"),
    )

    pwa_panels = ObjectList(
        [
            MultiFieldPanel(
                [
                    FieldPanel("pwa_name"),
                    FieldPanel("pwa_short_name"),
                    FieldPanel("pwa_description"),
                    FieldPanel("pwa_icon_192"),
                    FieldPanel("pwa_icon_512"),
                    FieldPanel("pwa_icon_180"),
                    FieldPanel("pwa_theme_color"),
                    FieldPanel("pwa_background_color"),
                ],
                heading=_("Progressive Web App"),
            ),
        ],
        heading=_("PWA"),
    )

    forms_panels = ObjectList(
        [
            MultiFieldPanel(
                [FieldPanel("messages_email")],
                heading=_("Where the messages from the site arrive"),
            ),
            MultiFieldPanel(
                [
                    FieldPanel("captcha_provider"),
                    FieldPanel("captcha_site_key"),
                    FieldPanel("captcha_secret_key"),
                ],
                heading=_("Anti-spam / CAPTCHA"),
            ),
        ],
        heading=_("Forms"),
    )

    map_panels = ObjectList(
        [
            MultiFieldPanel(
                [
                    FieldPanel("map_routing_service"),
                    FieldPanel("map_api_key"),
                    FieldPanel("map_default_center"),
                    FieldPanel("map_default_zoom"),
                ],
                heading=_("Map & routing"),
            ),
        ],
        heading=_("Map"),
    )

    seo_panels = ObjectList(
        [
            MultiFieldPanel(
                [
                    FieldPanel("seo_indexing"),
                    FieldPanel("allow_ai_bots"),
                    FieldPanel("canonical_domain"),
                ],
                heading=_("Indexing & canonical"),
            ),
            MultiFieldPanel(
                [
                    FieldPanel("robots_txt_extra"),
                ],
                heading=_("robots.txt"),
            ),
        ],
        heading=_("SEO"),
    )

    github_panels = ObjectList(
        [
            MultiFieldPanel(
                [
                    FieldPanel("github_url"),
                ],
                heading=_("GitHub"),
            ),
        ],
        heading=_("GitHub"),
    )

    edit_handler = TabbedInterface(
        [
            general_panels,
            functions_panels,
            theme_panels,
            branding_panels,
            contact_panels,
            social_panels,
            navigation_panels,
            pwa_panels,
            forms_panels,
            map_panels,
            seo_panels,
            github_panels,
        ]
    )

    class Meta:
        verbose_name = _("site settings")
        verbose_name_plural = _("site settings")

    def __str__(self) -> str:
        return f"Settings for {self.site}"

    def clean(self):
        super().clean()
        check_typed_colours(self, ("pwa_theme_color", "pwa_background_color"))
        if self.color_scheme_dark and not self.color_scheme_dark.is_dark_mode:
            raise ValidationError(
                {
                    "color_scheme_dark": _(
                        "This colour scheme is for a light page. Choose another one, "
                        "or turn on its “Dark mode”."
                    )
                }
            )
        self._check_captcha_keys()

    def _check_captcha_keys(self):
        from apps.website import captcha

        if self.captcha_provider not in captcha.PROVIDERS:
            return
        missing = {
            name: _("Turnstile and hCaptcha need this key.")
            for name in ("captcha_site_key", "captcha_secret_key")
            if not getattr(self, name)
        }
        if missing:
            raise ValidationError(missing)
        if captcha.Captcha(self).has_wrong_keys():
            raise ValidationError(
                {"captcha_secret_key": _("The service does not know this key.")}
            )


# ═══════════════════════════════════════════════════════════════════════════
# PaymentSettings — separate settings model for payment configuration
# ═══════════════════════════════════════════════════════════════════════════

PAYMENT_MODE_CHOICES = [
    ("test", _("Test")),
    ("live", _("Live")),
]


class PaymentSettingsForm(WagtailAdminModelForm):
    def clean_bank_iban(self):
        """Only a new one: an old mistake must not stop the other settings."""
        typed = self.cleaned_data["bank_iban"]
        if not typed or "bank_iban" not in self.changed_data:
            return typed
        iban = tidy_iban(typed)
        if not is_an_iban(iban):
            raise ValidationError(
                _(
                    "This is not a valid IBAN: a letter or a digit is missing or wrong. Copy it "
                    "again from the papers of the bank."
                )
            )
        return iban


@register_setting
class PaymentSettings(BaseSiteSetting):
    """
    Per-site payment configuration.

    Registered as a separate settings panel so payment credentials
    are isolated from general site settings with granular admin permissions.
    """

    base_form_class = PaymentSettingsForm

    # -- Mode tab -----------------------------------------------------------
    payment_mode = models.CharField(
        max_length=10,
        choices=PAYMENT_MODE_CHOICES,
        default="test",
        verbose_name=_("Payment mode"),
        help_text=_(
            "Test uses the test keys and the PayPal sandbox, so no real money "
            "moves. Switch to Live only after filling in the live keys."
        ),
    )

    # -- Stripe test --------------------------------------------------------
    stripe_test_enabled = models.BooleanField(
        default=False, verbose_name=_("Stripe enabled (test)"),
        help_text=_(
            "If on, people can pay event fees by card through Stripe. "
            "Ask the club's own adviser before switching it on."
        ),
    )
    stripe_test_public_key = models.CharField(
        max_length=255, blank=True, verbose_name=_("Stripe public key (test)"),
        help_text=_(
            "In the Stripe Dashboard, turn on test mode and open Developers > "
            "API keys. Copy the publishable key (pk_test_...)."
        ),
    )
    stripe_test_secret_key = SecretField(
        context="apps.website.payments",
        max_length=255, blank=True, verbose_name=_("Stripe secret key (test)"),
        help_text=_(
            "In the Stripe Dashboard, turn on test mode and open Developers > "
            "API keys. Copy the secret key (sk_test_...) and never share it."
        ),
    )
    stripe_test_webhook_secret = SecretField(
        context="apps.website.payments",
        max_length=255, blank=True, verbose_name=_("Stripe webhook secret (test)"),
        help_text=_(
            "In test mode, open Developers > Webhooks and add the endpoint "
            "https://your-domain/en/events/payment/webhook/stripe/ with the "
            "event checkout.session.completed, then copy its signing secret "
            "(whsec_...). It confirms payments even when the person does not "
            "come back to the site after paying."
        ),
    )

    # -- PayPal test --------------------------------------------------------
    paypal_test_enabled = models.BooleanField(
        default=False, verbose_name=_("PayPal enabled (test)"),
        help_text=_(
            "If on, people can pay event fees with PayPal. "
            "Ask the club's own adviser before switching it on."
        ),
    )
    paypal_test_client_id = models.CharField(
        max_length=255, blank=True, verbose_name=_("PayPal client ID (test)"),
        help_text=_(
            "In the PayPal Developer dashboard open Apps & Credentials, choose "
            "Sandbox and copy the Client ID of your app."
        ),
    )
    paypal_test_secret = SecretField(
        context="apps.website.payments",
        max_length=255, blank=True, verbose_name=_("PayPal secret (test)"),
        help_text=_(
            "Shown next to the Client ID of the same Sandbox app in PayPal "
            "Developer > Apps & Credentials. Never share it."
        ),
    )

    # -- Stripe live --------------------------------------------------------
    stripe_live_enabled = models.BooleanField(
        default=False, verbose_name=_("Stripe enabled (live)"),
        help_text=_(
            "If on, people can pay event fees by card through Stripe. "
            "Ask the club's own adviser before switching it on."
        ),
    )
    stripe_live_public_key = models.CharField(
        max_length=255, blank=True, verbose_name=_("Stripe public key (live)"),
        help_text=_(
            "In the Stripe Dashboard, turn off test mode and open Developers > "
            "API keys. Copy the publishable key (pk_live_...)."
        ),
    )
    stripe_live_secret_key = SecretField(
        context="apps.website.payments",
        max_length=255, blank=True, verbose_name=_("Stripe secret key (live)"),
        help_text=_(
            "In the Stripe Dashboard, turn off test mode and open Developers > "
            "API keys. Copy the secret key (sk_live_...) and never share it."
        ),
    )
    stripe_live_webhook_secret = SecretField(
        context="apps.website.payments",
        max_length=255, blank=True, verbose_name=_("Stripe webhook secret (live)"),
        help_text=_(
            "With test mode off, open Developers > Webhooks and add the endpoint "
            "https://your-domain/en/events/payment/webhook/stripe/ with the "
            "event checkout.session.completed, then copy its signing secret "
            "(whsec_...). It confirms payments even when the person does not "
            "come back to the site after paying."
        ),
    )

    # -- PayPal live --------------------------------------------------------
    paypal_live_enabled = models.BooleanField(
        default=False, verbose_name=_("PayPal enabled (live)"),
        help_text=_(
            "If on, people can pay event fees with PayPal. "
            "Ask the club's own adviser before switching it on."
        ),
    )
    paypal_live_client_id = models.CharField(
        max_length=255, blank=True, verbose_name=_("PayPal client ID (live)"),
        help_text=_(
            "In the PayPal Developer dashboard open Apps & Credentials, choose "
            "Live and copy the Client ID of your app."
        ),
    )
    paypal_live_secret = SecretField(
        context="apps.website.payments",
        max_length=255, blank=True, verbose_name=_("PayPal secret (live)"),
        help_text=_(
            "Shown next to the Client ID of the same Live app in PayPal "
            "Developer > Apps & Credentials. Never share it."
        ),
    )

    # -- Bank transfer ------------------------------------------------------
    bank_transfer_enabled = models.BooleanField(
        default=False, verbose_name=_("Bank transfer enabled"),
        help_text=_(
            "If on, people can pay event fees by bank transfer. They get the "
            "account details on screen and by email."
        ),
    )
    bank_account_holder = models.CharField(
        max_length=255, blank=True, verbose_name=_("Account holder"),
    )
    bank_iban = models.CharField(
        max_length=34, blank=True, verbose_name=_("IBAN"),
        help_text=_(
            "Up to 34 characters without spaces, for example "
            "IT60X0542811101000000123456."
        ),
    )
    bank_bic = models.CharField(
        max_length=11, blank=True, verbose_name=_("BIC / SWIFT"),
        help_text=_(
            "Bank identifier code of 8 or 11 characters, for example BCITITMM."
        ),
    )
    bank_name = models.CharField(
        max_length=255, blank=True, verbose_name=_("Bank name"),
    )
    bank_transfer_instructions = RichTextField(
        blank=True,
        verbose_name=_("Bank transfer instructions"),
        help_text=_(
            "Extra text below the account details, for example a reminder to "
            "put the payment reference in the transfer description."
        ),
    )
    bank_transfer_expiry_days = models.PositiveIntegerField(
        default=5,
        verbose_name=_("Bank transfer expiry (days)"),
        help_text=_(
            "Days the member has to pay, but never later than the day before "
            "the event. Unpaid registrations then expire and the place goes "
            "to the waiting list."
        ),
    )

    # -- Computed helpers ---------------------------------------------------

    @property
    def is_test_mode(self):
        return self.payment_mode == "test"

    @property
    def stripe_enabled(self):
        enabled = self.stripe_test_enabled if self.is_test_mode else self.stripe_live_enabled
        return enabled and not is_unreadable(self.stripe_secret_key)

    @property
    def paypal_enabled(self):
        enabled = self.paypal_test_enabled if self.is_test_mode else self.paypal_live_enabled
        return enabled and not is_unreadable(self.paypal_secret)

    @property
    def stripe_public_key(self):
        if self.is_test_mode:
            return self.stripe_test_public_key
        return self.stripe_live_public_key

    @property
    def stripe_secret_key(self):
        if self.is_test_mode:
            return self.stripe_test_secret_key
        return self.stripe_live_secret_key

    @property
    def stripe_webhook_secret(self):
        if self.is_test_mode:
            return self.stripe_test_webhook_secret
        return self.stripe_live_webhook_secret

    @property
    def paypal_client_id(self):
        if self.is_test_mode:
            return self.paypal_test_client_id
        return self.paypal_live_client_id

    @property
    def paypal_secret(self):
        if self.is_test_mode:
            return self.paypal_test_secret
        return self.paypal_live_secret

    @property
    def paypal_base_url(self):
        if self.is_test_mode:
            return "https://api-m.sandbox.paypal.com"
        return "https://api-m.paypal.com"

    @property
    def available_providers(self):
        """Return list of enabled payment provider keys."""
        providers = []
        if self.stripe_enabled:
            providers.append("stripe")
        if self.paypal_enabled:
            providers.append("paypal")
        if self.bank_transfer_enabled:
            providers.append("bank_transfer")
        return providers

    def clean(self):
        """
        Stripe needs the webhook secret: without it, it cannot tell the site who paid.

        A site that already worked without it can go on: the home page of the admin asks
        for the secret.
        """
        super().clean()
        before = type(self).objects.filter(pk=self.pk).first()
        errors = {}
        for mode in ("test", "live"):
            enabled, secret = f"stripe_{mode}_enabled", f"stripe_{mode}_webhook_secret"
            if not getattr(self, enabled) or getattr(self, secret):
                continue
            goes_on = before and getattr(before, enabled) and not getattr(before, secret)
            starts_now = self.payment_mode == mode and before and before.payment_mode != mode
            if starts_now or not goes_on:
                errors[secret] = _(
                    "Stripe cannot be on without this secret: it could not tell the site "
                    "about a person who pays and closes the page."
                )
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        from apps.events.closing import can_pay_again, working_providers

        stored = PaymentSettings.objects.filter(pk=self.pk).first()
        before = stored and working_providers(stored)
        super().save(*args, **kwargs)
        if stored:  # Otherwise they are made now, because somebody asked for them.
            can_pay_again(self, before)

    # -- Admin panels -------------------------------------------------------

    mode_panels = ObjectList(
        [
            MultiFieldPanel(
                [FieldPanel("payment_mode")],
                heading=_("Active mode"),
            ),
        ],
        heading=_("Mode"),
    )

    test_panels = ObjectList(
        [
            MultiFieldPanel(
                [
                    FieldPanel("stripe_test_enabled"),
                    FieldPanel("stripe_test_public_key"),
                    FieldPanel("stripe_test_secret_key"),
                    FieldPanel("stripe_test_webhook_secret"),
                ],
                heading=_("Stripe (test)"),
            ),
            MultiFieldPanel(
                [
                    FieldPanel("paypal_test_enabled"),
                    FieldPanel("paypal_test_client_id"),
                    FieldPanel("paypal_test_secret"),
                ],
                heading=_("PayPal (test)"),
            ),
        ],
        heading=_("Test configuration"),
        help_text=_("Used only while the payment mode is Test."),
    )

    live_panels = ObjectList(
        [
            MultiFieldPanel(
                [
                    FieldPanel("stripe_live_enabled"),
                    FieldPanel("stripe_live_public_key"),
                    FieldPanel("stripe_live_secret_key"),
                    FieldPanel("stripe_live_webhook_secret"),
                ],
                heading=_("Stripe (live)"),
            ),
            MultiFieldPanel(
                [
                    FieldPanel("paypal_live_enabled"),
                    FieldPanel("paypal_live_client_id"),
                    FieldPanel("paypal_live_secret"),
                ],
                heading=_("PayPal (live)"),
            ),
        ],
        heading=_("Live configuration"),
        help_text=_("Used only while the payment mode is Live. Real money is charged."),
    )

    bank_transfer_panels = ObjectList(
        [
            MultiFieldPanel(
                [
                    FieldPanel("bank_transfer_enabled"),
                    FieldPanel("bank_account_holder"),
                    FieldPanel("bank_iban"),
                    FieldPanel("bank_bic"),
                    FieldPanel("bank_name"),
                    FieldPanel("bank_transfer_instructions"),
                    # Here and not on the field: the text changes without a migration.
                    FieldPanel(
                        "bank_transfer_expiry_days",
                        heading=_("Days to pay"),
                        help_text=_(
                            "How many days people have to pay for an event. Near the event "
                            "they have less: until the day before it, but at least one day. "
                            "After that the site cancels the registration by itself and the "
                            "place is free again. Staff get a notice and decide if the person "
                            "chose a bank transfer, or if it is not certain that the person "
                            "knew the day and could pay."
                        ),
                    ),
                ],
                heading=_("Bank transfer"),
                help_text=_(
                    "Members see these details on the payment instructions "
                    "page after choosing bank transfer."
                ),
            ),
        ],
        heading=_("Bank transfer"),
    )

    edit_handler = TabbedInterface(
        [
            mode_panels,
            test_panels,
            live_panels,
            bank_transfer_panels,
        ]
    )

    class Meta:
        verbose_name = _("payment settings")
        verbose_name_plural = _("payment settings")

    def __str__(self) -> str:
        return f"Payment settings for {self.site}"
