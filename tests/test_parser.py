"""
Unit tests for the ParserAgent.
Tests collection parsing, dependency graph building, auth detection,
chained variable extraction, and nested JSON handling.
"""

import pytest

from postman_converter.agents.parser import ParserAgent
from postman_converter.models import AuthType


# ── Fixtures ───────────────────────────────────────────────────────────

@pytest.fixture
def parser():
    return ParserAgent()


@pytest.fixture
def minimal_collection():
    """A minimal Postman v2.1 collection."""
    return {
        "info": {
            "name": "Minimal Collection",
            "_postman_id": "test-id-123",
            "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json",
        },
        "item": [
            {
                "name": "Simple GET",
                "request": {
                    "method": "GET",
                    "url": {
                        "raw": "https://api.example.com/users",
                        "host": ["api", "example", "com"],
                        "path": ["users"],
                    },
                },
            }
        ],
    }


@pytest.fixture
def chained_collection():
    """A Postman collection with chained request dependencies."""
    return {
        "info": {
            "name": "Chained Collection",
            "_postman_id": "chained-id",
            "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json",
        },
        "variable": [
            {"key": "baseUrl", "value": "https://api.gdbank.com"},
        ],
        "item": [
            {
                "name": "PingFed Token",
                "request": {
                    "method": "POST",
                    "url": {
                        "raw": "{{baseUrl}}/as/token.oauth2",
                    },
                    "body": {
                        "mode": "urlencoded",
                        "urlencoded": [
                            {"key": "grant_type", "value": "client_credentials"},
                            {"key": "client_id", "value": "my-client"},
                        ],
                    },
                },
                "event": [
                    {
                        "listen": "test",
                        "script": {
                            "exec": [
                                "var jsonData = pm.response.json();",
                                "pm.environment.set('accessToken', jsonData.access_token);",
                                "pm.test('Status code is 200', function() {",
                                "    pm.response.to.have.status(200);",
                                "});",
                            ],
                        },
                    }
                ],
            },
            {
                "name": "Get Accounts",
                "request": {
                    "method": "GET",
                    "url": {
                        "raw": "{{baseUrl}}/api/accounts",
                    },
                    "header": [
                        {
                            "key": "Authorization",
                            "value": "Bearer {{accessToken}}",
                        }
                    ],
                },
                "event": [
                    {
                        "listen": "test",
                        "script": {
                            "exec": [
                                "var jsonData = pm.response.json();",
                                "pm.environment.set('accountId', jsonData.data.accounts[0].accountId);",
                                "pm.environment.set('balance', jsonData.data.accounts[0].balance.amount);",
                            ],
                        },
                    }
                ],
            },
            {
                "name": "Transfer Funds",
                "request": {
                    "method": "POST",
                    "url": {
                        "raw": "{{baseUrl}}/api/transfer",
                    },
                    "header": [
                        {
                            "key": "Authorization",
                            "value": "Bearer {{accessToken}}",
                        },
                        {
                            "key": "Content-Type",
                            "value": "application/json",
                        },
                    ],
                    "body": {
                        "mode": "raw",
                        "raw": '{"from": {"accountId": "{{accountId}}"}, "amount": {"value": "{{balance}}"}}',
                    },
                },
            },
        ],
    }


@pytest.fixture
def nested_folder_collection():
    """Collection with nested folders."""
    return {
        "info": {
            "name": "Nested Folder Collection",
            "_postman_id": "nested-id",
            "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json",
        },
        "item": [
            {
                "name": "Auth",
                "item": [
                    {
                        "name": "Login",
                        "request": {
                            "method": "POST",
                            "url": {"raw": "https://api.example.com/login"},
                        },
                    }
                ],
            },
            {
                "name": "Users",
                "item": [
                    {
                        "name": "Admin",
                        "item": [
                            {
                                "name": "Get Admin Users",
                                "request": {
                                    "method": "GET",
                                    "url": {"raw": "https://api.example.com/admin/users"},
                                },
                            }
                        ],
                    }
                ],
            },
        ],
    }


@pytest.fixture
def collection_with_auth():
    """Collection with various auth types."""
    return {
        "info": {
            "name": "Auth Collection",
            "_postman_id": "auth-id",
            "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json",
        },
        "auth": {
            "type": "bearer",
            "bearer": [
                {"key": "token", "value": "test-token-123"},
            ],
        },
        "item": [
            {
                "name": "Protected Endpoint",
                "request": {
                    "method": "GET",
                    "url": {"raw": "https://api.example.com/protected"},
                    "auth": {
                        "type": "apikey",
                        "apikey": [
                            {"key": "key", "value": "X-API-Key"},
                            {"key": "value", "value": "test-api-key"},
                        ],
                    },
                },
            }
        ],
    }


# ── Basic Parsing Tests ───────────────────────────────────────────────

class TestBasicParsing:
    def test_parses_collection_name(self, parser, minimal_collection):
        result = parser.parse(minimal_collection)
        assert result.name == "Minimal Collection"

    def test_parses_single_request(self, parser, minimal_collection):
        result = parser.parse(minimal_collection)
        assert result.total_requests == 1
        assert result.requests[0].name == "Simple GET"

    def test_parses_request_method(self, parser, minimal_collection):
        result = parser.parse(minimal_collection)
        assert result.requests[0].method.value == "GET"

    def test_parses_request_url(self, parser, minimal_collection):
        result = parser.parse(minimal_collection)
        assert "api.example.com" in result.requests[0].url


