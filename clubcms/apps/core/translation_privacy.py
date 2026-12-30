"""
Keep a translation at least as private as its original page.

Wagtail stores a restriction on one page and applies it to the pages below. The
other languages are separate pages: a restriction added after the translation
left the same text public there.

A restriction set by staff is repeated on the translations of the pages it
covers, and the copies follow when staff change or remove it. A restriction
that staff set on a translation is never changed: Wagtail then asks for both.
"""

from collections import defaultdict

from django.db import models, transaction
from django.db.models.signals import m2m_changed, post_save, pre_delete
from django.dispatch import receiver
from django.utils.translation import gettext_lazy as _
from wagtail.models import Locale, Page, PageViewRestriction
from wagtail.signals import copy_for_translation_done, post_page_move

LOGIN = PageViewRestriction.LOGIN
GROUPS = PageViewRestriction.GROUPS
NONE = PageViewRestriction.NONE


class RestrictionCopy(models.Model):
    """Marks a restriction that this module, not the staff, put on a translation."""

    original = models.ForeignKey(
        PageViewRestriction,
        on_delete=models.CASCADE,
        related_name="copies",
        verbose_name=_("Restriction of the original page"),
    )
    copy = models.OneToOneField(
        PageViewRestriction,
        on_delete=models.CASCADE,
        related_name="copied_from",
        verbose_name=_("Restriction of the translation"),
    )


def originals():
    """The restrictions set by staff."""
    return (
        PageViewRestriction.objects.filter(copied_from=None)
        .exclude(restriction_type=NONE)
        .select_related("page")
    )


def covers(existing, wanted):
    """Whether everybody who passes *existing* would also pass *wanted*."""
    if wanted.restriction_type == LOGIN:
        return existing.restriction_type in (LOGIN, GROUPS)
    if existing.restriction_type != wanted.restriction_type:
        return False
    if wanted.restriction_type == GROUPS:
        return set(existing.groups.all()) <= set(wanted.groups.all())
    return existing.password == wanted.password


def made_from(locale_id, other_locale_id, steps):
    """
    Whether the version in *other_locale_id* was translated from *locale_id*.

    *steps* are the (from, to) languages that wagtail-localize recorded for the
    page. Copies made by code have no record: the default language is then the
    original.
    """
    reached, todo = set(), [locale_id]
    while todo:
        current = todo.pop()
        new = {to for start, to in steps if start == current} - reached
        reached |= new
        todo.extend(new)
    return other_locale_id in reached or (
        not is_recorded(other_locale_id, steps)
        and locale_id == Locale.get_default().pk
    )


def is_recorded(locale_id, steps):
    """Whether wagtail-localize knows the version of the page in this language."""
    return any(locale_id in step for step in steps)


def translation_steps(keys):
    from wagtail_localize.models import Translation

    steps = defaultdict(set)
    for key, start, to in Translation.objects.filter(source__object__in=keys).values_list(
        "source__object", "source__locale", "target_locale"
    ):
        steps[key].add((start, to))
    return steps


def unprotected(restriction, keys=None):
    """
    Return the translations that need a copy of *restriction*, parents first.

    *keys* limits the search to some translation keys. The restrictions of the
    pages above do not count, because staff can remove them for other reasons.
    """
    if restriction.restriction_type == NONE:
        return []
    pages = Page.objects.descendant_of(restriction.page, inclusive=True)
    if keys is not None:
        pages = pages.filter(translation_key__in=keys)
    locales = defaultdict(set)
    for key, locale_id in pages.values_list("translation_key", "locale"):
        locales[key].add(locale_id)
    steps = translation_steps(list(locales))

    done = [restriction.page.path]
    done += restriction.copies.values_list("copy__page__path", flat=True)
    found = []
    versions = Page.objects.filter(translation_key__in=list(locales)).order_by("path")
    for page in versions:
        key = page.translation_key
        if page.path.startswith(tuple(done)) or not any(
            made_from(locale_id, page.locale_id, steps[key]) for locale_id in locales[key]
        ):
            continue
        done.append(page.path)
        own = originals().filter(page=page)
        if not any(covers(existing, restriction) for existing in own):
            found.append(page)
    return found


def _write_copy(copy, restriction):
    copy.restriction_type = restriction.restriction_type
    copy.password = restriction.password
    copy.is_being_copied = True  # tells the signals that this is not the staff
    copy.save()
    copy.groups.set(restriction.groups.all())


@transaction.atomic
def protect(restriction, keys=None):
    """Repeat *restriction* on the translations it does not reach; return them."""
    pages = unprotected(restriction, keys)
    for page in pages:
        copy = PageViewRestriction(page=page)
        _write_copy(copy, restriction)
        RestrictionCopy.objects.create(original=restriction, copy=copy)
    return pages


def protect_pages(pages):
    """Repeat every restriction that concerns the translation keys of *pages*."""
    keys = list(pages.values_list("translation_key", flat=True))
    for restriction in originals():
        protect(restriction, keys)


@transaction.atomic
def _changed_by_staff(restriction):
    # Staff decided for this translation: the original no longer drives it.
    RestrictionCopy.objects.filter(copy=restriction).delete()
    for link in restriction.copies.select_related("copy__page"):
        _write_copy(link.copy, restriction)
    # Wagtail saves the restriction first and its groups later.
    if restriction.restriction_type != GROUPS or restriction.groups.exists():
        protect(restriction)


@receiver(post_save, sender=PageViewRestriction)
def on_restriction_saved(sender, instance, raw=False, **kwargs):
    if not raw and not hasattr(instance, "is_being_copied"):
        _changed_by_staff(instance)


@receiver(m2m_changed, sender=PageViewRestriction.groups.through)
def on_groups_changed(sender, instance, action, reverse, **kwargs):
    if action.startswith("post_") and not reverse and not hasattr(instance, "is_being_copied"):
        _changed_by_staff(instance)


@receiver(pre_delete, sender=PageViewRestriction)
def on_restriction_deleted(sender, instance, origin=None, **kwargs):
    """Free the translations, unless the restriction goes away with its page."""
    if getattr(origin, "model", type(origin)) is not PageViewRestriction:
        return
    for link in instance.copies.select_related("copy"):
        link.copy.delete()


@receiver(copy_for_translation_done)
def on_page_translated(sender, source_obj, target_obj, **kwargs):
    if not isinstance(target_obj, Page):
        return
    # Wagtail has just copied the restrictions of the page: mark them as copies.
    sources = list(source_obj.view_restrictions.select_related("copied_from__original"))
    for copy in target_obj.view_restrictions.filter(copied_from=None):
        for source in sources:
            if covers(source, copy) and covers(copy, source):
                link = getattr(source, "copied_from", None)
                original = link.original if link else source
                RestrictionCopy.objects.create(original=original, copy=copy)
                break
    protect_pages(Page.objects.filter(pk=target_obj.pk))


@receiver(post_page_move)
def on_page_moved(sender, instance, **kwargs):
    protect_pages(Page.objects.descendant_of(instance, inclusive=True))
