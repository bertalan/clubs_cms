"""
The book of the money, filled with the payments that the site knows.

The day of a payment is written down only since a short time. Older ones get the day of the
registration, with ``day_is_known=False``. Going back removes the table: the registrations
and the payments to check have not changed.
"""

from datetime import datetime, time

import django.db.models.deletion
from django.db import migrations, models
from django.utils import timezone

ONLINE = ("stripe", "paypal")


def fill(apps, schema_editor):
    """Copies of the rules of the app, as they are now: the app can change, this cannot."""
    Registration = apps.get_model("events", "EventRegistration")
    LatePayment = apps.get_model("events", "LatePayment")
    Movement = apps.get_model("events", "MoneyMovement")
    Page = apps.get_model("website", "EventDetailPage")

    which_site = _sites(apps)
    days = {}
    for key, day in Page.objects.order_by("-pk").values_list("translation_key", "start_date"):
        days[key] = day  # the first page made is the original
    rows, sessions = [], set()

    def add(amount, received, refunded, provider, session_id, payment_id, known, **facts):
        session_id = session_id if provider in ONLINE else ""
        if (provider, session_id) in sessions:
            session_id = ""
        sessions.add((provider, session_id))
        facts |= {"provider": provider, "session_id": session_id, "payment_id": payment_id}
        rows.append(
            Movement(
                kind="received", amount=amount, moved_at=received, day_is_known=known, **facts
            )
        )
        if refunded:
            moment, is_known = refunded
            rows.append(
                Movement(
                    kind="refunded",
                    is_about_a_refund=True,
                    amount=-amount,
                    moved_at=moment,
                    day_is_known=is_known,
                    **facts,
                )
            )

    def about(registration):
        event = registration.event
        site, site_name = which_site(event)
        return {
            "registration": registration,
            "event_title": event.title[:255],
            "event_day": timezone.localdate(days[event.translation_key]),
            "person": _name(registration)[:255],
            "site": site,
            "site_name": site_name,
        }

    paid = (
        Registration.objects.filter(payment_status__in=["paid", "refunded"])
        .exclude(payment_provider="free")
        .select_related("event", "user")
        .order_by("pk")
    )
    for registration in paid.iterator(chunk_size=500):
        by_provider = registration.paid_amount is not None
        amount = registration.paid_amount if by_provider else registration.payment_amount
        if amount <= 0:
            continue
        known = registration.paid_on is not None
        received = _noon(registration.paid_on) if known else registration.registered_at
        refunded = None
        if registration.payment_status == "refunded":
            on = registration.refunded_on
            refunded = (_noon(on), True) if on else (received, False)
        provider = registration.payment_provider
        by_transfer = provider == "bank_transfer"
        add(
            amount,
            received,
            refunded,
            provider,
            # Without an ID staff marked it as paid, and the order is of another payment.
            registration.payment_session_id if by_provider or registration.payment_id else "",
            registration.payment_id,
            known,
            transfer_reference=registration.payment_reference if by_transfer else "",
            **about(registration),
        )

    others = (
        LatePayment.objects.exclude(reason="unverified")
        .filter(amount__gt=0)
        .select_related("registration__event", "registration__user", "site")
        .order_by("pk")
    )
    for late in others.iterator(chunk_size=500):
        if _is_in_registration(late):
            continue
        facts = {"event_title": late.event_title}
        if late.registration:
            facts = about(late.registration)
        if late.site or not late.registration:
            site, site_name = which_site(None, late.site)
            facts |= {"site": site, "site_name": site_name}
        cancelled = late.reason == "cancelled"
        by_transfer = late.provider == "bank_transfer"
        add(
            late.amount,
            _noon(late.paid_on) if late.paid_on else late.received_at,
            (late.decided_at, True) if late.decision == "refunded" else None,
            late.provider,
            late.session_id,
            "" if by_transfer else late.payment_id,
            bool(late.paid_on) or not cancelled,
            transfer_reference=late.payment_id if by_transfer else "",
            **facts,
        )
    Movement.objects.bulk_create(rows, batch_size=500)


