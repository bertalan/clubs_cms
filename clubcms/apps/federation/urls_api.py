"""
Federation API URL patterns.

Included at /api/federation/ when FEDERATION_ENABLED is True.
"""

from django.urls import path

from apps.federation.api.views import (
    FederationAidAreasAPIView,
    FederationEventsAPIView,
    FederationInterestAPIView,
)

app_name = "federation_api"

urlpatterns = [
    path("events/", FederationEventsAPIView.as_view(), name="events"),
    path("interest/", FederationInterestAPIView.as_view(), name="interest"),
    path("aid-areas/", FederationAidAreasAPIView.as_view(), name="aid_areas"),
]
