"""
Shared WCAG 2.2 form helpers for ClubCMS.

Provides CSS class mapping, autocomplete attributes, and aria-*
enhancements that can be applied to any Django ModelForm.

Extracted from apps/events/forms.py to be reused across all apps.
"""

from django import forms

# ---------------------------------------------------------------------------
# WCAG 2.2 helpers
# ---------------------------------------------------------------------------

# Map field names to HTML autocomplete attribute values
_AUTOCOMPLETE_MAP = {
    # Event registration fields
    "first_name": "given-name",
    "last_name": "family-name",
    "email": "email",
    "passenger_email": "email",
    "passenger_first_name": "given-name",
    "passenger_last_name": "family-name",
    "passenger_phone": "tel",
    # Member profile fields
    "phone": "tel",
    "mobile": "tel",
    "address": "street-address",
    "city": "address-level2",
    "postal_code": "postal-code",
    "country": "country",
    # Signup / auth fields
    "username": "username",
    "display_name": "nickname",
    "password1": "new-password",
    "password2": "new-password",
    # Someone else's contact
    "passenger_emergency_contact": "off",
    # Contact fields (mutual aid)
    "requester_name": "name",
    "requester_phone": "tel",
    "requester_email": "email",
}

# CSS class for each widget type
_CSS_CLASS_MAP = {
    forms.TextInput: "form-input",
    forms.EmailInput: "form-input",
    forms.NumberInput: "form-input",
    forms.DateInput: "form-input",
    forms.Textarea: "form-textarea",
    forms.Select: "form-select",
    forms.CheckboxInput: "form-check-input",
}


class SaveOwnFieldsMixin:
    """
    A model form that writes only the columns of its own fields.

    A plain ``save()`` writes the whole row as it was when the page loaded it, and undoes
    in silence what somebody else changed since then.

    A field that ``clean()`` takes out of ``cleaned_data`` is not written.
    """

    #: Columns that the form fills without a field of the same name.
    other_columns = ()

    def save(self, commit=True):
        instance = super().save(commit=False)
        if commit:
            if instance._state.adding:
                instance.save()
            else:
                own = {
                    column.name
                    for column in instance._meta.concrete_fields
                    if column.name in self.cleaned_data or getattr(column, "auto_now", False)
                }
                instance.save(update_fields=own.union(self.other_columns))
            self.save_m2m()
        return instance


def _apply_wcag_attrs(form):
    """
    Apply WCAG 2.2 attributes to all fields in a form.

    - aria-required="true" on required fields
    - autocomplete on personal-data fields
    - CSS classes on widgets

    Django writes aria-describedby, with the ids of the help and of the errors
    that includes/_form_field.html gives.
    """
    for name, field in form.fields.items():
        widget = field.widget
        attrs = widget.attrs

        # aria-required
        if field.required:
            attrs["aria-required"] = "true"

        # autocomplete
        if name in _AUTOCOMPLETE_MAP:
            attrs["autocomplete"] = _AUTOCOMPLETE_MAP[name]

        # CSS classes
        widget_type = type(widget)
        if widget_type in _CSS_CLASS_MAP:
            existing = attrs.get("class", "")
            css_class = _CSS_CLASS_MAP[widget_type]
            if css_class not in existing:
                attrs["class"] = f"{existing} {css_class}".strip()
