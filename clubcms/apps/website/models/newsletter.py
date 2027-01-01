"""
Newsletter models.

- NewsletterCategory: topic categories for newsletters (e.g. Club News, Events).
- NewsletterSubscription: email-based subscriptions with category preferences.
- SentNewsletter: campaigns composed with StreamField, with scheduling and
  visibility options.
- NewsletterPage: Wagtail page (RoutablePageMixin) for subscribe, unsubscribe,
  archive, and detail views.
"""

from datetime import timedelta

from django.conf import settings
from django.core import signing
from django.db import models, transaction
from django.db.models.functions import Lower
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.translation import gettext_lazy as _

from wagtail.contrib.routable_page.models import RoutablePageMixin, route
from wagtail.fields import RichTextField, StreamField
from wagtail.admin.panels import FieldPanel
from wagtail.models import Locale, Page

from apps.core.demo.photos import in_current_language
from apps.core.sections import OnePerLanguageMixin
from apps.website.blocks.email import NEWSLETTER_BLOCKS
from apps.website.functions import NEWSLETTER, FunctionPageMixin


class NewsletterCategory(models.Model):
    """Topic category for newsletters (snippet)."""

    name = models.CharField(
        max_length=100,
        verbose_name=_("Name"),
    )
    slug = models.SlugField(
        unique=True,
        verbose_name=_("Slug"),
        help_text=_(
            "Appears in the archive filter address, for example "
            "?category=club-news. Use lowercase letters, numbers and hyphens."
        ),
    )
    description = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("Description"),
    )
    is_default = models.BooleanField(
        default=False,
        verbose_name=_("Default"),
        help_text=_(
            "New subscribers who tick no category are subscribed to all "
            "default categories."
        ),
    )
    sort_order = models.PositiveIntegerField(
        default=0,
        verbose_name=_("Sort order"),
        help_text=_(
            "Lower numbers come first in the archive filters and the subscribe form."
        ),
    )

    class Meta:
        verbose_name = _("Newsletter category")
        verbose_name_plural = _("Newsletter categories")
        ordering = ["sort_order", "name"]

    def __str__(self):
        return self.name


# Days to confirm an address. After that the site deletes it.
KEEP_DAYS = 30


class NewsletterSubscriptionQuerySet(models.QuerySet):
    def receiving(self):
        """Who gets the newsletters: subscribed, and with a confirmation."""
        return self.filter(is_active=True, confirmed_at__isnull=False)


