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

# For the pages that have a category: their translations keep it. By default wagtail-localize
# would also make a translation of the category, still without its words.
SAME_CATEGORY = [SynchronizedField("category")]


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
        # The form of the panel has no locale, so Django does not check the two together.
        same = type(self).objects.filter(slug=self.slug, locale_id=self.locale_id)
        if same.exclude(pk=self.pk).exists():
            raise ValidationError({"slug": self.unique_error_message(type(self), ("slug",))})
