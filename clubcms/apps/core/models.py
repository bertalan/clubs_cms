"""
Transactional models: Activity log, Reactions, Comments.
Wagtail page models: SearchPage, ContributionsPage.

These models use GenericForeignKey to work with any content type
(pages, events, photos, etc.).
"""

import math

from django.conf import settings
from django.contrib import messages
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.paginator import EmptyPage, PageNotAnInteger, Paginator
from django.db import models, transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.html import linebreaks
from django.utils.text import slugify
from django.utils.translation import gettext_lazy as _

from wagtail.admin.panels import FieldPanel, MultiFieldPanel
from wagtail.contrib.routable_page.models import RoutablePageMixin, route
from wagtail.fields import RichTextField, StreamField
from wagtail.log_actions import log
from wagtail.models import Locale, Page

from apps.core.backups.models import BackupRun, BackupSettings  # noqa: F401
from apps.core.languages import one_version_each
from apps.core.member_text import HTML, clean_member_html
from apps.core.page_access import visible_pages
from apps.core.sections import OnePerLanguageMixin
from apps.core.theming.models import Theme  # noqa: F401
from apps.core.translation_privacy import RestrictionCopy  # noqa: F401
from apps.core.vulnerabilities import LibraryVulnerability  # noqa: F401
from apps.members.access import senders_only, why_no_contributions
from apps.website.blocks import BODY_BLOCKS
from apps.website.functions import FEDERATION, is_on


# ---------------------------------------------------------------------------
# Activity
# ---------------------------------------------------------------------------


class Activity(models.Model):
    """
    Log of user actions: uploads, registrations, comments, etc.

    Used for per-user activity feeds and admin audit trails.
    """

    ACTION_CHOICES = [
        ("upload", _("Upload")),
        ("register", _("Registration")),
        ("comment", _("Comment")),
        ("reaction", _("Reaction")),
        ("profile_update", _("Profile update")),
        ("login", _("Login")),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="activities",
        verbose_name=_("User"),
    )
    action = models.CharField(
        max_length=30,
        choices=ACTION_CHOICES,
        verbose_name=_("Action"),
    )

    # Generic target (page, event, photo, etc.)
    target_content_type = models.ForeignKey(
        ContentType,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        verbose_name=_("Target content type"),
    )
    target_id = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name=_("Target ID"),
    )
    target = GenericForeignKey("target_content_type", "target_id")
    target_title = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("Target title"),
    )
    target_url = models.URLField(
        blank=True,
        verbose_name=_("Target URL"),
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name=_("Created at"),
    )

    class Meta:
        ordering = ["-created_at"]
        verbose_name = _("activity")
        verbose_name_plural = _("activities")
        indexes = [
            models.Index(fields=["user", "-created_at"]),
            models.Index(fields=["action", "-created_at"]),
        ]

    def __str__(self):
        return f"{self.user} — {self.get_action_display()} — {self.target_title}"


# ---------------------------------------------------------------------------
# Reaction
# ---------------------------------------------------------------------------


class Reaction(models.Model):
    """
    Like/Love reaction on any content.

    Unique constraint per user + content object prevents duplicate reactions.
    """

    REACTION_CHOICES = [
        ("like", _("Like")),
        ("love", _("Love")),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="reactions",
        verbose_name=_("User"),
    )
    reaction_type = models.CharField(
        max_length=10,
        choices=REACTION_CHOICES,
        default="like",
        verbose_name=_("Reaction"),
    )

    # Generic target
    content_type = models.ForeignKey(
        ContentType,
        on_delete=models.CASCADE,
        verbose_name=_("Content type"),
    )
    object_id = models.PositiveIntegerField(
        verbose_name=_("Object ID"),
    )
    content_object = GenericForeignKey("content_type", "object_id")

    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name=_("Created at"),
    )

    class Meta:
        ordering = ["-created_at"]
        verbose_name = _("reaction")
        verbose_name_plural = _("reactions")
        constraints = [
            models.UniqueConstraint(
                fields=["user", "content_type", "object_id"],
                name="unique_reaction_per_user",
            ),
        ]
        indexes = [
            models.Index(fields=["content_type", "object_id"]),
        ]

    def __str__(self):
        return _("{reaction} by {user} on {title}").format(
            reaction=self.get_reaction_type_display(), user=self.user, title=self.content_object
        )


