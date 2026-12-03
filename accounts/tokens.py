import hashlib
import hmac
import secrets

from django.conf import settings


ACCESS_CODE_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"


def digest_token(token):
    return hmac.new(
        settings.SECRET_KEY.encode("utf-8"),
        token.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def generate_access_code(length=8):
    return "".join(secrets.choice(ACCESS_CODE_ALPHABET) for _ in range(length))


def generate_invitation_token():
    return secrets.token_urlsafe(32)
