"""
Newsletter models.

- NewsletterCategory: topic categories for newsletters (e.g. Club News, Events).
- NewsletterSubscription: email-based subscriptions with category preferences.
- SentNewsletter: campaigns composed with StreamField, with scheduling and
  visibility options.
- NewsletterPage: Wagtail page (RoutablePageMixin) for subscribe, unsubscribe,
  archive, and detail views.
"""

from django.conf import settings
from django.db import models
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from django.utils.translation import gettext_lazy as _

from wagtail.contrib.routable_page.models import RoutablePageMixin, route
from wagtail.fields import RichTextField, StreamField
from wagtail.admin.panels import FieldPanel
from wagtail.models import Page

from apps.core.http import get_client_ip
from apps.website.blocks.email import NEWSLETTER_BLOCKS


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


class NewsletterSubscription(models.Model):
    """Stores a newsletter email subscription."""

    email = models.EmailField(
        unique=True,
        verbose_name=_("Email address"),
    )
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
    ip_address = models.GenericIPAddressField(
        null=True,
        blank=True,
        verbose_name=_("IP address"),
    )

    class Meta:
        verbose_name = _("Newsletter subscription")
        verbose_name_plural = _("Newsletter subscriptions")
        ordering = ["-subscribed_at"]

    def __str__(self):
        status = "active" if self.is_active else "inactive"
        return f"{self.email} ({status})"

    def make_unsubscribe_token(self):
        """Proof for the links of the emails. It can only unsubscribe this address."""
        return salted_hmac(
            "newsletter.unsubscribe", f"{self.pk}:{self.email}", algorithm="sha256"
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
        """The subscription of an unsubscribe link, or None if the link is wrong."""
        subscription = cls.objects.filter(pk=pk).first()
        if subscription and constant_time_compare(
            token, subscription.make_unsubscribe_token()
        ):
            return subscription
        return None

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


class NewsletterPage(RoutablePageMixin, Page):
    """
    Newsletter area served as a Wagtail page.

    Index (serve) → archive listing.
    Sub-routes: subscribe, unsubscribe, detail/<pk>.
    """

    intro = RichTextField(
        blank=True,
        verbose_name=_("Intro text"),
    )

    content_panels = Page.content_panels + [
        FieldPanel("intro"),
    ]

    max_count = 1
    parent_page_types = ["website.HomePage"]
    subpage_types = []
    template = "website/newsletter_archive.html"

    class Meta:
        verbose_name = _("Newsletter page")
        verbose_name_plural = _("Newsletter pages")

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _get_captcha_context():
        """Return captcha provider/key from SiteSettings for templates."""
        from apps.website.models.settings import SiteSettings
        from wagtail.models import Site

        site = Site.objects.filter(is_default_site=True).first()
        if not site:
            return {}
        try:
            ss = SiteSettings.for_site(site)
        except Exception:
            return {}
        return {
            "captcha_provider": ss.captcha_provider,
            "captcha_site_key": ss.captcha_site_key,
        }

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
            is_subscriber = NewsletterSubscription.objects.filter(
                email=request.user.email, is_active=True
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
        from apps.website.forms import NewsletterSubscribeForm

        if request.method == "POST":
            form = NewsletterSubscribeForm(request.POST)
            if form.is_valid():
                email = form.cleaned_data["email"]
                categories = form.cleaned_data.get("categories", [])
                sub, created = NewsletterSubscription.objects.get_or_create(
                    email=email,
                    defaults={"ip_address": get_client_ip(request)},
                )
                if not created and not sub.is_active:
                    sub.is_active = True
                    sub.unsubscribed_at = None
                    sub.ip_address = get_client_ip(request)
                    sub.save(
                        update_fields=["is_active", "unsubscribed_at", "ip_address"]
                    )

                if categories:
                    sub.categories.set(categories)
                elif created:
                    defaults = NewsletterCategory.objects.filter(is_default=True)
                    if defaults.exists():
                        sub.categories.set(defaults)

                msg_framework.success(request, _("Thanks for subscribing!"))
                return redirect(self.url + self.reverse_subpage("subscribe"))

            ctx = {"form": form, "page": self}
            ctx.update(self._get_captcha_context())
            return render(request, "website/newsletter_subscribe.html", ctx)

        form = NewsletterSubscribeForm()
        ctx = {"form": form, "page": self}
        ctx.update(self._get_captcha_context())
        return render(request, "website/newsletter_subscribe.html", ctx)

    # ------------------------------------------------------------------
    # Route: unsubscribe
    # ------------------------------------------------------------------

    @route(r"^unsubscribe/$", name="unsubscribe")
    def unsubscribe_view(self, request):
        from django.contrib import messages as msg_framework
        from apps.website.forms import NewsletterUnsubscribeForm

        if request.method == "POST":
            form = NewsletterUnsubscribeForm(request.POST)
            if form.is_valid():
                NewsletterSubscription.unsubscribe(
                    email__iexact=form.cleaned_data["email"]
                )
                # The same answer for every address: who is subscribed is private.
                msg_framework.success(
                    request,
                    _(
                        "If this address was subscribed, it will no longer receive"
                        " our newsletter."
                    ),
                )
                return redirect(self.url + self.reverse_subpage("unsubscribe"))

            ctx = {"form": form, "page": self}
            ctx.update(self._get_captcha_context())
            return render(request, "website/newsletter_unsubscribe.html", ctx)

        form = NewsletterUnsubscribeForm()
        ctx = {"form": form, "page": self}
        ctx.update(self._get_captcha_context())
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
                is_subscriber = NewsletterSubscription.objects.filter(
                    email=request.user.email, is_active=True
                ).exists()
            if not is_subscriber:
                raise Http404

        base_url = getattr(settings, "WAGTAILADMIN_BASE_URL", "").rstrip("/")
        body_html = render_newsletter_body_html(newsletter, base_url=base_url)

        ctx = {
            "newsletter": newsletter,
            "body_html": body_html,
            "page": self,
        }
        return render(request, "website/newsletter_detail.html", ctx)
