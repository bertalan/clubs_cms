"""
Admin-only maintenance views for cache and task management.

Accessible from the Wagtail admin sidebar under Settings → Maintenance.
Requires superuser access.
"""

import logging

from django.contrib import messages
from django.core.cache import cache, caches
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views import View

from wagtail.admin.auth import any_permission_required, permission_required
from wagtail.admin.views.generic.base import WagtailAdminTemplateMixin

from apps.core.theming.email import look_of_site
from apps.website.functions import NEWSLETTER, is_on

logger = logging.getLogger(__name__)


class MaintenanceView(WagtailAdminTemplateMixin, View):
    """Dashboard showing cache stats and action buttons."""

    template_name = "website/admin/maintenance.html"
    page_title = gettext_lazy("Maintenance")
    header_icon = "cog"

    def get_breadcrumbs_items(self):
        return [*self.breadcrumbs_items, {"url": "", "label": self.page_title}]

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_superuser:
            messages.error(request, _("Access denied."))
            return redirect("wagtailadmin_home")
        return super().dispatch(request, *args, **kwargs)

    def get(self, request):
        from django.contrib.sessions.models import Session
        from django.utils import timezone

        from django_q.models import Failure, OrmQ, Schedule, Success

        context = self.get_context_data()
        context.update(
            {
                "cache_backend": type(caches["default"]).__name__,
                "sessions_total": Session.objects.count(),
                "sessions_expired": Session.objects.filter(
                    expire_date__lt=timezone.now()
                ).count(),
                "q_queued": OrmQ.objects.count(),
                "q_success": Success.objects.count(),
                "q_failure": Failure.objects.count(),
                "q_schedules": Schedule.objects.count(),
            }
        )
        return self.render_to_response(context)

    def post(self, request):
        action = request.POST.get("action", "")

        if action == "clear_cache":
            cache.clear()
            messages.success(request, _("Cache cleared successfully."))
            logger.info("Cache cleared by %s", request.user)

        elif action == "clear_sessions":
            from django.contrib.sessions.models import Session
            from django.utils import timezone

            count = Session.objects.filter(expire_date__lt=timezone.now()).delete()[0]
            messages.success(
                request,
                _("%(count)d expired sessions removed.") % {"count": count},
            )
            logger.info("Cleared %d expired sessions (by %s)", count, request.user)

        elif action == "clear_q_success":
            from django_q.models import Success

            count = Success.objects.all().delete()[0]
            messages.success(
                request,
                _("%(count)d completed task logs removed.") % {"count": count},
            )
            logger.info("Cleared %d Q success logs (by %s)", count, request.user)

        elif action == "clear_q_failure":
            from django_q.models import Failure

            count = Failure.objects.all().delete()[0]
            messages.warning(
                request,
                _("%(count)d failed task logs removed.") % {"count": count},
            )
            logger.info("Cleared %d Q failure logs (by %s)", count, request.user)

        elif action == "clear_all":
            from django.contrib.sessions.models import Session
            from django.utils import timezone

            from django_q.models import Failure, Success

            cache.clear()
            sess = Session.objects.filter(expire_date__lt=timezone.now()).delete()[0]
            succ = Success.objects.all().delete()[0]
            fail = Failure.objects.all().delete()[0]
            messages.success(
                request,
                _(
                    "All cleared: cache, %(sess)d sessions, "
                    "%(succ)d success logs, %(fail)d failure logs."
                )
                % {"sess": sess, "succ": succ, "fail": fail},
            )
            logger.info(
                "Full maintenance clear by %s: %d sessions, %d success, %d failure",
                request.user,
                sess,
                succ,
                fail,
            )

        return redirect("maintenance_admin")


# ═══════════════════════════════════════════════════════════════════════════
# Newsletter send view
# ═══════════════════════════════════════════════════════════════════════════


