"""
What the site holds about one person, in a file for that person.

``SHOWN`` says what goes in the file, ``LEFT_OUT`` names the relations to the account that
give nothing, and why. A test compares both with the models: a new relation, and a new field
of a table that is in the file, need a decision here.

The file never says who the other people are: see ``left_out`` in each entry.
"""

import json
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePosixPath

from django.apps import apps
from django.core.serializers.json import DjangoJSONEncoder
from django.db.models import FileField, Q
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.functional import Promise
from django.utils.text import capfirst
from django.utils.translation import get_language
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from apps.members.email_addresses import confirmed_addresses, sent_from


@dataclass(frozen=True)
class Kind:
    """One table with rows about the person, and what the person gets of each row."""

    model: str
    fields: str
    #: The field that points at the account.
    link: str = ""
    #: The field with the address of a person without an account. It counts only for who
    #: has confirmed that address: otherwise it can belong to somebody else.
    email: str = ""
    #: The field that repeats a value of the account, with the same name.
    same: str = ""
    #: What does not go in the file: other people, notes of the staff, keys and tokens.
    left_out: str = ""
    title: str | Promise = ""
    #: The attribute with a file of the person.
    file: str = ""

    @property
    def names(self):
        return self.fields.split()

    def rows(self, user, addresses):
        model = apps.get_model(self.model)
        own = Q()
        if self.link:
            own |= Q(**{self.link: user.pk})
        if self.same and (value := getattr(user, self.same)):
            own |= Q(**{f"{self.same}__iexact": value})
        if self.email and addresses:
            without_account = Q(**{self.link: None}) if self.link else Q()
            own |= sent_from(self.email, addresses) & without_account
        if not own:
            return model._base_manager.none()
        related = [
            field.name
            for field in model._meta.fields
            if field.name in self.names and field.is_relation
        ]
        found = model._base_manager.filter(own).order_by("pk")
        # Without a name it would follow every relation.
        return found.select_related(*related) if related else found


