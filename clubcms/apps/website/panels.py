"""Custom Wagtail admin panels for the website app."""

from wagtail.admin.panels import MultiFieldPanel, Panel

from apps.website.functions import is_on


class FunctionPanel(MultiFieldPanel):
    """Fields that an editor sees only while their function is on."""

    def __init__(self, *args, function=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.function = function

    def clone_kwargs(self):
        return {**super().clone_kwargs(), "function": self.function}

    class BoundPanel(MultiFieldPanel.BoundPanel):
        def is_shown(self):
            return is_on(self.panel.function, self.request) and super().is_shown()


class PendingCoverPanel(Panel):
    """The cover image sent with a contribution, until the page is published."""

    class BoundPanel(Panel.BoundPanel):
        template_name = "admin/website/panels/pending_cover.html"

        def is_shown(self):
            return self.upload is not None

        @property
        def upload(self):
            from apps.website.models.uploads import PhotoUpload

            if not self.instance.pk:
                return None
            pending = PhotoUpload.objects.pending().exclude(file="")
            return pending.filter(page=self.instance.pk).first()

        def get_context_data(self, parent_context=None):
            from apps.website.models import GalleryPage
            from apps.website.models.uploads import is_photo_moderator

            context = super().get_context_data(parent_context)
            context["upload"] = self.upload
            if is_photo_moderator(self.request.user):
                gallery = GalleryPage.objects.live().first()
                if gallery and gallery.url:
                    context["queue_url"] = gallery.url + gallery.reverse_subpage(
                        "moderation_queue"
                    )
            return context


class OriginalEventPanel(Panel):
    """On a translated event: the original page decides dates, places and prices."""

    class BoundPanel(Panel.BoundPanel):
        template_name = "admin/website/panels/original_event.html"

        def is_shown(self):
            return self.instance.original != self.instance

        def get_context_data(self, parent_context=None):
            context = super().get_context_data(parent_context)
            original = self.instance.original
            context["original"] = original
            context["language"] = original.locale.get_display_name()
            context["can_edit"] = original.permissions_for_user(self.request.user).can_edit()
            return context
