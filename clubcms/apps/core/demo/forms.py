"""The form of the documents in the admin of a demo site: it says how large they can be."""

from apps.core import document_forms
from apps.core.demo import uploads


class DocumentForm(document_forms.DocumentForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "file" in self.fields:
            field = self.fields["file"]
            field.help_text = uploads.help_for_files(field.help_text)
