"""
Tests for security fixes: access control.

SEC-3: HelperDetailView requires active membership.
"""

from datetime import date, timedelta

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse

User = get_user_model()


@pytest.mark.django_db
class TestHelperDetailAccess:
    """SEC-3: HelperDetailView requires active membership."""

    @pytest.fixture(autouse=True)
    def _setup_aid_page(self, all_functions_on):
        """Create a MutualAidPage in the Wagtail page tree with a Site."""
        from wagtail.models import Page, Site

        from apps.mutual_aid.models import MutualAidPage

        root = Page.objects.filter(depth=1).first()
        if not root:
            root = Page.add_root(title="Root")
        # Use an existing depth-2 page or create one
        home = Page.objects.filter(depth=2).first()
        if not home:
            home = Page(title="Test Home", slug="test-home")
            root.add_child(instance=home)
        Site.objects.update_or_create(
            hostname="localhost",
            defaults={"root_page": home, "is_default_site": True},
        )
        self.aid_page = MutualAidPage(title="Mutual Aid", slug="mutual-aid")
        home.add_child(instance=self.aid_page)
        self.aid_page.save_revision().publish()

    def _helper_url(self, helper):
        return self.aid_page.url + self.aid_page.reverse_subpage(
            "helper_detail", kwargs={"pk": helper.pk}
        )

    def _create_helper(self):
        """Create a user who is available as a helper."""
        return User.objects.create_user(
            username="helper1",
            password="testpass123!",
            aid_available=True,
            aid_location_city="Rome",
            membership_expiry=date.today() + timedelta(days=365),
        )

    def test_anonymous_redirected_to_login(self, client):
        """Anonymous user is redirected to login."""
        helper = self._create_helper()
        response = client.get(self._helper_url(helper))
        assert response.status_code == 302
        assert "login" in response.url or "account" in response.url

    @pytest.mark.parametrize("days", [None, -1])
    def test_who_is_not_a_member_gets_the_open_form(self, client, days):
        """No active membership: the form open to everybody, with the emergency numbers."""
        helper = self._create_helper()
        viewer = User.objects.create_user(
            username="nonmember", password="testpass123!",
            membership_expiry=days and date.today() + timedelta(days=days),
        )
        client.force_login(viewer)
        response = client.get(self._helper_url(helper), follow=True)
        assert response.redirect_chain[-1][0].endswith("/ask/")
        content = response.content.decode()
        assert "helper-detail__profile" not in content
        assert "helper-detail__emergency" in content

    def test_active_member_gets_200(self, client):
        """Active member gets 200."""
        helper = self._create_helper()
        viewer = User.objects.create_user(
            username="active", password="testpass123!",
            membership_expiry=date.today() + timedelta(days=30),
        )
        client.force_login(viewer)
        response = client.get(self._helper_url(helper))
        assert response.status_code == 200
