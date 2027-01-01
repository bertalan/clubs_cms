"""In INSTALLED_APPS in the place of wagtail.users: the same app, with the pages of this site."""

from wagtail.users.apps import WagtailUsersAppConfig


class UsersConfig(WagtailUsersAppConfig):
    user_viewset = "apps.members.views_users.UserViewSet"
    group_viewset = "apps.members.views_users.GroupViewSet"
