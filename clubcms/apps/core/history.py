"""The entries of Reports, Site history, that are not about one row."""

from wagtail.log_actions import log
from wagtail.models import Site


def log_about_the_site(action, user=None, **options):
    """
    An entry goes away with its object. What somebody did with the data of the members is
    about no account, neither theirs nor the deleted one: so the object is the site.
    """
    # Deleting the home page deletes the site too, but the notes stay.
    site = Site.objects.order_by("-is_default_site").first() or Site(pk=0, hostname="-")
    log(site, action, user=user, **options)
