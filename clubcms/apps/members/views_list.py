"""
The list of the members in the admin, and its export.

The file holds the personal data of many people, so it needs a permission of its own, and the
site writes down who made it, when, and with how many members.
"""

from io import BytesIO

from django.http import FileResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import patch_cache_control
from django.utils.decorators import method_decorator
from django.utils.functional import cached_property
from django.utils.text import capfirst
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.generic import TemplateView
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from wagtail.admin.auth import permission_required
from wagtail.admin.views import generic
from wagtail.admin.views.generic.base import WagtailAdminTemplateMixin
from wagtail.admin.widgets import Button

from apps.core.history import log_about_the_site
from apps.members.models import ClubUser

PERMISSION = "members.export_clubuser"
ACTION = "members.export"

# What a club needs to write to its members and to know who is valid. Not the notes, the
# choices, the photo and the reason of a suspension. Think twice before you add one.
COLUMNS = (
    "card_number",
    "first_name",
    "last_name",
    "email",
    "phone",
    "mobile",
    "address",
    "city",
    "province",
    "postal_code",
    "country",
    "membership_date",
    "membership_expiry",
    "card_status",
    "products",
)


def headings():
    return [str(capfirst(ClubUser._meta.get_field(name).verbose_name)) for name in COLUMNS]


def _with_filters(name, request):
    """An address with the filters, the search and the order of the list."""
    chosen = request.GET.copy()
    for other in ("p", "_w_filter_fragment"):  # the page, and a detail of Wagtail
        chosen.pop(other, None)
    return f"{reverse(name)}?{chosen.urlencode()}"


class MemberIndexView(generic.IndexView):
    @cached_property
    def header_more_buttons(self):
        buttons = super().header_more_buttons
        if self.request.user.has_perm(PERMISSION):
            url = _with_filters("clubusers:export", self.request)
            buttons = [
                *buttons,
                Button(_("Export the list"), url=url, icon_name="download", priority=90),
            ]
        return buttons


@method_decorator(permission_required(PERMISSION), name="dispatch")
class MemberExportView(WagtailAdminTemplateMixin, TemplateView):
    """GET says what the file holds, POST makes it. The address has the filters of the list."""

    template_name = "admin/members/export.html"
    page_title = gettext_lazy("Export the list of members")
    header_icon = "download"
    #: The view of the list, as the viewset makes it.
    index_view = None

    def dispatch(self, request, *args, **kwargs):
        self.list = self.index_view.view_class(**self.index_view.view_initkwargs)
        self.list.setup(request)
        if not self.list.user_has_any_permission(self.list.any_permission_required):
            return redirect("wagtailadmin_home")
        return super().dispatch(request, *args, **kwargs)

    @property
    def list_url(self):
        return _with_filters("clubusers:index", self.request)

    def get_breadcrumbs_items(self):
        return [
            *self.breadcrumbs_items,
            {"url": self.list_url, "label": capfirst(ClubUser._meta.verbose_name_plural)},
            {"url": "", "label": self.page_title},
        ]

    def get_context_data(self, **kwargs):
        members = self.list.get_queryset()
        return {
            **super().get_context_data(**kwargs),
            "total": members.count(),
            "is_part": self.list.is_filtering or self.list.is_searching,
            "columns": headings(),
            "list_url": self.list_url,
        }

    def post(self, request, *args, **kwargs):
        members = list(self.list.get_queryset().prefetch_related("products"))
        response = FileResponse(
            workbook_of(members),
            as_attachment=True,
            filename=f"members-{timezone.localdate():%Y-%m-%d}.xlsx",
        )
        patch_cache_control(response, private=True, no_store=True)
        # Last, so that the log has only the files that were made.
        log_about_the_site(ACTION, user=request.user, data={"members": len(members)})
        return response


def workbook_of(members):
    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet(title=_("Members")[:31])
    sheet.freeze_panes = "A2"
    sheet.append([_cell(sheet, heading) for heading in headings()])
    for member in members:
        sheet.append([_cell(sheet, _value(member, name)) for name in COLUMNS])
    file = BytesIO()
    workbook.save(file)
    file.seek(0)
    return file


def _value(member, name):
    if name == "products":
        return ", ".join(product.name for product in member.products.all())
    if name == "card_status":
        # Also who has no card is "active" in the database.
        return member.get_card_status_display() if member.card_number else ""
    return getattr(member, name)


def _cell(sheet, value):
    """
    The members write most of these texts, and one that starts with "=", "+", "-" or "@"
    could be a formula. Here it is a text, also after somebody edits the cell.
    """
    if not isinstance(value, str):
        return WriteOnlyCell(sheet, value)
    cell = WriteOnlyCell(sheet, ILLEGAL_CHARACTERS_RE.sub("", value))
    cell.data_type = "s"
    cell.number_format = "@"
    return cell
