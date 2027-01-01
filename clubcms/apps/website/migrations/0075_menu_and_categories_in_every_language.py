"""
The menu, the footer and the categories can have a version in each language.

What a site has is in the language of its home page, and becomes the original: the site
shows it in every language until somebody translates it.
"""

import uuid
from itertools import count

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

MENUS = ["navbar", "navbaritem", "footer", "footermenuitem"]
CATEGORIES = {"newscategory": "newspage", "eventcategory": "eventdetailpage", "partnercategory": "partnerpage"}
TRANSLATED = [*MENUS, *CATEGORIES]
SLUG_HELP = {
    "newscategory": "Appears in the address of the filtered list, for example ?category=club-news. Use lowercase letters, numbers and hyphens.",
    "eventcategory": "Appears in the address of the filtered list, for example ?category=rally. Use lowercase letters, numbers and hyphens.",
    "partnercategory": "Appears in the address of the filtered list, for example ?category=sponsors. Use lowercase letters, numbers and hyphens.",
}


def locale_field(**options):
    return models.ForeignKey(
        editable=False, on_delete=django.db.models.deletion.PROTECT, related_name="+",
        to="wagtailcore.locale", verbose_name="locale", **options,
    )


def language_of_the_site(apps):
    site = apps.get_model("wagtailcore", "Site").objects.filter(is_default_site=True).first()
    if site:
        return site.root_page.locale_id
    locales = apps.get_model("wagtailcore", "Locale").objects
    found = locales.filter(language_code=settings.LANGUAGE_CODE).first() or locales.first()
    return found.pk if found else None


def name_the_language(apps, schema_editor):
    locale = language_of_the_site(apps)
    for name in TRANSLATED:
        rows = apps.get_model("website", name).objects
        for pk in rows.values_list("pk", flat=True):
            rows.filter(pk=pk).update(locale_id=locale, translation_key=uuid.uuid4())


def give_each_its_slug(categories):
    """Two categories can have the same one in two languages: the later gets a number."""
    taken, seen = set(categories.values_list("slug", flat=True)), set()
    for pk, slug in categories.order_by("pk").values_list("pk", "slug"):
        if slug in seen:
            numbered = (f"{slug[:40]}-{number}" for number in count(2))
            slug = next(free for free in numbered if free not in taken)
            categories.filter(pk=pk).update(slug=slug)
            taken.add(slug)
        seen.add(slug)


def keep_the_originals(apps, schema_editor):
    """
    Backwards a category has one name: pages go back to the original, translations go away.

    A translated menu or footer stays, as a menu of its own that the site does not use.
    """
    revisions = apps.get_model("wagtailcore", "Revision").objects
    for name, page in CATEGORIES.items():
        categories = apps.get_model("website", name)
        pages = apps.get_model("website", page).objects
        originals, copies = {}, []
        for pk, key in categories.objects.order_by("pk").values_list("pk", "translation_key"):
            original = originals.setdefault(key, pk)
            if original != pk:
                pages.filter(category=pk).update(category=original)
                # The panel opens the last revision of a page, not its row
                for revision in revisions.filter(
                    content_type__app_label="website", content_type__model=page,
                    content__category=pk,
                ):
                    revision.content["category"] = original
                    revision.save(update_fields=["content"])
                copies.append([pk])
        # Not delete(): backwards the page of the old models is tied to another class
        with schema_editor.connection.cursor() as cursor:
            cursor.executemany(f"DELETE FROM {categories._meta.db_table} WHERE id = %s", copies)
        give_each_its_slug(categories.objects)
    # PostgreSQL changes no table that still has rows to check
    schema_editor.connection.check_constraints()


class Migration(migrations.Migration):

    dependencies = [
        ("wagtailcore", "0094_alter_page_locale"),
        ("website", "0074_legal_details"),
    ]

    operations = [
        *(
            operation
            for name in TRANSLATED
            for operation in (
                migrations.AddField(name, "locale", locale_field(null=True)),
                migrations.AddField(
                    name, "translation_key", models.UUIDField(editable=False, null=True)
                ),
            )
        ),
        migrations.RunPython(name_the_language, migrations.RunPython.noop),
        *(
            operation
            for name in TRANSLATED
            for operation in (
                migrations.AlterField(name, "locale", locale_field()),
                migrations.AlterField(
                    name, "translation_key", models.UUIDField(default=uuid.uuid4, editable=False)
                ),
            )
        ),
        *(
            migrations.AlterField(
                name, "slug", models.SlugField(help_text=SLUG_HELP[name], verbose_name="Slug")
            )
            for name in CATEGORIES
        ),
        *(
            migrations.AlterUniqueTogether(name, {("translation_key", "locale")})
            for name in MENUS
        ),
        *(
            migrations.AlterUniqueTogether(
                name, {("translation_key", "locale"), ("locale", "slug")}
            )
            for name in CATEGORIES
        ),
        # The last one, because backwards it is the first: a slug is then unique again
        migrations.RunPython(migrations.RunPython.noop, keep_the_originals),
    ]
