"""
Views for the website app.

Provides views for:
- Partner member verification (VerifyMemberView)
- Preview of a photo waiting for approval (photo_upload_preview)
- Version of a photo, made when a browser asks for it (photo_version)
- Confirmation link of a newsletter subscription (newsletter_confirm)
- Unsubscribe link of the newsletter emails (newsletter_unsubscribe)

The other newsletter views are served by NewsletterPage (RoutablePageMixin)
in apps.website.models.newsletter.
"""

import logging
import re

from django.conf import settings
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_safe
from django.views.generic import FormView
from PIL.Image import DecompressionBombError
from wagtail.images import get_image_model
from wagtail.images.models import Filter
from wagtail.images.utils import verify_signature

from apps.core.animations import ANIMATION, moving_version
from apps.core.demo import reload
from apps.core.exceptions import AccessDenied
from apps.core.http import get_client_ip
from apps.members import two_step
from apps.notifications.services import mask_email
from apps.website.forms import VerificationForm
from apps.website.functions import NEWSLETTER, is_on
from apps.website.models.newsletter import NewsletterPage, NewsletterSubscription
from apps.website.models.partners import PartnerPage
from apps.website.models.uploads import PhotoUpload
from apps.website.models.verification import VerificationLog

logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════════════════════════
# 1. VerifyMemberView
# ═══════════════════════════════════════════════════════════════════════════


class VerifyMemberView(LoginRequiredMixin, FormView):
    """
    Partner owners (or staff) verify a member by card number + secondary
    factor (display_name, city, or phone).

    Rate limited: max 20 attempts/hour per partner, lockout after 5
    consecutive failures for 15 minutes.
    """

    template_name = "website/verification/verify_member.html"
    form_class = VerificationForm

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            from django.conf import settings as django_settings

            login_url = getattr(django_settings, "LOGIN_URL", "/accounts/login/")
            return redirect(f"{login_url}?next={request.path}")

        # Partner owners with a partnership valid today, or staff.
        # Page.owner is not the partner: it is who created the page.
        if not request.user.is_staff:
            today = timezone.localdate()
            is_partner_owner = PartnerPage.objects.live().filter(
                Q(partnership_start=None) | Q(partnership_start__lte=today),
                Q(partnership_end=None) | Q(partnership_end__gte=today),
                partner_owner=request.user,
            ).exists()
            if not is_partner_owner:
                raise AccessDenied(_("Only partner owners and staff can verify members."))
        elif missing := two_step.redirect_to_missing_step(
            request, then=request.get_full_path()
        ):
            return missing

        return super().dispatch(request, *args, **kwargs)

    def _check_rate_limit(self, user):
        """
        Check rate limiting for verification attempts.

        Returns (allowed: bool, message: str).
        """
        now = timezone.now()
        one_hour_ago = now - timezone.timedelta(hours=1)
        fifteen_min_ago = now - timezone.timedelta(minutes=15)

        # Check hourly rate limit (20 attempts/hour)
        hourly_count = VerificationLog.objects.filter(
            partner=user,
            created_at__gte=one_hour_ago,
        ).count()

        if hourly_count >= 20:
            return False, _(
                "Rate limit exceeded. Maximum 20 verification "
                "attempts per hour."
            )

        # Check consecutive failure lockout (5 failures in last 15 min)
        recent_logs = VerificationLog.objects.filter(
            partner=user,
            created_at__gte=fifteen_min_ago,
        ).order_by("-created_at")[:5]

        if recent_logs.count() >= 5:
            all_failures = all(
                log.result != "success" for log in recent_logs
            )
            if all_failures:
                return False, _(
                    "Account temporarily locked. Too many failed "
                    "verification attempts. Please try again in 15 minutes."
                )

        return True, ""

    @transaction.atomic
    def _attempt(self, user, data):
        """
        Check and log one attempt. Returns (result, member, message).

        The limits count the log, so parallel requests must not read it before
        the others have written: each user makes one attempt at a time.
        """
        from apps.members.models import ClubUser

        ClubUser.objects.select_for_update().get(pk=user.pk)
        allowed, message = self._check_rate_limit(user)
        if not allowed:
            return "rate_limited", None, message

        # Look up the member by card number
        member = ClubUser.objects.filter(card_number=data["card_number"]).first()
        if member is None:
            result = "not_found"
        elif not self._second_factor_matches(
            member, data["verification_type"], data["verification_value"]
        ):
            result = "wrong_data"
        elif not member.is_active_member:
            result = "expired"
        else:
            result = "success"

        VerificationLog.objects.create(
            partner=user,
            card_number=data["card_number"],
            verification_type=data["verification_type"],
            result=result,
            ip_address=get_client_ip(self.request),
        )
        return result, member, ""

    def form_valid(self, request_form):
        result, member, message = self._attempt(self.request.user, request_form.cleaned_data)

        if result == "rate_limited":
            context = {"result": result, "message": message}
        elif result == "success":
            # Nothing else about the member may be added here.
            context = {
                "result": result,
                "message": _("Member verified successfully."),
                "member_display_name": member.display_name or _("N/A"),
                "member_valid_until": member.membership_expiry,
            }
        elif result == "expired":
            context = {
                "result": result,
                "message": _("This member's membership has expired."),
            }
        else:
            # One answer for both cases, or it would tell which cards exist.
            context = {
                "result": "failed",
                "message": _(
                    "Verification failed. The provided information "
                    "does not match our records."
                ),
            }
        return render(
            self.request, "website/verification/verify_result.html", context
        )

    @staticmethod
    def _second_factor_matches(member, v_type, v_value):
        def normalize(value):
            if v_type == "phone":
                return re.sub(r"[\s\-\.\(\)]", "", value)
            return " ".join(value.split()).lower()

        # v_type is one of the form choices, each the name of a member field.
        expected = [getattr(member, v_type)]
        if v_type == "display_name":
            # The card shows the full name. Not card_name(), which can be the card number.
            expected.append(member.get_full_name())
        # An empty field never matches: "-" would normalize to it.
        return normalize(v_value) in {normalize(value) for value in expected} - {""}


