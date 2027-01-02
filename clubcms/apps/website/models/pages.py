"""
Wagtail Page models for the Club CMS website.

The page hierarchy is described in docs/content-model.md.
Template convention: website/pages/{model_name_snake_case}.html
"""

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.core.paginator import EmptyPage, PageNotAnInteger, Paginator
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.http import Http404
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils import timezone
from django.utils.functional import cached_property
from django.utils.text import slugify
from django.utils.translation import get_language
from django.utils.translation import gettext_lazy as _

from modelcluster.contrib.taggit import ClusterTaggableManager
from modelcluster.fields import ParentalKey, ParentalManyToManyField
from taggit.models import TaggedItemBase

from wagtail.admin.panels import (
    FieldPanel,
    FieldRowPanel,
    InlinePanel,
    MultiFieldPanel,
    ObjectList,
    TabbedInterface,
)
from wagtail.fields import RichTextField, StreamField
from wagtail.models import Collection, Locale, Page, Site
from wagtail.search import index
from wagtail.contrib.routable_page.models import RoutablePageMixin, route

# ---------------------------------------------------------------------------
# StreamField block imports from apps.website.blocks (created by AG-3)
# ---------------------------------------------------------------------------
from apps.core.demo import automatic
from apps.core.exceptions import AccessDenied
from apps.core.mail import with_email_note
from apps.core.page_access import visible_pages
from apps.core.positions import LIMITS, LocationForm, parse_coordinates
from apps.core.sections import OnePerLanguageMixin
from apps.members.access import senders_only, why_no_photos
from apps.website.blocks import BODY_BLOCKS, EVENT_BLOCKS, HOME_BLOCKS, NEWS_BLOCKS
from apps.website.functions import NEWSLETTER
from apps.website.links import LINK_HELP, LinkField
from apps.website.models.categories import PageWithCategory
from apps.website.panels import FunctionPanel, OriginalEventPanel, PendingCoverPanel


# ---------------------------------------------------------------------------
# Tagged-item through models (required by django-taggit + modelcluster)
# ---------------------------------------------------------------------------

class NewsPageTag(TaggedItemBase):
    """Through model for NewsPage tags."""

    content_object = ParentalKey(
        "website.NewsPage",
        related_name="tagged_items",
        on_delete=models.CASCADE,
        verbose_name=_("News page"),
    )


class EventPageTag(TaggedItemBase):
    """Through model for EventDetailPage tags."""

    content_object = ParentalKey(
        "website.EventDetailPage",
        related_name="tagged_items",
        on_delete=models.CASCADE,
        verbose_name=_("Event page"),
    )


# ═══════════════════════════════════════════════════════════════════════════
# 1. HomePage
# ═══════════════════════════════════════════════════════════════════════════

class HomePage(Page):
    """
    Main landing page.  Only one instance is allowed per site.
    Hero section + StreamField body + optional featured event.
    """

    # --- Hero section ---
    hero_badge = models.CharField(
        max_length=120,
        blank=True,
        verbose_name=_("Hero badge"),
        help_text=_("Short text above the hero title, e.g. Since 1985."),
    )
    hero_title = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("Hero title"),
        help_text=_(
            "Main headline at the top of the homepage. If empty, the hero shows no headline."
        ),
    )
    hero_subtitle = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("Hero subtitle"),
        help_text=_("One line of text shown under the hero title."),
    )
    hero_image = models.ForeignKey(
        "wagtailimages.Image",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name=_("Hero background image"),
        help_text=_(
            "Shown behind the hero text, cropped to 1920 x 800 pixels. "
            "Also used as the preview image when the page is shared on social media."
        ),
    )
    primary_cta_text = models.CharField(
        max_length=120,
        blank=True,
        verbose_name=_("Primary button text"),
    )
    primary_cta_link = models.ForeignKey(
        "wagtailcore.Page",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name=_("Primary button page"),
    )
    primary_cta_url = LinkField(
        blank=True,
        verbose_name=_("Primary button external URL"),
        help_text=LINK_HELP,
    )
    secondary_cta_text = models.CharField(
        max_length=120,
        blank=True,
        verbose_name=_("Secondary button text"),
    )
    secondary_cta_link = models.ForeignKey(
        "wagtailcore.Page",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name=_("Secondary button page"),
    )
    secondary_cta_url = LinkField(
        blank=True,
        verbose_name=_("Secondary button external URL"),
        help_text=LINK_HELP,
    )

    # --- StreamField body ---
    body = StreamField(
        HOME_BLOCKS,
        blank=True,
        use_json_field=True,
        verbose_name=_("Body"),
        help_text=_(
            "Shown below the upcoming events. If it opens with a Rich text block "
            "plus Statistics or Call to action, they are laid out side by side."
        ),
    )

    # --- Featured content ---
    featured_event = models.ForeignKey(
        "wagtailcore.Page",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name=_("Featured event"),
    )

    # --- Wagtail config ---
    max_count = 1
    # No list of child types: each section says that it goes here, and how many times.
    parent_page_types = ["wagtailcore.Page"]
    template = "website/pages/home_page.html"

    content_panels = Page.content_panels + [
        MultiFieldPanel(
            [
                FieldPanel("hero_badge"),
                FieldPanel("hero_title"),
                FieldPanel("hero_subtitle"),
                FieldPanel("hero_image"),
            ],
            heading=_("Hero section"),
        ),
        MultiFieldPanel(
            [
                FieldPanel("primary_cta_text"),
                FieldPanel("primary_cta_link"),
                FieldPanel("primary_cta_url"),
                FieldPanel("secondary_cta_text"),
                FieldPanel("secondary_cta_link"),
                FieldPanel("secondary_cta_url"),
            ],
            heading=_("Call-to-action buttons"),
            help_text=_(
                "A button appears only when it has both a text and a link. The link is the "
                "chosen page or, if no page is chosen, the external URL."
            ),
        ),
        FieldPanel("body"),
        MultiFieldPanel(
            [
                FieldPanel("featured_event"),
            ],
            heading=_("Featured content"),
        ),
    ]

    promote_panels = Page.promote_panels

    search_fields = Page.search_fields + [
        index.SearchField("hero_title"),
        index.SearchField("hero_subtitle"),
        index.SearchField("body"),
    ]

    class Meta:
        verbose_name = _("Home page")
        verbose_name_plural = _("Home pages")

    def __str__(self) -> str:
        return self.title

    def _split_intro_body_blocks(self):
        opening_block_types = {"rich_text", "stats", "cta"}
        promoted_blocks = {}
        promoted_indices = []
        promoted_raw_values = {}

        for idx, block in enumerate(self.body):
            if block.block_type not in opening_block_types:
                break
            if block.block_type in promoted_blocks:
                break

            promoted_blocks[block.block_type] = block
            promoted_indices.append(idx)
            promoted_raw_values[block.block_type] = self.body.raw_data[idx].get("value", {})

            if len(promoted_blocks) == len(opening_block_types):
                break

        enabled = "rich_text" in promoted_blocks and (
            "stats" in promoted_blocks or "cta" in promoted_blocks
        )
        if not enabled:
            promoted_indices = []
            promoted_blocks = {}

        remaining_blocks = [
            block for index, block in enumerate(self.body) if index not in promoted_indices
        ]

        stats_items = []
        raw_stats_value = promoted_raw_values.get("stats") or {}
        for item in raw_stats_value.get("stats", []):
            if isinstance(item, dict):
                # ListBlock wraps items: {"type": "item", "value": {...}}
                inner = item.get("value", item) if "type" in item else item
                if isinstance(inner, dict):
                    stats_items.append(
                        {
                            "value": inner.get("value", ""),
                            "label": inner.get("label", ""),
                            "icon": inner.get("icon", ""),
                        }
                    )
                else:
                    stats_items.append({"value": inner, "label": "", "icon": ""})
        for item in raw_stats_value.get("items", []):
            if isinstance(item, dict):
                inner = item.get("value", item) if "type" in item else item
                if isinstance(inner, dict):
                    stats_items.append(
                        {
                            "value": inner.get("number", ""),
                            "label": inner.get("label", ""),
                            "icon": inner.get("icon", ""),
                        }
                    )
                else:
                    stats_items.append({"value": inner, "label": "", "icon": ""})

        return {
            "enabled": enabled,
            "rich_text": promoted_blocks.get("rich_text"),
            "stats": promoted_blocks.get("stats"),
            "cta": promoted_blocks.get("cta"),
            "stats_title": raw_stats_value.get("title", ""),
            "stats_items": [item for item in stats_items if item["value"] or item["label"]],
            "remaining": remaining_blocks,
        }

    @cached_property
    def home_intro_section(self):
        return self._split_intro_body_blocks()

    @cached_property
    def remaining_body_blocks(self):
        return self.home_intro_section["remaining"]


# ═══════════════════════════════════════════════════════════════════════════
# 2. AboutPage
# ═══════════════════════════════════════════════════════════════════════════

class AboutPage(OnePerLanguageMixin, Page):
    """
    Main 'About Us' page.  Allows BoardPage as only child type.
    """

    intro = RichTextField(
        blank=True,
        verbose_name=_("Introduction"),
    )
    cover_image = models.ForeignKey(
        "wagtailimages.Image",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name=_("Cover image"),
        help_text=_(
            "Wide image under the page title, cropped to 1200 x 500 pixels. "
            "Also used as the preview image when the page is shared on social media."
        ),
    )
    body = StreamField(
        BODY_BLOCKS,
        blank=True,
        use_json_field=True,
        verbose_name=_("Body"),
    )

    # --- Wagtail config ---
    subpage_types = ["website.BoardPage"]
    template = "website/pages/about_page.html"

    content_panels = Page.content_panels + [
        FieldPanel("intro"),
        FieldPanel("cover_image"),
        FieldPanel("body"),
    ]

    promote_panels = Page.promote_panels

    search_fields = Page.search_fields + [
        index.SearchField("intro"),
        index.SearchField("body"),
    ]

    class Meta:
        verbose_name = _("About page")
        verbose_name_plural = _("About pages")


# ═══════════════════════════════════════════════════════════════════════════
# 3. BoardPage
# ═══════════════════════════════════════════════════════════════════════════

class BoardPage(Page):
    """
    Board of directors / team members page.
    Must be a child of AboutPage.
    """

    intro = RichTextField(
        blank=True,
        verbose_name=_("Introduction"),
    )
    body = StreamField(
        BODY_BLOCKS,
        blank=True,
        use_json_field=True,
        verbose_name=_("Body"),
        help_text=_("Add a Team grid block to list the board members with photo and role."),
    )

    # --- Wagtail config ---
    parent_page_types = ["website.AboutPage"]
    subpage_types = []
    template = "website/pages/board_page.html"

    content_panels = Page.content_panels + [
        FieldPanel("intro"),
        FieldPanel("body"),
    ]

    promote_panels = Page.promote_panels

    search_fields = Page.search_fields + [
        index.SearchField("intro"),
        index.SearchField("body"),
    ]

    class Meta:
        verbose_name = _("Board page")
        verbose_name_plural = _("Board pages")


