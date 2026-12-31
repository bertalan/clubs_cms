"""
Which pages a visitor may see in a list.

Wagtail enforces the privacy settings of a page only when it serves the page:
every query that shows titles, dates or links must filter by itself.
"""

from wagtail.models import PageViewRestriction

from apps.website.functions import switched_off_pages


def visible_pages(queryset, request=None):
    """
    Return the published pages of *queryset* that *request* could open.

    A restriction also covers everything below its page. Without a request only
    public pages are returned. The page of a function that is switched off is never
    there.
    """
    queryset = queryset.live()
    off = switched_off_pages(request)
    if off:
        queryset = queryset.not_exact_type(*off)
    if request is None:
        return queryset.public()
    for restriction in PageViewRestriction.objects.select_related("page"):
        if not restriction.accept_request(request):
            queryset = queryset.not_descendant_of(restriction.page, inclusive=True)
    return queryset
