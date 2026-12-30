"""What the pages of a demo site say more than the ones of a club."""

from django import template

from apps.core.mail import email_note

register = template.Library()

# After a text that promises an email.
register.simple_tag(email_note, name="email_note")