# ═══════════════════════════════════════════════════════════════════════════
# 4. NewsIndexPage
# ═══════════════════════════════════════════════════════════════════════════

class NewsIndexPage(OnePerLanguageMixin, Page):
    """
    Listing page for all news articles, with filtering and pagination.
    """

    intro = RichTextField(
        blank=True,
        verbose_name=_("Introduction"),
        help_text=_("Shown at the top of the page, above the list of articles."),
    )
    body = StreamField(
        BODY_BLOCKS,
        blank=True,
        use_json_field=True,
        verbose_name=_("Body"),
        help_text=_("Shown below the list of articles and the page numbers."),
    )

    # --- Wagtail config ---
    subpage_types = ["website.NewsPage"]
    template = "website/pages/news_index_page.html"

    content_panels = Page.content_panels + [
        FieldPanel("intro"),
        FieldPanel("body"),
    ]

    promote_panels = Page.promote_panels

    search_fields = Page.search_fields + [
        index.SearchField("intro"),
    ]

    class Meta:
        verbose_name = _("News index page")
        verbose_name_plural = _("News index pages")

    # --- Context / pagination ---

    def get_context(self, request, *args, **kwargs):
        from apps.website.models.snippets import NewsCategory

        context = super().get_context(request, *args, **kwargs)

        all_news = (
            visible_pages(NewsPage.objects.all(), request)
            .descendant_of(self)
            .order_by("-display_date", "-first_published_at")
        )

        # Filtering
        category_slug = request.GET.get("category")
        tag = request.GET.get("tag")

        if category_slug:
            all_news = all_news.filter(category__in=NewsCategory.objects.with_slug(category_slug))
        if tag:
            all_news = all_news.filter(tags__slug=tag)

        # Pagination
        paginator = Paginator(all_news, 12)
        page_number = request.GET.get("page")
        try:
            news_pages = paginator.page(page_number)
        except PageNotAnInteger:
            news_pages = paginator.page(1)
        except EmptyPage:
            news_pages = paginator.page(paginator.num_pages)

        # Provide categories for the filter bar
        context["news_pages"] = news_pages
        context["paginator"] = paginator
        context["categories"] = NewsCategory.objects.in_page_language()
        context["current_category"] = category_slug
        return context


# ═══════════════════════════════════════════════════════════════════════════
# 5. NewsPage
# ═══════════════════════════════════════════════════════════════════════════

class NewsPage(PageWithCategory, Page):
    """
    Individual news article / blog post.
    """

    cover_image = models.ForeignKey(
        "wagtailimages.Image",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name=_("Cover image"),
        help_text=_(
            "Shown at the top of the article and on its card in the news list. "
            "Also used as the preview image on social media."
        ),
    )
    intro = models.TextField(
        blank=True,
        verbose_name=_("Introduction / excerpt"),
        help_text=_(
            "Shown at the top of the article and, cut to 25 words, on its card in the news list."
        ),
    )
    body = StreamField(
        NEWS_BLOCKS,
        blank=True,
        use_json_field=True,
        verbose_name=_("Body"),
    )
    display_date = models.DateField(
        default=timezone.now,
        verbose_name=_("Display date"),
        help_text=_("Shown on the article and used to sort the news list, newest first."),
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="news_articles",
        verbose_name=_("Author"),
        help_text=_(
            "Shown by name on the article and on its card in the news list. "
            "Leave empty for no byline."
        ),
    )

    # Tags and categories
    tags = ClusterTaggableManager(
        through="website.NewsPageTag",
        blank=True,
        verbose_name=_("Tags"),
        help_text=_("Visitors can click a tag to see all articles with the same tag."),
    )
    category = models.ForeignKey(
        "website.NewsCategory",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="news_pages",
        verbose_name=_("Category"),
        help_text=_(
            "Visitors can filter the news list by category. "
            "Categories are managed under Snippets."
        ),
    )
    send_newsletter = models.BooleanField(
        default=False,
        verbose_name=_("Send this article to the newsletter subscribers"),
        help_text=_(
            "The title and the introduction leave by email when the article goes "
            "online. This happens only once: later changes and translations send "
            "nothing. An article that is not public is not sent."
        ),
    )

    # --- Wagtail config ---
    # The copy of an article is a new article: its editor decides again.
    exclude_fields_in_copy = ["send_newsletter"]
    parent_page_types = ["website.NewsIndexPage"]
    subpage_types = []
    template = "website/pages/news_page.html"

    content_panels = Page.content_panels + [
        MultiFieldPanel(
            [
                FieldPanel("display_date"),
                FieldPanel("author"),
            ],
            heading=_("Article metadata"),
        ),
        PendingCoverPanel(),
        FieldPanel("cover_image"),
        FieldPanel("intro"),
        FieldPanel("body"),
        MultiFieldPanel(
            [
                FieldPanel("category"),
                FieldPanel("tags"),
            ],
            heading=_("Categorisation"),
        ),
        FunctionPanel(
            [FieldPanel("send_newsletter")], heading=_("Newsletter"), function=NEWSLETTER
        ),
    ]

    promote_panels = Page.promote_panels

    search_fields = Page.search_fields + [
        index.SearchField("intro"),
        index.SearchField("body"),
        index.SearchField("category_names"),
        # Not the full name: a public search would tell who is behind a display name
        index.RelatedFields("author", [index.SearchField("get_visible_name")]),
    ]

    class Meta:
        verbose_name = _("News page")
        verbose_name_plural = _("News pages")
        ordering = ["-display_date"]

    @cached_property
    def reading_time(self) -> int:
        """Estimated reading time in minutes based on body content."""
        word_count = len(self.intro.split()) if self.intro else 0
        for block in self.body:
            if hasattr(block.value, "source"):
                word_count += len(str(block.value.source).split())
            else:
                word_count += len(str(block.value).split())
        minutes = max(1, round(word_count / 200))
        return minutes


# ═══════════════════════════════════════════════════════════════════════════
# 6. EventsPage (Index)
# ═══════════════════════════════════════════════════════════════════════════

class EventsPage(OnePerLanguageMixin, Page):
    """
    Listing page for upcoming and past events with filtering and pagination.
    """

    intro = RichTextField(
        blank=True,
        verbose_name=_("Introduction"),
        help_text=_("Shown at the top of the page, above the list of events."),
    )
    body = StreamField(
        BODY_BLOCKS,
        blank=True,
        use_json_field=True,
        verbose_name=_("Body"),
        help_text=_("Shown below the list of events and the page numbers."),
    )

    # --- Wagtail config ---
    subpage_types = ["website.EventDetailPage"]
    template = "website/pages/events_page.html"

    content_panels = Page.content_panels + [
        FieldPanel("intro"),
        FieldPanel("body"),
    ]

    promote_panels = Page.promote_panels

    search_fields = Page.search_fields + [
        index.SearchField("intro"),
    ]

    class Meta:
        verbose_name = _("Events page")
        verbose_name_plural = _("Events pages")

    # --- Context / pagination ---

    def get_context(self, request, *args, **kwargs):
        from apps.events.utils import with_own_registration
        from apps.website.models.snippets import EventCategory

        context = super().get_context(request, *args, **kwargs)
        now = timezone.now()

        events_qs = (
            visible_pages(EventDetailPage.objects.all(), request)
            .descendant_of(self)
        )

        # Determine which view: upcoming (default) or past
        show = request.GET.get("show", "upcoming")

        if show == "past":
            events_qs = events_qs.filter(start_date__lt=now).order_by("-start_date")
        else:
            events_qs = events_qs.filter(start_date__gte=now).order_by("start_date")

        # Filtering
        category_slug = request.GET.get("category")
        tag = request.GET.get("tag")

        if category_slug:
            events_qs = events_qs.filter(
                category__in=EventCategory.objects.with_slug(category_slug)
            )
        if tag:
            events_qs = events_qs.filter(tags__slug=tag)

        # Text search: last, because its results cannot be filtered. It accepts
        # only filters on indexed fields, so the ones above become a list of ids.
        search_query = request.GET.get("q", "").strip()
        if search_query:
            found = list(events_qs.values_list("pk", flat=True))
            events_qs = EventDetailPage.objects.filter(pk__in=found).search(search_query)

        # Pagination
        paginator = Paginator(events_qs, 12)
        page_number = request.GET.get("page")
        try:
            events = paginator.page(page_number)
        except PageNotAnInteger:
            events = paginator.page(1)
        except EmptyPage:
            events = paginator.page(paginator.num_pages)

        events.object_list = with_own_registration(
            getattr(request, "user", None), events.object_list
        )

        # Categories for filter UI
        categories = EventCategory.objects.in_page_language()

        context["event_pages"] = events
        context["paginator"] = paginator
        context["show"] = show
        context["categories"] = categories
        context["current_category"] = category_slug
        context["search_query"] = search_query
        return context


# ═══════════════════════════════════════════════════════════════════════════
# 7. EventDetailPage
# ═══════════════════════════════════════════════════════════════════════════