class NewsletterSubscription(models.Model):
    """
    An address that asked for the newsletter.

    A new one is not active until the person confirms it. The active ones without a
    confirmation come from the versions that did not ask for it.
    """

    # As the person wrote it. The same address with other capitals is the same person:
    # look it up with ``email__iexact``.
    email = models.EmailField(verbose_name=_("Email address"))
    is_active = models.BooleanField(
        default=True,
        verbose_name=_("Active"),
        help_text=_("If off, no newsletters are sent to this address."),
    )
    categories = models.ManyToManyField(
        NewsletterCategory,
        blank=True,
        related_name="subscriptions",
        verbose_name=_("Categories"),
        help_text=_(
            "The subscriber receives newsletters of these categories, plus "
            "every newsletter sent without a category."
        ),
    )
    subscribed_at = models.DateTimeField(
        default=timezone.now,
        verbose_name=_("Subscribed at"),
    )
    unsubscribed_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_("Unsubscribed at"),
    )
    confirmed_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_("Confirmed at"),
        help_text=_("An address without a confirmation receives no newsletter."),
    )
    # Empty also for who left the newsletter before the site asked for a confirmation.
    confirm_by = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_("Confirm by"),
        help_text=_("If the address is still not confirmed, the site deletes it."),
    )
    ip_address = models.GenericIPAddressField(
        null=True,
        blank=True,
        verbose_name=_("IP address"),
    )

    objects = NewsletterSubscriptionQuerySet.as_manager()

    class Meta:
        verbose_name = _("Newsletter subscription")
        verbose_name_plural = _("Newsletter subscriptions")
        ordering = ["-subscribed_at"]
        constraints = [
            models.UniqueConstraint(
                Lower("email"),
                name="one_newsletter_subscription_per_address",
                violation_error_message=_("This address is already subscribed."),
            )
        ]

    def __str__(self):
        status = "active" if self.is_active else "inactive"
        return f"{self.email} ({status})"

    @property
    def receives(self):
        """The same rule as ``receiving``, for one row."""
        return self.is_active and self.confirmed_at is not None

    def make_unsubscribe_token(self):
        """Proof for the links of the emails. It can only unsubscribe this address."""
        return self._unsubscribe_token(settings.SECRET_KEY)

    def _unsubscribe_token(self, key):
        return salted_hmac(
            "newsletter.unsubscribe",
            f"{self.pk}:{self.email}",
            secret=key,
            algorithm="sha256",
        ).hexdigest()

    def get_unsubscribe_url(self):
        """Full address of the unsubscribe page, in the active language."""
        path = reverse(
            "website:newsletter_unsubscribe",
            args=[self.pk, self.make_unsubscribe_token()],
        )
        return getattr(settings, "WAGTAILADMIN_BASE_URL", "").rstrip("/") + path

    @classmethod
    def from_unsubscribe_token(cls, pk, token):
        """
        The subscription of an unsubscribe link, or None if the link is wrong.

        The keys in SECRET_KEY_FALLBACKS count too, for the emails sent before a new key.
        """
        subscription = cls.objects.filter(pk=pk).first()
        if subscription is None:
            return None
        keys = [settings.SECRET_KEY, *settings.SECRET_KEY_FALLBACKS]
        # A list, so all the keys are compared: the time does not say which one was right.
        is_right = any([
            constant_time_compare(token, subscription._unsubscribe_token(key))
            for key in keys
        ])
        return subscription if is_right else None

    def _confirmation_salt(self):
        """The link confirms this address, not another one that took its place."""
        return f"newsletter.confirm:{self.pk}:{self.email}"

    def get_confirmation_url(self, categories=()):
        """
        Full address of the page that confirms, in the active language.

        The chosen categories travel in the link and not in the row: until the
        confirmation nobody knows whether the request comes from the owner of the address.
        """
        token = signing.dumps(
            [category.pk for category in categories], salt=self._confirmation_salt()
        )
        path = reverse("website:newsletter_confirm", args=[self.pk, token])
        return getattr(settings, "WAGTAILADMIN_BASE_URL", "").rstrip("/") + path

    @classmethod
    def from_confirmation_token(cls, pk, token):
        """The subscription of a link and the chosen categories, or two empty values."""
        subscription = cls.objects.filter(pk=pk).first()
        if subscription is None:
            return None, []
        try:
            # It accepts the keys in SECRET_KEY_FALLBACKS too.
            categories = signing.loads(
                token,
                salt=subscription._confirmation_salt(),
                max_age=timedelta(days=KEEP_DAYS),
            )
        except signing.BadSignature:
            return None, []
        return subscription, NewsletterCategory.objects.filter(pk__in=categories)

    def topics_after(self, categories):
        """The categories of this address once it confirms a link with these ones."""
        if categories:
            return list(categories)
        current = list(self.categories.all())
        if current or self.confirmed_at:
            return current
        return list(NewsletterCategory.objects.filter(is_default=True))

    @transaction.atomic
    def confirm(self, categories):
        """Return False if the address was deleted in the meantime."""
        # The lock makes the daily job wait, see services_subscription.
        rows = type(self).objects.select_for_update()
        if rows.filter(pk=self.pk).first() is None:
            return False
        self.categories.set(self.topics_after(categories))
        self.is_active = True
        self.unsubscribed_at = None
        self.confirmed_at = timezone.now()
        self.confirm_by = None
        self.save(
            update_fields=["is_active", "unsubscribed_at", "confirmed_at", "confirm_by"]
        )
        return True

    @classmethod
    def unsubscribe(cls, **lookup):
        """Who left before keeps the first date."""
        cls.objects.filter(is_active=True, **lookup).update(
            is_active=False, unsubscribed_at=timezone.now()
        )


