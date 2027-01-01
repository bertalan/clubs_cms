"""
The data that this site collects, for the privacy page.

The list follows the functions that are on, and every number comes from the setting or from
the job that deletes: nothing is written twice. A function that is off is still in the list
while the site holds data of it.

``tables`` names what an entry speaks about. A test compares them with the tables in the
file that a member downloads, see apps/members/export.py: a new one needs a text here too.

These are facts about the program. What the club does with the data, and why, is the text
that the club writes on the page.
"""

from dataclasses import dataclass

from django.apps import apps
from django.conf import settings
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from apps.core.backups.models import BackupSettings
from apps.events.retention import PEOPLE_MONTHS
from apps.members.retention import NOTICE_DAYS
from apps.notifications.tasks import DEVICE_DAYS
from apps.notifications.tasks import KEEP_DAYS as NOTIFICATION_DAYS
from apps.website import captcha
from apps.website.functions import FEDERATION, MUTUAL_AID, NEWSLETTER
from apps.website.models import PaymentSettings, SiteSettings
from apps.website.models.newsletter import KEEP_DAYS as UNCONFIRMED_DAYS
from apps.website.models.newsletter import LEFT_MONTHS
from apps.website.models.uploads import POSITION_CONFIRM_DAYS
from apps.website.services_contact import KEEP_DAYS as MESSAGE_DAYS
from apps.website.services_verification import KEEP_DAYS as CHECK_DAYS


@dataclass(frozen=True)
class Entry:
    title: str
    #: Which data, and who else gets them.
    what: str
    #: How long they stay.
    kept: str
    tables: tuple = ()
    is_on: bool = True
    #: While the function is off, the entry stays if one of these has rows: tables or queries.
    rows_in: tuple = ()

    @property
    def is_left_over(self):
        return not self.is_on and any(_has_rows(rows) for rows in self.rows_in)


def _has_rows(rows):
    if isinstance(rows, str):
        rows = apps.get_model(rows)._base_manager
    return rows.exists()


def _is_online(label):
    """Whether the site has a page of this type that visitors can open."""
    return apps.get_model(label).objects.live().exists()


def collected_data(request):
    """The entries of the page, in the active language."""
    return [entry for entry in all_entries(request) if entry.is_on or entry.is_left_over]


def all_entries(request):
    club = SiteSettings.for_request(request)
    return [
        _account(club),
        _membership(),
        _second_step(),
        _events(),
        _payments(PaymentSettings.for_request(request)),
        _sent_in(),
        _roadside_help(club),
        _partner_clubs(club),
        _card_checks(),
        _newsletter(club),
        _notifications(),
        _contact_form(request),
        _cookies(),
        _other_services(club),
        _logs(),
        _backups(BackupSettings.load()),
    ]


def _account(club):
    months = club.former_member_months
    return Entry(
        title=_("Your account"),
        what=_(
            "Your name, username and email address, and what you add in your profile: phone, "
            "address, photo, a few words about you, what you want to receive. The day of your last "
            "login. The site does not keep the password itself, only a code to check it."
        ),
        kept=ngettext(
            "Until the club deletes the account because you asked for it. Otherwise %(months)s "
            "month after the end of the membership or, if you never became a member, after your "
            "last login. An email tells you %(days)s days before.",
            "Until the club deletes the account because you asked for it. Otherwise %(months)s "
            "months after the end of the membership or, if you never became a member, after your "
            "last login. An email tells you %(days)s days before.",
            months,
        )
        % {"months": months, "days": NOTICE_DAYS},
        tables=(
            "members.ClubUser",
            "members.DeletionRequest",
            "account.EmailAddress",
            "socialaccount.SocialAccount",
            "wagtailusers.UserProfile",
            "core.Activity",
        ),
    )


def _membership():
    return Entry(
        title=_("Membership and card"),
        what=_("Your requests, the answers of the club, the number of your card and its dates."),
        kept=_(
            "As long as the account. After that the approved requests stay in the accounts of "
            "the club, without your name."
        ),
        tables=("members.MembershipRequest",),
    )


def _second_step():
    return Entry(
        title=_("Two-step verification"),
        what=_(
            "If you turn it on: the key that your app shares with the site, or your passkeys. "
            "Fingerprint and face stay on your device."
        ),
        kept=_("Until you turn it off, or as long as the account."),
        tables=("mfa.Authenticator",),
    )