class EventDetailPage(PageWithCategory, RoutablePageMixin, Page):
    """
    Individual event with details, location, registration, and pricing.

    Uses RoutablePageMixin so that sub-routes like ``register/`` are
    served by the same Wagtail page, keeping URLs human-friendly.
    """

    # --- Core Fields ---
    cover_image = models.ForeignKey(
        "wagtailimages.Image",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name=_("Cover image"),
        help_text=_(
            "Shown at the top of the event page and on its card in the events list. "
            "Also used as the preview image on social media."
        ),
    )
    intro = models.TextField(
        blank=True,
        verbose_name=_("Introduction / excerpt"),
        help_text=_("Shown at the top of the event page and on its card in the events list."),
    )
    body = StreamField(
        EVENT_BLOCKS,
        blank=True,
        use_json_field=True,
        verbose_name=_("Body"),
    )

    # --- Date/Time ---
    start_date = models.DateTimeField(
        verbose_name=_("Start date & time"),
        help_text=_("After this moment the event moves to the past events list."),
    )
    end_date = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_("End date & time"),
        help_text=_("Leave empty if the event has no set end time."),
    )

    # --- Location ---
    location_name = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("Venue name"),
    )
    location_address = models.CharField(
        max_length=500,
        blank=True,
        verbose_name=_("Address"),
        help_text=_("Shown under the venue name, and hidden if the venue name is empty."),
    )
    location_coordinates = models.CharField(
        max_length=100,
        blank=True,
        verbose_name=_("Coordinates"),
        help_text=_(
            "Latitude and longitude separated by a comma, e.g. 45.4642,9.1900. "
            "When filled in, the event page shows a map."
        ),
    )
    latitude = models.FloatField(
        null=True,
        blank=True,
        editable=False,
        verbose_name=_("Latitude"),
    )
    longitude = models.FloatField(
        null=True,
        blank=True,
        editable=False,
        verbose_name=_("Longitude"),
    )

    # --- Registration ---
    registration_open = models.BooleanField(
        default=False,
        verbose_name=_("Registration open"),
        help_text=_(
            "If off, the event page shows registration as closed, even before the deadline."
        ),
    )
    registration_deadline = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_("Registration deadline"),
        help_text=_(
            "Must be before the event start. A pricing tier marked as "
            "registration deadline takes priority over this date."
        ),
    )
    max_attendees = models.PositiveIntegerField(
        default=0,
        verbose_name=_("Max attendees"),
        help_text=_(
            "Leave 0 for no limit. When the limit is reached, registration shows as closed."
        ),
    )

    # --- Pricing ---
    base_fee = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        default=0,
        verbose_name=_("Base fee"),
        help_text=_("Price per person in euros, e.g. 25.00. Leave 0 for a free event."),
    )
    early_bird_discount = models.PositiveIntegerField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        verbose_name=_("Early-bird discount (%)"),
        help_text=_(
            "Applied until the early-bird deadline. If the active pricing tier "
            "has a higher discount, that one is used instead: the two do not add "
            "up. The member discount is added."
        ),
    )
    early_bird_deadline = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_("Early-bird deadline"),
        help_text=_("After this moment the event page shows the full price again."),
    )
    member_discount_percent = models.PositiveIntegerField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        verbose_name=_("Member discount (%)"),
        help_text=_(
            "Applies to active members. If a member's plan gives a higher "
            "discount, that one is used instead."
        ),
    )

    # --- Guest & Passenger ---
    allow_guests = models.BooleanField(
        default=True,
        verbose_name=_("Allow guest registration"),
    )
    passenger_fee = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        default=0,
        verbose_name=_("Passenger fee"),
        help_text=_("Price for a passenger. Leave 0 to charge the same as the base fee."),
    )
    passenger_member_discount_percent = models.PositiveIntegerField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        verbose_name=_("Passenger member discount (%)"),
        help_text=_("Applies when the person registering is an active member."),
    )
    passenger_included = models.BooleanField(
        default=False,
        verbose_name=_("Passenger included in base fee"),
        help_text=_("If on, passengers ride for free and the passenger fee is ignored."),
    )

    # --- Route / Logistics ---
    meeting_point = models.CharField(
        max_length=500,
        blank=True,
        verbose_name=_("Meeting point"),
    )
    difficulty_level = models.CharField(
        max_length=20,
        blank=True,
        choices=[
            ("easy", _("Easy")),
            ("moderate", _("Moderate")),
            ("hard", _("Hard")),
            ("expert", _("Expert")),
        ],
        verbose_name=_("Difficulty level"),
    )

    # --- Tags and categories ---
    tags = ClusterTaggableManager(
        through="website.EventPageTag",
        blank=True,
        verbose_name=_("Tags"),
        help_text=_("Visitors can click a tag to see all events with the same tag."),
    )
    category = models.ForeignKey(
        "website.EventCategory",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="events",
        verbose_name=_("Category"),
        help_text=_(
            "Visitors can filter the events list by category. "
            "Categories are managed under Snippets."
        ),
    )

    # --- Organizer ---
    organizer_name = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("Organizer name"),
        help_text=_(
            "Not shown on the page; used only in the event data read by search "
            "engines. If empty, the club name is used."
        ),
    )
    organizer_url = models.URLField(
        blank=True,
        verbose_name=_("Organizer URL"),
        help_text=_("Used only in search engine data, and only if an organizer name is set."),
    )

    # --- Wagtail config ---
    parent_page_types = ["website.EventsPage"]
    subpage_types = []
    template = "website/pages/event_detail_page.html"

    # --- Panels ---
    content_panels = Page.content_panels + [
        PendingCoverPanel(),
        FieldPanel("cover_image"),
        FieldPanel("intro"),
        OriginalEventPanel(),
        MultiFieldPanel(
            [
                FieldRowPanel(
                    [
                        FieldPanel("start_date"),
                        FieldPanel("end_date"),
                    ]
                ),
            ],
            heading=_("Schedule"),
        ),
        FieldPanel("body"),
        MultiFieldPanel(
            [
                FieldPanel("category"),
                FieldPanel("tags"),
            ],
            heading=_("Categorisation"),
        ),
        MultiFieldPanel(
            [
                FieldPanel("organizer_name"),
                FieldPanel("organizer_url"),
            ],
            heading=_("Organizer"),
        ),
    ]

    registration_panels = [
        OriginalEventPanel(),
        MultiFieldPanel(
            [
                FieldPanel("registration_open"),
                FieldPanel("registration_deadline"),
                # Here and not on the field: the text changes without a migration.
                FieldPanel(
                    "max_attendees",
                    help_text=_(
                        "Places for people: the registrant, each guest and the "
                        "passenger take one each. Leave 0 for no limit. When no place "
                        "is left, registration shows as closed."
                    ),
                ),
                FieldPanel(
                    "allow_guests",
                    help_text=_(
                        "Off: only people who sign in can register, and they can still "
                        "bring others. On: everybody can. Who has already registered "
                        "keeps the place."
                    ),
                ),
            ],
            heading=_("Registration settings"),
        ),
        MultiFieldPanel(
            [
                FieldPanel("base_fee"),
                FieldPanel("member_discount_percent"),
                FieldPanel("early_bird_discount"),
                FieldPanel("early_bird_deadline"),
            ],
            heading=_("Pricing"),
        ),
        MultiFieldPanel(
            [
                FieldPanel("passenger_fee"),
                FieldPanel("passenger_member_discount_percent"),
                FieldPanel("passenger_included"),
            ],
            heading=_("Passenger pricing"),
        ),
        InlinePanel("pricing_tiers", label=_("Pricing tiers")),
    ]

    base_form_class = LocationForm

    map_panels = [
        MultiFieldPanel(
            [
                FieldPanel("location_name"),
                FieldPanel("location_address"),
                FieldPanel("location_coordinates"),
                FieldPanel("meeting_point"),
                FieldPanel("difficulty_level"),
            ],
            heading=_("Location"),
        ),
    ]

    promote_panels = Page.promote_panels

    edit_handler = TabbedInterface(
        [
            ObjectList(content_panels, heading=_("Content")),
            ObjectList(map_panels, heading=_("Location")),
            ObjectList(registration_panels, heading=_("Registration")),
            ObjectList(promote_panels, heading=_("Promote")),
            ObjectList(Page.settings_panels, heading=_("Settings")),
        ]
    )

    search_fields = Page.search_fields + [
        index.SearchField("intro"),
        index.SearchField("body"),
        index.SearchField("location_name"),
        index.SearchField("location_address"),
        index.SearchField("meeting_point"),
        index.SearchField("category_names"),
        index.FilterField("latitude"),
        index.FilterField("longitude"),
        index.FilterField("start_date"),
    ]

    class Meta:
        verbose_name = _("Event detail page")
        verbose_name_plural = _("Event detail pages")
        ordering = ["-start_date"]

    def clean(self):
        super().clean()
        if self.registration_deadline and self.start_date:
            if self.registration_deadline >= self.start_date:
                raise ValidationError(
                    {"registration_deadline": _("Registration deadline must be before the event start date.")}
                )
        # Auto-populate latitude/longitude from location_coordinates
        self._sync_lat_lng()

    def save(self, *args, **kwargs):
        from apps.events.closing import event_has_moved, event_is_back
        from apps.events.payment import is_online
        from apps.events.utils import original_version

        self._sync_lat_lng()
        # A draft is saved without its dates.
        fields = kwargs.get("update_fields")
        stored = EventDetailPage.objects.filter(pk=self.pk)
        before = fields is None or "start_date" in fields
        before = before and stored.values_list("start_date", flat=True).first()
        goes_online = self.live and (fields is None or "live" in fields) and not is_online(self)
        super().save(*args, **kwargs)
        if goes_online:
            event_is_back(self)
        if before and before != self.start_date:
            versions = EventDetailPage.objects.filter(translation_key=self.translation_key)
            if original_version(versions).pk == self.pk:
                event_has_moved(self, before)

    def _sync_lat_lng(self):
        """Latitude and longitude of location_coordinates, none for a place that cannot exist."""
        self.latitude, self.longitude = parse_coordinates(self.location_coordinates) or (None, None)

    @classmethod
    def from_db(cls, *args, **kwargs):
        # Older versions saved the two numbers without a check.
        page = super().from_db(*args, **kwargs)
        for name in LIMITS.keys() - page.get_deferred_fields():
            value = getattr(page, name)
            # The comparison is also false for "nan".
            if value is not None and not abs(value) <= LIMITS[name][0]:
                setattr(page, name, None)
        return page

    # --- Computed properties ---

    @cached_property
    def original(self):
        """
        The language version that decides dates, limit and prices for all of them.

        wagtail-localize copies these fields to the translations, but only when staff
        update them. A page detached from it keeps its own values.
        """
        from apps.events.utils import original_version

        if not self.pk:  # the preview of a new event
            return self
        original = original_version(
            EventDetailPage.objects.filter(translation_key=self.translation_key)
        )
        # This object can be a draft: its values are not in the database.
        if original is None or original.pk == self.pk:
            return self
        original.original = original
        return original

    @property
    def is_past(self) -> bool:
        """Return True if the event has already ended (or started, when no end_date)."""
        reference = self.original.end_date or self.original.start_date
        return reference < timezone.now()

    @property
    def computed_deadline(self):
        """Deadline from PricingTier with is_deadline=True, or fallback to registration_deadline."""
        from datetime import timedelta

        original = self.original
        deadline_tier = original.pricing_tiers.filter(is_deadline=True).first()
        if deadline_tier and original.start_date:
            offset = timedelta(
                days=deadline_tier.days_before,
                hours=deadline_tier.hours_before,
                minutes=deadline_tier.minutes_before,
            )
            return original.start_date - offset
        return original.registration_deadline

    @property
    def is_registration_open(self) -> bool:
        """Check if registration is currently accepted."""
        if not self.original.registration_open:
            return False
        if self.is_past:
            return False
        deadline = self.computed_deadline
        if deadline and timezone.now() > deadline:
            return False
        return not self.is_full

    def registration_state(self, request) -> str:
        """
        What the visitor can do now: "open", "closed", or "later".

        Later means that the event has a price, and the club has not published its conditions
        of sale yet: see apps/events/conditions.py.
        """
        from apps.events.conditions import are_missing_for

        if not self.is_registration_open:
            return "closed"
        return "later" if are_missing_for(request, self) else "open"

    @property
    def has_price(self) -> bool:
        """Whether somebody can have something to pay, before any discount."""
        original = self.original
        passenger_fee = 0 if original.passenger_included else original.passenger_fee
        return (original.base_fee or 0) > 0 or (passenger_fee or 0) > 0

    @property
    def is_full(self) -> bool:
        limit = self.original.max_attendees
        return bool(limit) and self.confirmed_count >= limit

    @cached_property
    def confirmed_count(self) -> int:
        """People with a place, from every language: registrants, guests, passengers."""
        from apps.events.models import EventRegistration

        return EventRegistration.objects.of_event(self).holding_seats().seats()

    @property
    def spots_remaining(self) -> int | None:
        """Return the places left for people, or None if unlimited."""
        if not self.original.max_attendees:
            return None
        remaining = self.original.max_attendees - self.confirmed_count
        return max(0, remaining)

    def get_context(self, request, *args, **kwargs):
        context = super().get_context(request, *args, **kwargs)
        if request.user.is_authenticated:
            from apps.events.models import EventFavorite
            from apps.events.utils import own_registrations

            context["user_registration"] = own_registrations(request.user, [self]).get(
                self.translation_key
            )
            context["is_favorited"] = (
                EventFavorite.objects.of_event(self).filter(user=request.user).exists()
            )
        return context

    # ------------------------------------------------------------------
    # Routable sub-pages
    # ------------------------------------------------------------------

    @route(r"^$")
    def detail_view(self, request):
        """Serve the normal event detail page."""
        return self.render(request)

    @route(r"^register/$", name="register")
    def register_view(self, request):
        """
        Handle event registration for both authenticated and guest users.

        GET:  display the registration form with pricing info.
        POST: validate and create the EventRegistration record.
        """
        from apps.events.conditions import conditions_for
        from apps.events.forms import EventRegistrationForm, GuestRegistrationForm
        from apps.events.utils import calculate_price, events_area_url, own_registrations

        user = request.user if request.user.is_authenticated else None
        if not user and not self.original.allow_guests:
            messages.info(
                request, _("Only people with an account can register for this event. Please sign in.")
            )
            return redirect_to_login(request.path)
        own = own_registrations(request.user, [self]).get(self.translation_key)
        if own and request.method != "POST":
            messages.info(
                request,
                _("You are already registered for this event.")
                if own.holds_seats
                else _("You are on the waiting list"),
            )
            site = Site.find_for_request(request)
            return redirect(events_area_url("my_registrations", default=self.url, site=site))
        if self.registration_state(request) == "later":
            return self.render(
                request,
                template="events/register.html",
                context_overrides={"event": self, "page": self, "opens_later": True},
            )
        form_class = EventRegistrationForm if user else GuestRegistrationForm
        conditions = conditions_for(request, self, calculate_price(self, user=user))
        options = {
            "event_page": self,
            "user": user,
            "conditions": conditions,
            "conditions_url": conditions.get_url(request) if conditions else "",
        }

        if request.method == "POST":
            form = form_class(request.POST, **options)
            if form.is_valid():
                return self._process_registration(request, form, user)
        else:
            form = form_class(**options)

        return self._render_register_form(request, form, user)

    @route(r"^toggle-favorite/$", name="toggle_favorite")
    def toggle_favorite_view(self, request):
        """
        Toggle this event as a favorite for the authenticated user.

        POST only.  Returns JSON for AJAX, redirect for plain forms.
        Includes a server-side debounce (1 second) to prevent spamming.
        """
        from django.core.cache import cache
        from django.http import JsonResponse
        from django.shortcuts import redirect

        from apps.events.models import EventFavorite

        if not request.user.is_authenticated:
            from django.conf import settings as django_settings

            login_url = getattr(django_settings, "LOGIN_URL", "/account/login/")
            return redirect(f"{login_url}?next={request.path}")

        if request.method != "POST":
            raise Http404

        # Server-side debounce
        cache_key = f"toggle_fav_{request.user.pk}"
        if cache.get(cache_key):
            if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                return JsonResponse(
                    {"error": _("Please wait before toggling again.")},
                    status=429,
                )
            return redirect(request.META.get("HTTP_REFERER", self.url))
        cache.set(cache_key, True, 1)

        removed, _by_model = (
            EventFavorite.objects.of_event(self).filter(user=request.user).delete()
        )
        created = not removed
        if created:
            EventFavorite.objects.get_or_create(user=request.user, event=self)

        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return JsonResponse({"favorited": created, "event_pk": self.pk})

        return redirect(request.META.get("HTTP_REFERER", self.url))

    @route(r"^ics/$", name="event_ics")
    def event_ics_view(self, request):
        """Export this event as an ICS file download."""
        from django.http import HttpResponse

        from apps.events.utils import generate_single_ics

        if not self.start_date:
            raise Http404

        ics_content = generate_single_ics(self)
        response = HttpResponse(ics_content, content_type="text/calendar")
        date_prefix = self.start_date.strftime("%Y-%m-%d")
        slug = slugify(self.title)[:60]
        filename = f"{date_prefix}-{slug}.ics"
        response["Content-Disposition"] = (
            f'attachment; filename="{filename}"'
        )
        return response

    def _process_registration(self, request, form, user):
        """Validate business rules and create the EventRegistration."""
        from django.contrib import messages
        from django.db import transaction
        from django.shortcuts import redirect
        from django.utils import timezone as tz

        from apps.events.conditions import accepted_version, are_missing_for, digest_of
        from apps.events.guests import guest_url, offer_transfer
        from apps.events.models import EventRegistration
        from apps.events.payment import give_deadline, payment_settings_of
        from apps.events.utils import (
            calculate_price,
            lock_event,
            price_key,
            registration_total,
        )

        # Validate registration is open
        if not self.is_registration_open or are_missing_for(request, self):
            form.add_error(
                None,
                _("This event is full.")
                if self.is_full
                else _("Registration is not open for this event."),
            )
            return self._render_register_form(request, form, user)

        # Check deadline
        deadline = self.computed_deadline
        if deadline and tz.now() > deadline:
            form.add_error(None, _("The registration deadline has passed."))
            return self._render_register_form(request, form, user)

        # Check member permissions
        if user and hasattr(user, "can_register_events"):
            if not user.can_register_events:
                form.add_error(
                    None,
                    _(
                        "Your membership does not include event registration. "
                        "Please upgrade your membership."
                    ),
                )
                return self._render_register_form(request, form, user)

        # Calculate payment amount
        pricing = calculate_price(self, user=user)
        if request.POST.get("price_shown", price_key(pricing)) != price_key(pricing):
            form.add_error(
                None,
                _(
                    "The price has changed since you opened this page. "
                    "Check the new price and confirm again."
                ),
            )
            return self._render_register_form(request, form, user)
        if form.conditions and request.POST.get("conditions_shown") != digest_of(form.conditions):
            form.ask_for_the_terms_again()
            return self._render_register_form(request, form, user)
        payment_amount = registration_total(
            pricing,
            guests=form.cleaned_data.get("guests") or 0,
            has_passenger=form.cleaned_data.get("has_passenger", False),
        )

        # Build registration
        registration = form.save(commit=False)
        registration.event = self
        registration.payment_amount = payment_amount

        if user:
            registration.user = user
        else:
            registration.language = get_language()

        if form.conditions:
            registration.conditions = accepted_version(form.conditions)
            registration.conditions_accepted_at = tz.now()

        if payment_amount <= 0:
            registration.payment_status = "paid"
            registration.payment_provider = "free"

        with transaction.atomic():
            # One registration at a time from here: the seats, and a double click.
            limit = lock_event(self).max_attendees
            registrations = EventRegistration.objects.of_event(self)

            if user and registrations.filter(
                user=user, status__in=["registered", "confirmed", "waitlist"]
            ).exists():
                form.add_error(None, _("You are already registered for this event."))
                return self._render_register_form(request, form, user)

            if limit and registration.seats > limit:
                form.add_error(
                    None,
                    _(
                        "This event has {places} places in all, fewer than the people "
                        "you want to register."
                    ).format(places=limit),
                )
                return self._render_register_form(request, form, user)

            taken = registrations.holding_seats().seats()
            if limit and taken + registration.seats > limit:
                registration.status = "waitlist"
            else:
                registration.status = "registered"
            give_deadline(registration, payment_settings_of(self))
            registration.save()
            offer_transfer(registration)  # the email of the commit says how to pay

        if user:
            return self._after_member_registration(request, registration)
        return redirect(guest_url(registration))

    def _after_member_registration(self, request, registration):
        """Say how it went and open the page where the member pays or sees the registration."""
        from django.utils.formats import date_format, number_format

        from apps.events.utils import events_area_url

        page, args = "my_registrations", None
        if registration.awaits_payment:
            page, args = "payment_choice", [registration.pk]
        # Where the member is signed in.
        area = events_area_url(page, args, default="", site=Site.find_for_request(request))

        if registration.status == "waitlist":
            messages.info(
                request,
                with_email_note(_(
                    "There are not enough places left: you are on the waiting list. "
                    "We will write to you if a place becomes free."
                )),
            )
        elif registration.awaits_payment and not area:
            messages.warning(
                request,
                _(
                    "You are registered. This site has no page for payments: write to the "
                    "club to agree how to pay {amount} \u20ac."
                ).format(amount=number_format(registration.payment_amount, decimal_pos=2)),
            )
        else:
            messages.success(
                request,
                _("You are registered for {event} on {date}.").format(
                    event=self.title,
                    date=date_format(
                        timezone.localtime(self.original.start_date), "DATETIME_FORMAT"
                    ),
                ),
            )
        return redirect(area or self.url)

    @route(r"^registration/(\d+)/([\w-]+)/$", name="guest_registration")
    def guest_registration_view(self, request, pk, signature):
        """Where a guest, who has no account, sees the registration and pays for it."""
        from django.utils.cache import add_never_cache_headers

        from apps.events.cancellations import can_cancel
        from apps.events.guests import guest_url, registration_of, start_payment
        from apps.events.payment import (
            NOT_A_TAX_DOCUMENT,
            check_stripe_session,
            closed_note,
            payment_details,
            payment_settings_of,
            ways_to_pay,
        )

        registration = registration_of(pk, signature, self)
        if registration is None:
            raise Http404
        payment_settings = payment_settings_of(registration.event)
        address = self.url + self.reverse_subpage("guest_registration", args=[pk, signature])
        error = ""

        if request.method == "POST":
            if not registration.awaits_payment or registration.payment_question:
                return redirect(address)
            next_address = start_payment(
                request.POST.get("provider", ""), registration, payment_settings, request
            )
            if next_address:
                return redirect(next_address)
            if not registration.awaits_payment or registration.payment_question:
                return redirect(address)
            error = _("Payment service temporarily unavailable. Please try again.")
        elif "session_id" in request.GET:
            check_stripe_session(registration)
            if not registration.awaits_payment:
                return redirect(address)
        elif "unpaid" in request.GET:
            error = _("Your payment was not completed. You can choose again how to pay.")

        providers, transfer_too_late = ways_to_pay(registration, payment_settings)
        if registration.awaits_transfer:
            providers = [provider for provider in providers if provider != "bank_transfer"]
        # What the staff still have to decide about: only the refund of who gave up the place,
        # or also money that came when there was no place.
        undecided = set(registration.late_payments.waiting().values_list("reason", flat=True))
        refund_to_decide = registration.status == "cancelled" and undecided == {"cancelled"}
        response = self.render(
            request,
            template="events/guest_registration.html",
            context_overrides={
                "registration": registration,
                "event": self,
                "payment_settings": payment_settings,
                "payment_details": payment_details(registration),
                "not_a_tax_document": NOT_A_TAX_DOCUMENT,
                "closed_note": closed_note(registration),
                "available_providers": providers,
                "transfer_too_late": transfer_too_late,
                "error": error,
                "cancel_url": guest_url(registration, page="guest_cancel")
                if can_cancel(registration)
                else "",
                # Stripe has sent the person back, but does not confirm the payment yet.
                "processing": "session_id" in request.GET,
                "refund_to_decide": refund_to_decide,
                "no_place": registration.has_money
                and not registration.holds_seats
                and bool(undecided)
                and not refund_to_decide,
                "contact_page": ContactPage.for_visitor(request, Locale.get_active()),
                "page": self,
            },
        )
        add_never_cache_headers(response)
        return response

    @route(r"^registration/(\d+)/([\w-]+)/cancel/$", name="guest_cancel")
    def guest_cancel_view(self, request, pk, signature):
        """
        A guest cancels the registration, after a question.

        Opening the address changes nothing: mail programs open the links by themselves.
        """
        from django.utils.cache import add_never_cache_headers

        from apps.events.cancellations import can_cancel, cancel_own
        from apps.events.guests import registration_of

        registration = registration_of(pk, signature, self)
        if registration is None:
            raise Http404
        address = self.url + self.reverse_subpage("guest_registration", args=[pk, signature])
        if request.method == "POST":
            # The page of the registration says it, now and later: no message above it.
            cancel_own(registration)
            return redirect(address)
        if not can_cancel(registration):
            return redirect(address)
        response = self.render(
            request,
            template="events/guest_cancel.html",
            context_overrides={
                "registration": registration,
                "event": self,
                "registration_url": address,
                "page": self,
            },
        )
        add_never_cache_headers(response)
        return response

    @route(r"^registration/(\d+)/([\w-]+)/paypal/$", name="guest_paypal_return")
    def guest_paypal_return_view(self, request, pk, signature):
        """PayPal sends the guest back here: take the money of the order just approved."""
        from apps.events.guests import registration_of
        from apps.events.payment import payment_settings_of, settle_paypal_order

        registration = registration_of(pk, signature, self)
        if registration is None:
            raise Http404
        outcome = settle_paypal_order(registration, payment_settings_of(registration.event))
        address = self.url + self.reverse_subpage("guest_registration", args=[pk, signature])
        # Without an answer the page says that the payment is being processed.
        return redirect(address + ("?unpaid=1" if outcome == "unpaid" else ""))

    def _render_register_form(self, request, form, user):
        """Render the register form with its prices."""
        from apps.events.conditions import digest_of
        from apps.events.payment import deadline_before_registering, payment_settings_of
        from apps.events.utils import calculate_price, price_key, registration_totals

        pricing = calculate_price(self, user=user)
        pay_by = ""
        if pricing["final_price"] or pricing["passenger_price"]:
            pay_by = deadline_before_registering(self, payment_settings_of(self), user)
        return self.render(
            request,
            template="events/register.html",
            context_overrides={
                "form": form,
                "event": self,
                "pricing": pricing,
                "price_key": price_key(pricing),
                "conditions_key": digest_of(form.conditions) if form.conditions else "",
                "totals": registration_totals(pricing),
                "pay_by": pay_by,
                "page": self,
            },
        )

    # The last one of the class: above it, ``route`` is the decorator.
    def route(self, request, path_components):
        """
        A guest has only the address of the registration, below one language of the event.

        If that language is offline, another one answers at the same address.
        """
        if not self.live and path_components[:1] == ["registration"]:
            from apps.events.utils import one_per_event

            online = EventDetailPage.objects.live().filter(translation_key=self.translation_key)
            for page in one_per_event(online, get_language()):
                return page.route(request, path_components)
        return super().route(request, path_components)


