"""
The functions that a club switches on by itself: on a new site they are all off.

The switches are in the site settings, except for online payments: Stripe and PayPal
already have their own in the payment settings.
"""

from django.http import Http404
from wagtail.models import Site

NEWSLETTER = "newsletter_enabled"
MUTUAL_AID = "mutual_aid_enabled"
FEDERATION = "federation_enabled"

ALL = (NEWSLETTER, MUTUAL_AID, FEDERATION)


def is_on(function, request=None):
    """Without a request, for example in a job of the worker, the default site decides."""
    from apps.website.models.settings import SiteSettings

    if request is not None and Site.find_for_request(request):
        return getattr(SiteSettings.for_request(request), function)
    site = Site.objects.filter(is_default_site=True).first()
    return site is not None and getattr(SiteSettings.for_site(site), function)


def switched_off_pages(request=None):
    """The types of page that nobody can open, because their function is off."""
    return [
        page_type
        for page_type in FunctionPageMixin.__subclasses__()
        if not is_on(page_type.function, request)
    ]


class FunctionPageMixin:
    """
    A page that does not exist for visitors while its function is off.

    It stays in the admin, preview included, so that a club can prepare it first.
    """

    function = None
    # The names of the views that answer all the same
    always_open = ()

    def serve(self, request, view=None, args=None, kwargs=None):
        name = getattr(view, "__name__", "")
        if name not in self.always_open and not is_on(self.function, request):
            raise Http404
        return super().serve(request, view, args, kwargs)

    def get_sitemap_urls(self, request=None):
        if not is_on(self.function, request):
            return []
        return super().get_sitemap_urls(request)


class FunctionMenuMixin:
    """A group of the admin menu, there only while its function is on."""

    function = None

    def get_menu_item(self, order=None):
        item = super().get_menu_item(order)
        has_items = item.is_shown
        item.is_shown = lambda request: is_on(self.function, request) and has_items(request)
        return item
