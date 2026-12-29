"""Custom Wagtail admin panels for the website app."""

from wagtail.admin.panels import Panel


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

            context = super().get_context_data(parent_context)
            context["upload"] = self.upload
            if self.request.user.is_staff:
                gallery = GalleryPage.objects.live().first()
                if gallery and gallery.url:
                    context["queue_url"] = gallery.url + gallery.reverse_subpage(
                        "moderation_queue"
                    )
            return context