# ═══════════════════════════════════════════════════════════════════════════
# 7b. EventsAreaPage
# ═══════════════════════════════════════════════════════════════════════════

class EventsAreaPage(OnePerLanguageMixin, RoutablePageMixin, Page):
    """
    Container page for authenticated event-management views.

    Routes:
        /                              — landing (redirect to my-registrations)
        /my-registrations/             — list user's registrations
        /my-events/                    — favorite events (upcoming)
        /my-events/archive/            — past favorites
        /cancel/<pk>/                  — cancel registration (POST)
        /payment/<pk>/                 — choose payment provider
        /payment/<pk>/bank-transfer/   — bank transfer instructions
        /payment/<pk>/success/         — payment success
        /payment/<pk>/cancel/          — payment cancelled
    """

    intro = RichTextField(
        blank=True,
        verbose_name=_("Introduction"),
    )

    parent_page_types = ["wagtailcore.Page", "website.HomePage"]
    subpage_types = []
    template = "events/my_registrations.html"

    content_panels = Page.content_panels + [
        FieldPanel("intro"),
    ]

    class Meta:
        verbose_name = _("Events Area Page")
        verbose_name_plural = _("Events Area Pages")

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _login_required(self, request):
        """Return a redirect to login if user is not authenticated, else None."""
        if not request.user.is_authenticated:
            from django.conf import settings as django_settings
            from django.shortcuts import redirect

            login_url = getattr(django_settings, "LOGIN_URL", "/account/login/")
            return redirect(f"{login_url}?next={request.path}")
        return None

    # ------------------------------------------------------------------
    # Landing → my-registrations
    # ------------------------------------------------------------------

    @route(r"^$")
    def landing_view(self, request):
        redir = self._login_required(request)
        if redir:
            return redir
        from django.shortcuts import redirect

        return redirect(self.url + self.reverse_subpage("my_registrations"))

    # ------------------------------------------------------------------
    # My Registrations
    # ------------------------------------------------------------------

    @route(r"^my-registrations/$", name="my_registrations")
    def my_registrations_view(self, request):
        redir = self._login_required(request)
        if redir:
            return redir

        from apps.events.models import EventRegistration

        qs = (
            EventRegistration.objects.filter(user=request.user)
            .select_related("event")
            .order_by("-registered_at")
        )

        paginator = Paginator(qs, 20)
        page_number = request.GET.get("page")
        try:
            page_obj = paginator.page(page_number)
        except PageNotAnInteger:
            page_obj = paginator.page(1)
        except EmptyPage:
            page_obj = paginator.page(paginator.num_pages)

        return self.render(
            request,
            template="events/my_registrations.html",
            context_overrides={
                "registrations": page_obj,
                "page_obj": page_obj,
                "is_paginated": page_obj.has_other_pages(),
                "page": self,
                # Nobody cancels a registration when the event has started: see cancel_view.
                "now": timezone.now(),
            },
        )

    # ------------------------------------------------------------------
    # My Events (upcoming favorites)
    # ------------------------------------------------------------------

    @route(r"^my-events/$", name="my_events")
    def my_events_view(self, request):
        redir = self._login_required(request)
        if redir:
            return redir

        from apps.events.utils import favorite_events, with_own_registration

        now = timezone.now()
        events = [
            event
            for event in favorite_events(request.user, request)
            if event.start_date >= now
        ]

        paginator = Paginator(events, 20)
        page_number = request.GET.get("page")
        try:
            page_obj = paginator.page(page_number)
        except PageNotAnInteger:
            page_obj = paginator.page(1)
        except EmptyPage:
            page_obj = paginator.page(paginator.num_pages)

        return self.render(
            request,
            template="events/my_events.html",
            context_overrides={
                "favorites": with_own_registration(request.user, page_obj),
                "page_obj": page_obj,
                "is_paginated": page_obj.has_other_pages(),
                "page": self,
            },
        )

    # ------------------------------------------------------------------
    # My Events Archive (past favorites)
    # ------------------------------------------------------------------

    @route(r"^my-events/archive/$", name="my_events_archive")
    def my_events_archive_view(self, request):
        redir = self._login_required(request)
        if redir:
            return redir

        from apps.events.utils import favorite_events

        now = timezone.now()
        events = [
            event
            for event in reversed(favorite_events(request.user, request))
            if event.start_date < now
        ]

        paginator = Paginator(events, 30)
        page_number = request.GET.get("page")
        try:
            page_obj = paginator.page(page_number)
        except PageNotAnInteger:
            page_obj = paginator.page(1)
        except EmptyPage:
            page_obj = paginator.page(paginator.num_pages)

        # Group by year
        grouped = {}
        for event in page_obj:
            year = event.start_date.year
            grouped.setdefault(year, []).append(event)
        favorites_by_year = dict(sorted(grouped.items(), reverse=True))

        return self.render(
            request,
            template="events/my_events_archive.html",
            context_overrides={
                "favorites": page_obj,
                "favorites_by_year": favorites_by_year,
                "page_obj": page_obj,
                "is_paginated": page_obj.has_other_pages(),
                "page": self,
            },
        )

    # ------------------------------------------------------------------
    # Cancel Registration
    # ------------------------------------------------------------------

    @route(r"^cancel/(\d+)/$", name="cancel")
    def cancel_view(self, request, pk):
        redir = self._login_required(request)
        if redir:
            return redir

        if request.method != "POST":
            from django.http import HttpResponseNotAllowed

            return HttpResponseNotAllowed(["POST"])

        from django.shortcuts import get_object_or_404, redirect

        from apps.events.cancellations import cancel_own
        from apps.events.models import EventRegistration

        registration = get_object_or_404(EventRegistration, pk=pk, user=request.user)
        if said := cancel_own(registration):
            messages.success(request, said)

        return redirect(self.url + self.reverse_subpage("my_registrations"))

    # ------------------------------------------------------------------
    # Payment Choice
    # ------------------------------------------------------------------

    @route(r"^payment/(\d+)/$", name="payment_choice")
    def payment_choice_view(self, request, pk):
        redir = self._login_required(request)
        if redir:
            return redir

        from django.shortcuts import get_object_or_404, redirect

        from apps.events.models import EventRegistration
        from apps.events.payment import open_checkout, payment_settings_of, ways_to_pay

        registration = get_object_or_404(
            EventRegistration, pk=pk, user=request.user,
        )
        if not registration.awaits_payment:
            return redirect(self.url + self.reverse_subpage("my_registrations"))

        payment_settings = payment_settings_of(registration.event)
        error = None

        if request.method == "POST" and not registration.payment_question:
            provider = request.POST.get("provider", "")
            if provider in ways_to_pay(registration, payment_settings)[0]:
                if provider == "bank_transfer":
                    return self._setup_bank_transfer(request, registration, payment_settings)
                address = open_checkout(provider, registration, payment_settings, request)
                if address:
                    return redirect(address)
                if not registration.awaits_payment or registration.payment_question:
                    return redirect(request.path)
                error = _("Payment service temporarily unavailable. Please try again.")

        return self._render_payment_choice(request, registration, payment_settings, error)

    def _render_payment_choice(self, request, registration, payment_settings, error=None):
        from apps.events.payment import ways_to_pay

        providers, transfer_too_late = ways_to_pay(registration, payment_settings)
        ctx = {
            "registration": registration,
            "event": registration.event.localized,
            "available_providers": providers,
            "transfer_too_late": transfer_too_late,
            "contact_page": ContactPage.for_visitor(request, Locale.get_active()),
            "payment_settings": payment_settings,
            "page": self,
        }
        if error:
            ctx["error"] = error
        return self.render(
            request,
            template="events/payment_choice.html",
            context_overrides=ctx,
        )

    def _setup_bank_transfer(self, request, registration, payment_settings):
        from django.shortcuts import redirect

        from apps.events.payment import resume_bank_transfer, start_bank_transfer

        if resume_bank_transfer(registration):
            return redirect(
                self.url
                + self.reverse_subpage(
                    "bank_transfer_instructions", args=[str(registration.pk)]
                )
            )

        if not start_bank_transfer(registration, payment_settings):
            if not registration.awaits_payment:
                return redirect(request.path)
            return self._render_payment_choice(request, registration, payment_settings)

        if registration.user:
            try:
                from django.utils.formats import date_format

                from apps.notifications.services import create_notification

                create_notification(
                    notification_type="payment_instructions",
                    title=lambda: _("Payment instructions: {event}").format(
                        event=registration.event.title,
                    ),
                    body=lambda: _(
                        "Please complete the bank transfer of \u20ac{amount} "
                        "with reference {ref}. Deadline: {expires}."
                    ).format(
                        amount=registration.payment_amount,
                        ref=registration.payment_reference,
                        expires=date_format(
                            timezone.localtime(registration.payment_expires_at)
                        ),
                    ),
                    url=self.url + self.reverse_subpage("bank_transfer_instructions", args=[str(registration.pk)]),
                    recipients=[registration.user],
                    channels=["email"],
                    content_object=registration,
                )
            except Exception:
                pass

        return redirect(
            self.url + self.reverse_subpage("bank_transfer_instructions", args=[str(registration.pk)])
        )

    # ------------------------------------------------------------------
    # Bank Transfer Instructions
    # ------------------------------------------------------------------

    @route(r"^payment/(\d+)/bank-transfer/$", name="bank_transfer_instructions")
    def bank_transfer_view(self, request, pk):
        redir = self._login_required(request)
        if redir:
            return redir

        from django.shortcuts import get_object_or_404, redirect

        from apps.events.models import EventRegistration
        from apps.events.payment import payment_settings_of

        registration = get_object_or_404(
            EventRegistration, pk=pk, user=request.user,
        )
        late = registration.chose_transfer and registration.is_too_late_to_pay
        chosen = registration.payment_provider == "bank_transfer" or late
        if not chosen or not registration.holds_seats:
            return redirect(self.url + self.reverse_subpage("my_registrations"))

        payment_settings = payment_settings_of(registration.event)

        return self.render(
            request,
            template="events/payment_bank_transfer.html",
            context_overrides={
                "registration": registration,
                "contact_page": ContactPage.for_visitor(request, self.locale),
                "event": registration.event.localized,
                "payment_settings": payment_settings,
                "page": self,
            },
        )

    # ------------------------------------------------------------------
    # Payment Success
    # ------------------------------------------------------------------

    @route(r"^payment/(\d+)/success/$", name="payment_success")
    def payment_success_view(self, request, pk):
        redir = self._login_required(request)
        if redir:
            return redir

        from django.shortcuts import get_object_or_404

        from apps.events.models import EventRegistration
        from apps.events.payment import (
            NOT_A_TAX_DOCUMENT,
            check_stripe_session,
            payment_details,
        )

        registration = get_object_or_404(
            EventRegistration, pk=pk, user=request.user,
        )
        check_stripe_session(registration)

        return self.render(
            request,
            template="events/payment_success.html",
            context_overrides={
                "registration": registration,
                "event": registration.event.localized,
                "payment_verified": registration.payment_status == "paid",
                "payment_details": payment_details(registration),
                "not_a_tax_document": NOT_A_TAX_DOCUMENT,
                "page": self,
            },
        )

    # ------------------------------------------------------------------
    # Payment Cancel
    # ------------------------------------------------------------------

    @route(r"^payment/(\d+)/cancel/$", name="payment_cancel")
    def payment_cancel_view(self, request, pk):
        redir = self._login_required(request)
        if redir:
            return redir

        from django.shortcuts import get_object_or_404

        from apps.events.models import EventRegistration

        registration = get_object_or_404(
            EventRegistration, pk=pk, user=request.user,
        )

        return self.render(
            request,
            template="events/payment_cancel.html",
            context_overrides={
                "registration": registration,
                "event": registration.event.localized,
                "page": self,
            },
        )


