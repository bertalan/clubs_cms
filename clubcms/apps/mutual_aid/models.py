"""
Mutual Aid models.

Includes the Wagtail page model (MutualAidPage) with RoutablePageMixin,
privacy settings and aid requests.
"""

import math
import re
import uuid

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import NON_FIELD_ERRORS
from django.db import models
from django.http import HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.formats import date_format
from django.utils.translation import gettext_lazy as _
from django.views.decorators.cache import cache_control

from wagtail.admin.panels import FieldPanel, MultiFieldPanel
from wagtail.contrib.routable_page.models import RoutablePageMixin, path, route
from wagtail.fields import RichTextField, StreamField
from wagtail.models import Page

from apps.core.exceptions import AccessDenied
from apps.core.phones import phone_link
from apps.mutual_aid.areas import describe, helpers_today
from apps.website.functions import FEDERATION, MUTUAL_AID, FunctionPageMixin, is_on


# ---------------------------------------------------------------------------
# StreamField blocks for emergency contacts
# ---------------------------------------------------------------------------
from wagtail.blocks import CharBlock, StructBlock


class EmergencyContactBlock(StructBlock):
    """A single emergency contact entry."""

    name = CharBlock(max_length=100, label=_("Name"))
    role = CharBlock(max_length=100, blank=True, label=_("Role"))
    phone = CharBlock(max_length=30, label=_("Phone"))

    class Meta:
        icon = "warning"
        label = _("Emergency Contact")


# ---------------------------------------------------------------------------
# MutualAidPage (Wagtail Page)
# ---------------------------------------------------------------------------


