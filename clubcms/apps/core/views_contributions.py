"""The drafts that members have sent, for the staff who can publish them."""

from django.contrib.auth import get_user_model
from django.db.models import Exists, OuterRef, Q
from django.utils.translation import gettext_lazy as _
from wagtail.admin.views.reports.base import PageReportView
from wagtail.models import Page, PageLogEntry
from wagtail.permissions import page_permission_policy

from apps.core.models import _SUBMITTABLE_CT_MODELS, SENT_FROM_SITE


def waiting_contributions(user):
    """
    The pages sent by the members that ``user`` can publish, and nobody has decided about.

    News and events of the members are drafts like those of the staff, in the same
    sections. What tells them apart is the history of the page, which says who sent it from
    the site. The pages sent before it did have only the owner, who cannot enter the admin.

    A translation has the owner of the original, but it is not a contribution: the staff
    decide about the original, the first page that was made.
    """
    people = get_user_model().objects
    staff = people.with_perm(
        "wagtailadmin.access_admin",
        is_active=None,
        backend="django.contrib.auth.backends.ModelBackend",
    )
    sent = PageLogEntry.objects.filter(page=OuterRef("pk"), action=SENT_FROM_SITE)
    original = Page.objects.filter(
        translation_key=OuterRef("translation_key"), pk__lt=OuterRef("pk")
    )
    return (
        page_permission_policy.instances_user_has_permission_for(user, "publish")
        .filter(
            content_type__model__in=_SUBMITTABLE_CT_MODELS,
            live=False,
            first_published_at=None,
            owner__isnull=False,
            alias_of=None,
        )
        .filter(Exists(sent) | ~Q(owner__in=staff.values("pk")))
        .exclude(Exists(original))
        .exclude(contributionpage__moderation_status="rejected")
        .annotate_approved_schedule()
        .filter(_approved_schedule=False)  # the others go online by themselves
    )


class WaitingContributionsView(PageReportView):
    page_title = _("Contributions to check")
    header_icon = "edit"
    index_url_name = "waiting_contributions"
    index_results_url_name = "waiting_contributions_results"
    permission_required = "publish"

    def get_queryset(self):
        self.queryset = (
            waiting_contributions(self.request.user)
            .select_related("locale")
            .specific(defer=True)
            .order_by("latest_revision_created_at")
        )
        return super().get_queryset()
