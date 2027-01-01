"""The views of the snippets that have a version in each language."""

from wagtail.models import Site
from wagtail.snippets.views.snippets import CreateView, IndexView, SnippetViewSet


class HomeLanguageMixin:
    """
    "Add" makes the snippet in the language of the home page.

    Wagtail takes LANGUAGE_CODE, which is English for every club: the menu that a club writes
    in Italian would be an English one. The list passes its own language to "Add"; the chooser
    of the site settings passes none.
    """

    def get_locale(self):
        site = Site.find_for_request(self.request)
        if site and not self.request.GET.get("locale"):
            return site.root_page.locale
        return super().get_locale()


class HomeLanguageIndexView(HomeLanguageMixin, IndexView):
    pass


class HomeLanguageCreateView(HomeLanguageMixin, CreateView):
    pass


class TranslatedSnippetViewSet(SnippetViewSet):
    index_view_class = HomeLanguageIndexView
    add_view_class = HomeLanguageCreateView
