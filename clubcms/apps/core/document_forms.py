"""The documents that the staff upload: which kinds of file the site takes."""

from django.core.validators import FileExtensionValidator
from django.utils.text import format_lazy
from django.utils.translation import gettext_lazy as _
from wagtail.documents.forms import BaseDocumentForm

# Not WAGTAILDOCS_EXTENSIONS: Wagtail looks at it also when only the title changes, so a
# document of another kind that is already on the site could not be changed any more.
KINDS = (
    "pdf", "doc", "docx", "odt", "rtf", "txt",
    "xls", "xlsx", "ods", "csv", "ppt", "pptx", "odp",
    "jpg", "jpeg", "png", "webp", "svg", "eps",
    "otf", "ttf", "woff2",
    "gpx", "kml", "ics", "mp3", "mp4", "zip",
)
_KINDS_TO_READ = ", ".join(KINDS).upper()


class DocumentForm(BaseDocumentForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "file" in self.fields:
            field = self.fields["file"]
            kinds = format_lazy(_("The site takes these kinds of file: {kinds}."), kinds=_KINDS_TO_READ)
            field.help_text = format_lazy("{} {}", kinds, field.help_text) if field.help_text else kinds

    def clean_file(self):
        file = self.cleaned_data["file"]
        if "file" in self.changed_data:
            message = _("The site does not take files of this kind. It takes: %(allowed_extensions)s.")
            FileExtensionValidator(KINDS, message)(file)
        return file
