from unittest.mock import patch

from bs4 import BeautifulSoup
from django.core.management import call_command
from django.test import TestCase

from wagtail.models import Site

from apps.website.models import HomePage, PartnerPage, SiteSettings


def _noop_members(self):
    return []


def _noop_aid(self, members):
    pass


class HomePageIntroTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        call_command("build_demo_db", lang="en", verbosity=0)
        with (
            patch("apps.core.demo.loader.DemoLoader._load_members", _noop_members),
            patch("apps.core.demo.loader.DemoLoader._load_aid_requests", _noop_aid),
        ):
            call_command("load_demo", lang="en", primary=True, flush=True, apply=True, verbosity=0)

    def test_opening_streamfield_blocks_are_promoted(self):
        page = HomePage.objects.live().first()

        intro = page.home_intro_section

        self.assertTrue(intro["enabled"])
        self.assertEqual(intro["rich_text"].block_type, "rich_text")
        self.assertEqual(intro["stats"].block_type, "stats")
        self.assertEqual(intro["cta"].block_type, "cta")
        self.assertEqual(page.remaining_body_blocks, [])

    def test_homepage_renders_spotlight_section(self):
        response = self.client.get("/en/", follow=True)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "page-home__spotlight")
        self.assertContains(response, 'class="home-body"')
        self.assertContains(response, "Welcome to Moto Club Aquile Rosse")
        self.assertContains(response, "Join Us")
        self.assertContains(response, "250+")

        content = response.content.decode()
        self.assertLess(content.find('class="home-partners'), content.find('page-home__spotlight'))

    def test_a_partner_without_logo_shows_its_first_letter(self):
        PartnerPage.objects.update(logo=None)

        response = self.client.get("/en/", follow=True)

        page = BeautifulSoup(response.content, "html.parser")
        cards = page.select(".home-partners__card")
        self.assertTrue(cards)
        for card in cards:
            name = card.select_one(".home-partners__card-name").get_text(strip=True)
            initial = card.select_one(".home-partners__card-initial")
            self.assertEqual(initial.get_text(strip=True), name[0].upper())
            # The name is next to it: a screen reader would read "G Garage".
            self.assertEqual(initial["aria-hidden"], "true")

    def test_spotlight_renders_for_each_theme(self):
        site = Site.objects.filter(is_default_site=True).first()
        settings = SiteSettings.for_site(site)

        for theme in ["velocity", "heritage", "terra", "zen", "clubs", "tricolore"]:
            settings.theme = theme
            settings.save()

            response = self.client.get("/en/", follow=True)

            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "page-home__spotlight")