# ═══════════════════════════════════════════════════════════════════════════
# 8. GalleryPage
# ═══════════════════════════════════════════════════════════════════════════

class GalleryPage(OnePerLanguageMixin, RoutablePageMixin, Page):
    """
    Main gallery hub.  Displays albums from Wagtail collections.

    Sub-routes handle photo upload, user uploads list, and staff moderation.
    """

    intro = RichTextField(
        blank=True,
        verbose_name=_("Introduction"),
        help_text=_("Shown at the top of the page, above the albums."),
    )
    root_collection = models.ForeignKey(
        Collection,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name=_("Root collection"),
        help_text=_(
            "Choose a collection: each of its sub-collections with at least "
            "one image becomes a public album. If empty, the gallery has no "
            "albums."
        ),
    )
    body = StreamField(
        BODY_BLOCKS,
        blank=True,
        use_json_field=True,
        verbose_name=_("Body"),
        help_text=_("Shown at the bottom of the page, below the albums."),
    )

    # --- Wagtail config ---
    subpage_types = []
    template = "website/pages/gallery_page.html"

    content_panels = Page.content_panels + [
        FieldPanel("intro"),
        FieldPanel("root_collection"),
        FieldPanel("body"),
    ]

    promote_panels = Page.promote_panels

    search_fields = Page.search_fields + [
        index.SearchField("intro"),
    ]

    class Meta:
        verbose_name = _("Gallery page")
        verbose_name_plural = _("Gallery pages")

    def refusal_for(self, user):
        """Why this user cannot send photos. None for who can."""
        from wagtail.images.permissions import permission_policy

        admin = {}
        if permission_policy.user_has_permission(user, "add"):
            admin = {
                "admin_url": reverse("wagtailimages:add_multiple"),
                "admin_label": _("Add photos in the admin"),
            }
        return why_no_photos(user, **admin)

    def get_context(self, request, *args, **kwargs):
        context = super().get_context(request, *args, **kwargs)
        from wagtail.images import get_image_model

        from apps.website.templatetags.photo_tags import ALBUM_VERSIONS

        ImageModel = get_image_model()

        # Without a chosen collection there are no albums: falling back to Root
        # would publish every collection of the site.
        root = self.root_collection
        children = root.get_children() if root else Collection.objects.none()
        albums = []
        for child in children:
            images = ImageModel.objects.filter(collection=child)
            if images.exists():
                albums.append(
                    {
                        "id": child.pk,
                        "name": child.name,
                        "collection": child,
                        "cover_image": images.first(),
                        "image_count": images.count(),
                    }
                )

        # If a specific album was requested via GET param, show its images
        album_id = request.GET.get("album")
        album = None
        photos = None
        if album_id:
            # Only children of the chosen collection are albums: the images of
            # any other collection were not meant for the gallery.
            try:
                album = children.get(pk=int(album_id))
            except (ValueError, Collection.DoesNotExist):
                raise Http404
            all_images = (
                ImageModel.objects.filter(collection=album)
                .order_by("-created_at", "pk")
                .prefetch_renditions(*ALBUM_VERSIONS)
            )
            paginator = Paginator(all_images, 24)
            page_number = request.GET.get("page")
            try:
                photos = paginator.page(page_number)
            except PageNotAnInteger:
                photos = paginator.page(1)
            except EmptyPage:
                photos = paginator.page(paginator.num_pages)
            context["paginator"] = paginator

        context["albums"] = albums
        context["album"] = album
        context["photos"] = photos
        context["refusal"] = self.refusal_for(request.user)
        return context

    # ------------------------------------------------------------------
    # Route: photo upload (active member + can_upload)
    # ------------------------------------------------------------------

    @route(r"^upload/$", name="upload_photo")
    @senders_only
    def upload_photo_view(self, request):
        import logging

        from django.contrib.auth.decorators import login_required

        from apps.core.held_photos import delete_used
        from apps.website.forms import PhotoUploadForm
        from apps.website.models.uploads import PhotoUpload
        from apps.website.services_photo_notices import tell_staff

        if request.method == "POST":
            form = PhotoUploadForm(request.POST, request.FILES, request=request)
            if form.is_valid():
                files = zip(
                    form.cleaned_data["photos"],
                    form.cleaned_data["photo_files"],
                    form.cleaned_data["positions"],
                )
                title_prefix = form.cleaned_data.get("title_prefix", "")
                event = form.cleaned_data.get("event")
                tags = form.cleaned_data.get("tags", [])

                uploads_created = 0
                for i, (f, photo_file, position) in enumerate(files):
                    if title_prefix:
                        title = f"{title_prefix} - {i + 1}"
                    else:
                        name_part = f.name.rsplit(".", 1)[0] if "." in f.name else f.name
                        title = name_part

                    latitude, longitude = position or (None, None)
                    upload = PhotoUpload.objects.create(
                        title=title,
                        file=photo_file,
                        latitude=latitude,
                        longitude=longitude,
                        uploaded_by=request.user,
                        event=event,
                    )
                    if tags:
                        upload.tags.set(tags)
                    uploads_created += 1
                delete_used(form)
                tell_staff(self, upload)

                from django.shortcuts import render
                return render(
                    request,
                    "website/uploads/upload_photo.html",
                    {
                        "form": PhotoUploadForm(request=request),
                        "success": True,
                        "uploads_count": uploads_created,
                        "page": self,
                    },
                )
        else:
            form = PhotoUploadForm(request=request)

        from django.shortcuts import render
        return render(
            request,
            "website/uploads/upload_photo.html",
            {"form": form, "page": self},
        )

    # ------------------------------------------------------------------
    # Route: my uploads (login required)
    # ------------------------------------------------------------------

    @route(r"^my-uploads/$", name="my_uploads")
    def my_uploads_view(self, request):
        from django.shortcuts import redirect, render

        from apps.website.models.uploads import PhotoUpload

        if not request.user.is_authenticated:
            from django.conf import settings as django_settings

            login_url = getattr(django_settings, "LOGIN_URL", "/accounts/login/")
            return redirect(f"{login_url}?next={request.path}")

        uploads_qs = PhotoUpload.objects.filter(
            uploaded_by=request.user
        ).select_related("image", "event", "page").order_by(
            # The photos with a question for the author come first.
            models.F("position_confirm_by").asc(nulls_last=True), "-uploaded_at"
        )

        paginator = Paginator(uploads_qs, 20)
        page_number = request.GET.get("page")
        try:
            page_obj = paginator.page(page_number)
        except PageNotAnInteger:
            page_obj = paginator.page(1)
        except EmptyPage:
            page_obj = paginator.page(paginator.num_pages)

        return render(
            request,
            "website/uploads/my_uploads.html",
            {
                "uploads": page_obj,
                "refusal": self.refusal_for(request.user),
                "page_obj": page_obj,
                "is_paginated": paginator.num_pages > 1,
                "page": self,
            },
        )

    # ------------------------------------------------------------------
    # Route: keep or delete the place of a photo (its author, POST)
    # ------------------------------------------------------------------

    @route(r"^uploads/(?P<pk>\d+)/position/$", name="photo_position")
    def photo_position_view(self, request, pk):
        from django.contrib.auth.views import redirect_to_login
        from django.http import HttpResponseBadRequest, HttpResponseNotAllowed
        from django.shortcuts import get_object_or_404, redirect

        from apps.website.models.uploads import PhotoUpload

        my_uploads = self.url + self.reverse_subpage("my_uploads")
        if not request.user.is_authenticated:
            return redirect_to_login(my_uploads)
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])

        upload = get_object_or_404(PhotoUpload, pk=pk, uploaded_by=request.user)
        action = request.POST.get("action")
        if action == "keep":
            if upload.position_for(request.user):
                upload.position_confirm_by = None
                upload.save(update_fields=["position_confirm_by"])
                messages.success(request, _("The place of the photo is kept."))
            else:
                messages.error(request, _("The place of the photo was already deleted."))
        elif action == "delete":
            upload.discard_position()
            upload.save(update_fields=upload.POSITION_FIELDS)
            messages.success(request, _("The place of the photo was deleted."))
        else:
            return HttpResponseBadRequest()
        return redirect(my_uploads)

    # ------------------------------------------------------------------
    # Route: preview of a pending photo (its owner and staff)
    # ------------------------------------------------------------------

    @route(r"^uploads/(?P<pk>\d+)/preview/$", name="photo_preview")
    def photo_preview_view(self, request, pk):
        from apps.website.views import photo_upload_preview

        return photo_upload_preview(request, pk)

    # ------------------------------------------------------------------
    # Route: moderation queue (staff only)
    # ------------------------------------------------------------------

    @route(r"^moderation/$", name="moderation_queue")
    def moderation_queue_view(self, request):
        from django.shortcuts import redirect, render

        from apps.members import two_step
        from apps.website.models.uploads import PhotoUpload, is_photo_moderator

        if not request.user.is_authenticated:
            from django.conf import settings as django_settings

            login_url = getattr(django_settings, "LOGIN_URL", "/accounts/login/")
            return redirect(f"{login_url}?next={request.path}")

        if not is_photo_moderator(request.user):
            raise AccessDenied(_("Staff only."))
        missing = two_step.redirect_to_missing_step(request, then=request.get_full_path())
        if missing:
            return missing

        uploads_qs = PhotoUpload.objects.pending().select_related(
            "image", "uploaded_by", "event", "page"
        ).order_by("-uploaded_at")

        paginator = Paginator(uploads_qs, 30)
        page_number = request.GET.get("page")
        try:
            page_obj = paginator.page(page_number)
        except PageNotAnInteger:
            page_obj = paginator.page(1)
        except EmptyPage:
            page_obj = paginator.page(paginator.num_pages)

        return render(
            request,
            "website/uploads/moderation_queue.html",
            {
                "uploads": page_obj,
                "page_obj": page_obj,
                "is_paginated": paginator.num_pages > 1,
                "page": self,
            },
        )

    # ------------------------------------------------------------------
    # Route: approve photo (staff only, POST)
    # ------------------------------------------------------------------

    @route(r"^moderation/approve/(?P<pk>\d+)/$", name="approve_photo")
    def approve_photo_view(self, request, pk):
        from django.http import HttpResponseNotAllowed, JsonResponse
        from django.shortcuts import get_object_or_404

        from apps.members import two_step
        from apps.website.models.uploads import PhotoUpload, is_photo_moderator
        from apps.website.services_photo_notices import correct_staff_notices, tell_author

        if not is_photo_moderator(request.user):
            raise AccessDenied(_("Staff only."))

        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        missing = two_step.redirect_to_missing_step(
            request, then=self.url + self.reverse_subpage("moderation_queue")
        )
        if missing:
            return missing

        error = None
        try:
            # The lock makes a second click, or another moderator, wait and get 404.
            with transaction.atomic():
                # A cover image is approved together with its page.
                upload = get_object_or_404(
                    PhotoUpload.objects.pending().filter(page=None).select_for_update(),
                    pk=pk,
                )
                upload.approve(request.user)
        except ValidationError as exc:
            error = exc.messages[0]
        else:
            tell_author(self, upload, request.user)
            correct_staff_notices(self, upload)

        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            if error:
                return JsonResponse({"status": "error", "pk": pk, "error": error}, status=409)
            return JsonResponse({"status": "approved", "pk": pk})

        if error:
            messages.error(request, error)
        elif self.root_collection and upload.image.collection.is_child_of(
            self.root_collection
        ):
            messages.success(
                request,
                _("The photo is in the gallery, in the album '%(album)s'.")
                % {"album": upload.image.collection.name},
            )
        elif not self.root_collection:
            messages.warning(
                request,
                _(
                    "The photo is approved, but the gallery does not show it: choose "
                    "a root collection for the albums in the gallery page."
                ),
            )

        from django.http import HttpResponseRedirect
        return HttpResponseRedirect(
            self.url + self.reverse_subpage("moderation_queue")
        )

    # ------------------------------------------------------------------
    # Route: reject photo (staff only, POST)
    # ------------------------------------------------------------------

    @route(r"^moderation/reject/(?P<pk>\d+)/$", name="reject_photo")
    def reject_photo_view(self, request, pk):
        from django.http import HttpResponseNotAllowed, JsonResponse
        from django.shortcuts import get_object_or_404

        from apps.members import two_step
        from apps.website.models.uploads import PhotoUpload, is_photo_moderator
        from apps.website.services_photo_notices import correct_staff_notices, tell_author

        if not is_photo_moderator(request.user):
            raise AccessDenied(_("Staff only."))

        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        missing = two_step.redirect_to_missing_step(
            request, then=self.url + self.reverse_subpage("moderation_queue")
        )
        if missing:
            return missing

        reason = request.POST.get("reason", "").strip()

        with transaction.atomic():
            upload = get_object_or_404(
                PhotoUpload.objects.pending().select_for_update(), pk=pk
            )
            upload.reject(reason or _("Rejected by moderator."))
        tell_author(self, upload, request.user, reason)
        correct_staff_notices(self, upload)

        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return JsonResponse({
                "status": "rejected",
                "pk": pk,
                "reason": str(reason),
            })

        from django.http import HttpResponseRedirect
        return HttpResponseRedirect(
            self.url + self.reverse_subpage("moderation_queue")
        )


