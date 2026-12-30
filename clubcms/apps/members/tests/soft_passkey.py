"""A passkey in software: it answers the site as the browser and a phone would."""

import json
import os
import re
from hashlib import sha256

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.hashes import SHA256
from fido2 import cbor
from fido2.cose import ES256
from fido2.utils import websafe_encode

USER_PRESENT, USER_VERIFIED, HAS_KEY = 0x01, 0x04, 0x40


def page_data(html):
    """What the page gives to its passkey script."""
    return json.loads(re.search(r'<script id="js_data"[^>]*>(.*?)</script>', html, re.S)[1])


class SoftPasskey:
    def __init__(self, host):
        self.host = host
        self.origin = f"https://{host}"
        self.id = os.urandom(16)
        self.key = ec.generate_private_key(ec.SECP256R1())

    def create(self, html):
        """The answer to a page that adds a passkey, as text for its hidden field."""
        options = page_data(html)["creation_options"]["publicKey"]
        assert options["rp"]["id"] == self.host
        public_key = cbor.encode(dict(ES256.from_cryptography_key(self.key.public_key())))
        data = self._data(
            USER_PRESENT | USER_VERIFIED | HAS_KEY,
            bytes(16) + len(self.id).to_bytes(2, "big") + self.id + public_key,
        )
        attestation = cbor.encode({"fmt": "none", "attStmt": {}, "authData": data})
        client = self._client("webauthn.create", options["challenge"])
        return self._answer(clientDataJSON=client, attestationObject=attestation)

    def get(self, html):
        """The answer to a page that asks for a passkey."""
        options = page_data(html)["request_options"]["publicKey"]
        data = self._data(USER_PRESENT | USER_VERIFIED)
        client = self._client("webauthn.get", options["challenge"])
        signature = self.key.sign(data + sha256(client).digest(), ec.ECDSA(SHA256()))
        return self._answer(clientDataJSON=client, authenticatorData=data, signature=signature)

    def _client(self, kind, challenge):
        return json.dumps(
            {"type": kind, "challenge": challenge, "origin": self.origin}
        ).encode()

    def _data(self, flags, key=b""):
        return sha256(self.host.encode()).digest() + bytes([flags]) + bytes(4) + key

    def _answer(self, **response):
        encoded = websafe_encode(self.id)
        return json.dumps(
            {
                "id": encoded,
                "rawId": encoded,
                "type": "public-key",
                "response": {name: websafe_encode(value) for name, value in response.items()},
                "clientExtensionResults": {},
            }
        )
