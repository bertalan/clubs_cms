"""The page of the admin that uploads several images at a time."""

import secrets

from django.http import JsonResponse
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.html import format_html
from django.utils.translation import gettext as _
from wagtail.images.views import multiple

from apps.core.held_photos import STOP, HeldPhoto, delete_used


class AddImagesView(multiple.AddView):
    """
    The view of Wagtail, with the question about a photo that would lose something.

    The other forms of the admin show it by themselves, with the file field. Here
    each file has its own answer: the script of the page puts the "error message"
    in the row of the file, sends every form in it, and replaces it with ``form``.
    """

    def get_invalid_response_data(self, form):
        if not form.fields["file"].widget.held:
            return super().get_invalid_response_data(form)
        return {"success": False, "error_message": self._question(form)}

    def post(self, request):
        if "file-held" not in request.POST:
            return super().post(request)
        form = self.get_upload_form_class()(
            request.POST, request.FILES, user=request.user
        )
        photo = form["file"].data
        if isinstance(photo, HeldPhoto) and photo.choice == STOP:
            text = format_html("<p>{}</p>", _("The file was not uploaded."))
            return JsonResponse({"success": False, "form": text})
        if not form.is_valid():
            return JsonResponse({"success": False, "form": self._question(form)})
        image = self.save_object(form)
        return JsonResponse({"success": True, self.context_object_id_name: image.pk})

    def save_object(self, form):
        image = super().save_object(form)  # with form.save(commit=False)
        delete_used(form)
        return image

    def _question(self, form):
        # The answers for several files are in the same page.
        form.auto_id = f"id_{secrets.token_hex(4)}_%s"
        return render_to_string(
            "admin/core/held_image_form.html",
            {"form": form, "action": reverse("wagtailimages:add_multiple")},
            request=self.request,
        )
