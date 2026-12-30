"""
Views for the members app.

Binary file views (PDF, QR, barcode) remain as Django views because
they serve non-HTML responses.  All HTML member-area views have been
migrated to MembersAreaPage (RoutablePageMixin) in models.py.
"""

from barcode.errors import BarcodeError
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import FileResponse, Http404, HttpResponse
from django.utils.decorators import method_decorator
from django.utils.translation import gettext_lazy as _
from django.views import View
from django.views.decorators.cache import cache_control

from apps.core.theming import resolver
from apps.members.card import card_pdf
from apps.members.utils import card_barcode_png, card_qr_png
from apps.website.models import SiteSettings


# ---------------------------------------------------------------------------


@method_decorator(cache_control(private=True, no_store=True), name="dispatch")
class CardView(LoginRequiredMixin, View):
    """Base for the card files: personal data, for the owner only, never stored."""


class CardPDFView(CardView):
    """Download the membership card as a PDF, in the size of a credit card."""

    def get(self, request, *args, **kwargs):
        user = request.user
        if not user.card_number:
            raise Http404(_("No membership card available."))

        pdf = card_pdf(
            user, SiteSettings.for_request(request), resolver.for_request(request)
        )
        return FileResponse(
            pdf,
            as_attachment=True,
            filename=f"card-{user.card_number}.pdf",
            content_type="application/pdf",
        )


# ---------------------------------------------------------------------------
# 5. QRCodeView — serve QR code image
# ---------------------------------------------------------------------------


class QRCodeView(CardView):
    """Serve the QR code image for the logged-in user's card."""

    def get(self, request, *args, **kwargs):
        user = request.user
        if not user.card_number:
            raise Http404(_("No membership card available."))

        club_name = SiteSettings.for_request(request).resolved_site_name
        return HttpResponse(card_qr_png(user, club_name), content_type="image/png")


# ---------------------------------------------------------------------------
# 6. BarcodeView — serve barcode image
# ---------------------------------------------------------------------------


class BarcodeView(CardView):
    """Serve the barcode image for the logged-in user's card."""

    def get(self, request, *args, **kwargs):
        user = request.user
        if not user.card_number:
            raise Http404(_("No membership card available."))

        try:
            png = card_barcode_png(user)
        except BarcodeError:
            raise Http404(_("Barcode generation not available."))
        return HttpResponse(png, content_type="image/png")
