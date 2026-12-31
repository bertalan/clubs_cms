"""The privacy choices of a helper."""

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError

from apps.mutual_aid.models import AidPrivacySettings

User = get_user_model()


@pytest.mark.django_db
class TestAidPrivacySettings:
    """Tests for AidPrivacySettings model."""

    def test_privacy_defaults_all_false(self):
        """All show_* fields should default to False."""
        user = User.objects.create_user(
            username="privacyuser", password="testpass123!"
        )
        privacy = AidPrivacySettings.objects.create(user=user)

        assert privacy.show_phone_on_aid is False
        assert privacy.show_mobile_on_aid is False
        assert privacy.show_whatsapp_on_aid is False
        assert privacy.show_email_on_aid is False
        assert privacy.show_exact_location is False
        assert privacy.show_photo_on_aid is False
        assert privacy.show_bio_on_aid is False
        assert privacy.show_hours_on_aid is False

    def test_privacy_one_to_one_with_user(self):
        """Each user can have at most one privacy settings record."""
        user = User.objects.create_user(
            username="onetooneuser", password="testpass123!"
        )
        AidPrivacySettings.objects.create(user=user)

        with pytest.raises(IntegrityError):
            AidPrivacySettings.objects.create(user=user)