SHOWN = (
    Kind(
        "members.ClubUser",
        link="pk",
        title=gettext_lazy("Your account"),
        fields=(
            "username first_name last_name display_name email phone mobile "
            "address city province postal_code country bio adult_declared_on "
            "date_joined last_login is_active is_staff is_superuser groups "
            "card_number card_status card_status_changed membership_date membership_expiry "
            "products delete_on delete_email_sent_on "
            "show_in_directory public_profile show_real_name_to_members "
            "aid_available aid_radius_km aid_location_city aid_coordinates aid_notes "
            "aid_open_since aid_question_sent_on "
            "email_notifications push_notifications news_updates event_updates "
            "event_reminders membership_alerts partner_updates aid_requests partner_events "
            "partner_event_comments digest_frequency email_language"
        ),
        left_out=(
            "password profile_code calendar_version aid_question_due user_permissions "
            # Only staff read it.
            "card_status_reason "
            # It is in the file as a photo.
            "photo"
        ),
        file="photo",
    ),
    Kind("account.EmailAddress", link="user", fields="email verified primary"),
    Kind(
        "socialaccount.SocialAccount",
        link="user",
        fields="provider uid date_joined last_login extra_data",
    ),
    Kind(
        "mfa.Authenticator",
        link="user",
        title=gettext_lazy("Two-step verification"),
        fields="type created_at last_used_at",
        left_out="data",
    ),
    Kind(
        "members.MembershipRequest",
        link="user",
        fields="product status notes admin_notes created_at updated_at processed_at",
        left_out="processed_by",
    ),
    Kind("members.DeletionRequest", link="user", fields="asked_at"),
    Kind(
        "events.EventRegistration",
        link="user",
        email="email",
        fields=(
            "event status registered_at first_name last_name email language notes guests "
            "guest_names has_passenger passenger_is_member passenger_first_name passenger_last_name "
            "passenger_email passenger_phone passenger_emergency_contact payment_status "
            "payment_provider payment_amount paid_amount payment_reference payment_id "
            "payment_expires_at told_expires_at closed_by_site_at paid_on refunded_on "
            "conditions conditions_accepted_at"
        ),
        left_out="payment_session_id passenger_member told_with",
    ),
    Kind(
        "events.EventRegistration",
        link="passenger_member",
        email="passenger_email",
        title=gettext_lazy("Event registrations where you are the passenger"),
        fields=(
            "event status passenger_first_name passenger_last_name passenger_email "
            "passenger_phone"
        ),
        left_out=(
            "user registered_at first_name last_name email language notes guests "
            "guest_names has_passenger passenger_is_member passenger_emergency_contact payment_status "
            "payment_provider payment_amount paid_amount payment_reference payment_id "
            "payment_session_id payment_expires_at told_expires_at told_with "
            "closed_by_site_at paid_on refunded_on conditions conditions_accepted_at"
        ),
    ),
    Kind(
        "events.LatePayment",
        link="registration__user",
        fields=(
            "event_title provider amount payment_id reason received_at paid_on decision "
            "decided_at is_test"
        ),
        left_out="registration session_id site",
    ),
    Kind(
        "events.MoneyMovement",
        link="registration__user",
        fields=(
            "kind amount moved_at day_is_known is_about_a_refund event_title event_day provider "
            "payment_id transfer_reference is_test site_name person member_number written_at"
        ),
        left_out="registration session_id site",
    ),
    Kind(
        "events.CheckoutFailure",
        link="registration__user",
        fields="registration provider failed_at",
        left_out="site is_solved",
    ),
    Kind("events.EventFavorite", link="user", fields="event added_at"),
    Kind(
        "federation.ExternalEventInterest",
        link="user",
        fields="external_event interest_level created_at updated_at",
    ),
    Kind(
        "federation.ExternalEventComment",
        link="user",
        fields="external_event content is_deleted created_at updated_at",
    ),
    Kind(
        "mutual_aid.AidPrivacySettings",
        link="user",
        fields=(
            "show_phone_on_aid show_mobile_on_aid show_whatsapp_on_aid show_email_on_aid "
            "show_exact_location show_photo_on_aid show_bio_on_aid show_hours_on_aid"
        ),
    ),
    Kind(
        "mutual_aid.AidRequest",
        link="requester_user",
        email="requester_email",
        title=gettext_lazy("Requests for help that you sent"),
        fields=(
            "area requester_name requester_phone requester_email issue_type description "
            "location urgency status created_at updated_at"
        ),
        left_out="helper emails",
    ),
    Kind(
        "mutual_aid.AidRequest",
        link="helper",
        title=gettext_lazy("Requests for help that you received"),
        fields="issue_type urgency status created_at updated_at",
        left_out=(
            "area requester_user requester_name requester_phone requester_email description "
            "location emails"
        ),
    ),
    Kind(
        "website.PhotoUpload",
        link="uploaded_by",
        fields=(
            "title event page tags latitude longitude position_confirm_by is_approved "
            "approved_at rejection_reason uploaded_at"
        ),
        left_out="approved_by file preview image",
        file="source_file",
    ),
    Kind(
        "core.Contribution",
        link="user",
        fields="contribution_type title body status created_at updated_at",
        left_out="moderated_by moderation_note",
    ),
    Kind(
        "core.ContributionPage",
        link="author",
        fields="title full_url first_published_at",
    ),
    Kind(
        "core.Comment",
        link="user",
        fields="content_object content moderation_status created_at updated_at",
        left_out="content_type object_id parent moderated_by",
    ),
    Kind(
        "core.Reaction",
        link="user",
        fields="content_object reaction_type created_at",
        left_out="content_type object_id",
    ),
    Kind(
        "core.Activity",
        link="user",
        fields="action target_title target_url created_at",
        left_out="target_content_type target_id",
    ),
    Kind(
        "website.NewsPage",
        link="author",
        title=gettext_lazy("Articles with your name"),
        fields="title full_url first_published_at",
    ),
    Kind(
        "wagtailcore.Page",
        link="owner",
        title=gettext_lazy("Pages that you made"),
        fields="title full_url first_published_at",
    ),
    Kind(
        "website.PartnerPage",
        link="partner_owner",
        title=gettext_lazy("Partner pages that you manage"),
        fields="title full_url owner_email",
    ),
    Kind(
        "website.VerificationLog",
        link="partner",
        title=gettext_lazy("Card checks that you made"),
        fields="verification_type result ip_address created_at",
        left_out="card_number",
    ),
    Kind(
        "website.VerificationLog",
        same="card_number",
        title=gettext_lazy("Checks of your card by partners"),
        fields="card_number verification_type result created_at",
        left_out="partner ip_address",
    ),
    Kind(
        "website.NewsletterSubscription",
        email="email",
        fields=(
            "email is_active categories subscribed_at confirmed_at confirm_by "
            "unsubscribed_at ip_address"
        ),
    ),
    Kind(
        "website.NewsletterDelivery",
        email="subscription__email",
        title=gettext_lazy("Newsletters that the site sent you"),
        fields="newsletter status",
        left_out="subscription",
    ),
    Kind(
        "website.ContactMessage",
        email="email",
        fields="name email subject message created_at",
        left_out="email_sent",
    ),
    Kind(
        "notifications.NotificationQueue",
        link="recipient",
        fields="notification_type channel status created_at scheduled_for sent_at",
        # The text went to the person, and it can name other people.
        left_out=(
            "title body url content_type object_id claimed_at attempts error_message"
        ),
    ),
    Kind(
        "notifications.UnsubscribeToken",
        link="user",
        title=gettext_lazy("Links to unsubscribe in your emails"),
        fields="notification_type created_at unsubscribed_at",
        left_out="token",
    ),
    Kind(
        "notifications.PushSubscription",
        link="user",
        title=gettext_lazy("Devices with push notifications"),
        fields="user_agent is_active created_at last_used",
        left_out="endpoint p256dh_key auth_key",
    ),
    Kind(
        "wagtailusers.UserProfile",
        link="user",
        title=gettext_lazy("Your settings in the admin area"),
        fields=(
            "preferred_language current_time_zone theme contrast density keyboard_shortcuts "
            "submitted_notifications approved_notifications rejected_notifications "
            "updated_comments_notifications"
        ),
        left_out="avatar dismissibles",
        file="avatar",
    ),
    Kind(
        "wagtailimages.Image",
        link="uploaded_by_user",
        title=gettext_lazy("Images that you uploaded"),
        fields="title created_at",
        left_out=(
            "collection file description width height focal_point_x focal_point_y "
            "focal_point_width focal_point_height file_size file_hash tags"
        ),
    ),
    Kind(
        "wagtaildocs.Document",
        link="uploaded_by_user",
        title=gettext_lazy("Documents that you uploaded"),
        fields="title created_at",
        left_out="collection file file_size file_hash tags",
    ),
)

