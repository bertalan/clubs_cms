"""What the pages of two-step verification say about a person."""

from allauth.mfa.models import Authenticator
from django import template

from apps.members import two_step as rules

register = template.Library()


@register.simple_tag(takes_context=True)
def two_step(context, user=None):
    """
    About who is logged in, or about ``user``: at login the page of the second step
    knows the person, who is not logged in yet.
    """
    request = context["request"]
    user = user or request.user
    types = list(Authenticator.objects.filter(user=user).values_list("type", flat=True))
    return {
        "has_app": rules.APP in types,
        "has_passkey": rules.PASSKEY in types,
        "is_last_passkey": types.count(rules.PASSKEY) == 1,
        "is_on": rules.APP in types or rules.PASSKEY in types,
        "is_required": rules.is_required(user),
        "against": rules.reason_against(user),
        "next": request.session.get(rules.NEXT, ""),
    }


@register.simple_tag
def passkeys_of(methods):
    return [method.wrap() for method in methods]


@register.filter
def in_groups(text):
    """Groups of four, easier to read and to copy by hand. The site ignores the spaces."""
    return " ".join(text[i : i + 4] for i in range(0, len(text), 4))
