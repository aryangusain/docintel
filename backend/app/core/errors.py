"""Typed domain exceptions. HTTP mapping lives in ``app.api.errors``."""


class AuthenticationError(Exception):
    """Credentials are missing or invalid. The message is an internal reason, never a token."""
