"""
Sanitizer Agent — scrubs secrets, tokens, and PII from Postman collections
before any data reaches the LLM. Banking-grade security for GD Bank VDI.
"""

from __future__ import annotations

import re
import json
import logging
from copy import deepcopy
from typing import Any


logger = logging.getLogger(__name__)


# ── Patterns that indicate secrets ─────────────────────────────────────

_SECRET_KEY_PATTERNS: list[re.Pattern] = [
    re.compile(p, re.IGNORECASE)
    for p in [
        r"password",
        r"passwd",
        r"secret",
        r"api[_-]?key",
        r"access[_-]?key",
        r"auth[_-]?token",
        r"bearer",
        r"client[_-]?secret",
        r"private[_-]?key",
        r"credential",
        r"ssn",
        r"social[_-]?security",
        r"account[_-]?number",
        r"routing[_-]?number",
        r"card[_-]?number",
        r"\bcvv\b",
        r"\bpin\b",
    ]
]

_SECRET_VALUE_PATTERNS: list[re.Pattern] = [
    re.compile(p)
    for p in [
        # JWT tokens (3 base64 segments separated by dots)
        r"eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]+",
        # Bearer tokens
        r"Bearer\s+[A-Za-z0-9_\-\.]+",
        # AWS keys
        r"AKIA[0-9A-Z]{16}",
        # Generic long hex strings (possible tokens)
        r"[0-9a-fA-F]{32,}",
        # Base64 encoded strings (> 40 chars)
        r"[A-Za-z0-9+/]{40,}={0,2}",
    ]
]

_PII_PATTERNS: dict[str, re.Pattern] = {
    "email": re.compile(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+"),
    "ssn": re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
    "phone": re.compile(r"\b\d{3}[-.]?\d{3}[-.]?\d{4}\b"),
    "card_number": re.compile(r"\b\d{4}[- ]?\d{4}[- ]?\d{4}[- ]?\d{4}\b"),
}

_REDACTED = "{{REDACTED}}"


class SanitizerAgent:
    """
    Scrubs secrets, tokens, credentials, and PII from Postman JSON
    before passing it to LLM-driven agents.
    """

    def __init__(
        self,
        redact_pii: bool = True,
        redact_secrets: bool = True,
        custom_patterns: list[str] | None = None,
    ):
        self.redact_pii = redact_pii
        self.redact_secrets = redact_secrets
        self._custom_patterns = [
            re.compile(p, re.IGNORECASE)
            for p in (custom_patterns or [])
        ]
        self._findings: list[dict[str, str]] = []

    # ── Public API ─────────────────────────────────────────────────────

    def sanitize_collection(
        self, collection_json: dict[str, Any]
    ) -> dict[str, Any]:
        """
        Deep-copy and sanitize a Postman collection dict.
        Returns the sanitized copy; original is untouched.
        """
        self._findings = []
        sanitized = deepcopy(collection_json)
        self._walk(sanitized, path="root")
        logger.info(
            "Sanitizer completed: %d findings redacted", len(self._findings)
        )
        return sanitized

    def sanitize_json_string(self, raw_json: str) -> str:
        """Sanitize a raw JSON string representation."""
        try:
            data = json.loads(raw_json)
            sanitized = self.sanitize_collection(data)
            return json.dumps(sanitized, indent=2)
        except json.JSONDecodeError:
            # If not valid JSON, do a value-level scan on the raw string
            return self._redact_values_in_string(raw_json)

    @property
    def findings(self) -> list[dict[str, str]]:
        """Return a list of all findings from the last sanitization run."""
        return list(self._findings)

    # ── Internal Traversal ─────────────────────────────────────────────

    def _walk(self, obj: Any, path: str = "") -> Any:
        """Recursively walk the JSON structure and redact secrets."""
        if isinstance(obj, dict):
            # Special handling for Postman key-value array items
            if "key" in obj and "value" in obj and isinstance(obj["key"], str):
                if self._is_secret_key(obj["key"]) and obj["value"] != _REDACTED:
                    self._record(f"{path}.value", "secret_key", str(obj["value"])[:20])
                    obj["value"] = _REDACTED

            for key in list(obj.keys()):
                child_path = f"{path}.{key}"
                if self._is_secret_key(key):
                    # Don't double log if we already redacted
                    if obj[key] != _REDACTED:
                        self._record(child_path, "secret_key", str(obj[key])[:20])
                        obj[key] = _REDACTED
                else:
                    obj[key] = self._walk(obj[key], child_path)
        elif isinstance(obj, list):
            for i, item in enumerate(obj):
                obj[i] = self._walk(item, f"{path}[{i}]")
        elif isinstance(obj, str):
            obj = self._redact_values_in_string(obj, path)
        return obj

    def _is_secret_key(self, key: str) -> bool:
        """Check if a dict key name suggests it holds a secret."""
        for pattern in _SECRET_KEY_PATTERNS:
            if pattern.search(key):
                return True
        for pattern in self._custom_patterns:
            if pattern.search(key):
                return True
        return False

    def _redact_values_in_string(
        self, value: str, path: str = ""
    ) -> str:
        """Scan string values for embedded tokens and PII."""
        result = value

        if self.redact_secrets:
            for pattern in _SECRET_VALUE_PATTERNS:
                if pattern.search(result):
                    self._record(path, "secret_value", result[:30])
                    result = pattern.sub(_REDACTED, result)

        if self.redact_pii:
            for pii_type, pattern in _PII_PATTERNS.items():
                if pattern.search(result):
                    self._record(path, f"pii_{pii_type}", result[:30])
                    result = pattern.sub(_REDACTED, result)

        return result

    def _record(self, path: str, finding_type: str, preview: str) -> None:
        """Log a finding for audit trail."""
        entry = {
            "path": path,
            "type": finding_type,
            "preview": f"{preview}..." if len(preview) >= 20 else preview,
        }
        self._findings.append(entry)
        logger.debug("Sanitizer finding: %s", entry)
