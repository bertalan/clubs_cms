"""
What the categories of news, events and partners share: one name for each language.

The versions of a category have the same slug, which is in the address of a filtered list.
A page can point to any version: its own language does not matter.
"""

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Case, OuterRef, Subquery, When
from django.utils.translation import get_language
from wagtail.models import TranslatableMixin
from wagtail_localize.fields import SynchronizedField


class PageWithCategory:
    """What the pages that have a category share."""

    # Their translations keep it. By default wagtail-localize would also make a translation of
    # the category, still without its words.
    override_translatable_fields = [SynchronizedField("category")]

    def category_names(self):
        """For the search: the name that the page shows, and the one written first."""
        if not self.category:
            return []
        first, *others = self.category.get_translations(inclusive=True).order_by("pk")
        return [first.name] + [row.name for row in others if row.locale_id == self.locale_id]


class CategoryQuerySet(models.QuerySet):
    def in_page_language(self):
        """
        Each category once, in the language of the page.

        Without that translation it is the version written first: no category disappears.
        """
        versions = self.model.objects.filter(translation_key=OuterRef("translation_key"))
        chosen = versions.order_by(
            Case(When(locale__language_code=get_language(), then=0), default=1), "pk"
        )
        return self.filter(pk=Subquery(chosen.values("pk")[:1]))

    def with_slug(self, slug):
        """The category that has this slug, in all its languages."""
        found = self.model.objects.filter(slug=slug)
        return self.filter(translation_key__in=found.values("translation_key"))


class TranslatedCategory(TranslatableMixin, models.Model):
    objects = CategoryQuerySet.as_manager()

    class Meta:
        abstract = True
        unique_together = [("translation_key", "locale"), ("locale", "slug")]

    def __str__(self) -> str:
        return self.name

    def clean(self):
        super().clean()
        # In any language: the address of a filter names one category.
        same = type(self).objects.filter(slug=self.slug)
        if same.exclude(translation_key=self.translation_key).exists():
            raise ValidationError({"slug": self.unique_error_message(type(self), ("slug",))})