# ---------------------------------------------------------------------------
# Comment
# ---------------------------------------------------------------------------


class Comment(models.Model):
    """
    Moderated comment on any content. Supports reply threading.
    """

    STATUS_CHOICES = [
        ("pending", _("Pending")),
        ("approved", _("Approved")),
        ("rejected", _("Rejected")),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="user_comments",
        verbose_name=_("User"),
    )
    content = models.TextField(
        verbose_name=_("Content"),
    )

    # Generic target
    content_type = models.ForeignKey(
        ContentType,
        on_delete=models.CASCADE,
        verbose_name=_("Content type"),
    )
    object_id = models.PositiveIntegerField(
        verbose_name=_("Object ID"),
    )
    content_object = GenericForeignKey("content_type", "object_id")

    # Threading
    parent = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="replies",
        verbose_name=_("Reply to"),
    )

    # Moderation
    moderation_status = models.CharField(
        max_length=10,
        choices=STATUS_CHOICES,
        default="pending",
        verbose_name=_("Status"),
    )
    moderated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="moderated_comments",
        verbose_name=_("Moderated by"),
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name=_("Created at"),
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name=_("Updated at"),
    )

    class Meta:
        ordering = ["created_at"]
        verbose_name = _("comment")
        verbose_name_plural = _("comments")
        indexes = [
            models.Index(fields=["content_type", "object_id", "moderation_status"]),
            models.Index(fields=["user", "-created_at"]),
        ]

    def __str__(self):
        return _("Comment by {user} ({status})").format(
            user=self.user, status=self.get_moderation_status_display()
        )

    @property
    def is_reply(self):
        return self.parent_id is not None


# ---------------------------------------------------------------------------
# Contribution
# ---------------------------------------------------------------------------


class Contribution(models.Model):
    """
    Member-submitted content: stories, event proposals, announcements.

    All contributions start as 'pending' and must be approved by a moderator.
    """

    TYPE_CHOICES = [
        ("story", _("Story")),
        ("proposal", _("Event proposal")),
        ("announcement", _("Announcement")),
    ]
    STATUS_CHOICES = [
        ("pending", _("Pending")),
        ("approved", _("Approved")),
        ("rejected", _("Rejected")),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="contributions",
        verbose_name=_("Author"),
    )
    contribution_type = models.CharField(
        max_length=20,
        choices=TYPE_CHOICES,
        verbose_name=_("Type"),
    )
    title = models.CharField(
        max_length=255,
        verbose_name=_("Title"),
    )
    body = models.TextField(
        verbose_name=_("Content"),
    )
    status = models.CharField(
        max_length=10,
        choices=STATUS_CHOICES,
        default="pending",
        db_index=True,
        verbose_name=_("Status"),
    )
    moderated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="moderated_contributions",
        verbose_name=_("Moderated by"),
    )
    moderation_note = models.TextField(
        blank=True,
        null=True,
        verbose_name=_("Moderation note"),
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name=_("Created at"),
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name=_("Updated at"),
    )

    class Meta:
        ordering = ["-created_at"]
        verbose_name = _("contribution")
        verbose_name_plural = _("contributions")
        indexes = [
            models.Index(fields=["user", "-created_at"]),
            models.Index(fields=["status", "-created_at"]),
        ]

    def __str__(self):
        return f"[{self.get_status_display()}] {self.title}"


# ---------------------------------------------------------------------------
# Haversine distance utility
# ---------------------------------------------------------------------------

