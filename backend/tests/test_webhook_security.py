"""Unit tests for the Zapier-only outbound webhook URL policy."""
import pytest

from webhook_security import is_allowed_zapier_webhook_url


@pytest.mark.parametrize("url", [
    "https://hooks.zapier.com/hooks/catch/123456/abcdef/",
    "https://HOOKS.ZAPIER.COM/hooks/catch/123456/abcdef/",
    "https://hooks.zapier.com:443/hooks/catch/123456/abcdef/?key=value",
])
def test_accepts_zapier_catch_hook_urls(url):
    assert is_allowed_zapier_webhook_url(url) is True


@pytest.mark.parametrize("url", [
    "",
    None,
    123,
    "PLACEHOLDER_REPLACE_WITH_ZAPIER_URL",
    "http://hooks.zapier.com/hooks/catch/123456/abcdef/",
    "//hooks.zapier.com/hooks/catch/123456/abcdef/",
    "https://hooks.zapier.com.evil.example/hooks/catch/123456/abcdef/",
    "https://evil.example/hooks/catch/123456/abcdef/",
    "https://hooks.zapier.com@evil.example/hooks/catch/123456/abcdef/",
    "https://user:pass@hooks.zapier.com/hooks/catch/123456/abcdef/",
    "https://hooks.zapier.com:8443/hooks/catch/123456/abcdef/",
    "https://hooks.zapier.com/hooks/catch/",
    "https://hooks.zapier.com/hooks/catch/123456/abcdef/#fragment",
    " https://hooks.zapier.com/hooks/catch/123456/abcdef/",
    "https://hooks.zapier.com/hooks/catch/123456/abcdef/\n",
    "https://127.0.0.1/hooks/catch/123456/abcdef/",
    "https://[::1]/hooks/catch/123456/abcdef/",
])
def test_rejects_unsafe_or_malformed_urls(url):
    assert is_allowed_zapier_webhook_url(url) is False


def test_rejects_overlong_url():
    assert is_allowed_zapier_webhook_url(
        "https://hooks.zapier.com/hooks/catch/" + ("a" * 2050)
    ) is False
