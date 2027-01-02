"""
Federation models: FederatedClub, ExternalEvent, ExternalEventInterest,
ExternalEventComment, FederationInfoPage.
"""

import logging
import re
import uuid

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import models
from django.http import Http404, HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.safestring import mark_safe
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy

from wagtail.admin.panels import FieldPanel, MultiFieldPanel
from wagtail.contrib.routable_page.models import RoutablePageMixin, route
from wagtail.fields import RichTextField, StreamField
from wagtail.models import Page

from apps.core.exceptions import AccessDenied
from apps.core.secret_field import SecretField
from apps.core.sections import OnePerLanguageMixin
from apps.core.seo import dump_json_ld, plain_text
from apps.core.views_errors import not_valid
from apps.federation.utils import generate_public_key, generate_secret_key, web_address
from apps.members.access import members_only
from apps.website.blocks import BODY_BLOCKS, FAQBlock, TimelineBlock
from apps.website.functions import FEDERATION, FunctionPageMixin

logger = logging.getLogger(__name__)


class FederatedClub(models.Model):
    """
    A partner club in the federation network.
    Only admins can create/edit these records.

    Each direction of the link has its own credential, issued by the club
    that grants the access:

    - ``inbound_key`` / ``inbound_secret``: generated here and handed to the
      partner; requests the partner sends us must carry this key and be
      signed with this secret.
    - ``outbound_key`` / ``outbound_secret``: issued by the partner on its
      own site and pasted here; we use them to call the partner.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(
        max_length=255,
        verbose_name=_("Club name"),
        help_text=_("Shown to visitors on the federation page and next to every event imported from this club."),
    )
    short_code = models.CharField(
        max_length=20,
        unique=True,
        verbose_name=_("Club code"),
        help_text=_(
            "The code the partner uses for itself on its own site "
            "(its FEDERATION_OUR_CLUB_CODE setting), e.g. MANDELLO. "
            "Ask the partner's administrator. It labels imported events."
        ),
    )
    city = models.CharField(
        max_length=100,
        blank=True,
        verbose_name=_("City"),
        help_text=_("Shown on the federation page next to the club name, so members know where the club is."),
    )
    base_url = models.URLField(
        verbose_name=_("Partner site address"),
        help_text=_(
            "Root address of the partner's ClubCMS site, without any path, "
            "e.g. https://partner.example. Events are read from "
            "<address>/api/federation/events/."
        ),
    )
    description = models.TextField(
        blank=True,
        verbose_name=_("Description"),
        help_text=_("One or two sentences about the club, shown on the public federation page."),
    )
    logo_url = models.CharField(
        max_length=500,
        blank=True,
        verbose_name=_("Logo address"),
        help_text=_(
            "Full https:// address of the partner's logo image, or a path "
            "starting with /static/. Shown on the federation page."
        ),
    )
    inbound_key = models.CharField(
        max_length=64,
        unique=True,
        default=generate_public_key,
        editable=False,
        verbose_name=_("Access key we issued"),
    )
    inbound_secret = SecretField(
        context="apps.federation.partners",
        max_length=128,
        default=generate_secret_key,
        editable=False,
        verbose_name=_("Access secret we issued"),
    )
    outbound_key = models.CharField(
        max_length=64,
        blank=True,
        verbose_name=_("Partner's access key"),
        help_text=_(
            "Starts with pk_. The partner's administrator creates it on their "
            "own site, in the record for our club, and sends it to you. Paste "
            "it exactly as received."
        ),
    )
    outbound_secret = SecretField(
        context="apps.federation.partners",
        max_length=128,
        blank=True,
        verbose_name=_("Partner's access secret"),
        help_text=_(
            "Starts with sk_. Sent by the partner together with the key, "
            "ideally over a different channel (phone, encrypted message). "
            "Until both values are filled in, we cannot read the partner's "
            "events."
        ),
    )
    is_active = models.BooleanField(
        default=False,
        verbose_name=_("Active"),
        help_text=_(
            "Turns the link on or off without deleting it. Requests are "
            "accepted only when the club is both approved and active."
        ),
    )
    is_approved = models.BooleanField(
        default=False,
        verbose_name=_("Approved"),
        help_text=_(
            "Tick after confirming with the partner who runs its site. "
            "Requests are accepted only when the club is both approved and active."
        ),
    )
    share_our_events = models.BooleanField(
        default=False,
        verbose_name=_("Share our events"),
        help_text=_(
            "Lets this partner read our published events through the "
            "federation API. Only event data is shared, never member data."
        ),
    )
    share_our_helpers = models.BooleanField(
        default=False,
        verbose_name=_("Share where our members help"),
        help_text=_(
            "Lets this partner show the areas where our members offer help on the "
            "road. It reads how many they are only when they are 3 or more, and "
            "never a name or a contact."
        ),
    )
    auto_import = models.BooleanField(
        default=True,
        verbose_name=_("Publish imported events immediately"),
        help_text=_(
            "If on, events fetched from this partner are approved "
            "automatically. If off, they wait in Federation → External "
            "Events until someone approves them."
        ),
    )
    # The last answer of the partner about its own helpers, without any person: see
    # sync_aid_areas(). Empty when it gives none.
    aid_areas = models.JSONField(default=list, blank=True, editable=False)
    aid_url = models.URLField(max_length=500, blank=True, editable=False)
    last_sync = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_("Last successful sync"),
    )
    last_error = models.TextField(
        blank=True,
        verbose_name=_("Last sync error"),
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Created"))
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name=_("Created by"),
    )

    class Meta:
        verbose_name = _("Federated Club")
        verbose_name_plural = _("Federated Clubs")
        ordering = ["name"]

    def clean(self):
        super().clean()
        if self.logo_url and not (
            self.logo_url.startswith("/static/")
            or self.logo_url.startswith("http://")
            or self.logo_url.startswith("https://")
        ):
            raise ValidationError(
                {"logo_url": _("Logo must be a URL (http/https) or a /static/ path.")}
            )

    @property
    def code_in_address(self):
        """Wagtail finds a page only if its address has letters, digits, "_" and "-"."""
        return re.sub(r"[^\w-]+", "-", self.short_code) or "-"

    @property
    def has_outbound_credential(self):
        """True when the partner's key and secret for us are both filled in."""
        return bool(self.outbound_key.strip() and self.outbound_secret.strip())

    def regenerate_inbound_credential(self):
        """Replace the credential we issued: the old one stops working."""
        self.inbound_key = generate_public_key()
        self.inbound_secret = generate_secret_key()
        self.save(update_fields=["inbound_key", "inbound_secret"])

    def __str__(self):
        return self.name


