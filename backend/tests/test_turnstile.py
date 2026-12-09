"""Unit tests for the side-effect-free Turnstile response validator."""

from turnstile import valid_turnstile_result


def _valid_result(**overrides):
    result = {
        "success": True,
        "hostname": "preview.flareonix.in",
        "action": "admin_password_reset",
    }
    result.update(overrides)
    return result


def test_accepts_successful_matching_challenge():
    assert valid_turnstile_result(
        _valid_result(), {"preview.flareonix.in"}
    ) is True


def test_rejects_unsuccessful_challenge():
    assert valid_turnstile_result(
        _valid_result(success=False), {"preview.flareonix.in"}
    ) is False


def test_rejects_unapproved_hostname():
    assert valid_turnstile_result(
        _valid_result(hostname="attacker.example"), {"preview.flareonix.in"}
    ) is False


def test_rejects_unexpected_action():
    assert valid_turnstile_result(
        _valid_result(action="login"), {"preview.flareonix.in"}
    ) is False


def test_rejects_malformed_provider_payloads():
    for payload in (None, [], "success", {}, {"success": True},
                    {"success": True, "hostname": 123, "action": "admin_password_reset"}):
        assert valid_turnstile_result(payload, {"preview.flareonix.in"}) is False


def test_normalizes_hostname_case_and_trailing_dot():
    assert valid_turnstile_result(
        _valid_result(hostname="PREVIEW.FLAREONIX.IN."),
        {"Preview.Flareonix.in."},
    ) is True