_EARTH_RADIUS_KM = 6371.0


def haversine_km(lat1, lon1, lat2, lon2):
    """
    Return approximate distance in km between two lat/lon points.

    Uses the Haversine formula — accurate enough for event proximity
    searches up to a few hundred km.
    """
    lat1, lon1, lat2, lon2 = map(math.radians, [lat1, lon1, lat2, lon2])
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    )
    return _EARTH_RADIUS_KM * 2 * math.asin(math.sqrt(a))


# ---------------------------------------------------------------------------
# SearchPage
# ---------------------------------------------------------------------------

RADIUS_CHOICES = [10, 25, 50, 100, 200]
DEFAULT_RADIUS_KM = 50
PER_PAGE_CHOICES = [25, 50, 100]
DEFAULT_PER_PAGE = 25


class SearchPage(OnePerLanguageMixin, RoutablePageMixin, Page):
    """
    Site-wide search page with full-text and geo-proximity filtering.

    Each page comes once: the version in the language in use, which is the only one that
    the words are looked for in. What does not exist in this language comes after the rest,
    with the name of its own. Partner events carry no language and are always there. Near a
    position there is only what has one, the nearest first in any language.

    Query params: q, type, per_page, page. A search near a position is a POST with the
    same names and with lat, lng and radius: in the address the position would end up in
    the history of the browser and in the logs of the web server.
    """

    intro = RichTextField(blank=True, verbose_name=_("Introduction"))

    content_panels = Page.content_panels + [
        FieldPanel("intro"),
    ]

    subpage_types = []
    template = "search/search_results.html"

    class Meta:
        verbose_name = _("Search page")
        verbose_name_plural = _("Search pages")

    # ── helpers ────────────────────────────────────────────────────────

    @staticmethod
    def _safe_float(value):
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _safe_int(value):
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _searched(request):
        return request.POST if request.method == "POST" else request.GET

    def _get_params(self, request):
        """Extract and validate the parameters. The position counts only in a POST."""
        searched = self._searched(request)
        query = searched.get("q", "").strip()
        lat = self._safe_float(request.POST.get("lat"))
        lng = self._safe_float(request.POST.get("lng"))
        radius = self._safe_int(searched.get("radius"))
        if radius not in RADIUS_CHOICES:
            radius = DEFAULT_RADIUS_KM
        result_type = searched.get("type", "all")
        if result_type not in ("all", "events", "news", "pages"):
            result_type = "all"
        per_page = self._safe_int(searched.get("per_page")) or DEFAULT_PER_PAGE
        if per_page not in PER_PAGE_CHOICES:
            per_page = DEFAULT_PER_PAGE
        return query, lat, lng, radius, result_type, per_page

    # ── full-text search ──────────────────────────────────────────────

    MIN_FULLTEXT_LENGTH = 4

    @staticmethod
    def _search_pages(query, result_type, request=None, near=False):
        from django.db.models import Q
        from apps.places.models import PlacePage
        from apps.website.models.pages import EventDetailPage, NewsPage

        def once(queryset):
            return one_version_each(visible_pages(queryset, request))

        events = []
        pages = []
        use_fulltext = len(query) >= SearchPage.MIN_FULLTEXT_LENGTH if query else False

        if result_type in ("all", "events"):
            qs = once(EventDetailPage.objects.all())
            if query:
                if use_fulltext:
                    qs = qs.search(query)
                else:
                    qs = qs.filter(
                        Q(title__icontains=query)
                        | Q(intro__icontains=query)
                        | Q(location_name__icontains=query)
                    )
            events = list(qs)

        if result_type in ("all", "pages", "news"):
            kinds = {
                "all": Page.objects.not_type(EventDetailPage),
                "pages": Page.objects.not_type(EventDetailPage, NewsPage),
                "news": Page.objects.type(NewsPage),
            }
            if near:  # apart from the events, only the places have a position
                kinds["all"] = kinds["pages"] = PlacePage.objects.all()
            qs = once(kinds[result_type])
            if query:
                if use_fulltext:
                    qs = qs.search(query)
                else:
                    qs = qs.filter(title__icontains=query)
            pages = list(qs)

        return events, pages

    @staticmethod
    def _search_external_events(query, request):
        if not is_on(FEDERATION, request):
            return []
        try:
            from apps.federation.models import ExternalEvent

            qs = ExternalEvent.objects.filter(
                is_approved=True, is_hidden=False
            ).select_related("source_club")
            if query:
                from django.db.models import Q

                qs = qs.filter(
                    Q(event_name__icontains=query)
                    | Q(description__icontains=query)
                    | Q(location_name__icontains=query)
                    | Q(location_address__icontains=query)
                )
            return list(qs)
        except Exception:
            return []

    @staticmethod
    def _link_partner_events(results, request):
        """
        Give the partner events in *results* the address of their page on this site.

        Everybody finds the events, but that page asks for an account. A site
        without the federation page leads to the page of the partner.
        """
        events = [item for item in results if hasattr(item, "event_name")]
        if not events:
            return
        from apps.federation.models import FederationInfoPage

        pages = visible_pages(FederationInfoPage.objects.all(), request)
        page = pages.filter(locale=Locale.get_active()).first() or pages.first()
        if page is None:
            return
        for event in events:
            event.page_url = page.url + page.reverse_subpage(
                "event_detail", args=[event.source_club.code_in_address, event.pk]
            )

    # ── geo filtering ─────────────────────────────────────────────────

    @staticmethod
    def _apply_geo_filter(events, lat, lng, radius_km):
        if lat is None or lng is None:
            return events

        filtered = []
        for ev in events:
            ev_lat = getattr(ev, "latitude", None) or getattr(ev, "location_lat", None)
            ev_lng = getattr(ev, "longitude", None) or getattr(ev, "location_lon", None)
            if ev_lat is None or ev_lng is None:
                continue
            try:
                dist = haversine_km(lat, lng, float(ev_lat), float(ev_lng))
            except (TypeError, ValueError):
                continue
            if dist <= radius_km:
                ev.distance_km = round(dist, 1)
                filtered.append(ev)

        filtered.sort(key=lambda e: e.distance_km)
        return filtered

    # ── main context ──────────────────────────────────────────────────

    def get_context(self, request, *args, **kwargs):
        context = super().get_context(request, *args, **kwargs)
        query, lat, lng, radius, result_type, per_page = self._get_params(request)

        geo_active = lat is not None and lng is not None
        events, pages = self._search_pages(query, result_type, request, near=geo_active)
        external_events = (
            self._search_external_events(query, request)
            if result_type in ("all", "events")
            else []
        )

        language = Locale.get_active()
        all_events = events + external_events
        if geo_active:
            all_events = self._apply_geo_filter(all_events, lat, lng, radius)
            pages = self._apply_geo_filter(pages, lat, lng, radius)
            results = sorted(all_events + pages, key=lambda item: item.distance_km)
        else:
            results = sorted(
                all_events + pages,
                key=lambda item: getattr(item, "written_in", language.pk) != language.pk,
            )

        paginator = Paginator(results, per_page)
        page_number = self._searched(request).get("page")
        try:
            page_obj = paginator.page(page_number)
        except PageNotAnInteger:
            page_obj = paginator.page(1)
        except EmptyPage:
            page_obj = paginator.page(paginator.num_pages)
        self._link_partner_events(page_obj, request)
        others = Locale.objects.exclude(pk=language.pk).in_bulk()
        for item in page_obj:
            item.other_language = others.get(getattr(item, "written_in", None))
            page_type = getattr(item, "specific_class", None)
            item.type_name = page_type.__name__ if page_type else ""

        context.update(
            {
                "search_query": query,
                "results": page_obj,
                "page_obj": page_obj,
                "paginator": paginator,
                "result_count": paginator.count,
                "events_count": len(all_events),
                "pages_count": len(pages),
                "geo_active": geo_active,
                "user_lat": lat,
                "user_lng": lng,
                "radius": radius,
                "radius_choices": RADIUS_CHOICES,
                "result_type": result_type,
                "per_page": per_page,
                "per_page_choices": PER_PAGE_CHOICES,
            }
        )
        return context


