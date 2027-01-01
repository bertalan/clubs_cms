"""
T16 + T17 — Test PWA manifest, service worker, offline, push subscription.
"""

import json
import re

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.notifications.models import PushSubscription
from apps.website.models.settings import SiteSettings
from wagtail.models import Site

User = get_user_model()


class TestPWAManifest(TestCase):
    """GET /manifest.json must return valid PWA manifest."""

    def setUp(self):
        self.site = Site.objects.get(is_default_site=True)
        self.site_settings = SiteSettings.for_site(self.site)

    def test_manifest_returns_200(self):
        resp = self.client.get("/manifest.json")
        self.assertEqual(resp.status_code, 200)

    def test_manifest_is_json(self):
        resp = self.client.get("/manifest.json")
        self.assertEqual(resp["Content-Type"], "application/json")

    def test_manifest_has_required_fields(self):
        resp = self.client.get("/manifest.json")
        data = json.loads(resp.content)
        self.assertIn("name", data)
        self.assertIn("short_name", data)
        self.assertIn("start_url", data)
        self.assertIn("display", data)
        self.assertEqual(data["display"], "standalone")
        self.assertEqual(data["start_url"], "/")

    def test_manifest_has_theme_color(self):
        resp = self.client.get("/manifest.json")
        data = json.loads(resp.content)
        self.assertIn("theme_color", data)
        self.assertTrue(data["theme_color"].startswith("#"))

    def test_manifest_has_icons_list(self):
        resp = self.client.get("/manifest.json")
        data = json.loads(resp.content)
        self.assertIn("icons", data)
        self.assertIsInstance(data["icons"], list)

    def test_manifest_has_scope(self):
        resp = self.client.get("/manifest.json")
        data = json.loads(resp.content)
        self.assertEqual(data.get("scope"), "/")

    def test_manifest_has_orientation(self):
        resp = self.client.get("/manifest.json")
        data = json.loads(resp.content)
        self.assertEqual(data.get("orientation"), "portrait-primary")

    def test_manifest_has_lang(self):
        resp = self.client.get("/manifest.json")
        data = json.loads(resp.content)
        self.assertIn("lang", data)

    def test_manifest_has_categories(self):
        resp = self.client.get("/manifest.json")
        data = json.loads(resp.content)
        self.assertIn("categories", data)
        self.assertIsInstance(data["categories"], list)

    def test_manifest_defaults_name_to_site_name(self):
        self.site_settings.site_name = "Moto Club Test"
        self.site_settings.pwa_name = ""
        self.site_settings.pwa_short_name = ""
        self.site_settings.save()

        resp = self.client.get("/manifest.json")
        data = json.loads(resp.content)

        self.assertEqual(data["name"], "Moto Club Test")
        self.assertEqual(data["short_name"], "Moto Club Test")


