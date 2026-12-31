"""A club that does not use the newsletter: nothing collects addresses, nothing is sent."""

import time
from datetime import timedelta
from urllib.parse import urlsplit

import pytest
from django.urls import reverse
from django.utils import timezone
from wagtail.models import Page

from apps.factories import (
    ClubUserFactory,
    NewsletterFactory,
    NewsletterSubscriptionFactory,
)
from apps.members.forms import PrivacySettingsForm, RegistrationForm
from apps.website.blocks.content import NewsletterSignupBlock
from apps.website.models import (
    LastRun,
    NewsletterPage,
    NewsletterSubscription,
    SentNewsletter,
)
from apps.website.models.pages import NewsPage
from apps.website.services_newsletter import send_newsletter, send_scheduled_newsletters
from apps.website.services_subscription import delete_unconfirmed

pytestmark = pytest.mark.django_db


@pytest.fixture
def page():
    home = Page.objects.get(depth=2)
    return home.add_child(instance=NewsletterPage(title="Letters", slug="letters"))


def test_nobody_can_subscribe(client, page):
    data = {"email": "ada@example.org", "form_ts": str(int(time.time()) - 60)}

    assert client.get(page.url + "subscribe/").status_code == 404
    assert client.post(page.url + "subscribe/", data).status_code == 404
    assert not NewsletterSubscription.objects.exists()


def test_the_archive_is_closed(client, page):
    newsletter = NewsletterFactory(status="sent", sent_at=timezone.now(), is_public=True)

    assert client.get(page.url).status_code == 404
    assert client.get(f"{page.url}{newsletter.pk}/").status_code == 404


def test_who_is_subscribed_can_always_leave(client, page):
    by_link, by_form = NewsletterSubscriptionFactory.create_batch(2)
    link = reverse(
        "website:newsletter_unsubscribe",
        args=[by_link.pk, by_link.make_unsubscribe_token()],
    )

    assert client.get(link).status_code == 200
    client.post(link)
    assert client.get(page.url + "unsubscribe/").status_code == 200
    data = {"email": by_form.email, "form_ts": str(int(time.time()) - 60)}
    client.post(page.url + "unsubscribe/", data)

    assert not NewsletterSubscription.objects.filter(is_active=True).exists()


def test_the_page_to_leave_has_no_link_to_the_closed_ones(client, page):
    html = client.get(page.url + "unsubscribe/").content.decode()

    assert "subscribe/" in html
    assert f'href="{page.url}subscribe/"' not in html
    assert f'href="{page.url}"' not in html


def not_confirmed(days_left):
    return NewsletterSubscriptionFactory(
        is_active=False,
        confirmed_at=None,
        confirm_by=timezone.now() + timedelta(days=days_left),
    )


def test_nobody_can_confirm_an_address(client, page, switch):
    subscription = not_confirmed(days_left=5)
    link = urlsplit(subscription.get_confirmation_url()).path

    assert client.get(link).status_code == 404
    assert client.post(link).status_code == 404
    subscription.refresh_from_db()
    assert not subscription.is_active

    switch(newsletter_enabled=True)

    client.post(link)
    subscription.refresh_from_db()
    assert subscription.is_active


def test_the_days_to_confirm_do_not_pass_while_nobody_can_confirm(switch):
    """The job ran 10 days ago, then the club switched the newsletter off."""
    last_run = timezone.now() - timedelta(days=10)
    LastRun.objects.update_or_create(job="newsletter-addresses", defaults={"at": last_run})
    subscription = not_confirmed(days_left=-3)

    assert delete_unconfirmed() == {"deleted": 0}

    assert LastRun.objects.get(job="newsletter-addresses").at == last_run
    assert NewsletterSubscription.objects.filter(pk=subscription.pk).exists()

    switch(newsletter_enabled=True)

    assert delete_unconfirmed() == {"deleted": 0}
    subscription.refresh_from_db()
    left = subscription.confirm_by - timezone.now()
    assert timedelta(days=6, hours=23) < left <= timedelta(days=7)


def test_the_panel_gives_no_day_of_deletion(admin_client, switch):
    NewsletterSubscriptionFactory(
        confirmed_at=None, confirm_by=timezone.now() + timedelta(days=5)
    )
    home, warning = reverse("wagtailadmin_home"), "Newsletter addresses without a confirmation"
    assert warning not in admin_client.get(home).content.decode()

    switch(newsletter_enabled=True)

    assert warning in admin_client.get(home).content.decode()


def test_the_sign_up_box_of_the_pages_is_not_there(page, switch):
    block = NewsletterSignupBlock()
    value = block.to_python({"heading": "Stay updated", "button_text": "Subscribe"})
    assert "<form" not in block.render(value)

    switch(newsletter_enabled=True)

    assert "<form" in block.render(value)


def test_the_forms_of_the_members_do_not_ask(switch):
    member = ClubUserFactory(newsletter=True)
    form = PrivacySettingsForm({}, instance=member)

    assert "newsletter" not in RegistrationForm().fields
    assert "newsletter" not in form.fields
    form.save()
    member.refresh_from_db()
    assert member.newsletter  # the choice stays as it was

    switch(newsletter_enabled=True)

    assert "newsletter" in RegistrationForm().fields
    assert "newsletter" in PrivacySettingsForm(instance=member).fields


def test_nothing_is_sent(mailoutbox):
    NewsletterSubscriptionFactory()
    by_hand = NewsletterFactory()
    planned = NewsletterFactory(
        status="scheduled", scheduled_at=timezone.now() - timedelta(minutes=1)
    )

    assert send_newsletter(by_hand.pk) == {"sent": 0, "failed": 0}
    assert send_scheduled_newsletters() == {"dispatched": 0}

    assert mailoutbox == []
    planned.refresh_from_db()
    assert planned.status == "scheduled"


def test_a_news_page_makes_no_newsletter():
    home = Page.objects.get(depth=2)
    news = home.add_child(
        instance=NewsPage(title="Ride", slug="ride", send_newsletter=True, live=False)
    )
    news.save_revision().publish()

    assert not SentNewsletter.objects.exists()


def test_the_panel_does_not_send_and_does_not_offer_it(admin_client, admin_menu_urls, switch):
    newsletter = NewsletterFactory()
    url = reverse("newsletter_send", args=[newsletter.pk])

    for response in (admin_client.get(url), admin_client.post(url)):
        assert response.status_code == 302
    assert reverse("sentnewsletter:index") not in admin_menu_urls()

    switch(newsletter_enabled=True)

    assert admin_client.get(url).status_code == 200
    assert reverse("sentnewsletter:index") in admin_menu_urls()


def test_the_editor_of_a_news_page_is_not_asked(admin_client, switch):
    home = Page.objects.get(depth=2)
    news = home.add_child(instance=NewsPage(title="Ride", slug="ride-2"))
    url = reverse("wagtailadmin_pages:edit", args=[news.pk])
    assert 'name="send_newsletter"' not in admin_client.get(url).content.decode()

    switch(newsletter_enabled=True)

    assert 'name="send_newsletter"' in admin_client.get(url).content.decode()
