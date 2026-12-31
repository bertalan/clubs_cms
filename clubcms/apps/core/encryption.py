"""
Encryption of the few secrets that the site must be able to read again.

The key comes from SECRET_KEY, which is only on the server: a copy of the database alone
does not open them. SECRET_KEY_FALLBACKS keeps open what an earlier key closed.
"""

import base64

from cryptography.fernet import Fernet, MultiFernet
from django.conf import settings
from django.utils.crypto import salted_hmac


def encrypt(text, context):
    """
    ``context`` names the use, such as "apps.members.two_step". Each one has a key of its
    own. A new name makes what is already saved unreadable.
    """
    return _cipher(context).encrypt(text.encode()).decode()


def decrypt(token, context):
    """Raise ``cryptography.fernet.InvalidToken`` if no key of the server opens it."""
    return _cipher(context).decrypt(token.encode()).decode()


def _cipher(context):
    return MultiFernet(
        Fernet(
            base64.urlsafe_b64encode(
                salted_hmac(context, "", secret=key, algorithm="sha256").digest()
            )
        )
        for key in [settings.SECRET_KEY, *settings.SECRET_KEY_FALLBACKS]
    )