# ═══════════════════════════════════════════════════════════════════════════
# 9. ContactPage
# ═══════════════════════════════════════════════════════════════════════════

class ContactPage(OnePerLanguageMixin, Page):
    """
    Contact information and contact form.
    """

    # Hero section (optional)
    hero_image = models.ForeignKey(
        "wagtailimages.Image",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name=_("Hero image"),
        help_text=_(
            "Shown at the top of the page, cropped to 1200 x 500 pixels. "
            "Also used as the preview image when the page is shared on social media."
        ),
    )
    hero_badge = models.CharField(
        max_length=50,
        blank=True,
        verbose_name=_("Hero badge"),
    )

    intro = RichTextField(
        blank=True,
        verbose_name=_("Introduction"),
    )
    form_title = models.CharField(
        max_length=255,
        blank=True,
        default=_("Contact us"),
        verbose_name=_("Form title"),
        help_text=_("Heading above the contact form. Leave empty to show no heading."),
    )
    success_message = RichTextField(
        blank=True,
        verbose_name=_("Success message"),
        help_text=_(
            "Shown in place of the form after a message is sent. "
            "If empty, a standard thank-you text is used."
        ),
    )
    body = StreamField(
        BODY_BLOCKS,
        blank=True,
        use_json_field=True,
        verbose_name=_("Body"),
        help_text=_("Shown in the side column, below the membership box."),
    )

    # Membership CTA (translatable - shown in sidebar)
    membership_title = models.CharField(
        max_length=100,
        blank=True,
        verbose_name=_("Membership box title"),
        help_text=_(
            "Heading of the membership box in the side column, e.g. Become a member. "
            "If empty, the box is hidden."
        ),
    )
    membership_description = models.TextField(
        blank=True,
        verbose_name=_("Membership box text"),
    )
    membership_price = models.CharField(
        max_length=50,
        blank=True,
        verbose_name=_("Membership price"),
        help_text=_("Shown as written, e.g. Annual fee 80 euros."),
    )
    membership_cta_text = models.CharField(
        max_length=50,
        blank=True,
        verbose_name=_("Membership button text"),
        help_text=_("If empty, the button says Learn more."),
    )
    membership_cta_url = LinkField(
        blank=True,
        verbose_name=_("Membership button link"),
        help_text=_(
            "An address of this site starts with /, for example /become-a-member/. The "
            "address of another site starts with https://. Without a link, the box shows "
            "no button."
        ),
    )

    # --- Wagtail config ---
    subpage_types = []
    template = "website/pages/contact_page.html"

    content_panels = Page.content_panels + [
        MultiFieldPanel(
            [
                FieldPanel("hero_image"),
                FieldPanel("hero_badge"),
            ],
            heading=_("Hero section"),
        ),
        FieldPanel("intro"),
        FieldPanel("form_title"),
        FieldPanel("success_message"),
        FieldPanel("body"),
        MultiFieldPanel(
            [
                FieldPanel("membership_title"),
                FieldPanel("membership_description"),
                FieldPanel("membership_price"),
                FieldPanel("membership_cta_text"),
                FieldPanel("membership_cta_url"),
            ],
            heading=_("Membership box"),
        ),
    ]

    promote_panels = Page.promote_panels

    edit_handler = TabbedInterface(
        [
            ObjectList(content_panels, heading=_("Content")),
            ObjectList(promote_panels, heading=_("Promote")),
            ObjectList(Page.settings_panels, heading=_("Settings")),
        ]
    )

    search_fields = Page.search_fields + [
        index.SearchField("intro"),
        index.SearchField("body"),
    ]

    def get_context(self, request, *args, **kwargs):
        from apps.website import captcha
        from apps.website.forms import ContactForm
        from apps.website.services_contact import KEEP_DAYS, get_recipient

        context = super().get_context(request, *args, **kwargs)
        initial = {"subject": request.GET.get("subject", "")}
        if request.user.is_authenticated:
            initial["name"] = request.user.get_full_name()
            initial["email"] = request.user.email
        context["form"] = ContactForm(initial=initial, captcha=captcha.for_request(request))
        context["form_success"] = "sent" in request.GET
        # After an error the form stays, so that nobody loses what they wrote.
        context["form_available"] = request.method == "POST" or bool(
            get_recipient(request)
        )
        if not automatic.minutes():  # a demo site deletes the messages much earlier
            context["keep_days"] = KEEP_DAYS
        context["privacy_page"] = PrivacyPage.for_visitor(request, Locale.get_active())
        return context

    def serve(self, request, *args, **kwargs):
        if request.method != "POST":
            return super().serve(request, *args, **kwargs)

        from apps.website import captcha
        from apps.website.forms import ContactForm
        from apps.website.services_contact import send_contact_message, within_limit

        form = ContactForm(request.POST, captcha=captcha.for_request(request))
        # A bot must not learn that it was recognised.
        sent = form.has_error(NON_FIELD_ERRORS, "spam_honeypot")
        if not sent and form.is_valid():
            if not within_limit(request):
                form.add_error(
                    None, _("You have sent too many messages. Please try again in an hour.")
                )
            elif send_contact_message(request, self, form.cleaned_data):
                sent = True
            else:
                form.add_error(
                    None,
                    _(
                        "Your message was not sent because of a problem on our side. "
                        "Please try again later or contact us in another way."
                    ),
                )
        if sent:
            return redirect(f"{self.get_url(request)}?sent=1")

        context = self.get_context(request, *args, **kwargs) | {"form": form}
        return TemplateResponse(request, self.get_template(request), context)

    class Meta:
        verbose_name = _("Contact page")
        verbose_name_plural = _("Contact pages")