def _is_in_registration(late):
    """Whether the registration has this same payment, so it is in the book already."""
    registration = late.registration
    if (
        registration is None
        or registration.payment_status not in ("paid", "refunded")
        or registration.payment_provider == "free"
        or late.reason == "paid"
        # The money went back, and then the person paid again.
        or (late.decision == "refunded" and registration.payment_status == "paid")
    ):
        return False
    payment_id = registration.payment_id
    if registration.payment_provider == "bank_transfer":
        payment_id = payment_id or registration.payment_reference
    there = (registration.payment_provider, registration.payment_session_id)
    return there == (late.provider, late.session_id) and (
        bool(late.session_id) or payment_id == late.payment_id
    )


def _noon(day):
    return timezone.make_aware(datetime.combine(day, time(12)))


def _name(registration):
    """The name that staff read in the list."""
    user = registration.user
    if user is None:
        name = f"{registration.first_name} {registration.last_name}".strip()
        return name or registration.email
    name = f"{user.first_name} {user.last_name}".strip()
    if name and user.display_name:
        return f"{name} ({user.display_name})"
    return name or user.display_name


def _sites(apps):
    """A function that says the site of a page, and its name."""
    from django.conf import settings

    Site = apps.get_model("wagtailcore", "Site")
    SiteSettings = apps.get_model("website", "SiteSettings")
    Page = apps.get_model("wagtailcore", "Page")
    names = dict(SiteSettings.objects.values_list("site", "site_name"))
    default = getattr(settings, "WAGTAIL_SITE_NAME", "Club CMS")
    sites = list(Site.objects.select_related("root_page"))
    main = next((site for site in sites if site.is_default_site), None)
    homes = {}
    for site in sites:
        # The home pages in the other languages are beside the one of the site.
        pages = Page.objects.filter(translation_key=site.root_page.translation_key)
        homes |= dict.fromkeys(pages.values_list("path", flat=True), site)

    def which(event, site=None):
        if event:
            above = [path for path in homes if event.path.startswith(path)]
            site = homes[max(above, key=len)] if above else None
        site = site or main
        return site, (names.get(site.pk) or default)[:255] if site else ""

    return which


class Migration(migrations.Migration):

    dependencies = [
        ('events', '0014_site_of_a_late_payment'),
        ('members', '0026_export_permission'),
        ('wagtailcore', '0098_apitoken'),
        ('website', '0074_legal_details'),
    ]

    operations = [
        migrations.CreateModel(
            name='MoneyMovement',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('kind', models.CharField(choices=[('received', 'Received'), ('refunded', 'Refunded'), ('correction', 'Correction')], max_length=20, verbose_name='Movement')),
                ('amount', models.DecimalField(decimal_places=2, max_digits=8, verbose_name='Amount')),
                ('moved_at', models.DateTimeField(db_index=True, verbose_name='Day')),
                ('day_is_known', models.BooleanField(default=True, verbose_name='The day is sure')),
                ('is_about_a_refund', models.BooleanField(default=False, verbose_name='About a refund')),
                ('written_at', models.DateTimeField(auto_now_add=True, verbose_name='Written down on')),
                ('site_name', models.CharField(blank=True, max_length=255, verbose_name='Site')),
                ('provider', models.CharField(blank=True, choices=[('stripe', 'Stripe'), ('paypal', 'PayPal'), ('bank_transfer', 'Bank Transfer'), ('free', 'Free')], max_length=20, verbose_name='Payment provider')),
                ('session_id', models.CharField(blank=True, max_length=255, verbose_name='Payment session ID')),
                ('payment_id', models.CharField(blank=True, max_length=255, verbose_name='Payment ID')),
                ('transfer_reference', models.CharField(blank=True, max_length=255, verbose_name='Payment reference')),
                ('event_title', models.CharField(blank=True, max_length=255, verbose_name='Event')),
                ('event_day', models.DateField(null=True, verbose_name='Day of the event')),
                ('person', models.CharField(blank=True, max_length=255, verbose_name='Name')),
                ('registration', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='movements', to='events.eventregistration', verbose_name='Registration')),
                ('site', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+', to='wagtailcore.site', verbose_name='Site')),
            ],
            options={
                'verbose_name': 'Movement of money',
                'verbose_name_plural': 'Movements of money',
                'ordering': ['moved_at', 'pk'],
                'default_permissions': (),
                'constraints': [models.UniqueConstraint(condition=models.Q(('kind', 'received'), models.Q(('session_id', ''), _negated=True)), fields=('provider', 'session_id'), name='each_payment_arrives_once')],
            },
        ),
        migrations.RunPython(fill, migrations.RunPython.noop),
    ]