class TestPWAServiceWorker(TestCase):
    """GET /sw.js must return valid service worker JavaScript."""

    def setUp(self):
        self.site = Site.objects.get(is_default_site=True)
        self.site_settings = SiteSettings.for_site(self.site)

    def test_sw_returns_200(self):
        resp = self.client.get("/sw.js")
        self.assertEqual(resp.status_code, 200)

    def test_sw_content_type(self):
        resp = self.client.get("/sw.js")
        self.assertEqual(resp["Content-Type"], "application/javascript")

    def test_sw_contains_install_handler(self):
        resp = self.client.get("/sw.js")
        content = resp.content.decode()
        self.assertIn("addEventListener('install'", content)

    def test_sw_contains_fetch_handler(self):
        resp = self.client.get("/sw.js")
        content = resp.content.decode()
        self.assertIn("addEventListener('fetch'", content)

    def test_sw_contains_activate_handler(self):
        resp = self.client.get("/sw.js")
        content = resp.content.decode()
        self.assertIn("addEventListener('activate'", content)

    def test_sw_references_offline_url(self):
        resp = self.client.get("/sw.js")
        content = resp.content.decode()
        self.assertIn("/offline/", content)

    def test_sw_caches_only_static_files(self):
        """Pages, /media/ and the member area hold personal data."""
        content = self.client.get("/sw.js").content.decode()
        self.assertIn('new URL("/static/", self.location.origin)', content)
        condition = (
            "if (request.url.startsWith(STATIC_BASE) && request.url.match("
            r"/\.(css|js|woff2?|ttf|eot|png|jpg|jpeg|gif|svg|webp|ico)$/)) {"
        )
        self.assertIn(condition, content)
        # The only write is inside that branch, which ends before the pages.
        self.assertEqual(content.count("cache.put("), 1)
        branch = content.split(condition)[1].split("// HTML pages")[0]
        self.assertIn("cache.put(", branch)
        self.assertEqual(content.count(".addAll("), 1)
        self.assertIn("cache.addAll([OFFLINE_URL])", content)

    def test_sw_asks_again_for_a_file_without_a_hash_in_its_name(self):
        """A stored copy of such a file hid every later version of it."""
        content = self.client.get("/sw.js").content.decode()
        always_the_same = re.search(r"/(\S+)/\.test\(request\.url\)", content)
        self.assertIsNotNone(always_the_same)
        for address, stored in (
            ("http://localhost/static/js/on-click.js", False),
            ("http://localhost/static/js/jquery-3.6.0.min.js", False),
            ("https://club.example/static/js/on-click.d04a487a7f5b.js", True),
            ("https://club.example/static/css/themes/zen/main.f4a472adbead.css", True),
        ):
            with self.subTest(address=address):
                self.assertEqual(bool(re.search(always_the_same[1], address)), stored)
        # The branch of the other files ends before the one that looks at the copies first.
        ask_again = "fetch(request, { cache: 'no-cache' }).catch(() => caches.match(request))"
        self.assertIn(ask_again, content)
        self.assertLess(content.index(ask_again), content.index("if (cached) return cached;"))

    def test_sw_cache_name_drops_the_old_cache(self):
        """The first versions stored card images, then files that never changed again."""
        content = self.client.get("/sw.js").content.decode()
        self.assertNotIn("clubcms-v1", content)
        self.assertNotIn("static-v2", content)
        self.assertIn(
            "keys.filter(key => key !== CACHE_NAME) .map(key => caches.delete(key))",
            " ".join(content.split()),
        )

    def test_sw_contains_push_handler(self):
        resp = self.client.get("/sw.js")
        content = resp.content.decode()
        self.assertIn("addEventListener('push'", content)

    def test_sw_contains_notificationclick_handler(self):
        resp = self.client.get("/sw.js")
        content = resp.content.decode()
        self.assertIn("addEventListener('notificationclick'", content)

    def test_sw_push_shows_notification(self):
        resp = self.client.get("/sw.js")
        content = resp.content.decode()
        self.assertIn("showNotification", content)

    def test_sw_notificationclick_opens_window(self):
        resp = self.client.get("/sw.js")
        content = resp.content.decode()
        self.assertIn("openWindow", content)

    def test_sw_uses_site_name_for_default_notification_title(self):
        self.site_settings.site_name = "Moto Club Test"
        self.site_settings.pwa_name = ""
        self.site_settings.save()

        resp = self.client.get("/sw.js")
        content = resp.content.decode()

        self.assertIn("title: \"Moto Club Test\"", content)


class TestPWAOfflinePage(TestCase):
    """GET /offline/ must return fallback page."""

    def test_offline_returns_200(self):
        resp = self.client.get("/offline/")
        self.assertEqual(resp.status_code, 200)

    def test_offline_contains_retry_button(self):
        resp = self.client.get("/offline/")
        content = resp.content.decode()
        self.assertIn("reload()", content)


# ---------------------------------------------------------------------------
# T17 — Push Subscription endpoints
# ---------------------------------------------------------------------------

VALID_SUB = {
    "endpoint": "https://fcm.googleapis.com/fcm/send/abc123",
    "keys": {
        "p256dh": "BNcRdreALRFXTkOOUHK1EtK2wtaz5Ry4YfYCA_0QTpQtUbVlUls0VJXg7A8u-Ts1XbjhazAkj7I99e8p8REfXSo",
        "auth": "tBHItJI5svbpC7-fGlkSog",
    },
}