# ---------------------------------------------------------------------------
# ContributionsPage — submittable page types registry
# ---------------------------------------------------------------------------

# Maps URL slug → (label, icon, description, form_class_path, page_model_path)
SUBMITTABLE_PAGE_TYPES = {
    "news": {
        "label": _("News article"),
        "icon": "newspaper",
        "desc": _("Write and publish a news article."),
        "form": "apps.core.forms.NewsSubmissionForm",
        "model": "apps.website.models.pages.NewsPage",
        "parent_model": "apps.website.models.pages.NewsIndexPage",
    },
    "event": {
        "label": _("Event proposal"),
        "icon": "calendar",
        "desc": _("Propose a new event for the club."),
        "form": "apps.core.forms.EventSubmissionForm",
        "model": "apps.website.models.pages.EventDetailPage",
        "parent_model": "apps.website.models.pages.EventsPage",
    },
    "story": {
        "label": _("Story / announcement"),
        "icon": "pencil",
        "desc": _("Share a story, announce something, or write freely."),
        "form": "apps.core.forms.ContributionForm",
        "model": "apps.core.models.ContributionPage",
        "parent_model": "apps.core.models.ContributionsPage",
    },
}

# Content types used to identify user-submitted pages in the listing
_SUBMITTABLE_CT_MODELS = ["newspage", "eventdetailpage", "contributionpage"]