class MutualAidPage(FunctionPageMixin, RoutablePageMixin, Page):
    """
    Wagtail page for the mutual aid section.

    Displays a map of available helpers, a list of helpers,
    and emergency contacts. Sub-routes handle helper detail,
    contact form, JSON API, and the request form that is open to everybody.
    """

    function = MUTUAL_AID

    intro = RichTextField(
        blank=True,
        verbose_name=_("Introduction"),
        help_text=_("Shown under the page heading, above the helper search and the map."),
    )
    body = StreamField(
        [
            ("emergency_contact", EmergencyContactBlock()),
        ],
        blank=True,
        use_json_field=True,
        verbose_name=_("Emergency contacts"),
        help_text=_(
            "Listed at the bottom of the helpers page. Visitors can tap each "
            "phone number to call it."
        ),
    )
    default_radius_km = models.PositiveIntegerField(
        default=50,
        verbose_name=_("Default map radius (km)"),
        help_text=_("Used when a member searches helpers near a place without choosing a distance."),
    )
    enable_federation = models.BooleanField(
        default=False,
        verbose_name=_("Show where partner clubs can help"),
        help_text=_(
            "If on, this page says in which areas the members of the approved and "
            "active partner clubs can help, with a button that opens their site. No "
            "name and no contact arrives here."
        ),
    )

    # Wagtail config
    parent_page_types = ["wagtailcore.Page", "website.HomePage"]
    subpage_types = []
    template = "mutual_aid/mutual_aid_page.html"

    content_panels = Page.content_panels + [
        FieldPanel("intro"),
        FieldPanel("body"),
        MultiFieldPanel(
            [
                FieldPanel("default_radius_km"),
                FieldPanel("enable_federation"),
            ],
            heading=_("Settings"),
        ),
    ]

    class Meta:
        verbose_name = _("Mutual Aid Page")
        verbose_name_plural = _("Mutual Aid Pages")

    # ------------------------------------------------------------------
    # Helpers (private)
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_float_locale(value):
        if not value:
            raise ValueError("empty")
        v = value.strip()
        if "," in v and "." not in v:
            v = v.replace(",", ".")
        number = float(v)
        if not math.isfinite(number):  # float() accepts "inf" and "nan"
            raise ValueError("not a number")
        return number

    @staticmethod
    def _is_active_member(user):
        if getattr(user, "is_staff", False) or getattr(user, "is_superuser", False):
            return True
        return getattr(user, "is_active_member", False)

    def _to_open_form(self, request):
        """Everybody can open an account, so without a membership it is worth a visitor."""
        return HttpResponseRedirect(self.get_url(request) + self.reverse_subpage("ask_for_help"))

    @staticmethod
    def _get_privacy(user):
        privacy, _ = AidPrivacySettings.objects.get_or_create(user=user)
        return privacy

    @staticmethod
    def _searched(request):
        """The form uses POST, so that no place is in the logs of the web server."""
        return request.POST if request.method == "POST" else request.GET

    def _parse_geo_params(self, request):
        searched = self._searched(request)
        try:
            lat = self._parse_float_locale(searched.get("lat", ""))
            lng = self._parse_float_locale(searched.get("lng", ""))
        except (ValueError, TypeError):
            return None, None, self.default_radius_km
        try:
            radius = int(searched.get("radius", str(self.default_radius_km)))
            radius = max(5, min(500, radius))
        except (ValueError, TypeError):
            radius = self.default_radius_km
        return lat, lng, radius

    def partner_areas(self, request):
        """Where the members of the partner clubs can help, as sentences for the visitor."""
        if not (self.enable_federation and is_on(FEDERATION, request)):
            return []
        from apps.federation.models import FederatedClub

        clubs = FederatedClub.objects.filter(is_active=True, is_approved=True)
        return [
            {
                "club": club.name,
                "url": club.aid_url or club.base_url,
                "sentences": [describe(**area) for area in club.aid_areas],
            }
            for club in clubs.exclude(aid_areas=[]).order_by("name")
        ]

    def _has_geo_search(self, request):
        searched = self._searched(request)
        try:
            self._parse_float_locale(searched.get("lat", ""))
            self._parse_float_locale(searched.get("lng", ""))
            return True
        except (ValueError, TypeError):
            return False

    # ------------------------------------------------------------------
    # Route: landing / map  (^$)
    # ------------------------------------------------------------------

    @route(r"^$")
    def map_view(self, request):
        from apps.mutual_aid.forms import GeoSearchForm
        from apps.mutual_aid.geo import distance_within, parse_coordinates

        # Who needs help on the road must not stop at a login: that page has a link to it.
        if not self._is_active_member(request.user):
            return self._to_open_form(request)

        is_geo = self._has_geo_search(request)
        user_lat, user_lng, radius = self._parse_geo_params(request)

        # Base queryset
        qs = helpers_today().exclude(aid_location_city="").order_by("aid_location_city")

        helpers_list = list(qs)
        privacy_of = {helper.pk: self._get_privacy(helper) for helper in helpers_list}
        if is_geo and user_lat is not None:
            filtered = []
            for helper in helpers_list:
                coords = parse_coordinates(getattr(helper, "aid_coordinates", ""))
                if coords:
                    exact = privacy_of[helper.pk].show_exact_location
                    helper.distance_km = distance_within(
                        user_lat, user_lng, coords, radius, exact
                    )
                    helper.distance_is_approximate = not exact
                    if helper.distance_km is not None:
                        filtered.append(helper)
                else:
                    helper.distance_km = None
                    filtered.append(helper)
            filtered.sort(key=lambda h: (h.distance_km is None, h.distance_km or 0))
            helpers_list = filtered

        all_helpers = []
        for h in helpers_list:
            privacy = privacy_of[h.pk]
            all_helpers.append({
                "pk": h.pk,
                "display_name": h.get_visible_name(viewer=request.user),
                "city": h.aid_location_city,
                "radius_km": h.aid_radius_km,
                "notes": h.aid_notes if privacy.show_bio_on_aid else "",
                "distance_km": getattr(h, "distance_km", None),
                "distance_is_approximate": getattr(h, "distance_is_approximate", False),
            })
        all_helpers.sort(
            key=lambda h: (h["distance_km"] is None, h["distance_km"] or 0)
        )

        context = {
            "helpers": helpers_list,
            "all_helpers": all_helpers,
            "partner_areas": self.partner_areas(request),
            "geo_form": GeoSearchForm(self._searched(request) or None),
            "search_active": is_geo,
            "search_lat": user_lat,
            "search_lng": user_lng,
            "search_radius": radius,
            "search_location": self._searched(request).get("location", ""),
            "aid_page": self,
            "total_count": len(helpers_list),
        }

        return self.render(
            request,
            template="mutual_aid/mutual_aid_page.html",
            context_overrides=context,
        )

    # ------------------------------------------------------------------
    # Route: answer to the question of includes/open_requests.html
    # ------------------------------------------------------------------

    @route(r"^open-requests/$", name="open_requests")
    @method_decorator(login_required)
    def open_requests_view(self, request):
        user = request.user
        answer = request.POST.get("answer")
        if user.aid_available and answer in ("yes", "no"):
            user.accept_open_requests(answer == "yes")
            user.save(update_fields=["aid_open_since", "aid_question_due"])
            messages.success(request, _("Mutual aid availability saved."))
        return HttpResponseRedirect(self.get_url(request))

    # ------------------------------------------------------------------
    # Route: helper detail
    # ------------------------------------------------------------------

    @route(r"^helper/(?P<pk>\d+)/$", name="helper_detail")
    @method_decorator(login_required)
    def helper_detail_view(self, request, pk):
        if not self._is_active_member(request.user):
            return self._to_open_form(request)

        helper = get_object_or_404(helpers_today(), pk=pk)
        privacy = self._get_privacy(helper)

        context = {
            "helper": helper,
            "privacy": privacy,
            "aid_page": self,
            "page": self,
        }
        return render(request, "mutual_aid/helper_card.html", context)

    # ------------------------------------------------------------------
    # Route: contact form
    # ------------------------------------------------------------------

    @route(r"^helper/(?P<pk>\d+)/contact/$", name="contact_form")
    @method_decorator(login_required)
    def contact_form_view(self, request, pk):
        from apps.mutual_aid.forms import AidRequestForm
        from apps.mutual_aid.services import queue_request_to_member
        from apps.website.services_contact import within_limit

        if not self._is_active_member(request.user):
            raise AccessDenied(_("Active membership is required."))

        helper = get_object_or_404(helpers_today(), pk=pk)

        if request.method == "POST":
            form = AidRequestForm(request.POST)
            if form.is_valid() and not within_limit(
                request, "aid_request_to_member", key=str(request.user.pk)
            ):
                form.add_error(None, _(
                    "You have sent too many messages. Please try again in an hour."
                ))
            if form.is_valid():
                aid_request = form.save(commit=False)
                aid_request.helper = helper
                aid_request.requester_user = request.user
                if queue_request_to_member(aid_request, self):
                    messages.success(request, _("Your help request has been sent."))
                else:
                    messages.warning(request, _(
                        "This member does not receive messages from the site, so nobody was "
                        "told about your request. If the page shows a phone number, call it. "
                        "Otherwise ask somebody else."
                    ))
                return HttpResponseRedirect(
                    self.url + self.reverse_subpage(
                        "helper_detail", kwargs={"pk": helper.pk}
                    )
                )
        else:
            form = AidRequestForm(initial={
                "requester_name": request.user.get_visible_name(),
                "requester_email": request.user.email,
                "requester_phone": request.user.mobile or request.user.phone,
            })

        return render(request, "mutual_aid/contact_form.html", {
            "form": form,
            "helper": helper,
            "privacy": self._get_privacy(helper),
            "page": self,
        })

    # ------------------------------------------------------------------
    # Route: a request from one member to another
    # ------------------------------------------------------------------

    @path("request/<uuid:pk>/", name="aid_request")
    @method_decorator(login_required)
    @method_decorator(cache_control(private=True, no_store=True))
    def aid_request_view(self, request, pk):
        """
        The contacts and the place of who asks. Only the two people of the request read
        them, and the staff who can already do it in the admin: for everybody else the
        request does not exist.
        """
        requests = AidRequest.objects.exclude(helper=None)
        user = request.user
        if not any(
            user.has_perm(f"mutual_aid.{action}_aidrequest") for action in ("view", "change")
        ):
            requests = requests.filter(models.Q(helper=user) | models.Q(requester_user=user))
        return render(request, "mutual_aid/aid_request.html", {
            "aid_request": get_object_or_404(requests, pk=pk),
            "page": self,
        })

    # ------------------------------------------------------------------
    # Route: request for help, open to everybody
    # ------------------------------------------------------------------

    @route(r"^ask/$", name="ask_for_help")
    def ask_for_help_view(self, request):
        """
        No login: a partner club sends its visitors here. The page shows areas, never a
        member, and the numbers of ``public_areas`` stay out of it.
        """
        from apps.core.demo import automatic
        from apps.mutual_aid.areas import helpers_in, public_areas
        from apps.mutual_aid.forms import OpenAidRequestForm
        from apps.mutual_aid.services import queue_request
        from apps.website import captcha
        from apps.website.models import PrivacyPage
        from apps.website.services_contact import KEEP_DAYS, within_limit

        url = self.get_url(request) + self.reverse_subpage("ask_for_help")
        areas = [area["area"] for area in public_areas()]
        options = {"areas": areas, "captcha": captcha.for_request(request)}
        user = request.user if request.user.is_authenticated else None

        if request.method != "POST":
            initial = {}
            if user:
                initial = {
                    "requester_name": user.get_visible_name(),
                    "requester_email": user.email,
                    "requester_phone": user.mobile or user.phone,
                }
            form = OpenAidRequestForm(initial=initial, **options)
        else:
            form = OpenAidRequestForm(request.POST, **options)
            # A bot must not learn that it was recognised.
            sent = form.has_error(NON_FIELD_ERRORS, "spam_honeypot")
            if not sent and form.is_valid():
                # The list of the areas is of this morning: somebody can have left since.
                if not helpers_in(form.cleaned_data["area"]):
                    form.add_error("area", _(
                        "Nobody can help in this area any more. Choose another area or "
                        "contact us in another way."
                    ))
                elif not within_limit(request, "aid_request"):
                    form.add_error(None, _(
                        "You have sent too many messages. Please try again in an hour."
                    ))
                elif not within_limit(
                    request, "aid_request_area", key=form.cleaned_data["area"]
                ):
                    form.add_error("area", _(
                        "The members of this area have received many requests in the last "
                        "hour. Please try again later or contact us in another way."
                    ))
                else:
                    aid_request = form.save(commit=False)
                    aid_request.requester_user = user
                    queue_request(aid_request, request.build_absolute_uri(url))
                    sent = True
            if sent:
                return HttpResponseRedirect(f"{url}?sent=1")

        return self.render(
            request,
            template="mutual_aid/ask_for_help.html",
            context_overrides={
                # After an error the form stays, so that nobody loses what they wrote.
                "form": form if areas or form.is_bound else None,
                "sent": "sent" in request.GET,
                # A demo site deletes the requests much earlier.
                "keep_days": None if automatic.minutes() else KEEP_DAYS,
                "is_active_member": self._is_active_member(request.user),
                "partner_areas": self.partner_areas(request),
                "privacy_page": PrivacyPage.for_visitor(request, self.locale),
            },
        )

    # ------------------------------------------------------------------
    # Route: JSON API for map JS
    # ------------------------------------------------------------------

    @route(r"^api/helpers/$", name="helpers_api")
    @method_decorator(login_required)
    def helpers_api_view(self, request):
        from apps.mutual_aid.geo import haversine_km, parse_coordinates

        if not self._is_active_member(request.user):
            return JsonResponse({"error": "Active membership required"}, status=403)

        searched = self._searched(request)
        try:
            user_lat = self._parse_float_locale(searched.get("lat", ""))
            user_lng = self._parse_float_locale(searched.get("lng", ""))
        except (ValueError, TypeError):
            user_lat = user_lng = None
        try:
            radius = int(searched.get("radius", str(self.default_radius_km)))
            radius = max(5, min(500, radius))
        except (ValueError, TypeError):
            radius = self.default_radius_km

        has_geo = user_lat is not None and user_lng is not None

        helpers = helpers_today().exclude(aid_location_city="")

        data = []
        for helper in helpers:
            privacy = self._get_privacy(helper)

            helper_data = {
                "id": helper.pk,
                "display_name": helper.get_visible_name(viewer=request.user),
                "city": helper.aid_location_city,
                "radius_km": helper.aid_radius_km,
                "notes": helper.aid_notes if privacy.show_bio_on_aid else "",
            }

            if privacy.show_exact_location and helper.aid_coordinates:
                coords = parse_coordinates(helper.aid_coordinates)
                if coords:
                    helper_data["lat"] = coords[0]
                    helper_data["lon"] = coords[1]

                    if has_geo:
                        dist = haversine_km(user_lat, user_lng, coords[0], coords[1])
                        helper_data["distance_km"] = round(dist, 1)
                        if dist > radius:
                            continue

            if privacy.show_photo_on_aid and helper.photo:
                try:
                    rendition = helper.photo.get_rendition("fill-80x80")
                    helper_data["photo_url"] = request.build_absolute_uri(rendition.url)
                except Exception:
                    pass

            data.append(helper_data)

        if has_geo:
            data.sort(key=lambda h: h.get("distance_km", 99999))

        return JsonResponse({"helpers": data, "total": len(data)})


