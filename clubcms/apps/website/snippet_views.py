"""The lists of the snippets that have a version in each language."""

from wagtail.models import Site
from wagtail.snippets.views.snippets import IndexView, SnippetViewSet


class HomeLanguageIndexView(IndexView):
    """
    Opens in the language of the home page.

    By default it is LANGUAGE_CODE, English for every club: one that writes in Italian would
    find an empty list.
    """

    def get_locale(self):
        site = Site.find_for_request(self.request)
        if site and not self.request.GET.get("locale"):
            return site.root_page.locale
        return super().get_locale()


class TranslatedSnippetViewSet(SnippetViewSet):
    index_view_class = HomeLanguageIndexView
