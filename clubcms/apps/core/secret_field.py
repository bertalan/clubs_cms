"""
A model field for the key of an outside service that staff type in the admin.

    api_token = SecretField(context="apps.website.backups", blank=True)

The code reads and writes ``api_token`` as any text. The database holds it encrypted, and
the form of the admin never sends it back: see ``SecretInput``.
"""

import logging

from cryptography.fernet import InvalidToken
from django import forms
from django.db import migrations, models
from django.db.models import Value
from django.template.loader import render_to_string

from apps.core.encryption import decrypt, encrypt

logger = logging.getLogger(__name__)

# In front of every encrypted value. What does not have it was saved before the
# encryption, or by hand: it works, and the next save encrypts it.
MARK = "encrypted:"

# A shorter key shows no character of its own in the admin.
SHOW_END_FROM = 16


class Secret(str):
    """A key in clear. An error page or a log that shows the variable does not show it."""

    def __repr__(self):
        return "<secret>"


class UnreadableSecret(Secret):
    """
    A key that this server cannot decrypt: an empty text, as if nobody had typed it.

    It keeps what the database holds, so a save does not lose it and the earlier
    SECRET_KEY makes it work again.
    """

    def __new__(cls, stored):
        secret = super().__new__(cls)
        secret.stored = stored
        return secret

    def __repr__(self):
        return "<unreadable secret>"

    def __getnewargs__(self):
        return (self.stored,)


def is_unreadable(secret):
    return isinstance(secret, UnreadableSecret)


def end_of(secret):
    """The last characters, to tell a key from another, or nothing if it is short."""
    return str(secret)[-4:] if len(secret) >= SHOW_END_FROM else ""


class SecretInput(forms.PasswordInput):
    """
    An empty field, with a note that says if a key is saved.

    An empty field keeps the saved key. The box under it removes the key.
    """

    REMOVE = object()

    key_name = ""
    typed = removed = False

    class Media:
        css = {"all": ["css/admin_secret_input.css"]}

    def __init__(self, attrs=None):
        # With "off" a browser can still fill in the password of the person.
        super().__init__({"autocomplete": "new-password", **(attrs or {})})

    def value_from_datadict(self, data, files, name):
        value = super().value_from_datadict(data, files, name)
        self.typed = bool(value and value.strip())
        self.removed = f"{name}-remove" in data
        return self.REMOVE if self.removed and not self.typed else value

    def value_omitted_from_data(self, data, files, name):
        return (
            super().value_omitted_from_data(data, files, name)
            and f"{name}-remove" not in data
        )

    def use_required_attribute(self, initial):
        return super().use_required_attribute(initial) and not initial

    def render(self, name, value, attrs=None, renderer=None):
        """``value`` is the saved key, also when the form comes back with an error."""
        attrs = dict(attrs or {})
        something_saved = bool(value) or is_unreadable(value)
        note_id = ""
        if something_saved or self.typed:
            note_id = f"{attrs.get('id') or name}-note"
            described_by = [attrs.get("aria-describedby"), note_id]
            attrs["aria-describedby"] = " ".join(filter(None, described_by))
        return render_to_string(
            "admin/core/secret_input.html",
            {
                "input": super().render(name, None, attrs, renderer),
                "name": name,
                "note_id": note_id,
                "key_name": self.key_name,
                "saved": something_saved,
                "end": end_of(value or ""),
                "unreadable": is_unreadable(value),
                "typed": self.typed,
                "removed": self.removed,
                "can_remove": something_saved and not self.is_required,
            },
        )


class SecretFormField(forms.CharField):
    """Its clean value is the new key, an empty text to remove it, None to keep it."""

    widget = SecretInput

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.widget.key_name = self.label

    def clean(self, value):
        if value is SecretInput.REMOVE:
            return ""
        value = self.to_python(value)
        # If the field is required and nothing is saved, the model says so.
        self.run_validators(value)
        return Secret(value) if value else None

    def bound_data(self, data, initial):
        return initial

    def has_changed(self, initial, data):
        return data is SecretInput.REMOVE or bool(self.to_python(data))


class SecretField(models.TextField):
    """
    A text that is encrypted when it is saved and decrypted when it is read.

    ``context`` names the use: see ``apps.core.encryption``. The column has no limit,
    because the encrypted text is longer: ``max_length`` is for what people type.

    The database cannot search it: only the filter for an empty value works.
    """

    warned = False

    def __init__(self, *args, context, **kwargs):
        self.context = context
        super().__init__(*args, **kwargs)

    def deconstruct(self):
        name, path, args, kwargs = super().deconstruct()
        return name, path, args, {**kwargs, "context": self.context}

    def to_python(self, value):
        """Also reads a file of ``dumpdata``, where the value is encrypted."""
        value = super().to_python(value)
        if not value or isinstance(value, Secret):
            return value
        if not value.startswith(MARK):
            return Secret(value)
        try:
            return Secret(decrypt(value.removeprefix(MARK), self.context))
        except InvalidToken:
            if not self.warned:  # a page of the site can read the row at every visit
                self.warned = True
                logger.error(
                    "%s cannot be read: has SECRET_KEY changed? Type the key again in the "
                    "admin, or put the earlier value in SECRET_KEY_FALLBACKS.",
                    self,
                )
            return UnreadableSecret(value)

    def from_db_value(self, value, expression, connection):
        return self.to_python(value)

    def get_prep_value(self, value):
        value = super().get_prep_value(value)
        if is_unreadable(value):
            return value.stored
        return MARK + encrypt(value, self.context) if value else value

    def value_to_string(self, obj):
        """For ``dumpdata`` and for the revisions of Wagtail."""
        return self.get_prep_value(self.value_from_object(obj)) or ""

    def formfield(self, **kwargs):
        # Without the widget that an admin has for every other long text.
        return super().formfield(
            **{**kwargs, "form_class": SecretFormField, "widget": SecretInput}
        )

    def save_form_data(self, instance, data):
        if data is not None:
            super().save_form_data(instance, data)


def encrypt_saved_secrets(app_label, model_name):
    """
    A step of a migration, after the columns became a ``SecretField``: it encrypts what
    the rows hold in clear, and can run again. The way back writes the keys in clear.
    """

    def rows(apps, schema_editor):
        model = apps.get_model(app_label, model_name)
        names = [f.name for f in model._meta.fields if isinstance(f, SecretField)]
        return model._base_manager.using(schema_editor.connection.alias), names

    def forwards(apps, schema_editor):
        table, names = rows(apps, schema_editor)
        for row in table.only(*names):
            row.save(update_fields=names)

    def backwards(apps, schema_editor):
        table, names = rows(apps, schema_editor)
        for row in table.only(*names):
            keys = {name: getattr(row, name) for name in names}
            lost = [name for name, key in keys.items() if is_unreadable(key)]
            if lost:
                raise RuntimeError(
                    f"{app_label}.{model_name} {row.pk}: this SECRET_KEY does not read "
                    f"{', '.join(lost)}. Put the earlier value in SECRET_KEY_FALLBACKS, "
                    "or remove the key in the admin."
                )
            # As a Value of another field, or the update would encrypt them again.
            table.filter(pk=row.pk).update(
                **{name: Value(str(key), models.TextField()) for name, key in keys.items()}
            )

    return migrations.RunPython(forwards, backwards)
