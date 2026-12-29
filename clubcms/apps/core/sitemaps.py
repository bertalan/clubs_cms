"""
Multilingual sitemap.

Wagtail lists the live, public pages of every locale, with hreflang alternates
between translations. This adds x-default: the page in the main language, for
the visitors whose language has no translation.
"""

from django.conf import settings
from wagtail.contrib.sitemaps import Sitemap


class MultilingualSitemap(Sitemap):
    def _urls(self, page, protocol, domain):
        urls = super()._urls(page, protocol, domain)
        main_language = settings.LANGUAGE_CODE.split("-")[0]
        for url in urls:
            for alternate in url.get("alternates") or []:
                if alternate["lang_code"] == main_language:
                    x_default = {**alternate, "lang_code": "x-default"}
                    url["alternates"] = [*url["alternates"], x_default]
                    break
        return urls