# ═══════════════════════════════════════════════════════════════════════════
# 2. Preview of a photo waiting for approval
# ═══════════════════════════════════════════════════════════════════════════


def photo_upload_preview(request, pk):
    """
    Send a small copy of a pending photo to its author and to the moderators.

    Used by the gallery page and, for cover images, by the Wagtail admin.
    """
    with transaction.atomic():
        upload = get_object_or_404(
            PhotoUpload.objects.pending().select_for_update(), pk=pk
        )
        if upload.uploaded_by_id != request.user.pk and not upload.can_be_moderated_by(
            request.user
        ):
            raise Http404
        if not upload.source_file:
            raise Http404
        try:
            content = upload.read_preview()
        except Exception:  # missing, or damaged, which raises many different errors
            logger.warning("No preview for photo upload %s", pk, exc_info=True)
            raise Http404

    return HttpResponse(
        content,
        content_type="image/webp",
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@require_safe
def photo_version(request, signature, image_id, spec):
    """
    Lead to a version of a photo. The first time it makes it.

    The address is signed: only the ones that a page writes work, see
    ``templatetags/photo_tags.py``.
    """
    if not verify_signature(signature.encode(), image_id, spec):
        raise PermissionDenied
    image = get_object_or_404(get_image_model(), pk=image_id)
    version = Filter(spec)
    if settings.DEMO_SITE and not image.find_existing_renditions(version) and reload.is_running():
        # It would wait for the end of the reload. A few of these stop every process.
        return HttpResponse(status=503, headers={"Retry-After": "60", "Cache-Control": "no-store"})
    try:
        made = moving_version(image) if spec == ANIMATION else image.get_rendition(version)
        response = redirect(made.url)
    except (OSError, DecompressionBombError) as error:
        if getattr(error, "errno", None):
            raise  # the disk has a problem, not the photo
        logger.warning("Photo %s is missing or damaged: %s", image.pk, error)
        return HttpResponse(status=410, headers={"Cache-Control": "no-store"})
    response["Cache-Control"] = "public, max-age=3600"
    return response


def newsletter_confirm(request, pk, token):
    """
    Confirm a newsletter subscription with the link of an email.

    GET changes nothing, because mail filters open the links: only the button confirms.
    A view and not a route of NewsletterPage, so the link works also if the page moves.
    While the newsletter is off it answers 404: nobody can subscribe.
    """
    if not is_on(NEWSLETTER, request):
        raise Http404
    context = {}
    subscription, categories = NewsletterSubscription.from_confirmation_token(
        pk, token
    )
    if subscription and request.method == "POST":
        if subscription.confirm(categories):
            context["masked_email"] = mask_email(subscription.email)
            context["done"] = True
    elif subscription:
        current = list(subscription.categories.all())
        topics = subscription.topics_after(categories)
        context["masked_email"] = mask_email(subscription.email)
        context["topics"] = topics
        context["replaced"] = current if set(current) != set(topics) else []
    context |= _newsletter_urls(request)
    return render(request, "website/newsletter_confirm.html", context)


def _newsletter_urls(request):
    """
    Where to subscribe and unsubscribe with a form. Empty without a newsletter page.

    While the newsletter is off nobody can subscribe, but who is subscribed can leave.
    """
    page = NewsletterPage.objects.live().first()
    if not page or not page.url:
        return {}
    page = page.localized
    names = ("subscribe", "unsubscribe") if is_on(NEWSLETTER, request) else ("unsubscribe",)
    return {f"{name}_url": page.url + page.reverse_subpage(name) for name in names}


@csrf_exempt
def newsletter_unsubscribe(request, pk, token):
    """
    Leave the newsletter with the link of an email, without an account.

    GET changes nothing: it asks for a confirmation. POST has no CSRF check, because
    mail programs send it without cookies (RFC 8058). The proof is the token, an HMAC
    made with SECRET_KEY that only the recipient has, and it can only unsubscribe.
    The answer is not a redirect, because mail programs do not follow it.

    A view and not a route of NewsletterPage: Wagtail cannot exempt one route from the
    CSRF check, and the link must also work if the page is gone.
    """
    context = {}
    subscription = NewsletterSubscription.from_unsubscribe_token(pk, token)
    if subscription:
        context["masked_email"] = mask_email(subscription.email)
        if request.method == "POST":
            NewsletterSubscription.unsubscribe(pk=subscription.pk)
            context["done"] = True
    context |= _newsletter_urls(request)
    return render(request, "website/newsletter_unsubscribe_link.html", context)