# The line in the history of a page that tells a contribution from a draft of the staff.
SENT_FROM_SITE = "core.sent_from_site"


class ContributionsPage(OnePerLanguageMixin, RoutablePageMixin, Page):
    """
    Member contributions hub: list own submissions & submit new content.

    Supports creating real Wagtail page types (NewsPage, EventDetailPage)
    as well as generic ContributionPage, all as drafts pending moderation.

    Routes:
    - index: my submissions list; a visitor reads who can send them
    - submit/: choose page type (active members)
    - submit/<type>/: type-specific form (active members)
    """

    intro = RichTextField(blank=True, verbose_name=_("Introduction"))

    content_panels = Page.content_panels + [
        FieldPanel("intro"),
    ]

    subpage_types = ["core.ContributionPage"]
    template = "account/my_contributions.html"

    class Meta:
        verbose_name = _("Contributions page")
        verbose_name_plural = _("Contributions pages")

    # ── helpers ───────────────────────────────────────────────────────

    @staticmethod
    def _text_to_streamfield(text, body_format=""):
        """Convert the text of a member, plain or HTML, to StreamField data."""
        # Rich text is stored and shown as HTML: plain text is escaped, and HTML is cleaned
        # here too, so that no form can store it as it came.
        if body_format == HTML:
            html = clean_member_html(text)
        else:
            # As the panel writes it: the search index reads a space only from a closed tag.
            html = linebreaks(text.strip(), autoescape=True).replace("<br>", "<br/>")
        return [{"type": "rich_text", "value": html}]

    @staticmethod
    def _unique_slug(title, parent):
        """Generate a unique slug under *parent*."""
        slug_base = slugify(title)[:50] or "submission"
        slug = slug_base
        counter = 1
        while Page.objects.filter(
            slug=slug, path__startswith=parent.path
        ).exists():
            slug = f"{slug_base}-{counter}"
            counter += 1
        return slug

    def refusal_for(self, user):
        """Why this user cannot send a contribution from here. None for who can."""
        admin = {}
        if self.permissions_for_user(user).can_add_subpage():
            admin = {
                "admin_url": reverse(
                    "wagtailadmin_pages:add", args=["core", "contributionpage", self.pk]
                ),
                "admin_label": _("Add a contribution in the admin"),
            }
        return why_no_contributions(user, **admin)

    # ── index: my submissions ─────────────────────────────────────────

    def get_context(self, request, *args, **kwargs):
        context = super().get_context(request, *args, **kwargs)
        context["refusal"] = self.refusal_for(request.user)
        if request.user.is_authenticated:
            from apps.website.models import GalleryPage

            if gallery := GalleryPage.for_visitor(request, self.locale):
                context["gallery"] = gallery
                context["photo_refusal"] = gallery.refusal_for(request.user)
            own = Page.objects.filter(
                owner=request.user,
                content_type__model__in=_SUBMITTABLE_CT_MODELS,
            )
            # What is published does not wait for its translation
            own = own.exclude(
                live=False, translation_key__in=own.live().values("translation_key")
            )
            qs = one_version_each(own).specific().order_by("-latest_revision_created_at")
            paginator = Paginator(qs, 20)
            page_number = request.GET.get("page")
            try:
                page_obj = paginator.page(page_number)
            except PageNotAnInteger:
                page_obj = paginator.page(1)
            except EmptyPage:
                page_obj = paginator.page(paginator.num_pages)
            context["contributions"] = page_obj
            context["page_obj"] = page_obj
            context["paginator"] = paginator
            context["is_paginated"] = paginator.num_pages > 1
        return context

    # ── submit: type selection ────────────────────────────────────────

    @route(r"^submit/$", name="submit_contribution")
    @senders_only
    def submit_type_selector(self, request):
        return render(
            request,
            "account/submit_select_type.html",
            {
                "page": self,
                "page_types": SUBMITTABLE_PAGE_TYPES,
            },
        )

    # ── submit: type-specific form ────────────────────────────────────

    @route(r"^submit/(?P<page_type>[\w-]+)/$", name="submit_page_type")
    @senders_only
    def submit_page_type_view(self, request, page_type):
        type_info = SUBMITTABLE_PAGE_TYPES.get(page_type)
        if not type_info:
            from django.http import Http404
            raise Http404

        # Lazy-import form and model classes
        from importlib import import_module

        def _import(dotted):
            mod_path, cls_name = dotted.rsplit(".", 1)
            return getattr(import_module(mod_path), cls_name)

        FormClass = _import(type_info["form"])
        PageModel = _import(type_info["model"])
        ParentModel = _import(type_info["parent_model"])

        if request.method == "POST":
            form = FormClass(
                request.POST, request.FILES, user=request.user,
            )
            if form.is_valid():
                return self._create_submitted_page(
                    request, form, page_type, type_info,
                    PageModel, ParentModel,
                )
        else:
            form = FormClass(user=request.user)

        return render(
            request,
            f"account/submit_{page_type}.html",
            {
                "page": self,
                "form": form,
                "type_info": type_info,
                "page_type_slug": page_type,
            },
        )

    def _create_submitted_page(
        self, request, form, page_type, type_info, PageModel, ParentModel,
    ):
        """Build the correct page model instance and save as draft."""
        from apps.core.held_photos import delete_used

        data = form.cleaned_data

        if page_type == "story":
            # ContributionPage: child of self
            parent = self
            instance = PageModel(
                title=data["title"],
                slug=self._unique_slug(data["title"], parent),
                locale=self.locale,
                contribution_type=data["contribution_type"],
                body=self._text_to_streamfield(data["body"], data["body_format"]),
                author=request.user,
                owner=request.user,
                live=False,
                has_unpublished_changes=True,
            )
        elif page_type == "news":
            parent = ParentModel.objects.filter(
                locale=self.locale,
            ).first()
            if not parent:
                messages.error(request, _("News section not configured."))
                return redirect(self.url)
            instance = PageModel(
                title=data["title"],
                slug=self._unique_slug(data["title"], parent),
                locale=self.locale,
                intro=data.get("intro", ""),
                body=self._text_to_streamfield(data["body"], data["body_format"]),
                author=request.user,
                owner=request.user,
                category=data.get("category"),
                live=False,
                has_unpublished_changes=True,
            )
        elif page_type == "event":
            parent = ParentModel.objects.filter(
                locale=self.locale,
            ).first()
            if not parent:
                messages.error(request, _("Events section not configured."))
                return redirect(self.url)
            instance = PageModel(
                title=data["title"],
                slug=self._unique_slug(data["title"], parent),
                locale=self.locale,
                intro=data.get("intro", ""),
                body=self._text_to_streamfield(data["body"], data["body_format"]),
                start_date=data["start_date"],
                end_date=data.get("end_date"),
                location_name=data.get("location_name", ""),
                location_address=data.get("location_address", ""),
                category=data.get("category"),
                owner=request.user,
                live=False,
                has_unpublished_changes=True,
            )
        else:
            from django.http import Http404
            raise Http404

        with transaction.atomic():
            parent.add_child(instance=instance)
            instance.save_revision()
            log(instance, SENT_FROM_SITE, user=request.user)
            if data.get("cover_image"):
                from apps.website.models.uploads import PhotoUpload

                # Last: if the page cannot be saved, no file is left behind.
                PhotoUpload.objects.create(
                    title=instance.title,
                    file=data["cover_image"],
                    uploaded_by=request.user,
                    page=instance,
                )
        delete_used(form)
        messages.success(
            request,
            _("Your submission has been received and is awaiting moderation."),
        )
        return redirect(self.url)


