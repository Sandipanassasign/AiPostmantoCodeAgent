"""
Unit tests for the SanitizerAgent.
Tests secret detection, PII redaction, and custom pattern support.
"""

import pytest

from postman_converter.agents.sanitizer import SanitizerAgent


# ── Fixtures ───────────────────────────────────────────────────────────

@pytest.fixture
def sanitizer():
    return SanitizerAgent()


@pytest.fixture
def sanitizer_no_pii():
    return SanitizerAgent(redact_pii=False)


@pytest.fixture
def sample_collection():
    """A minimal Postman collection with embedded secrets."""
    return {
        "info": {"name": "Test Collection"},
        "auth": {
            "type": "bearer",
            "bearer": [
                {
                    "key": "token",
                    "value": "eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.signature123",
                    "type": "string",
                }
            ],
        },
        "variable": [
            {"key": "baseUrl", "value": "https://api.gdbank.com"},
            {"key": "api_key", "value": "sk-1234567890abcdef1234567890abcdef"},
            {"key": "client_secret", "value": "super-secret-value-12345"},
        ],
        "item": [
            {
                "name": "Get Accounts",
                "request": {
                    "method": "GET",
                    "url": "{{baseUrl}}/api/accounts",
                    "header": [
                        {"key": "Authorization", "value": "Bearer eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.sig"},
                        {"key": "X-Custom", "value": "safe-value"},
                    ],
                },
            }
        ],
    }


# ── Secret Key Detection Tests ─────────────────────────────────────────

class TestSecretKeyDetection:
    def test_redacts_password_key(self, sanitizer):
        data = {"password": "my-pass-123"}
        result = sanitizer.sanitize_collection(data)
        assert result["password"] == "{{REDACTED}}"

    def test_redacts_api_key(self, sanitizer):
        data = {"api_key": "key-123", "api-key": "key-456"}
        result = sanitizer.sanitize_collection(data)
        assert result["api_key"] == "{{REDACTED}}"
        assert result["api-key"] == "{{REDACTED}}"

    def test_redacts_client_secret(self, sanitizer):
        data = {"client_secret": "cs-12345"}
        result = sanitizer.sanitize_collection(data)
        assert result["client_secret"] == "{{REDACTED}}"

    def test_redacts_bearer_key(self, sanitizer):
        data = {"bearer": "tok-12345"}
        result = sanitizer.sanitize_collection(data)
        assert result["bearer"] == "{{REDACTED}}"

    def test_preserves_safe_keys(self, sanitizer):
        data = {"name": "Test", "method": "GET", "url": "https://api.example.com"}
        result = sanitizer.sanitize_collection(data)
        assert result == data

    def test_redacts_banking_pii_keys(self, sanitizer):
        data = {
            "account_number": "123456789",
            "routing_number": "021000021",
            "card_number": "4111111111111111",
            "cvv": "123",
            "ssn": "123-45-6789",
        }
        result = sanitizer.sanitize_collection(data)
        for key in data:
            assert result[key] == "{{REDACTED}}", f"Key {key} was not redacted"


# ── Secret Value Detection Tests ───────────────────────────────────────

class TestSecretValueDetection:
    def test_redacts_jwt_token(self, sanitizer):
        data = {
            "value": "eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.sig123"
        }
        result = sanitizer.sanitize_collection(data)
        assert "eyJ" not in result["value"]

    def test_redacts_bearer_prefix_in_value(self, sanitizer):
        data = {"header": "Bearer abc123def456ghi789jkl012mno345"}
        result = sanitizer.sanitize_collection(data)
        assert "abc123" not in result["header"]

    def test_redacts_aws_key_pattern(self, sanitizer):
        data = {"id": "AKIAIOSFODNN7EXAMPLE"}
        result = sanitizer.sanitize_collection(data)
        assert "AKIA" not in result["id"]


# ── PII Detection Tests ───────────────────────────────────────────────

class TestPIIDetection:
    def test_redacts_email(self, sanitizer):
        data = {"contact": "john.doe@gdbank.com"}
        result = sanitizer.sanitize_collection(data)
        assert "@gdbank.com" not in result["contact"]

    def test_redacts_ssn(self, sanitizer):
        data = {"info": "SSN is 123-45-6789"}
        result = sanitizer.sanitize_collection(data)
        assert "123-45-6789" not in result["info"]

    def test_redacts_credit_card(self, sanitizer):
        data = {"card": "4111 1111 1111 1111"}
        result = sanitizer.sanitize_collection(data)
        assert "4111" not in result["card"]

    def test_skips_pii_when_disabled(self, sanitizer_no_pii):
        data = {"contact": "john.doe@gdbank.com"}
        result = sanitizer_no_pii.sanitize_collection(data)
        assert "john.doe@gdbank.com" in result["contact"]


# ── Nested Structure Tests ─────────────────────────────────────────────

class TestNestedStructures:
    def test_redacts_deeply_nested_secret(self, sanitizer):
        data = {
            "level1": {
                "level2": {
                    "level3": {
                        "password": "deep-secret"
                    }
                }
            }
        }
        result = sanitizer.sanitize_collection(data)
        assert result["level1"]["level2"]["level3"]["password"] == "{{REDACTED}}"

    def test_redacts_secrets_in_list(self, sanitizer):
        data = {
            "items": [
                {"api_key": "key1"},
                {"api_key": "key2"},
                {"name": "safe"},
            ]
        }
        result = sanitizer.sanitize_collection(data)
        assert result["items"][0]["api_key"] == "{{REDACTED}}"
        assert result["items"][1]["api_key"] == "{{REDACTED}}"
        assert result["items"][2]["name"] == "safe"


# ── Full Collection Tests ──────────────────────────────────────────────

class TestFullCollectionSanitization:
    def test_sanitize_sample_collection(self, sanitizer, sample_collection):
        result = sanitizer.sanitize_collection(sample_collection)

        # client_secret should be redacted
        for var in result["variable"]:
            if var["key"] == "client_secret":
                assert var["value"] == "{{REDACTED}}"

        # Findings should be recorded
        assert len(sanitizer.findings) > 0

    def test_original_unchanged(self, sanitizer, sample_collection):
        """Sanitizer should not mutate the input."""
        import copy
        original = copy.deepcopy(sample_collection)
        sanitizer.sanitize_collection(sample_collection)
        assert sample_collection == original

    def test_findings_audit_trail(self, sanitizer, sample_collection):
        sanitizer.sanitize_collection(sample_collection)
        findings = sanitizer.findings
        assert isinstance(findings, list)
        for f in findings:
            assert "path" in f
            assert "type" in f
            assert "preview" in f


# ── Custom Pattern Tests ───────────────────────────────────────────────

class TestCustomPatterns:
    def test_custom_key_pattern(self):
        sanitizer = SanitizerAgent(custom_patterns=[r"internal_id"])
        data = {"internal_id": "INT-12345", "name": "safe"}
        result = sanitizer.sanitize_collection(data)
        assert result["internal_id"] == "{{REDACTED}}"
        assert result["name"] == "safe"


# ── JSON String Sanitization ──────────────────────────────────────────

class TestJsonStringSanitization:
    def test_sanitize_valid_json_string(self, sanitizer):
        raw = '{"password": "secret123"}'
        result = sanitizer.sanitize_json_string(raw)
        import json
        parsed = json.loads(result)
        assert parsed["password"] == "{{REDACTED}}"

    def test_sanitize_invalid_json_with_secrets(self, sanitizer):
        raw = "Token: Bearer abc123def456ghi789jkl012mno345pqr678"
        result = sanitizer.sanitize_json_string(raw)
        assert "abc123" not in result