class SentNewsletter(models.Model):
    """A newsletter campaign composed and sent from the admin."""

    STATUS_CHOICES = [
        ("draft", _("Draft")),
        ("scheduled", _("Scheduled")),
        ("sending", _("Sending")),
        ("sent", _("Sent")),
        ("expired", _("Stopped, too old")),
    ]

    subject = models.CharField(
        max_length=255,
        verbose_name=_("Subject"),
    )
    body = StreamField(
        NEWSLETTER_BLOCKS,
        verbose_name=_("Body"),
        blank=True,
        use_json_field=True,
    )
    category = models.ForeignKey(
        NewsletterCategory,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="newsletters",
        verbose_name=_("Category"),
        help_text=_(
            "If set, only subscribers of this category receive it. Leave "
            "empty to send it to all active subscribers."
        ),
    )
    is_public = models.BooleanField(
        default=False,
        verbose_name=_("Public"),
        help_text=_(
            "If on, anyone can read it in the online archive. If off, only "
            "logged-in subscribers can."
        ),
    )
    status = models.CharField(
        max_length=10,
        choices=STATUS_CHOICES,
        default="draft",
        verbose_name=_("Status"),
        help_text=_(
            "Choose Scheduled to send it automatically at the date and time "
            "below. After sending, the system sets it to Sent. If it waited too "
            "long, for example because the server was off, the system stops it: "
            "nobody else receives it until you send it again."
        ),
    )
    scheduled_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_("Scheduled for"),
        help_text=_(
            "Checked every 5 minutes, so sending may start up to 5 minutes later."
        ),
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name=_("Created at"),
    )
    sent_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_("Sent at"),
    )
    # The start, then the last address with an outcome: the age limit of a
    # newsletter that is being sent counts from here.
    progress_at = models.DateTimeField(null=True, blank=True, editable=False)
    sent_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        verbose_name=_("Sent by"),
    )
    recipient_count = models.PositiveIntegerField(
        default=0,
        verbose_name=_("Recipients"),
    )
    # translation_key of the news page that this newsletter announces: the same for
    # all its translations, and it does not change with the title.
    news_key = models.UUIDField(null=True, blank=True, editable=False, db_index=True)

    class Meta:
        verbose_name = _("Newsletter")
        verbose_name_plural = _("Newsletters")
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.subject} ({self.get_status_display()})"