# ---------------------------------------------------------------------------
# AidPrivacySettings (per-user privacy for mutual aid)
# ---------------------------------------------------------------------------


class AidPrivacySettings(models.Model):
    """
    Per-user privacy settings for the mutual aid system.

    Controls what personal information is visible to other members. Partner clubs and
    visitors never see any of it, whatever is chosen here.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="aid_privacy",
        verbose_name=_("Member"),
    )
    show_phone_on_aid = models.BooleanField(
        default=False,
        verbose_name=_("Show phone number"),
        help_text=_("Shows the member's landline on their helper page, where active members can call it."),
    )
    show_mobile_on_aid = models.BooleanField(
        default=False,
        verbose_name=_("Show mobile number"),
        help_text=_("Shows the member's mobile on their helper page, with a call button for active members."),
    )
    show_whatsapp_on_aid = models.BooleanField(
        default=False,
        verbose_name=_("Show WhatsApp availability"),
        help_text=_(
            "Adds a WhatsApp button to the member's helper page. It works only "
            "when the mobile number is shown too."
        ),
    )
    show_email_on_aid = models.BooleanField(
        default=False,
        verbose_name=_("Show email address"),
        help_text=_("Shows the member's email on their helper page to active members."),
    )
    show_exact_location = models.BooleanField(
        default=False,
        verbose_name=_("Show exact location"),
        help_text=_("If off, the member gets no pin on the helpers map and only their city is shown."),
    )
    show_photo_on_aid = models.BooleanField(
        default=False,
        verbose_name=_("Show profile photo"),
        help_text=_("Shows the member's profile photo at the top of their helper page."),
    )
    show_bio_on_aid = models.BooleanField(
        default=False,
        verbose_name=_("Show helper notes"),
        help_text=_(
            "Shows the notes the member wrote in their helper profile on their "
            "helper page and on the helpers map."
        ),
    )
    show_hours_on_aid = models.BooleanField(
        default=False,
        verbose_name=_("Show availability hours"),
    )

    class Meta:
        verbose_name = _("Aid Privacy Settings")
        verbose_name_plural = _("Aid Privacy Settings")

    def __str__(self):
        return f"Aid privacy for {self.user}"

    @property
    def labels_on(self):
        names = [field for field in self._meta.fields if field.name.startswith("show_")]
        return [field.verbose_name for field in names if getattr(self, field.name)]

    @property
    def whatsapp_number(self):
        """
        The mobile as the wa.me links want it: only digits, with the country first. Empty
        when the helper shows no WhatsApp button, or wrote the number without the country.
        """
        mobile = self.user.mobile.strip()
        is_shown = self.show_mobile_on_aid and self.show_whatsapp_on_aid
        if not is_shown or not mobile.startswith(("+", "00")):
            return ""
        return re.sub(r"\D", "", mobile).removeprefix("00")


# ---------------------------------------------------------------------------
# AidRequest
# ---------------------------------------------------------------------------


class AidRequest(models.Model):
    """
    A request for help: from a member to one helper, or from anybody to an area.

    Personal data, sometimes of people without an account: a daily job deletes it, see
    services.py.
    """

    URGENCY_CHOICES = [
        ("low", _("Low - can wait")),
        ("medium", _("Medium - within a day")),
        ("high", _("High - urgent")),
        ("emergency", _("Emergency - immediate")),
    ]

    STATUS_CHOICES = [
        ("open", _("Open")),
        ("accepted", _("Accepted")),
        ("in_progress", _("In progress")),
        ("resolved", _("Resolved")),
        ("cancelled", _("Cancelled")),
    ]

    EMAILS_CHOICES = [
        ("pending", _("Pending")),
        ("sent", _("Sent")),
        ("partial", _("Sent only to some members")),
        ("failed", _("Failed")),
    ]

    ISSUE_TYPE_CHOICES = [
        ("breakdown", _("Breakdown")),
        ("flat_tire", _("Flat tire")),
        ("fuel", _("Out of fuel")),
        ("accident", _("Accident")),
        ("tow", _("Need towing")),
        ("tools", _("Need tools")),
        ("transport", _("Need transport")),
        ("accommodation", _("Need accommodation")),
        ("other", _("Other")),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    helper = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="aid_requests_received",
        verbose_name=_("Helper"),
        help_text=_("Empty when the request comes from the open form: it goes to an area."),
    )
    area = models.CharField(
        max_length=100,
        blank=True,
        verbose_name=_("Area"),
        help_text=_("Chosen in the open form: the request goes to the members who help there."),
    )
    requester_name = models.CharField(
        max_length=100,
        verbose_name=_("Requester name"),
    )
    requester_phone = models.CharField(
        max_length=30,
        blank=True,
        verbose_name=_("Requester phone"),
    )
    requester_email = models.EmailField(
        blank=True,
        verbose_name=_("Requester email"),
    )
    requester_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="aid_requests_sent",
        verbose_name=_("Requester (if member)"),
    )

    issue_type = models.CharField(
        max_length=20,
        choices=ISSUE_TYPE_CHOICES,
        default="other",
        verbose_name=_("Issue type"),
    )
    description = models.TextField(
        verbose_name=_("Description"),
    )
    location = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("Location"),
    )
    urgency = models.CharField(
        max_length=20,
        choices=URGENCY_CHOICES,
        default="medium",
        verbose_name=_("Urgency"),
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="open",
        verbose_name=_("Status"),
        help_text=_("For the club's own tracking: changing it does not notify the helper or the requester."),
    )
    # Empty when the helper does not want emails. Who asks in the open form does not know
    # whether they left: only the staff can read it here.
    emails = models.CharField(
        max_length=10,
        choices=EMAILS_CHOICES,
        blank=True,
        editable=False,
        verbose_name=_("Emails to the members"),
    )

    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Sent"))
    updated_at = models.DateTimeField(auto_now=True, verbose_name=_("Last updated"))

    class Meta:
        verbose_name = _("Aid Request")
        verbose_name_plural = _("Aid Requests")
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "created_at"]),
            models.Index(fields=["helper"]),
        ]

    def __str__(self):
        """Without personal data: the log of the admin keeps it after the deletion."""
        when = timezone.localtime(self.created_at)
        return f"{self.get_issue_type_display()}, {date_format(when, 'SHORT_DATETIME_FORMAT')}"

    @property
    def phone_link(self):
        """The address that calls who asks. Empty if they wrote no number."""
        return phone_link(self.requester_phone)