def _events():
    return Entry(
        title=_("Events"),
        what=_(
            "Your registrations, with your notes and who comes with you: the names and, for a "
            "passenger, the contacts and whom to call in an emergency. Without an account also "
            "your name and email address. The events that you save in your list."
        ),
        kept=_(
            "The notes until the event is over. The people who came with you, and the "
            "registrations without an account, %(months)s months after the event. Your "
            "registrations as long as the account."
        )
        % {"months": PEOPLE_MONTHS},
        tables=("events.EventRegistration", "events.EventFavorite", "events.CheckoutFailure"),
        is_on=_is_online("website.EventDetailPage"),
        rows_in=("events.EventRegistration",),
    )


def _payments(payments):
    services = [
        name
        for name, is_on in (("Stripe", payments.stripe_enabled), ("PayPal", payments.paypal_enabled))
        if is_on
    ]
    what = [_("The amount, the day and the number of each payment.")]
    if services:
        what.append(
            _("You pay on the page of %(services)s: the data of your card never reach this site.")
            % {"services": " / ".join(services)}
        )
    registrations = apps.get_model("events.EventRegistration").objects
    return Entry(
        title=_("Payments"),
        what=" ".join(what),
        kept="{} {}".format(
            _(
                "They stay, because the club needs them for its accounts. Your name goes when the "
                "account is deleted or, without an account, %(months)s months after the event."
            )
            % {"months": PEOPLE_MONTHS},
            _("The number of your membership card stays with each payment."),
        ),
        tables=("events.LatePayment", "events.MoneyMovement"),
        is_on=bool(services) or payments.bank_transfer_enabled,
        rows_in=(
            "events.LatePayment",
            "events.MoneyMovement",
            registrations.exclude(payment_provider=""),
        ),
    )


def _sent_in():
    return Entry(
        title=_("Photos, articles and comments"),
        what=_(
            "What you send, with the title and the day. A photo can hold the place where it was "
            "taken: the site takes it out of the file, and keeps it only if you want. Nobody but "
            "you and the staff sees that place."
        ),
        kept=_(
            "What the club publishes stays on the site, without your name once the account is "
            "deleted. The rest as long as the account. The place of a photo that you have not "
            "confirmed, %(days)s days."
        )
        % {"days": POSITION_CONFIRM_DAYS},
        tables=(
            "website.PhotoUpload",
            "website.NewsPage",
            "core.Contribution",
            "core.ContributionPage",
            "core.Comment",
            "core.Reaction",
            "wagtailcore.Page",
            "wagtailimages.Image",
            "wagtaildocs.Document",
        ),
        is_on=_is_online("website.GalleryPage") or _is_online("core.ContributionsPage"),
        rows_in=("website.PhotoUpload", "core.ContributionPage"),
    )


def _roadside_help(club):
    return Entry(
        title=_("Roadside help"),
        what=_(
            "If you offer help: your area, how far you go, your notes, and the contacts that "
            "you choose to show to the members. If you ask for help: your name, your contacts, "
            "where you are and what happened. The members who can come receive them by email."
        ),
        kept=_(
            "What you offer, until you change it or as long as the account. The requests, "
            "%(days)s days."
        )
        % {"days": MESSAGE_DAYS},
        tables=("mutual_aid.AidRequest", "mutual_aid.AidPrivacySettings"),
        is_on=getattr(club, MUTUAL_AID),
        rows_in=("mutual_aid.AidRequest", "mutual_aid.AidPrivacySettings"),
    )


def _partner_clubs(club):
    return Entry(
        title=_("Partner clubs"),
        what=_(
            "Your interest in the events of the partner clubs and your comments on them. They "
            "stay on this site: the partner clubs receive only how many people are interested, "
            "from 3 up, and can show that number on the page of the event. They never learn "
            "who."
        ),
        kept=_("As long as the account."),
        tables=("federation.ExternalEventInterest", "federation.ExternalEventComment"),
        is_on=getattr(club, FEDERATION),
        rows_in=("federation.ExternalEventInterest", "federation.ExternalEventComment"),
    )


def _card_checks():
    partners = apps.get_model("website.PartnerPage").objects.live().exclude(partner_owner=None)
    return Entry(
        title=_("Checks of the card"),
        what=_(
            "A partner of the club can check a card before a discount. The partner writes the "
            "number and something that the member says, and reads the name that the member "
            "chose and the expiry date. The site notes the number, the day, the answer and the "
            "IP address of the partner."
        ),
        kept=_("%(days)s days.") % {"days": CHECK_DAYS},
        tables=("website.VerificationLog", "website.PartnerPage"),
        is_on=partners.exists(),
        rows_in=("website.VerificationLog",),
    )