class ExternalEvent(models.Model):
    """
    An event fetched from a partner club.
    Imported fields are read-only in the admin and updated only via sync;
    staff decide locally only ``is_approved`` and ``is_hidden``.
    """

    EVENT_STATUS_CHOICES = [
        ("EventScheduled", pgettext_lazy("event", "Scheduled")),
        ("EventCancelled", pgettext_lazy("event", "Cancelled")),
        ("EventPostponed", _("Postponed")),
        ("EventMovedOnline", _("Moved Online")),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source_club = models.ForeignKey(
        FederatedClub,
        on_delete=models.CASCADE,
        related_name="external_events",
        verbose_name=_("Partner club"),
    )
    external_id = models.CharField(max_length=100, verbose_name=_("ID at the partner"))
    event_name = models.CharField(max_length=255, verbose_name=_("Event name"))
    start_date = models.DateTimeField(verbose_name=_("Start"))
    end_date = models.DateTimeField(null=True, blank=True, verbose_name=_("End"))
    location_name = models.CharField(max_length=255, blank=True, verbose_name=_("Venue"))
    location_address = models.CharField(max_length=500, blank=True, verbose_name=_("Address"))
    location_lat = models.FloatField(null=True, blank=True, verbose_name=_("Latitude"))
    location_lon = models.FloatField(null=True, blank=True, verbose_name=_("Longitude"))
    description = models.TextField(blank=True, verbose_name=_("Description"))
    event_status = models.CharField(
        max_length=20,
        choices=EVENT_STATUS_CHOICES,
        default="EventScheduled",
        verbose_name=_("Status"),
    )
    image_url = models.URLField(blank=True, verbose_name=_("Image address"))
    detail_url = models.URLField(blank=True, verbose_name=_("Event page on the partner site"))
    is_approved = models.BooleanField(
        default=True,
        verbose_name=_("Approved"),
        help_text=_(
            "The event appears in the partner events list and in site search "
            "only if it is approved and not hidden. The partner club's "
            "\"Publish imported events immediately\" setting fills this box "
            "when the event first arrives. If that setting is off, a sync "
            "clears the box when the partner changes the name, description, "
            "venue, address, image or link."
        ),
    )
    # How many of our members are interested, for the partner: see interest.py. Null when
    # nothing waits to leave, and {} to make the partner forget the numbers that it has.
    numbers_to_send = models.JSONField(null=True, editable=False)
    partner_has_numbers = models.BooleanField(default=False, db_default=False, editable=False)
    is_hidden = models.BooleanField(
        default=False,
        verbose_name=_("Hidden"),
        help_text=_(
            "Keeps the event off our site even when it is approved. "
            "The sync never changes it, so use this to remove an event for good."
        ),
    )
    fetched_at = models.DateTimeField(auto_now_add=True, verbose_name=_("First imported"))
    updated_at = models.DateTimeField(auto_now=True, verbose_name=_("Last updated"))

    class Meta:
        verbose_name = _("External Event")
        verbose_name_plural = _("External Events")
        unique_together = [("source_club", "external_id")]
        ordering = ["start_date"]
        indexes = [
            models.Index(fields=["start_date"]),
            models.Index(fields=["is_approved", "is_hidden"]),
        ]

    def __str__(self):
        return f"{self.event_name} ({self.source_club.short_code})"

    @classmethod
    def from_db(cls, *args, **kwargs):
        # Older versions saved the partner's links without a check.
        event = super().from_db(*args, **kwargs)
        for name in {"image_url", "detail_url"} - event.get_deferred_fields():
            setattr(event, name, web_address(getattr(event, name)))
        return event


class ExternalEventInterest(models.Model):
    """
    A member's interest in an external event.
    """

    INTEREST_CHOICES = [
        ("interested", _("Interested")),
        ("maybe", _("Maybe")),
        ("going", _("Going")),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="event_interests",
        verbose_name=_("Member"),
    )
    external_event = models.ForeignKey(
        ExternalEvent,
        on_delete=models.CASCADE,
        related_name="interests",
        verbose_name=_("Partner event"),
    )
    interest_level = models.CharField(
        max_length=20, choices=INTEREST_CHOICES, verbose_name=_("Interest")
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Created"))
    updated_at = models.DateTimeField(auto_now=True, verbose_name=_("Last updated"))

    class Meta:
        verbose_name = _("External Event Interest")
        verbose_name_plural = _("External Event Interests")
        unique_together = [("user", "external_event")]
        indexes = [
            models.Index(fields=["external_event"]),
        ]

    def __str__(self):
        return f"{self.user} - {self.get_interest_level_display()} - {self.external_event}"


class ExternalEventComment(models.Model):
    """
    A comment on an external event for local member organization.
    Comments are never shared with the partner club.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="event_comments",
        verbose_name=_("Author"),
    )
    external_event = models.ForeignKey(
        ExternalEvent,
        on_delete=models.CASCADE,
        related_name="comments",
        verbose_name=_("Partner event"),
    )
    content = models.TextField(
        verbose_name=_("Comment"),
        help_text=_(
            "Shown on the event page to signed-in users of our site. "
            "It is never sent to the partner club."
        ),
    )
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Created"))
    updated_at = models.DateTimeField(auto_now=True, verbose_name=_("Last updated"))
    is_deleted = models.BooleanField(
        default=False,
        verbose_name=_("Deleted"),
        help_text=_(
            "If on, the comment no longer appears on the event page but stays "
            "in the database. Members turn it on when they delete their own comment."
        ),
    )

    class Meta:
        verbose_name = _("External Event Comment")
        verbose_name_plural = _("External Event Comments")
        ordering = ["created_at"]
        indexes = [
            models.Index(fields=["external_event", "created_at"]),
        ]

    def __str__(self):
        return _("Comment by {user} on {event}").format(
            user=self.user, event=self.external_event
        )


# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# FederationInfoPage (Wagtail RoutablePageMixin)
# ---------------------------------------------------------------------------


def _is_active_member(user):
    """Check if user is an active club member."""
    return getattr(user, "is_active_member", False)


def _is_in_the_club(user):
    """Who can read the numbers and the comments: the active members and the staff."""
    return _is_active_member(user) or user.is_staff


def _why_no_interest(user):
    return members_only(user, _("Only active members can express interest in partner events."))


def _why_no_comments(user):
    return members_only(user, _("Only active members can post comments."))


def _build_event_json_ld(event):
    """Build a schema.org/Event dict for JSON-LD structured data."""
    from django.template.defaultfilters import truncatewords

    data = {
        "@context": "https://schema.org",
        "@type": "Event",
        "name": event.event_name,
        "startDate": event.start_date.isoformat(),
        "eventStatus": f"https://schema.org/{event.event_status}",
        "eventAttendanceMode": "https://schema.org/OfflineEventAttendanceMode",
        "organizer": {
            "@type": "Organization",
            "name": event.source_club.name,
        },
    }

    if event.end_date:
        data["endDate"] = event.end_date.isoformat()
    if event.source_club.base_url:
        data["organizer"]["url"] = event.source_club.base_url
    if event.detail_url:
        data["url"] = event.detail_url

    if event.location_name or event.location_address:
        location = {"@type": "Place"}
        if event.location_name:
            location["name"] = event.location_name
        if event.location_address:
            location["address"] = event.location_address
        if event.location_lat and event.location_lon:
            location["geo"] = {
                "@type": "GeoCoordinates",
                "latitude": event.location_lat,
                "longitude": event.location_lon,
            }
        data["location"] = location

    if event.description:
        data["description"] = truncatewords(plain_text(event.description), 50)
    if event.image_url:
        data["image"] = event.image_url

    return data


class FederationInfoPage(OnePerLanguageMixin, FunctionPageMixin, RoutablePageMixin, Page):
    """
    Federation landing page with routable sub-views for
    partner events listing, detail, interest, and comments.

    Routes:
        /                                       — info landing
        /events/                                — partner events list
        /events/<club_code>/<event_id>/         — event detail
        /events/<club_code>/<event_id>/interest/  — set interest (POST)
        /events/<club_code>/<event_id>/comment/   — add comment (POST)
        /events/<club_code>/<event_id>/comment/delete/ — delete comment (POST)
    """

    function = FEDERATION

    intro = RichTextField(
        blank=True,
        verbose_name=_("Introduction"),
        help_text=_("Shown under the page title, before the partner club statistics."),
    )
    how_it_works = StreamField(
        [("step", TimelineBlock())],
        blank=True,
        use_json_field=True,
        verbose_name=_("How it works"),
        help_text=_('One block per step, shown in order under the heading "How It Works".'),
    )
    faq = StreamField(
        [("faq", FAQBlock())],
        blank=True,
        use_json_field=True,
        verbose_name=_("FAQ"),
    )
    body = StreamField(
        BODY_BLOCKS,
        blank=True,
        use_json_field=True,
        verbose_name=_("Additional content"),
        help_text=_("Shown at the bottom of the page, after the FAQ."),
    )
    cta_text = models.CharField(
        max_length=100,
        blank=True,
        verbose_name=_("Events button text"),
        help_text=_(
            'Button that opens the partner events list, e.g. "See partner events". '
            "Leave empty to hide the button."
        ),
    )
    events_intro = RichTextField(
        blank=True,
        verbose_name=_("Events page introduction"),
    )
    events_per_page = models.PositiveIntegerField(
        default=12,
        verbose_name=_("Events per page"),
        help_text=_("Applies to the partner events list. Further events move to the next pages."),
    )

    content_panels = Page.content_panels + [
        FieldPanel("intro"),
        FieldPanel("how_it_works"),
        MultiFieldPanel(
            [
                FieldPanel("cta_text"),
                FieldPanel("events_intro"),
                FieldPanel("events_per_page"),
            ],
            heading=_("Events Section"),
        ),
        FieldPanel("faq"),
        FieldPanel("body"),
    ]

    subpage_types = []
    parent_page_types = ["wagtailcore.Page", "website.HomePage"]
    template = "federation/federation_info_page.html"

    class Meta:
        verbose_name = _("Federation Info Page")
        verbose_name_plural = _("Federation Info Pages")

    # ------------------------------------------------------------------
    # Route: landing page (info, stats, partners, FAQ)
    # ------------------------------------------------------------------

    @route(r"^$")
    def info_view(self, request):
        return self.render(
            request,
            template="federation/federation_info_page.html",
            context_overrides=self._info_context(request),
        )

    def _info_context(self, request):
        from django.db.models import Count, Q

        partner_clubs = (
            FederatedClub.objects.filter(is_active=True, is_approved=True)
            .annotate(
                event_count=Count(
                    "external_events",
                    filter=Q(
                        external_events__is_approved=True,
                        external_events__is_hidden=False,
                    ),
                )
            )
            .order_by("name")
        )
        return {
            "partner_clubs": partner_clubs,
            "partner_count": partner_clubs.count(),
            "event_count": ExternalEvent.objects.filter(
                is_approved=True, is_hidden=False
            ).count(),
        }

    # ------------------------------------------------------------------
    # Route: events list
    # ------------------------------------------------------------------

    @route(r"^events/$", name="events_list")
    @method_decorator(login_required)
    def events_list_view(self, request):
        qs = (
            ExternalEvent.objects.filter(
                is_approved=True,
                is_hidden=False,
                start_date__gte=timezone.now(),
            )
            .select_related("source_club")
            .order_by("start_date")
        )

        # Optional filtering by club
        club_code = request.GET.get("club")
        if club_code:
            qs = qs.filter(source_club__short_code=club_code)

        # Optional search
        search = request.GET.get("q")
        if search:
            qs = qs.filter(event_name__icontains=search)

        paginator = Paginator(qs, self.events_per_page)
        page_number = request.GET.get("page")
        page_obj = paginator.get_page(page_number)

        partner_clubs = FederatedClub.objects.filter(
            is_active=True, is_approved=True
        ).order_by("name")

        return self.render(
            request,
            template="federation/external_events_list.html",
            context_overrides={
                "events": page_obj,
                "page_obj": page_obj,
                "paginator": paginator,
                "is_paginated": page_obj.has_other_pages(),
                "partner_clubs": partner_clubs,
                "selected_club": club_code or "",
                "search_query": search or "",
            },
        )

    @staticmethod
    def _get_event(club_code, event_id):
        """The event for every route: 404 unless it is approved and not hidden."""
        try:
            event = get_object_or_404(
                ExternalEvent.objects.select_related("source_club"),
                pk=event_id,
                is_approved=True,
                is_hidden=False,
            )
        except ValidationError as error:  # a link that was cut
            raise Http404 from error
        if event.source_club.code_in_address != club_code:
            raise Http404
        return event

    # ------------------------------------------------------------------
    # Route: event detail
    # ------------------------------------------------------------------

    @route(r"^events/(?P<club_code>[\w-]+)/(?P<event_id>[0-9a-f-]+)/$", name="event_detail")
    @method_decorator(login_required)
    def event_detail_view(self, request, club_code, event_id):
        event = self._get_event(club_code, event_id)

        user = request.user
        user_interest = None
        if user.is_authenticated:
            try:
                user_interest = ExternalEventInterest.objects.get(
                    user=user, external_event=event
                )
            except ExternalEventInterest.DoesNotExist:
                pass

        comments = (
            event.comments.filter(is_deleted=False)
            .select_related("user")
            .order_by("created_at")
        )
        interest_counts = None
        # Anybody can open an account: who is not a member reads only their own comments.
        if _is_in_the_club(user):
            interest_counts = {
                level: event.interests.filter(interest_level=level).count()
                for level in ("interested", "maybe", "going")
            }
        else:
            comments = comments.filter(user=user)

        json_ld = mark_safe(dump_json_ld(_build_event_json_ld(event)))

        return self.render(
            request,
            template="federation/external_event_detail.html",
            context_overrides={
                "event": event,
                "user_interest": user_interest,
                "comments": comments,
                "interest_counts": interest_counts,
                "interest_refusal": _why_no_interest(user),
                "comments_refusal": _why_no_comments(user),
                "is_in_the_club": _is_in_the_club(user),
                "json_ld": json_ld,
            },
        )

    # ------------------------------------------------------------------
    # Route: set interest (POST)
    # ------------------------------------------------------------------

    @route(r"^events/(?P<club_code>[\w-]+)/(?P<event_id>[0-9a-f-]+)/interest/$", name="set_interest")
    @method_decorator(login_required)
    def set_interest_view(self, request, club_code, event_id):
        if request.method != "POST":
            return HttpResponseRedirect(
                self.url + self.reverse_subpage("event_detail", args=[club_code, event_id])
            )

        if refusal := _why_no_interest(request.user):
            raise AccessDenied(refusal.text, refusal=refusal)

        event = self._get_event(club_code, event_id)

        interest_level = request.POST.get("interest_level", "")

        if interest_level == "remove":
            ExternalEventInterest.objects.filter(
                user=request.user, external_event=event
            ).delete()
        elif interest_level in ("interested", "maybe", "going"):
            ExternalEventInterest.objects.update_or_create(
                user=request.user,
                external_event=event,
                defaults={"interest_level": interest_level},
            )
        else:
            return not_valid(request, _("Choose one of the answers of the page."))

        return HttpResponseRedirect(
            self.url + self.reverse_subpage("event_detail", args=[club_code, event_id])
        )

    # ------------------------------------------------------------------
    # Route: add comment (POST)
    # ------------------------------------------------------------------

    @route(r"^events/(?P<club_code>[\w-]+)/(?P<event_id>[0-9a-f-]+)/comment/$", name="add_comment")
    @method_decorator(login_required)
    def add_comment_view(self, request, club_code, event_id):
        detail_url = self.url + self.reverse_subpage(
            "event_detail", args=[club_code, event_id]
        )

        if request.method != "POST":
            return HttpResponseRedirect(detail_url)

        if refusal := _why_no_comments(request.user):
            raise AccessDenied(refusal.text, refusal=refusal)

        event = self._get_event(club_code, event_id)

        content = request.POST.get("content", "").strip()
        if not content:
            return HttpResponseRedirect(detail_url)

        # Limit comment length
        content = content[:2000]

        ExternalEventComment.objects.create(
            user=request.user,
            external_event=event,
            content=content,
        )

        # Send notification to other commenters
        try:
            from apps.notifications.services import create_notification

            other_commenters = (
                ExternalEventComment.objects.filter(
                    external_event=event, is_deleted=False
                )
                .exclude(user=request.user)
                .values_list("user", flat=True)
                .distinct()
            )

            from django.contrib.auth import get_user_model

            User = get_user_model()
            recipients = [
                person
                for person in User.objects.filter(pk__in=other_commenters)
                if _is_in_the_club(person)
            ]

            if recipients:
                display_name = request.user.get_visible_name()
                create_notification(
                    notification_type="partner_event_comment",
                    title=lambda: _("New comment on {event}").format(
                        event=event.event_name
                    ),
                    body=lambda: _(
                        "{name} commented on the partner event {event}."
                    ).format(name=display_name, event=event.event_name),
                    url=detail_url,
                    recipients=recipients,
                    content_object=event,
                )
        except Exception:
            logger.exception("Failed to send comment notification")

        return HttpResponseRedirect(detail_url)

    # ------------------------------------------------------------------
    # Route: delete comment (POST)
    # ------------------------------------------------------------------

    @route(r"^events/(?P<club_code>[\w-]+)/(?P<event_id>[0-9a-f-]+)/comment/delete/$", name="delete_comment")
    @method_decorator(login_required)
    def delete_comment_view(self, request, club_code, event_id):
        detail_url = self.url + self.reverse_subpage(
            "event_detail", args=[club_code, event_id]
        )

        if request.method != "POST":
            return HttpResponseRedirect(detail_url)

        comment_id = request.POST.get("comment_id", "")

        comment = get_object_or_404(
            ExternalEventComment,
            pk=comment_id,
            user=request.user,
            external_event=self._get_event(club_code, event_id),
        )

        comment.is_deleted = True
        comment.save(update_fields=["is_deleted"])

        return HttpResponseRedirect(detail_url)
