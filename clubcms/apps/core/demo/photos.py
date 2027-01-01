"""
The photos of the demo and their credits.

``photos/credits.csv`` says who made each photo and under which licence. The page of the
demo with the credits is written from it, so an author is named in one place only.
"""

import csv
from collections import defaultdict
from collections.abc import Callable, Iterator
from functools import cache
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

from django.conf import settings
from django.utils.html import strip_tags
from django.utils.translation import get_language

FOLDER = Path(__file__).parent / "photos"


def photo_path(key: str) -> Path:
    return FOLDER / f"{key}.jpg"


def read_credits() -> dict[str, dict[str, str]]:
    """The lines of credits.csv, by the key of the photo."""
    with open(FOLDER / "credits.csv", encoding="utf-8", newline="") as file:
        return {Path(row["file"]).stem: row for row in csv.DictReader(file)}


def _shared_texts(data: dict) -> Iterator[tuple[tuple, str]]:
    """The texts that a site has once for all its languages, each with a key for them all."""
    for image in data["images"]:
        yield ("image", image["key"]), image["description"]
    for album in data["gallery_albums"]:
        yield ("album", *album["photos"]), album["name"]
    for key in (
        "tagline", "description", "hours", "address", "footer_description", "copyright_text",
    ):
        yield ("site", key), data["site_settings"][key]
    for club in data["federated_clubs"]:
        yield ("club", club["short_code"]), club["description"]
    for table, fields in (
        ("press_releases", ("title", "body")), ("brand_assets", ("name", "description")),
    ):
        for number, row in enumerate(data[table]):
            for field in fields:
                yield (table, number, field), row[field]
    # An article makes one newsletter: its title, and its introduction as a paragraph
    for page in data["pages"]:
        if page["page_type"] == "news":
            yield ("news", page["translation_key"]), page["title"]
            intro = f"<p>{escape(strip_tags(page['fields']['intro']))}</p>"
            yield ("newsletter", page["translation_key"]), intro


def _category_names(data: dict) -> Iterator[tuple[tuple, str]]:
    for row in data["categories"]:
        yield (row["cat_type"], row["slug"]), row["name"]


@cache
def _versions(read: Callable) -> dict[str, dict[str, str]]:
    """From each text that ``read`` finds, in any language, to all its versions by language."""
    from apps.core.demo import data_en, data_it  # they import this module

    texts = defaultdict(dict)
    for language, data in (("en", data_en.DATA), ("it", data_it.DATA)):
        for key, text in read(data):
            texts[key][language] = text
    return {text: versions for versions in texts.values() for text in versions.values()}


def in_current_language(text: str) -> str:
    """
    The version of ``text`` for the page that shows it.

    All the languages of a site share a photo, a category or the hours of the club, so on
    the site each has one text only. In English when the data has no version for the page,
    and unchanged if somebody wrote it. The names of the categories are common words, which
    a club can choose too: they change only on a demo site.
    """
    versions = _versions(_shared_texts).get(text)
    if not versions and settings.DEMO_SITE:
        versions = _versions(_category_names).get(text)
    return versions.get(get_language(), versions["en"]) if versions else text


def credits_body(images: list[dict], words: dict[str, str]) -> list[dict]:
    """
    The page with the credits, in the language of ``images`` and ``words``: the authors,
    then all the photos. ``{photo:key}`` stands for the id of an image: only the loader knows it.
    """
    gallery = [
        {"image": f"{{photo:{row['key']}}}", "caption": row["description"]} for row in images
    ]
    return [
        {"type": "rich_text", "value": _authors(images, words)},
        {
            "type": "gallery",
            "value": {"title": "", "images": gallery, "columns": "4", "lightbox": True},
        },
    ]


def _authors(images, words):
    photos = read_credits()
    asked, free, drawings = [], [], []
    for row in images:
        photo = photos[row["key"]]
        description, author = escape(row["description"]), escape(photo["author"])
        licence = _link(photo["licence_url"], words.get(photo["licence"], photo["licence"]))
        if not photo["source"]:
            drawings.append(licence)
        elif photo["licence"].startswith("CC BY"):
            changes = [words["changes"]]
            for change in photo["changes"].split("; "):
                if change.endswith(" blurred"):
                    changes.append(words.get(change, change))
            source = _link(photo["source"], urlsplit(photo["source"]).hostname)
            asked.append(
                f"<h3>{escape(photo['title'])}</h3>"
                f"<p>{description}</p>"
                f"<ul><li>{words['author']}: {author}</li>"
                f"<li>{words['licence']}: {licence}</li>"
                f"<li>{words['source']}: {source}</li>"
                f"<li>{', '.join(changes)}</li></ul>"
            )
        else:
            title = _link(photo["source"], photo["title"])
            free.append(f"<li>{description}: {title}, {words['by']} {author} ({licence})</li>")
    return (
        f"<h2>{words['asked']}</h2>{''.join(asked)}"
        f"<h2>{words['free']}</h2><ul>{''.join(free)}</ul>"
        f"<h2>{words['drawings']}</h2>"
        f"<p>{words['drawings_text'].format(licence=drawings[0])}</p>"
    )


def _link(url, text):
    return f'<a href="{escape(url)}">{escape(text)}</a>'
