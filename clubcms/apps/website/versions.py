"""
The versions of a menu, a footer or a category in the other languages.

When one is deleted, what uses it takes another one: the pages keep their category, the site
keeps its menu. When one changes its name, the search learns it.
"""

from django.contrib.contenttypes.models import ContentType
from django.db import models
from wagtail.models import ReferenceIndex, Revision
from wagtail.search.backends import get_search_backends
from wagtail.search.index import Indexed

VERSIONED = (
    "website.Navbar",
    "website.Footer",
    "website.NewsCategory",
    "website.EventCategory",
    "website.PartnerCategory",
)


def _fields_that_use(model):
    """The fields that the deletion of a row of *model* empties."""
    return [
        relation.field
        for relation in model._meta.get_fields(include_hidden=True)
        if isinstance(relation, models.ManyToOneRel) and relation.on_delete is models.SET_NULL
    ]


def _users(field, row):
    return field.model._base_manager.filter(**{field.name: row})


def is_used(row):
    return any(_users(field, row).exists() for field in _fields_that_use(type(row)))


def version_that_stays(row, leaving):
    """The one written first among those that are not in *leaving*, or None."""
    return row.get_translations().exclude(pk__in=leaving).order_by("pk").first()


def use_another_version(sender, instance, origin=None, **kwargs):
    """``pre_delete`` handler, so that it also works for a list and for a cascade."""
    leaving = [instance.pk]
    if isinstance(origin, models.QuerySet) and origin.model is sender:
        leaving = origin.values("pk")
    other = version_that_stays(instance, leaving)
    if not other:
        return
    for field in _fields_that_use(sender):
        moved = list(_users(field, instance).values_list("pk", flat=True))
        rows = field.model._base_manager.filter(pk__in=moved)
        rows.update(**{field.name: other})
        for row in rows:
            ReferenceIndex.create_or_update_for_object(row)
        _change_revisions(field, instance.pk, other.pk)


def index_what_uses(sender, instance, raw=False, **kwargs):
    """
    ``post_save`` and ``post_delete`` handler: the search keeps a copy of the category names.

    A page can point to any version, so these are the pages of all of them.
    """
    if raw:
        return
    for field in _fields_that_use(sender):
        if issubclass(field.model, Indexed):
            pages = field.model.get_indexed_objects().filter(
                **{f"{field.name}__translation_key": instance.translation_key}
            )
            for backend in get_search_backends(with_auto_update=True):
                backend.add_bulk(field.model, pages)


def _change_revisions(field, old, new):
    """The panel opens the last revision of a page, not its row."""
    revisions = Revision.objects.filter(
        content_type=ContentType.objects.get_for_model(field.model),
        **{f"content__{field.name}": old},
    )
    for pk, content in revisions.values_list("pk", "content"):
        Revision.objects.filter(pk=pk).update(content={**content, field.name: new})