#: "table.field" of the relations to the account that are not in the file.
LEFT_OUT = {
    # What the person decided or did as staff. Those rows are about other people, or about
    # the pages and the settings of the club.
    "admin.LogEntry.user",
    "core.BackupRun.user",
    "core.Comment.moderated_by",
    "core.Contribution.moderated_by",
    "core.ContributionPage.moderated_by",
    "federation.FederatedClub.created_by",
    "members.MembershipRequest.processed_by",
    "wagtail_localize.SegmentOverride.last_translated_by",
    "wagtail_localize.StringTranslation.last_translated_by",
    "wagtailcore.Comment.resolved_by",
    "wagtailcore.Comment.user",
    "wagtailcore.CommentReply.user",
    "wagtailcore.ModelLogEntry.user",
    "wagtailcore.Page.locked_by",
    "wagtailcore.PageLogEntry.user",
    "wagtailcore.PageSubscription.user",
    "wagtailcore.Revision.user",
    "wagtailcore.TaskState.finished_by",
    "wagtailcore.WorkflowState.requested_by",
    "website.PhotoUpload.approved_by",
    "website.SentNewsletter.sent_by",
    # The pages of the admin that are open now, and what is not saved there yet.
    "wagtailadmin.EditingSession.user",
    "wagtailadmin.FormState.user",
    "wagtailcore.UploadedFile.uploaded_by_user",
    # A key.
    "wagtailcore.APIToken.user",
}