# ═══════════════════════════════════════════════════════════════════════════
# 10. PrivacyPage
# ═══════════════════════════════════════════════════════════════════════════

class PrivacyPage(OnePerLanguageMixin, Page):
    """
    The text of the club, and under it the list of the data that the site collects.

    The list is not written by hand: see apps/website/collected_data.py. Every form that
    collects personal data links here with ``{% privacy_link %}``.
    """

    body = StreamField(
        BODY_BLOCKS,
        blank=True,
        use_json_field=True,
        verbose_name=_("Body"),
        help_text=_(
            "Write who is responsible for the data, what the club uses them for and what people "
            "can ask. Under this text the site adds by itself which data it collects and how "
            "long it keeps them."
        ),
    )
    last_updated = models.DateField(
        null=True,
        blank=True,
        verbose_name=_("Last updated"),
        help_text=_("Shown under the page title. Change it every time the policy is revised."),
    )

    # --- Wagtail config ---
    subpage_types = []
    template = "website/pages/privacy_page.html"

    content_panels = Page.content_panels + [
        FieldPanel("last_updated"),
        FieldPanel("body"),
    ]

    promote_panels = Page.promote_panels

    search_fields = Page.search_fields + [
        index.SearchField("body"),
    ]

    class Meta:
        verbose_name = _("Privacy page")
        verbose_name_plural = _("Privacy pages")

    def get_context(self, request, *args, **kwargs):
        from apps.members.models import MembersAreaPage
        from apps.website.collected_data import collected_data
        from apps.website.models.settings import SiteSettings

        context = super().get_context(request, *args, **kwargs)
        area = MembersAreaPage.for_visitor(request, Locale.get_active())
        context["club"] = SiteSettings.for_request(request)
        context["collected"] = collected_data(request)
        context["my_data_url"] = area.url + area.reverse_subpage("my_data") if area else ""
        return context


