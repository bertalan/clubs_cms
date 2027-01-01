"""
Email-safe StreamField blocks for newsletter composition.

These blocks produce content that can be rendered as inline-styled HTML
for email clients. Intentionally limited to elements that work reliably
across all major email clients (Gmail, Outlook, Apple Mail, etc.).
"""

from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from wagtail.blocks import (
    CharBlock,
    ChoiceBlock,
    RichTextBlock,
    StaticBlock,
    StructBlock,
    TextBlock,
)
from wagtail.images.blocks import ImageChooserBlock

from apps.website.links import LinkBlock


def validate_not_an_anchor(value):
    if value.startswith("#"):
        raise ValidationError(
            _(
                "An email is not a page of the site, so an address that starts with # leads "
                "nowhere. Write /events/ for a page of this site or https://example.com for "
                "another site."
            ),
            code="invalid",
        )


class NewsletterImageBlock(StructBlock):
    """Single image with optional caption, email-safe."""

    image = ImageChooserBlock(
        required=True,
        label=_("Image"),
        help_text=_("Resized to 560 pixels wide to fit the email."),
    )
    caption = CharBlock(
        max_length=255,
        required=False,
        label=_("Caption"),
        help_text=_("Shown in small grey text under the image."),
    )
    alt_text = CharBlock(
        max_length=255,
        required=False,
        label=_("Image description"),
        help_text=_(
            "Read out by screen readers and shown when the email program "
            "blocks images. If empty, the caption or image title is used."
        ),
    )

    class Meta:
        icon = "image"
        label = _("Image")


class NewsletterButtonBlock(StructBlock):
    """Call-to-action button, rendered as a linked table cell for email."""

    text = CharBlock(max_length=100, label=_("Button text"))
    url = LinkBlock(
        label=_("Link"),
        help_text=_(
            "The address of a page of this site starts with /, for example /events/. The "
            "address of another site starts with https://."
        ),
        validators=[validate_not_an_anchor],
    )
    style = ChoiceBlock(
        choices=[
            ("primary", _("Primary")),
            ("secondary", _("Secondary")),
        ],
        default="primary",
        label=_("Style"),
        help_text=_(
            "In the emails the primary button has the colour of the buttons of the site. "
            "The secondary one has only an outline."
        ),
    )

    class Meta:
        icon = "link"
        label = _("Button")


class NewsletterQuoteBlock(StructBlock):
    """Blockquote with optional attribution."""

    text = TextBlock(label=_("Quote text"))
    attribution = CharBlock(
        max_length=200,
        required=False,
        label=_("Quote author"),
    )

    class Meta:
        icon = "openquote"
        label = _("Quote")


# ═══════════════════════════════════════════════════════════════════════════
# Block list for newsletter StreamField
# ═══════════════════════════════════════════════════════════════════════════

NEWSLETTER_BLOCKS = [
    (
        "heading",
        CharBlock(
            icon="title",
            max_length=255,
            label=_("Heading"),
        ),
    ),
    (
        "text",
        RichTextBlock(
            icon="pilcrow",
            label=_("Text"),
            features=["bold", "italic", "link", "ol", "ul", "hr"],
        ),
    ),
    ("image", NewsletterImageBlock()),
    ("button", NewsletterButtonBlock()),
    ("divider", StaticBlock(admin_text="───", icon="horizontalrule", label=_("Divider"))),
    ("quote", NewsletterQuoteBlock()),
]