class NewsAnnouncement(models.Model):
    """
    A news page that the members were notified of: it does not happen again.

    Not a field of the page, because publishing an older revision would reset it.
    """

    # As SentNewsletter.news_key: one row for all the translations of a page.
    news_key = models.UUIDField(unique=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Created at"))

    def __str__(self):
        return str(self.news_key)


class NewsletterDelivery(models.Model):
    """
    The outcome of one newsletter for one subscriber.

    Only ``pending`` rows are sent. A row is ``sending`` from just before the email
    leaves until its outcome is known. If the worker stops in between nobody knows
    whether the email left, so the row stays like that and is never sent again.
    """

    STATUS_CHOICES = [
        ("pending", _("Pending")),
        ("sending", _("Sending")),
        ("sent", _("Sent")),
        ("failed", _("Failed")),
        ("skipped", _("Skipped")),
    ]

    newsletter = models.ForeignKey(
        SentNewsletter,
        on_delete=models.CASCADE,
        related_name="deliveries",
        verbose_name=_("Newsletter"),
    )
    subscription = models.ForeignKey(
        NewsletterSubscription,
        on_delete=models.CASCADE,
        related_name="deliveries",
        verbose_name=_("Newsletter subscription"),
    )
    status = models.CharField(
        max_length=10,
        choices=STATUS_CHOICES,
        default="pending",
        verbose_name=_("Status"),
    )

    class Meta:
        verbose_name = _("Newsletter delivery")
        verbose_name_plural = _("Newsletter deliveries")
        constraints = [
            models.UniqueConstraint(
                fields=["newsletter", "subscription"],
                name="one_delivery_per_newsletter_and_subscription",
            )
        ]

    def __str__(self):
        return f"{self.newsletter_id} -> {self.subscription_id}: {self.status}"


# ═══════════════════════════════════════════════════════════════════════════
# Wagtail page – Newsletter area (subscribe, unsubscribe, archive, detail)
# ═══════════════════════════════════════════════════════════════════════════


class NewsletterPage(OnePerLanguageMixin, FunctionPageMixin, RoutablePageMixin, Page):
    """
    Newsletter area served as a Wagtail page.

    Index (serve) → archive listing.
    Sub-routes: subscribe, unsubscribe, detail/<pk>.

    Who is subscribed can leave also after the club has switched the newsletter off.
    """

    function = NEWSLETTER
    always_open = ("unsubscribe_view",)

    intro = RichTextField(
        blank=True,
        verbose_name=_("Intro text"),
    )

    content_panels = Page.content_panels + [
        FieldPanel("intro"),
    ]

    parent_page_types = ["website.HomePage"]
    subpage_types = []
    template = "website/newsletter_archive.html"

    class Meta:
        verbose_name = _("Newsletter page")
        verbose_name_plural = _("Newsletter pages")

    # ------------------------------------------------------------------
    # Route: archive (index)  — default serve
    # ------------------------------------------------------------------

    def get_context(self, request, *args, **kwargs):
        ctx = super().get_context(request, *args, **kwargs)

        category_slug = request.GET.get("category")
        categories = NewsletterCategory.objects.all()
        active_category = None
        if category_slug:
            active_category = NewsletterCategory.objects.filter(
                slug=category_slug
            ).first()

        newsletters = SentNewsletter.objects.filter(status="sent")

        is_subscriber = False
        if request.user.is_authenticated:
            is_subscriber = NewsletterSubscription.objects.receiving().filter(
                email__iexact=request.user.email
            ).exists()

        if not is_subscriber:
            newsletters = newsletters.filter(is_public=True)

        if active_category:
            newsletters = newsletters.filter(category=active_category)

        newsletters = newsletters.select_related("category").order_by("-sent_at")[:50]

        ctx.update({
            "categories": categories,
            "active_category": active_category,
            "newsletters": newsletters,
            "is_subscriber": is_subscriber,
        })
        return ctx

    # ------------------------------------------------------------------
    # Route: subscribe
    # ------------------------------------------------------------------

    @route(r"^subscribe/$", name="subscribe")
    def subscribe_view(self, request):
        from django.contrib import messages as msg_framework
        from apps.website import captcha
        from apps.website.forms import NewsletterSubscribeForm
        from apps.website.services_subscription import (
            ask_to_confirm,
            next_step,
            not_sent,
            within_limit,
        )

        check = captcha.for_request(request)
        # The sign-up box of the other pages sends only the address. The checks are
        # here, so the other pages load no external script.
        from_box = request.method == "POST" and "form_ts" not in request.POST
        if request.method == "POST" and not from_box:
            form = NewsletterSubscribeForm(request.POST, captcha=check)
            if form.is_valid():
                data = form.cleaned_data
                if not within_limit(request, "newsletter_subscribe"):
                    form.add_error(
                        None,
                        _("You have sent too many requests. Please try again in an hour."),
                    )
                elif ask_to_confirm(request, data["email"], data["categories"]):
                    # The same answer for every address: who is subscribed is private.
                    msg_framework.success(request, next_step())
                    return redirect(self.url + self.reverse_subpage("subscribe"))
                else:
                    form.add_error(None, not_sent())
        else:
            initial = {"email": request.POST.get("email", "")}
            form = NewsletterSubscribeForm(initial=initial, captcha=check)

        ctx = {"form": form, "page": self, "from_box": from_box, "keep_days": KEEP_DAYS}
        return render(request, "website/newsletter_subscribe.html", ctx)

    # ------------------------------------------------------------------
    # Route: unsubscribe
    # ------------------------------------------------------------------

    @route(r"^unsubscribe/$", name="unsubscribe")
    def unsubscribe_view(self, request):
        from django.contrib import messages as msg_framework
        from apps.website.forms import NewsletterUnsubscribeForm
        from apps.website.services_subscription import (
            ask_to_leave,
            next_step_to_leave,
            within_limit,
        )

        if request.method == "POST":
            form = NewsletterUnsubscribeForm(request.POST)
            if form.is_valid():
                if within_limit(request, "newsletter_unsubscribe"):
                    ask_to_leave(request, form.cleaned_data["email"])
                    # Not a success: nobody has left yet.
                    msg_framework.info(request, next_step_to_leave())
                    return redirect(self.url + self.reverse_subpage("unsubscribe"))
                form.add_error(
                    None,
                    _("You have sent too many requests. Please try again in an hour."),
                )
        else:
            form = NewsletterUnsubscribeForm()

        ctx = {"form": form, "page": self}
        return render(request, "website/newsletter_unsubscribe.html", ctx)

    # ------------------------------------------------------------------
    # Route: detail
    # ------------------------------------------------------------------

    @route(r"^(?P<pk>\d+)/$", name="detail")
    def detail_view(self, request, pk):
        from django.http import Http404
        from apps.website.render_email import render_newsletter_body_html

        newsletter = get_object_or_404(SentNewsletter, pk=pk, status="sent")

        if not newsletter.is_public:
            is_subscriber = False
            if request.user.is_authenticated:
                is_subscriber = NewsletterSubscription.objects.receiving().filter(
                    email__iexact=request.user.email
                ).exists()
            if not is_subscriber:
                raise Http404

        base_url = getattr(settings, "WAGTAILADMIN_BASE_URL", "").rstrip("/")
        # What a club sent stays in its language. The letters of the demo follow the page,
        # and so do their buttons, which open the article in the same language.
        article = None
        if in_current_language(newsletter.subject) != newsletter.subject:
            versions = Page.objects.live().filter(translation_key=newsletter.news_key)
            article = versions.filter(locale=Locale.get_active()).first()
        for block in newsletter.body:
            if block.block_type == "text":
                block.value.source = in_current_language(block.value.source)
            elif block.block_type == "button" and article:
                block.value["text"] = _("Read the full article")
                block.value["url"] = f"{base_url}{article.url}"
        body_html = render_newsletter_body_html(newsletter, base_url=base_url)

        ctx = {
            "newsletter": newsletter,
            "body_html": body_html,
            "page": self,
        }
        return render(request, "website/newsletter_detail.html", ctx)
