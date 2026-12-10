"""Small, side-effect-free validation helpers for Cloudflare Turnstile."""
from typing import Any, Iterable


def valid_turnstile_result(
    result: Any,
    allowed_hostnames: Iterable[str],
    expected_action: str = "admin_password_reset",
) -> bool:
    """Accept only a successful Turnstile result for an allowed host and action."""
    if not isinstance(result, dict) or result.get("success") is not True:
        return False
    hostname = result.get("hostname")
    action = result.get("action")
    if not isinstance(hostname, str) or not isinstance(action, str):
        return False
    normalized_hosts = {
        host.strip().lower().rstrip(".")
        for host in allowed_hostnames
        if isinstance(host, str) and host.strip()
    }
    return (
        hostname.strip().lower().rstrip(".") in normalized_hosts
        and action == expected_action
    )
