"""The sections of the site: the pages below the home page, which a club adds from the panel."""

from apps.core.page_access import visible_pages


class OnePerLanguageMixin:
    """
    A section that a site has once in each language.

    ``max_count`` counts the pages of all the languages together: with it, the second home
    page could not have the sections of the first one.
    """

    @classmethod
    def can_create_at(cls, parent):
        there = cls.objects.filter(locale_id=parent.locale_id).exists()
        return super().can_create_at(parent) and not there

    @classmethod
    def for_visitor(cls, request, locale):
        """The page that a form links to: in this language if there is one, or None."""
        pages = visible_pages(cls.objects.all(), request)
        return pages.filter(locale=locale).first() or pages.first()


def join_other_languages(page):
    """
    Make a section added by hand a translation of the same section in the other languages.

    The switch of the language and ``page.localized`` find a page through its translation
    key, which a new page does not share with any other.
    """
    if not isinstance(page, OnePerLanguageMixin):
        return
    other = type(page).objects.exclude(locale_id=page.locale_id).first()
    if other and page.translation_key != other.translation_key:
        page.translation_key = other.translation_key
        page.save(update_fields=["translation_key"])
