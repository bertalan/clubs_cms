"""
The address search: the site asks Nominatim, the service of OpenStreetMap.

The browser never contacts the service, which learns neither the IP address nor the name
of who searches. Its rules ask for at most one request per second from the whole site, a
User-Agent that says who asks, answers kept for the next time, and no search while somebody
types: https://operations.osmfoundation.org/policies/nominatim/
"""

import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

import httpx
from django.conf import settings
from django.core.cache import cache
from django.utils.crypto import salted_hmac

from apps.core.locks import ADDRESS_TURN, if_free

logger = logging.getLogger(__name__)
# At the level INFO httpx writes every address that it opens: here it holds the search.
logging.getLogger("httpx").setLevel(logging.WARNING)

SERVICE = "https://nominatim.openstreetmap.org"
MOST_PLACES = 5
# They can have the name of their main town: the province of Lecco, the county of Durham.
AREAS = ("county", "province", "state_district", "region", "state")
MAX_BYTES = 200_000
KEEP_SECONDS = 24 * 60 * 60

# Seconds for the whole request: somebody waits, and so does a process of the site.
# httpx counts only the time of each step, so the request runs in a thread of its own.
TOTAL_SECONDS = 4
_threads = ThreadPoolExecutor(max_workers=2, thread_name_prefix="addresses")

# A little more than the second of the rule: each request leaves from its own process.
SECONDS_APART = 1.2
LAST = "address-last"
# After an error nobody waits for the service for a while.
PAUSE = "address-pause"
PAUSE_SECONDS = 30


class NoAnswer(Exception):
    """The service did not answer, or somebody else is searching at this moment."""


def find(text, language):
    """The places for a text: dictionaries with label, city, lat and lng."""
    asked = {"q": text, "limit": MOST_PLACES, "accept-language": language}
    words = json.dumps(asked, ensure_ascii=False).casefold()
    # Not a plain hash: who reads the table would find the text again by trying addresses
    key = f"address:{salted_hmac(__name__, words, algorithm='sha256').hexdigest()}"
    places = cache.get(key)
    if places is None:
        places = _ask("search", asked)
        cache.set(key, places, KEEP_SECONDS)
    return places


def place_at(lat, lng, language):
    """
    The place at a position, as a list. About 100 metres are enough to name the town.

    It is not in the cache, which would say where the members of the club are.
    """
    asked = {"lat": round(lat, 3), "lon": round(lng, 3), "zoom": 12, "accept-language": language}
    return _ask("reverse", asked)


def _ask(path, asked):
    if cache.get(PAUSE):
        raise NoAnswer
    # The site has few processes, and each one serves one person at a time. Only one of them
    # waits for the service, at most SECONDS_APART + TOTAL_SECONDS: the others say at once
    # to try again. PostgreSQL gives the lock back also when that process dies.
    with if_free(ADDRESS_TURN) as mine:
        if not mine:
            raise NoAnswer
        _keep_apart()
        return _answer_of(path, asked)


def _keep_apart():
    wait = cache.get(LAST, 0) + SECONDS_APART - time.time()
    if wait > 0:
        time.sleep(min(wait, SECONDS_APART))
    cache.set(LAST, time.time(), 60)


def _answer_of(path, asked):
    answer = _threads.submit(_download, path, asked)
    try:
        return _read(answer.result(timeout=TOTAL_SECONDS))
    except (httpx.HTTPError, TimeoutError, ValueError, KeyError, TypeError, AttributeError) as error:
        answer.cancel()  # if it is still waiting for a thread
        cache.set(PAUSE, True, PAUSE_SECONDS)
        # Not the text of the error, nor the traceback: they repeat the search.
        status = getattr(getattr(error, "response", None), "status_code", "")
        logger.warning("Nominatim gave no valid answer: %s %s", type(error).__name__, status)
        raise NoAnswer from None


def _download(path, asked):
    # The address of the site can have letters that a header cannot
    site = quote(settings.WAGTAILADMIN_BASE_URL, safe=":/")
    headers = {"User-Agent": f"ClubCMS ({site})"}
    with (
        httpx.Client(timeout=TOTAL_SECONDS, headers=headers) as client,
        client.stream(
            "GET", f"{SERVICE}/{path}", params={**asked, "format": "jsonv2", "addressdetails": 1}
        ) as response,
    ):
        if response.status_code == 400:
            return []  # a text without words, like ",,,"
        response.raise_for_status()
        body = b""
        for part in response.iter_bytes():
            body += part
            if len(body) > MAX_BYTES:
                raise ValueError("too long")
    return json.loads(body)


def _read(answer):
    """Only what the pages use. An answer that is not as expected raises an error."""
    if isinstance(answer, dict):
        answer = [] if "error" in answer else [answer]
    places = [_place(item) for item in answer[:MOST_PLACES]]
    towns = {place["city"] for place in places if place["city"]}
    others, areas = [], []
    for item, place in zip(answer, places):
        name = item.get("name")
        if not place["city"] and item.get("addresstype") in AREAS and name in towns:
            # Whoever writes only the name means the town, which the service puts after.
            areas.append(place | {"city": name})
        else:
            others.append(place)
    return others + areas


def _place(item):
    lat, lng = float(item["lat"]), float(item["lon"])
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        raise ValueError("not a position")
    address = item.get("address") or {}
    names = (address.get(kind) for kind in ("city", "town", "village", "municipality"))
    return {
        "label": str(item["display_name"])[:250],
        "city": str(next(filter(None, names), ""))[:100],
        "lat": lat,
        "lng": lng,
    }
