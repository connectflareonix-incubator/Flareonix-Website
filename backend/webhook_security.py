"""Narrow URL policy for the Flareonix Zapier Catch Hook integration."""
from urllib.parse import urlsplit


_ALLOWED_HOST = "hooks.zapier.com"


def is_allowed_zapier_webhook_url(value: object) -> bool:
    """Accept only HTTPS URLs on Zapier's official Catch Hook host.

    URL path and query are provider-issued identifiers/signatures, so preserve
    them. Reject credentials, non-default ports, fragments, control characters,
    whitespace, malformed authorities, and lookalike hostnames.
    """
    if not isinstance(value, str) or not value or len(value) > 2048:
        return False
    if any(ord(char) < 0x21 or ord(char) == 0x7F for char in value):
        return False
    try:
        parsed = urlsplit(value)
        if parsed.scheme.lower() != "https":
            return False
        if parsed.hostname is None or parsed.hostname.lower().rstrip(".") != _ALLOWED_HOST:
            return False
        if parsed.username is not None or parsed.password is not None:
            return False
        if parsed.port not in (None, 443):
            return False
        if parsed.fragment:
            return False
        path_parts = parsed.path.split("/")
        if (
            len(path_parts) not in (5, 6)
            or path_parts[0] != ""
            or path_parts[1] != "hooks"
            or path_parts[2] != "catch"
            or not path_parts[3]
            or not path_parts[4]
            or (len(path_parts) == 6 and path_parts[5] != "")
        ):
            return False
        return True
    except (ValueError, UnicodeError):
        return False
