"""
The photos of the demo and their credits.

``photos/credits.csv`` says who made each photo and under which licence. The page of the
demo with the credits is written from it, so an author is named in one place only.
"""

import csv
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

FOLDER = Path(__file__).parent / "photos"


def photo_path(key: str) -> Path:
    return FOLDER / f"{key}.jpg"


def read_credits() -> dict[str, dict[str, str]]:
    """The lines of credits.csv, by the key of the photo."""
    with open(FOLDER / "credits.csv", encoding="utf-8", newline="") as file:
        return {Path(row["file"]).stem: row for row in csv.DictReader(file)}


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