def _newsletter(club):
    return Entry(
        title=_("Newsletter"),
        what=_(
            "Your email address, the topics that you choose, the day and the IP address of the "
            "request, and which newsletters the site sent you."
        ),
        kept=_(
            "%(days)s days, if you do not confirm the address. If you unsubscribe, the address "
            "receives nothing and the site deletes it after %(months)s months. To have it "
            "deleted sooner, write to the club."
        )
        % {"days": UNCONFIRMED_DAYS, "months": LEFT_MONTHS},
        tables=("website.NewsletterSubscription", "website.NewsletterDelivery"),
        is_on=getattr(club, NEWSLETTER),
        rows_in=("website.NewsletterSubscription",),
    )


def _notifications():
    has_push = not settings.DEMO_SITE and bool(settings.WEBPUSH_SETTINGS.get("VAPID_PUBLIC_KEY"))
    what = [_("The messages that the site sends you, by email and in your notifications.")]
    kept = [_("The messages, %(days)s days.") % {"days": NOTIFICATION_DAYS}]
    if has_push or _has_rows("notifications.PushSubscription"):
        what.append(
            _(
                "If you turn them on for a device: the address that its browser gives for the "
                "notifications, and the type of browser. The company that makes the browser "
                "delivers them."
            )
        )
        kept.append(
            _("A device, until you turn it off or for %(days)s days after your last login.")
            % {"days": DEVICE_DAYS}
        )
    return Entry(
        title=_("Notifications"),
        what=" ".join(what),
        kept=" ".join(kept),
        tables=(
            "notifications.NotificationQueue",
            "notifications.PushSubscription",
            "notifications.UnsubscribeToken",
        ),
    )


def _contact_form(request):
    club = SiteSettings.for_request(request)
    return Entry(
        title=_("Contact form"),
        what=_("Your name, your email address and your message. The club also receives them by email."),
        kept=_("%(days)s days on the site. How long the email stays, the club decides.")
        % {"days": MESSAGE_DAYS},
        tables=("website.ContactMessage",),
        # Without the address of the club the page has no form.
        is_on=bool(club.inbox) and _is_online("website.ContactPage"),
        rows_in=("website.ContactMessage",),
    )


def _cookies():
    days = max(1, settings.SESSION_COOKIE_AGE // (24 * 60 * 60))
    return Entry(
        title=_("Cookies"),
        # The same words as on the page of a demo site.
        what=_(
            "The site sets cookies for your login, for the safety of the forms and for the "
            "language. Your browser also remembers the theme that you choose."
        ),
        kept=ngettext(
            "The login ends when you log out, or after %(days)s day.",
            "The login ends when you log out, or after %(days)s days.",
            days,
        )
        % {"days": days},
    )


def _other_services(club):
    what = [
        _(
            "Maps, videos and some images come from the servers of others, which see your IP "
            "address. They load only when you ask for them."
        )
    ]
    if getattr(club, MUTUAL_AID):
        # The same words as next to the search.
        what.append(
            _(
                "Addresses come from OpenStreetMap. The site sends it the words that you search "
                "or your position, not who you are."
            )
        )
    if provider := captcha.PROVIDERS.get(club.captcha_provider):
        what.append(
            _(
                "Against unwanted messages the contact form and the subscription to the "
                "newsletter use %(service)s, which sees your IP address when you open one of "
                "these two pages."
            )
            % {"service": provider.name}
        )
    return Entry(
        title=_("Services of others"),
        what=" ".join(what),
        kept=_("Each of these companies decides for itself."),
    )


def _logs():
    return Entry(
        title=_("Logs"),
        what=_(
            "The server that hosts the site can write down the IP address, the time and the page "
            "of each visit, to find faults and attacks. The site counts the wrong passwords and "
            "the forms that come from one address, to stop anyone who sends too many. It also "
            "notes what the staff change."
        ),
        kept=_("The counts disappear by themselves. For the rest, ask the club."),
    )


def _backups(backups):
    what = [_("Copies of the whole site, to repair it after a fault. They hold all the data of this page.")]
    if backups.destination != backups._meta.get_field("destination").default:
        what.append(_("They are encrypted and stay with a storage service outside the server."))
    return Entry(
        title=_("Backups"),
        what=" ".join(what),
        kept=_("The last %(count)s copies. The older ones are deleted.") % {"count": backups.keep},
        is_on=backups.frequency != backups.Frequency.OFF,
        rows_in=("core.BackupRun",),
    )