# ── Chained Request Tests ─────────────────────────────────────────────

class TestChainedRequests:
    def test_detects_variable_extractions(self, parser, chained_collection):
        result = parser.parse(chained_collection)

        # PingFed Token request should produce accessToken
        token_req = next(r for r in self._all_requests(result) if r.name == "PingFed Token")
        assert len(token_req.variable_extractions) > 0
        var_names = [v.variable_name for v in token_req.variable_extractions]
        assert "accessToken" in var_names

    def test_detects_variable_dependencies(self, parser, chained_collection):
        result = parser.parse(chained_collection)

        # Get Accounts depends on accessToken
        acct_req = next(r for r in self._all_requests(result) if r.name == "Get Accounts")
        assert "accessToken" in acct_req.depends_on_variables

    def test_execution_order_respects_deps(self, parser, chained_collection):
        result = parser.parse(chained_collection)

        # PingFed Token must come before Get Accounts and Transfer
        order = result.execution_order
        assert len(order) >= 2

        # Get position of each request ID in the order
        all_reqs = list(self._all_requests(result))
        req_map = {r.name: r.id for r in all_reqs}

        if req_map.get("PingFed Token") in order and req_map.get("Get Accounts") in order:
            token_idx = order.index(req_map["PingFed Token"])
            accts_idx = order.index(req_map["Get Accounts"])
            assert token_idx < accts_idx, "Token request should come before Accounts"

    def test_transfer_depends_on_account(self, parser, chained_collection):
        result = parser.parse(chained_collection)
        transfer_req = next(r for r in self._all_requests(result) if r.name == "Transfer Funds")
        assert "accountId" in transfer_req.depends_on_variables
        assert "balance" in transfer_req.depends_on_variables

    @staticmethod
    def _all_requests(collection):
        reqs = list(collection.requests)
        for folder in collection.folders:
            reqs.extend(folder.requests)
        return reqs


# ── Nested Folder Tests ────────────────────────────────────────────────

class TestNestedFolders:
    def test_parses_nested_folders(self, parser, nested_folder_collection):
        result = parser.parse(nested_folder_collection)
        assert result.total_folders >= 2

    def test_parses_deeply_nested_request(self, parser, nested_folder_collection):
        result = parser.parse(nested_folder_collection)
        # Should find all 2 requests across nested folders
        assert result.total_requests == 2


# ── Auth Detection Tests ──────────────────────────────────────────────

class TestAuthDetection:
    def test_detects_bearer_auth(self, parser, collection_with_auth):
        result = parser.parse(collection_with_auth)
        assert result.auth is not None
        assert result.auth.type == AuthType.BEARER

    def test_detects_api_key_auth(self, parser, collection_with_auth):
        result = parser.parse(collection_with_auth)
        req = result.requests[0]
        assert req.auth is not None
        assert req.auth.type == AuthType.API_KEY

    def test_detects_pingfed_auth_from_url(self, parser, chained_collection):
        result = parser.parse(chained_collection)
        all_reqs = list(result.requests)
        for folder in result.folders:
            all_reqs.extend(folder.requests)

        token_req = next(r for r in all_reqs if r.name == "PingFed Token")
        assert token_req.auth is not None
        assert token_req.auth.type == AuthType.PING_FEDERATE


# ── Variable Parsing Tests ─────────────────────────────────────────────

class TestVariableParsing:
    def test_parses_collection_variables(self, parser, chained_collection):
        result = parser.parse(chained_collection)
        assert len(result.variables) > 0
        var_keys = [v.key for v in result.variables]
        assert "baseUrl" in var_keys


# ── Nested JSON Body Tests ─────────────────────────────────────────────

class TestNestedJsonBody:
    def test_preserves_nested_request_body(self, parser, chained_collection):
        result = parser.parse(chained_collection)
        all_reqs = list(result.requests)
        for folder in result.folders:
            all_reqs.extend(folder.requests)

        transfer = next(r for r in all_reqs if r.name == "Transfer Funds")
        assert transfer.body is not None
        assert transfer.body.raw is not None
        assert '"from"' in transfer.body.raw
        assert '"accountId"' in transfer.body.raw


# ── Test Script Parsing Tests ──────────────────────────────────────────

class TestScriptParsing:
    def test_parses_test_scripts(self, parser, chained_collection):
        result = parser.parse(chained_collection)
        all_reqs = list(result.requests)
        for folder in result.folders:
            all_reqs.extend(folder.requests)

        token_req = next(r for r in all_reqs if r.name == "PingFed Token")
        assert len(token_req.test_scripts) > 0

    def test_extracts_assertions(self, parser, chained_collection):
        result = parser.parse(chained_collection)
        all_reqs = list(result.requests)
        for folder in result.folders:
            all_reqs.extend(folder.requests)

        token_req = next(r for r in all_reqs if r.name == "PingFed Token")
        all_assertions = []
        for ts in token_req.test_scripts:
            all_assertions.extend(ts.assertions)
        # Should have extracted the status code assertion
        assert any("200" in a for a in all_assertions)
