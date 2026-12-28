"""Password hashing and opaque session credentials using established libraries."""
import hashlib
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

HASHER = PasswordHasher()
SESSION_COOKIE = 'j8buddies_session'
SESSION_LIFETIME = 7 * 24 * 60 * 60


def hash_password(password):
    return HASHER.hash(password)


def verify_password(stored_hash, password):
    try:
        return HASHER.verify(stored_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def token_digest(token):
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def new_token():
    return secrets.token_urlsafe(32)