#: The labels of what is not a field.
EXTRA_LABELS = {
    "content_object": gettext_lazy("About"),
    "full_url": gettext_lazy("Address"),
}


def collect(user):
    """
    Return the sections of the file, without the empty ones, and the files of the person.

    Each section has a ``title`` and ``rows``, and each row a list of cells: the ``name``
    and the ``value`` are for a program, the ``label`` and the ``text`` for a person.
    """
    addresses = confirmed_addresses(user)
    sections, files = [], {}
    for kind in SHOWN:
        rows = []
        for item in kind.rows(user, addresses):
            cells = [_cell(item, name) for name in kind.names]
            content = getattr(item, kind.file) if kind.file else None
            # The portrait is an image, which has the file inside.
            content = getattr(content, "file", None) if kind.file == "photo" else content
            if content:
                path = f"files/{len(files) + 1}-{PurePosixPath(content.name).name}"
                files[path] = content
                cells.append({"name": "file", "label": _("File"), "value": path, "text": path})
            rows.append(cells)
        if rows:
            title = kind.title or capfirst(apps.get_model(kind.model)._meta.verbose_name_plural)
            sections.append({"table": kind.model, "title": str(title), "rows": rows})
    return sections, files


def _cell(item, name):
    if name in EXTRA_LABELS:
        value = getattr(item, name)
        if name == "content_object":
            # Only a title: the text of other rows can be the name of who wrote them.
            value = getattr(value, "title", None)
        return {
            "name": name,
            "label": str(EXTRA_LABELS[name]),
            "value": value,
            "text": value or "",
        }
    field = item._meta.get_field(name)
    value = getattr(item, name)
    if field.many_to_many:
        value = [str(one) for one in value.all()]
        text = ", ".join(value)
    elif field.is_relation:
        value = text = str(value) if value else ""
    elif isinstance(value, bool):
        text = _("Yes") if value else _("No")
    elif field.choices:
        text = str(getattr(item, f"get_{name}_display")() or "")
    elif isinstance(value, datetime):
        text = date_format(timezone.localtime(value), "DATETIME_FORMAT")
    elif hasattr(value, "isoformat"):
        text = date_format(value, "DATE_FORMAT")
    else:
        text = "" if value is None else str(value)
    return {"name": name, "label": capfirst(field.verbose_name), "value": value, "text": text}


def write_zip(user, site_name):
    """Return the open file, in the active language. It is deleted when it closes."""
    now = timezone.now()
    sections, files = collect(user)
    missing = []
    # On disk: a member can have hundreds of photos.
    target = tempfile.TemporaryFile()
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, content in files.items():
            try:
                with content.open("rb") as source:
                    # Photos do not get smaller.
                    archive.writestr(path, source.read(), zipfile.ZIP_STORED)
            except FileNotFoundError:
                missing.append(path)
        archive.writestr(
            "data.html",
            render_to_string(
                "members/export/data.html",
                {
                    "site_name": site_name,
                    "made_at": now,
                    "sections": sections,
                    "missing": missing,
                    "language": get_language(),
                },
            ),
        )
        data = {
            "site": site_name,
            "made_at": now,
            "missing_files": missing,
            "data": [
                {
                    "table": section["table"],
                    "title": section["title"],
                    "rows": [
                        {cell["name"]: cell["value"] for cell in row}
                        for row in section["rows"]
                    ],
                }
                for section in sections
            ],
        }
        archive.writestr(
            "data.json",
            json.dumps(data, cls=DjangoJSONEncoder, ensure_ascii=False, indent=2),
        )
    target.seek(0)
    return target
