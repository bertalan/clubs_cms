"""
The privacy dialog of a page that has two restrictions.

Wagtail expects one restriction for each page, and takes one of the two by chance as if
the other did not exist. A translation can have both, and a visitor must pass both: the
copy of the restriction of its original, see ``translation_privacy``, and one that staff
set there.
"""

from wagtail.admin.views.page_privacy import SetPrivacyView
from wagtail.admin.viewsets.pages import PageViewSet


class PrivacyDialogView(SetPrivacyView):
    """
    Shows and changes the restriction that staff set on this page. The dialog names the
    original page as the one that the other restriction comes from, with a link to it.
    """

    def get(self, request, *args, **kwargs):
        self._tell_apart()
        return super().get(request, *args, **kwargs)

    def post(self, request, *args, **kwargs):
        self._tell_apart()
        return super().post(request, *args, **kwargs)

    def _tell_apart(self):
        here = self.page.view_restrictions.order_by("pk")
        by_staff = here.filter(copied_from=None).first()
        copy = here.exclude(copied_from=None).select_related("copied_from__original").first()
        if by_staff and copy:
            self.restriction = self.object = by_staff
            self.restriction_on_ancestor = copy.copied_from.original


# For every type of page: it takes the place of the one of Wagtail for ``Page``.
page_viewset = PageViewSet(set_privacy_view_class=PrivacyDialogView)