@method_decorator(permission_required("website.change_sentnewsletter"), name="dispatch")
class SendNewsletterView(WagtailAdminTemplateMixin, View):
    """Confirm and trigger async sending of a newsletter campaign."""

    template_name = "website/admin/send_newsletter.html"
    page_title = gettext_lazy("Send Newsletter")
    header_icon = "doc-full"

    def get_breadcrumbs_items(self):
        index = {"url": reverse("sentnewsletter:index"), "label": _("Campaigns")}
        return [*self.breadcrumbs_items, index, {"url": "", "label": self.page_title}]

    def dispatch(self, request, *args, **kwargs):
        if not is_on(NEWSLETTER, request):
            messages.error(
                request, _("The newsletter is switched off in the site settings.")
            )
            return redirect("wagtailadmin_home")
        return super().dispatch(request, *args, **kwargs)

    def ask_for_a_text(self, request, newsletter):
        from apps.website.render_email import NEWSLETTER_IS_EMPTY

        messages.error(request, NEWSLETTER_IS_EMPTY)
        return redirect("sentnewsletter:edit", newsletter.pk)

    def get(self, request, pk):
        from apps.website.models.newsletter import (
            NewsletterSubscription,
            SentNewsletter,
        )
        from apps.website.render_email import has_something_to_read, render_newsletter_body_html

        newsletter = SentNewsletter.objects.filter(pk=pk).first()
        if not newsletter:
            messages.error(request, _("Newsletter not found."))
            return redirect("wagtailadmin_home")

        if newsletter.status == "sending":
            messages.warning(request, _("This newsletter is being sent."))
            return redirect("sentnewsletter:index")

        if newsletter.status != "sent" and not has_something_to_read(newsletter):
            return self.ask_for_a_text(request, newsletter)

        # Count subscribers — filter by category if set
        qs = NewsletterSubscription.objects.receiving()
        if newsletter.category:
            qs = qs.filter(categories=newsletter.category)
        subscriber_count = qs.count()

        look = look_of_site()
        body_preview = render_newsletter_body_html(newsletter, look=look)

        context = self.get_context_data()
        context.update(
            {
                "newsletter": newsletter,
                "look": look,
                "subscriber_count": subscriber_count,
                "already_sent": newsletter.status == "sent",
                "body_preview": body_preview,
            }
        )
        return self.render_to_response(context)

    def post(self, request, pk):
        from django_q.tasks import async_task

        from apps.website.models.newsletter import SentNewsletter
        from apps.website.render_email import has_something_to_read

        newsletter = SentNewsletter.objects.filter(pk=pk).first()
        if not newsletter:
            messages.error(request, _("Newsletter not found."))
            return redirect("wagtailadmin_home")

        if newsletter.status == "sent":
            messages.warning(request, _("This newsletter has already been sent."))
            return redirect("sentnewsletter:edit", pk)
        if newsletter.status == "sending":
            messages.warning(request, _("This newsletter is being sent."))
            return redirect("sentnewsletter:index")

        if not has_something_to_read(newsletter):
            return self.ask_for_a_text(request, newsletter)

        async_task(
            "apps.website.services_newsletter.send_newsletter",
            newsletter.pk,
            request.user.pk,
            requested_at=timezone.now(),
            task_name=f"newsletter-{newsletter.pk}",
        )

        messages.success(
            request,
            _("Newsletter '%(subject)s' queued for sending.")
            % {"subject": newsletter.subject},
        )
        return redirect("sentnewsletter:index")


@method_decorator(
    any_permission_required(
        *(f"website.{action}_sentnewsletter" for action in ("add", "change", "delete", "view"))
    ),
    name="dispatch",
)
class PreviewNewsletterView(WagtailAdminTemplateMixin, View):
    """Render a full email preview of a newsletter campaign in admin."""

    template_name = "website/admin/preview_newsletter.html"
    page_title = gettext_lazy("Preview Newsletter")
    header_icon = "doc-full"

    def get_breadcrumbs_items(self):
        index = {"url": reverse("sentnewsletter:index"), "label": _("Campaigns")}
        return [*self.breadcrumbs_items, index, {"url": "", "label": self.page_title}]

    def get(self, request, pk):
        from apps.website.models.newsletter import SentNewsletter
        from apps.website.render_email import render_newsletter_body_html

        newsletter = SentNewsletter.objects.filter(pk=pk).first()
        if not newsletter:
            messages.error(request, _("Newsletter not found."))
            return redirect("wagtailadmin_home")

        look = look_of_site()
        body_preview = render_newsletter_body_html(newsletter, look=look)

        context = self.get_context_data()
        context.update(
            {
                "newsletter": newsletter,
                "look": look,
                "body_preview": body_preview,
            }
        )
        return self.render_to_response(context)