# ═══════════════════════════════════════════════════════════════════════════
# 10b. SaleConditionsPage
# ═══════════════════════════════════════════════════════════════════════════

class SaleConditionsPage(OnePerLanguageMixin, Page):
    """
    What somebody accepts before registering for an event with a price.

    The club writes it. Each registration keeps the text that its person accepted: see
    apps/events/conditions.py. Without this page nobody can register for such an event.
    """

    body = RichTextField(
        features=["h2", "h3", "bold", "italic", "ol", "ul", "link", "document-link"],
        verbose_name=_("Body"),
        help_text=_(
            "For example what the price includes, how to cancel and when the club gives the "
            "money back. Who registers for an event with a price must accept this text, and "
            "the registration keeps the version that was accepted."
        ),
    )

    # --- Wagtail config ---
    subpage_types = []
    template = "website/pages/sale_conditions_page.html"

    content_panels = Page.content_panels + [
        FieldPanel("body"),
    ]

    promote_panels = Page.promote_panels

    search_fields = Page.search_fields + [
        index.SearchField("body"),
    ]

    class Meta:
        verbose_name = _("Conditions of sale page")
        verbose_name_plural = _("Conditions of sale pages")


# ═══════════════════════════════════════════════════════════════════════════
# 11. TransparencyPage
# ═══════════════════════════════════════════════════════════════════════════

class TransparencyPage(Page):
    """
    Legal documents, statutes, annual reports for nonprofit transparency.
    """

    intro = RichTextField(
        blank=True,
        verbose_name=_("Introduction"),
    )
    body = StreamField(
        BODY_BLOCKS,
        blank=True,
        use_json_field=True,
        verbose_name=_("Body"),
        help_text=_(
            "Use Document list and Accordion blocks to publish statutes, budgets "
            "and annual reports."
        ),
    )

    # --- Wagtail config ---
    # A club can have more than one, for example with the credits of the photos.
    subpage_types = []
    template = "website/pages/transparency_page.html"

    content_panels = Page.content_panels + [
        FieldPanel("intro"),
        FieldPanel("body"),
    ]

    promote_panels = Page.promote_panels

    search_fields = Page.search_fields + [
        index.SearchField("intro"),
        index.SearchField("body"),
    ]

    class Meta:
        verbose_name = _("Transparency page")
        verbose_name_plural = _("Transparency pages")


# ═══════════════════════════════════════════════════════════════════════════
# 12. PressPage
# ═══════════════════════════════════════════════════════════════════════════

class PressPage(OnePerLanguageMixin, Page):
    """
    Press office / media page with brand kit, press releases, and contact.
    """

    intro = RichTextField(
        blank=True,
        verbose_name=_("Introduction"),
    )
    press_email = models.EmailField(
        blank=True,
        verbose_name=_("Press email"),
        help_text=_("Shown publicly on the press page as a clickable link."),
    )
    press_phone = models.CharField(
        max_length=30,
        blank=True,
        verbose_name=_("Press phone"),
        help_text=_(
            "Shown publicly on the press page. Include the country code, e.g. +39 02 1234567."
        ),
    )
    press_contact = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("Press contact person"),
        help_text=_("Name shown publicly in the press contact box."),
    )
    body = StreamField(
        BODY_BLOCKS,
        blank=True,
        use_json_field=True,
        verbose_name=_("Body"),
        help_text=_(
            "Shown at the bottom, after the press releases and brand assets, "
            "which are managed under Snippets."
        ),
    )

    # --- Wagtail config ---
    subpage_types = []
    template = "website/pages/press_page.html"

    content_panels = Page.content_panels + [
        FieldPanel("intro"),
        MultiFieldPanel(
            [
                FieldPanel("press_email"),
                FieldPanel("press_phone"),
                FieldPanel("press_contact"),
            ],
            heading=_("Press contact"),
        ),
        FieldPanel("body"),
    ]

    promote_panels = Page.promote_panels

    search_fields = Page.search_fields + [
        index.SearchField("intro"),
        index.SearchField("body"),
    ]

    class Meta:
        verbose_name = _("Press page")
        verbose_name_plural = _("Press pages")

    def get_context(self, request, *args, **kwargs):
        context = super().get_context(request, *args, **kwargs)
        from apps.website.models.snippets import BrandAsset, PressRelease

        context["press_releases"] = PressRelease.objects.filter(
            is_archived=False
        ).order_by("-date")
        context["brand_assets"] = BrandAsset.objects.all().order_by("order", "name")
        return context


# ---------------------------------------------------------------------------
# MembershipPlansPage — public membership products page
# ---------------------------------------------------------------------------


class MembershipPlansPage(OnePerLanguageMixin, Page):
    """
    Public page showing available membership products/plans.

    Replaces the former Django TemplateView. As a Wagtail Page it gets
    automatic breadcrumbs, SEO tags, i18n via wagtail-localize, and lives
    in the page tree.
    """

    intro = RichTextField(
        blank=True,
        verbose_name=_("Introduction"),
        help_text=_(
            "Shown above the plans. The plans listed are the active Products "
            "under Snippets in this page's language."
        ),
    )

    # --- Wagtail config ---
    subpage_types = []
    template = "website/pages/membership_plans_page.html"

    content_panels = Page.content_panels + [
        FieldPanel("intro"),
    ]

    promote_panels = Page.promote_panels

    search_fields = Page.search_fields + [
        index.SearchField("intro"),
    ]

    class Meta:
        verbose_name = _("Membership plans page")
        verbose_name_plural = _("Membership plans pages")

    def get_context(self, request, *args, **kwargs):
        context = super().get_context(request, *args, **kwargs)
        from apps.website.models.snippets import Product

        context["products"] = Product.objects.filter(
            is_active=True, locale=self.locale
        ).order_by("order")
        if request.user.is_authenticated:
            held = request.user.held_products.values("translation_key")
            context["user_products"] = {
                p.pk for p in context["products"].filter(translation_key__in=held)
            }
            context["products"] = request.user.with_request_state(context["products"])
        else:
            context["user_products"] = set()
        return context