class TestPushSubscribeAuth(TestCase):
    """Push subscribe requires login."""

    def test_anonymous_gets_redirect(self):
        resp = self.client.post(
            reverse("notifications:push_subscribe"),
            data=json.dumps(VALID_SUB),
            content_type="application/json",
        )
        self.assertIn(resp.status_code, (302, 403))

    def test_anonymous_unsubscribe_gets_redirect(self):
        resp = self.client.post(
            reverse("notifications:push_unsubscribe"),
            data=json.dumps({"endpoint": "https://example.com/push"}),
            content_type="application/json",
        )
        self.assertIn(resp.status_code, (302, 403))


class TestPushSubscribe(TestCase):
    """POST /notifications/push/subscribe/ creates PushSubscription."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="pushuser", password="testpass123"
        )
        self.client.login(username="pushuser", password="testpass123")
        self.url = reverse("notifications:push_subscribe")

    def test_valid_subscribe_creates_record(self):
        resp = self.client.post(
            self.url,
            data=json.dumps(VALID_SUB),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertTrue(data["created"])
        self.assertEqual(PushSubscription.objects.filter(user=self.user).count(), 1)

    def test_duplicate_endpoint_updates_instead_of_creating(self):
        self.client.post(
            self.url,
            data=json.dumps(VALID_SUB),
            content_type="application/json",
        )
        # Second call with same endpoint
        resp = self.client.post(
            self.url,
            data=json.dumps(VALID_SUB),
            content_type="application/json",
        )
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertFalse(data["created"])
        self.assertEqual(PushSubscription.objects.filter(user=self.user).count(), 1)

    def test_invalid_json_returns_400(self):
        resp = self.client.post(
            self.url,
            data="not json",
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_missing_endpoint_returns_400(self):
        resp = self.client.post(
            self.url,
            data=json.dumps({"keys": VALID_SUB["keys"]}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_http_endpoint_rejected(self):
        bad = {**VALID_SUB, "endpoint": "http://insecure.com/push"}
        resp = self.client.post(
            self.url,
            data=json.dumps(bad),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_missing_keys_returns_400(self):
        resp = self.client.post(
            self.url,
            data=json.dumps({"endpoint": VALID_SUB["endpoint"], "keys": {}}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_subscription_stores_user_agent(self):
        self.client.post(
            self.url,
            data=json.dumps(VALID_SUB),
            content_type="application/json",
            HTTP_USER_AGENT="TestBrowser/1.0",
        )
        sub = PushSubscription.objects.get(user=self.user)
        self.assertEqual(sub.user_agent, "TestBrowser/1.0")


class TestPushUnsubscribe(TestCase):
    """POST /notifications/push/unsubscribe/ removes PushSubscription."""

    def setUp(self):
        self.user = User.objects.create_user(
            username="pushuser2", password="testpass123"
        )
        self.client.login(username="pushuser2", password="testpass123")
        self.url = reverse("notifications:push_unsubscribe")
        PushSubscription.objects.create(
            user=self.user,
            endpoint=VALID_SUB["endpoint"],
            p256dh_key=VALID_SUB["keys"]["p256dh"],
            auth_key=VALID_SUB["keys"]["auth"],
        )

    def test_unsubscribe_deletes_record(self):
        resp = self.client.post(
            self.url,
            data=json.dumps({"endpoint": VALID_SUB["endpoint"]}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["deleted"], 1)
        self.assertEqual(PushSubscription.objects.filter(user=self.user).count(), 0)

    def test_unsubscribe_nonexistent_returns_zero(self):
        resp = self.client.post(
            self.url,
            data=json.dumps({"endpoint": "https://other.example.com/push"}),
            content_type="application/json",
        )
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["deleted"], 0)

    def test_unsubscribe_missing_endpoint_returns_400(self):
        resp = self.client.post(
            self.url,
            data=json.dumps({}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_user_cannot_delete_other_users_subscription(self):
        other = User.objects.create_user(
            username="otheruser", password="testpass123"
        )
        PushSubscription.objects.create(
            user=other,
            endpoint="https://fcm.googleapis.com/fcm/send/other",
            p256dh_key="key",
            auth_key="auth",
        )
        # Try to delete other user's subscription
        resp = self.client.post(
            self.url,
            data=json.dumps({"endpoint": "https://fcm.googleapis.com/fcm/send/other"}),
            content_type="application/json",
        )
        data = resp.json()
        self.assertEqual(data["deleted"], 0)
        # Other user's sub still exists
        self.assertTrue(
            PushSubscription.objects.filter(user=other).exists()
        )