# ---------------------------------------------------------------------------
# ContributionPage
# ---------------------------------------------------------------------------


class ContributionPage(Page):
    """
    Individual member contribution: story, event proposal, or announcement.

    Created from the frontend form and moderated via Wagtail admin.
    Approved contributions are published as real pages with their own URL.
    """

    TYPE_CHOICES = [
        ("story", _("Story")),
        ("proposal", _("Event proposal")),
        ("announcement", _("Announcement")),
    ]
    STATUS_CHOICES = [
        ("pending", _("Pending")),
        ("approved", _("Approved")),
        ("rejected", _("Rejected")),
    ]

    contribution_type = models.CharField(
        max_length=20,
        choices=TYPE_CHOICES,
        verbose_name=_("Type"),
    )
    body = StreamField(
        BODY_BLOCKS, blank=True, use_json_field=True,
        verbose_name=_("Content"),
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="contribution_pages",
        verbose_name=_("Author"),
    )
    moderation_status = models.CharField(
        max_length=10,
        choices=STATUS_CHOICES,
        default="pending",
        db_index=True,
        verbose_name=_("Moderation status"),
    )
    moderated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="moderated_contribution_pages",
        verbose_name=_("Moderated by"),
    )
    moderation_note = models.TextField(
        blank=True,
        verbose_name=_("Moderation note"),
    )

    parent_page_types = ["core.ContributionsPage"]
    subpage_types = []
    template = "website/pages/contribution_page.html"

    content_panels = Page.content_panels + [
        FieldPanel("contribution_type"),
        FieldPanel("body"),
    ]

    settings_panels = Page.settings_panels + [
        MultiFieldPanel(
            [
                FieldPanel("author"),
                FieldPanel("moderation_status"),
                FieldPanel("moderated_by"),
                FieldPanel("moderation_note"),
            ],
            heading=_("Moderation"),
        ),
    ]

    class Meta:
        verbose_name = _("Contribution")
        verbose_name_plural = _("Contributions")

    def __str__(self):
        return f"[{self.get_moderation_status_display()}] {self.title}"
