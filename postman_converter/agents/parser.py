"""
Parser Agent — converts Postman Collection JSON (v2.0 / v2.1)
into the Normalized API Model consumed by all downstream agents.

Handles:
- Nested folder structures
- Chained request dependencies (response → next request variable passing)
- Authentication detection (Bearer, PingFederate, API Key, Basic, OAuth2)
- Pre-request and test script extraction with variable extraction mapping
- Deeply nested JSON request/response bodies
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from typing import Any, Optional

from postman_converter.models import (
    ApiRequest,
    AuthConfig,
    AuthType,
    Folder,
    Header,
    HttpMethod,
    NormalizedCollection,
    QueryParam,
    RequestBody,
    TestScript,
    Variable,
    VariableExtraction,
    VariableScope,
)

logger = logging.getLogger(__name__)


# ── Regex for Postman script variable extraction ───────────────────────

# pm.environment.set("varName", jsonData.some.path)
_ENV_SET_RE = re.compile(
    r"""pm\s*\.\s*environment\s*\.\s*set\s*\(\s*"""
    r"""["'](\w+)["']\s*,\s*"""
    r"""(?:jsonData|responseJson|json|data|parsedBody)"""
    r"""\.?([\w.\[\]]+)?\s*\)""",
    re.IGNORECASE,
)

# pm.variables.set("varName", jsonData.path)
_VAR_SET_RE = re.compile(
    r"""pm\s*\.\s*(?:variables|collectionVariables|globals)\s*\.\s*set\s*\(\s*"""
    r"""["'](\w+)["']\s*,\s*"""
    r"""(?:jsonData|responseJson|json|data|parsedBody)"""
    r"""\.?([\w.\[\]]+)?\s*\)""",
    re.IGNORECASE,
)

# pm.test("test name", function() { ... })
_TEST_RE = re.compile(
    r"""pm\s*\.\s*test\s*\(\s*["'](.+?)["']""",
    re.IGNORECASE,
)

# pm.expect(jsonData.x).to.eql(y)  or  pm.response.to.have.status(200)
_ASSERT_RE = re.compile(
    r"""pm\s*\.\s*(?:expect\(.*?\)|response)\s*\.to\s*\..*""",
    re.IGNORECASE,
)

# Variable references: {{varName}}
_VAR_REF_RE = re.compile(r"\{\{(\w+)\}\}")

# PingFederate token endpoint detection
_PINGFED_PATTERNS = [
    "/as/token.oauth2",
    "/pf/",
    "/pingfederate/",
    "pingfed",
]


class ParserAgent:
    """
    Parses a Postman Collection JSON file into a NormalizedCollection.
    Builds a dependency graph for chained request execution ordering.
    """

    def __init__(self):
        self._request_counter = 0

    # ── Public API ─────────────────────────────────────────────────────

    def parse(self, collection_json: dict[str, Any]) -> NormalizedCollection:
        """Parse a full Postman collection dict into a NormalizedCollection."""
        info = collection_json.get("info", {})
        items = collection_json.get("item", [])

        # Parse collection-level auth
        collection_auth = self._parse_auth(collection_json.get("auth"))

        # Parse collection-level variables
        variables = self._parse_variables(
            collection_json.get("variable", [])
        )

        # Parse all folders and requests recursively
        self._request_counter = 0
        folders: list[Folder] = []
        top_level_requests: list[ApiRequest] = []

        for item in items:
            if "item" in item:
                # This is a folder
                folders.append(self._parse_folder(item, path=""))
            else:
                # This is a top-level request
                top_level_requests.append(
                    self._parse_request(item, folder_path="")
                )

        # Flatten all requests for dependency graph
        all_requests = self._flatten_requests(folders, top_level_requests)

        # Build execution order based on variable dependencies
        execution_order = self._build_execution_order(all_requests)

        # Detect base URL from variables
        base_url = self._detect_base_url(variables, all_requests)

        collection = NormalizedCollection(
            name=info.get("name", "Unnamed Collection"),
            description=info.get("description"),
            base_url=base_url,
            auth=collection_auth,
            variables=variables,
            folders=folders,
            requests=top_level_requests,
            execution_order=execution_order,
            schema_version=info.get("schema", "v2.1.0"),
            total_requests=len(all_requests),
            total_folders=len(folders),
        )

        logger.info(
            "Parsed collection '%s': %d requests, %d folders, "
            "%d chained dependencies",
            collection.name,
            collection.total_requests,
            collection.total_folders,
            len(execution_order),
        )
        return collection

    def parse_file(self, file_path: str) -> NormalizedCollection:
        """Parse a Postman collection from a JSON file path."""
        with open(file_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return self.parse(data)

    # ── Folder Parsing ─────────────────────────────────────────────────

    def _parse_folder(
        self, item: dict[str, Any], path: str
    ) -> Folder:
        """Recursively parse a Postman folder (supports nesting)."""
        folder_name = item.get("name", "Unnamed Folder")
        current_path = f"{path}/{folder_name}" if path else folder_name
        folder_auth = self._parse_auth(item.get("auth"))

        requests: list[ApiRequest] = []
        subfolders: list[Folder] = []

        for child in item.get("item", []):
            if "item" in child:
                subfolders.append(
                    self._parse_folder(child, path=current_path)
                )
            else:
                requests.append(
                    self._parse_request(child, folder_path=current_path)
                )

        return Folder(
            name=folder_name,
            description=item.get("description"),
            requests=requests,
            subfolders=subfolders,
            auth=folder_auth,
        )

    # ── Request Parsing ────────────────────────────────────────────────

    def _parse_request(
        self, item: dict[str, Any], folder_path: str
    ) -> ApiRequest:
        """Parse a single Postman request item."""
        self._request_counter += 1
        request_data = item.get("request", {})

        # Generate a deterministic ID
        req_id = self._generate_id(item.get("name", ""), folder_path)

        # Parse URL
        url = self._parse_url(request_data.get("url", ""))

        # Parse method
        method_str = request_data.get("method", "GET").upper()
        try:
            method = HttpMethod(method_str)
        except ValueError:
            method = HttpMethod.GET

        # Parse headers
        headers = self._parse_headers(request_data.get("header", []))

        # Parse query params
        query_params = self._parse_query_params(request_data.get("url", {}))

        # Parse body (supports nested JSON) — pass headers for content-type detection
        body = self._parse_body(request_data.get("body"), headers=headers)

        # Parse auth
        auth = self._parse_auth(request_data.get("auth"))

        # Detect PingFederate from URL
        if auth is None and self._is_pingfed_url(url):
            auth = AuthConfig(
                type=AuthType.PING_FEDERATE,
                token_url=url,
                grant_type="client_credentials",
            )

        # Parse scripts (pre-request and test)
        pre_request_scripts = self._parse_scripts(
            item.get("event", []), script_type="prerequest"
        )
        test_scripts = self._parse_scripts(
            item.get("event", []), script_type="test"
        )

        # Extract variable operations from scripts
        all_extractions: list[VariableExtraction] = []
        for script in test_scripts + pre_request_scripts:
            all_extractions.extend(script.variable_extractions)

        # Detect variable dependencies ({{varName}} references)
        depends_on = self._detect_variable_references(request_data)

        # Variables this request produces
        produces = [e.variable_name for e in all_extractions]

        return ApiRequest(
            id=req_id,
            name=item.get("name", f"Request_{self._request_counter}"),
            description=item.get("description")
            or request_data.get("description"),
            method=method,
            url=url,
            headers=headers,
            query_params=query_params,
            body=body,
            auth=auth,
            pre_request_scripts=pre_request_scripts,
            test_scripts=test_scripts,
            variable_extractions=all_extractions,
            folder_path=folder_path,
            depends_on_variables=depends_on,
            produces_variables=produces,
        )

    # ── Auth Parsing ───────────────────────────────────────────────────

    def _parse_auth(
        self, auth_data: dict[str, Any] | None
    ) -> Optional[AuthConfig]:
        """Parse Postman auth block into AuthConfig."""
        if not auth_data:
            return None

        auth_type_str = auth_data.get("type", "noauth")

        if auth_type_str == "noauth":
            return None

        if auth_type_str == "bearer":
            bearer_items = auth_data.get("bearer", [])
            token = self._get_auth_value(bearer_items, "token")
            return AuthConfig(type=AuthType.BEARER, token=token)

        if auth_type_str == "basic":
            basic_items = auth_data.get("basic", [])
            return AuthConfig(
                type=AuthType.BASIC,
                username=self._get_auth_value(basic_items, "username"),
                password=self._get_auth_value(basic_items, "password"),
            )

        if auth_type_str == "apikey":
            apikey_items = auth_data.get("apikey", [])
            return AuthConfig(
                type=AuthType.API_KEY,
                api_key_header=self._get_auth_value(apikey_items, "key"),
                api_key_value=self._get_auth_value(apikey_items, "value"),
            )

        if auth_type_str == "oauth2":
            oauth_items = auth_data.get("oauth2", [])
            token_url = self._get_auth_value(oauth_items, "accessTokenUrl")

            # If it looks like a PingFederate endpoint
            if token_url and self._is_pingfed_url(token_url):
                return AuthConfig(
                    type=AuthType.PING_FEDERATE,
                    token_url=token_url,
                    client_id=self._get_auth_value(oauth_items, "clientId"),
                    client_secret=self._get_auth_value(
                        oauth_items, "clientSecret"
                    ),
                    grant_type=self._get_auth_value(
                        oauth_items, "grant_type"
                    )
                    or "client_credentials",
                )

            return AuthConfig(
                type=AuthType.OAUTH2,
                token_url=token_url,
                client_id=self._get_auth_value(oauth_items, "clientId"),
                client_secret=self._get_auth_value(
                    oauth_items, "clientSecret"
                ),
                grant_type=self._get_auth_value(oauth_items, "grant_type"),
            )

        # Fallback — store raw data
        return AuthConfig(
            type=AuthType.NONE,
            extra=auth_data,
        )

    @staticmethod
    def _get_auth_value(items: list, key: str) -> Optional[str]:
        """Extract value from Postman auth key-value array."""
        for item in items:
            if not isinstance(item, dict):
                continue
            if item.get("key") == key:
                return item.get("value")
        return None

    # ── Script Parsing ─────────────────────────────────────────────────

    def _parse_scripts(
        self, events: list[dict[str, Any]], script_type: str
    ) -> list[TestScript]:
        """Parse pre-request or test scripts from Postman events."""
        scripts: list[TestScript] = []

        for event in events:
            if event.get("listen") != script_type:
                continue

            script_data = event.get("script", {})
            exec_lines = script_data.get("exec", [])
            raw_script = "\n".join(exec_lines) if exec_lines else ""

            if not raw_script.strip():
                continue

            # Extract variable assignments
            extractions = self._extract_variable_operations(raw_script)

            # Extract assertion descriptions
            assertions = self._extract_assertions(raw_script)

            # Extract test names
            test_names = _TEST_RE.findall(raw_script)
            name = test_names[0] if test_names else None

            scripts.append(
                TestScript(
                    name=name,
                    script_type=script_type,
                    raw_script=raw_script,
                    assertions=assertions,
                    variable_extractions=extractions,
                )
            )

        return scripts

    @staticmethod
    def _extract_variable_operations(
        script: str,
    ) -> list[VariableExtraction]:
        """
        Parse pm.environment.set() and pm.variables.set() from scripts.
        These represent chained response-to-request data flow.
        """
        extractions: list[VariableExtraction] = []

        for match in _ENV_SET_RE.finditer(script):
            var_name = match.group(1)
            json_path = match.group(2) or ""
            extractions.append(
                VariableExtraction(
                    variable_name=var_name,
                    json_path=json_path,
                    scope=VariableScope.ENVIRONMENT,
                )
            )

        for match in _VAR_SET_RE.finditer(script):
            var_name = match.group(1)
            json_path = match.group(2) or ""
            scope = VariableScope.COLLECTION
            if "globals" in match.group(0).lower():
                scope = VariableScope.GLOBAL
            extractions.append(
                VariableExtraction(
                    variable_name=var_name,
                    json_path=json_path,
                    scope=scope,
                )
            )

        return extractions

    @staticmethod
    def _extract_assertions(script: str) -> list[str]:
        """Extract assertion statements from Postman test scripts."""
        assertions: list[str] = []
        for match in _ASSERT_RE.finditer(script):
            assertions.append(match.group(0).strip())
        return assertions

    # ── URL Parsing ────────────────────────────────────────────────────

    @staticmethod
    def _parse_url(url_data: Any) -> str:
        """Parse Postman URL (can be a string or object)."""
        if isinstance(url_data, str):
            return url_data
        if isinstance(url_data, dict):
            raw = url_data.get("raw", "")
            if raw:
                return raw
            # Reconstruct from parts
            protocol = url_data.get("protocol", "https")
            host = ".".join(url_data.get("host", []))
            path = "/".join(url_data.get("path", []))
            port = url_data.get("port", "")
            port_str = f":{port}" if port else ""
            return f"{protocol}://{host}{port_str}/{path}"
        return ""

    # ── Header Parsing ─────────────────────────────────────────────────

    @staticmethod
    def _parse_headers(header_data: list[dict[str, Any]]) -> list[Header]:
        """Parse Postman headers."""
        headers: list[Header] = []
        for h in header_data:
            if isinstance(h, dict):
                headers.append(
                    Header(
                        key=h.get("key", ""),
                        value=h.get("value", ""),
                        disabled=h.get("disabled", False),
                        description=h.get("description"),
                    )
                )
        return headers

    # ── Query Param Parsing ────────────────────────────────────────────

    @staticmethod
    def _parse_query_params(
        url_data: Any,
    ) -> list[QueryParam]:
        """Extract query parameters from Postman URL object."""
        if not isinstance(url_data, dict):
            return []

        params: list[QueryParam] = []
        for q in url_data.get("query", []):
            if isinstance(q, dict):
                params.append(
                    QueryParam(
                        key=q.get("key", ""),
                        value=q.get("value", ""),
                        disabled=q.get("disabled", False),
                    )
                )
        return params

    # ── Body Parsing ───────────────────────────────────────────────────

    @staticmethod
    def _parse_body(
        body_data: dict[str, Any] | None,
        headers: list[Header] | None = None,
    ) -> Optional[RequestBody]:
        """Parse Postman request body (preserves nested JSON structures)."""
        if not body_data:
            return None

        mode = body_data.get("mode")
        # v2.0 collections may pass body as empty {} with no mode
        if not mode:
            # No mode key — check if there's any raw content
            if not body_data.get("raw"):
                return None
            mode = "raw"

        if mode == "raw":
            raw = body_data.get("raw", "")
            if not raw.strip():
                return None

            # Detect content type: options (v2.1) → headers → auto-detect
            options = body_data.get("options", {})
            lang = options.get("raw", {}).get("language")

            if lang:
                # v2.1 explicit language
                content_type = (
                    "application/json" if lang == "json" else f"text/{lang}"
                )
            else:
                # Fallback: check request headers for Content-Type
                content_type = None
                if headers:
                    for h in headers:
                        if h.key.lower() == "content-type":
                            content_type = h.value
                            break

                # Last resort: auto-detect from raw content
                if not content_type:
                    stripped = raw.strip()
                    if (stripped.startswith("{") and stripped.endswith("}")) or \
                       (stripped.startswith("[") and stripped.endswith("]")):
                        content_type = "application/json"
                    else:
                        content_type = "text/plain"

            return RequestBody(
                mode="raw", raw=raw, content_type=content_type
            )

        if mode == "urlencoded":
            items = [
                {"key": i.get("key", ""), "value": i.get("value", "")}
                for i in body_data.get("urlencoded", [])
            ]
            return RequestBody(mode="urlencoded", urlencoded=items)

        if mode == "formdata":
            items = body_data.get("formdata", [])
            return RequestBody(mode="formdata", formdata=items)

        return RequestBody(mode=mode, raw=body_data.get("raw", ""))

    # ── Variable Parsing ────────────────────────────────────────────────

    @staticmethod
    def _parse_variables(
        variable_data: list[dict[str, Any]],
    ) -> list[Variable]:
        """Parse Postman collection-level variables."""
        variables: list[Variable] = []
        for v in variable_data:
            if isinstance(v, dict):
                variables.append(
                    Variable(
                        key=v.get("key", ""),
                        value=v.get("value", ""),
                        scope=VariableScope.COLLECTION,
                        description=v.get("description"),
                    )
                )
        return variables

    # ── Dependency Graph ───────────────────────────────────────────────

    def _detect_variable_references(
        self, request_data: dict[str, Any]
    ) -> list[str]:
        """
        Find all {{varName}} references in a request.
        These are dependencies this request needs from other responses.
        """
        text = json.dumps(request_data)
        return list(set(_VAR_REF_RE.findall(text)))

    def _flatten_requests(
        self,
        folders: list[Folder],
        top_level: list[ApiRequest],
    ) -> list[ApiRequest]:
        """Collect all requests from the folder tree into a flat list."""
        result = list(top_level)
        for folder in folders:
            result.extend(folder.requests)
            result.extend(
                self._flatten_requests(folder.subfolders, [])
            )
        return result

    def _build_execution_order(
        self, requests: list[ApiRequest]
    ) -> list[str]:
        """
        Topological sort of requests based on variable dependencies.
        Requests that produce variables should run before requests
        that consume those variables.
        """
        # Build a mapping: variable_name → request_id that produces it
        producers: dict[str, str] = {}
        for req in requests:
            for var_name in req.produces_variables:
                producers[var_name] = req.id

        # Build adjacency list
        graph: dict[str, list[str]] = {req.id: [] for req in requests}
        in_degree: dict[str, int] = {req.id: 0 for req in requests}

        for req in requests:
            for dep_var in req.depends_on_variables:
                if dep_var in producers:
                    producer_id = producers[dep_var]
                    if producer_id != req.id:
                        graph[producer_id].append(req.id)
                        in_degree[req.id] += 1

        # Kahn's topological sort
        queue = [
            rid for rid, deg in in_degree.items() if deg == 0
        ]
        order: list[str] = []

        while queue:
            node = queue.pop(0)
            order.append(node)
            for neighbor in graph.get(node, []):
                in_degree[neighbor] -= 1
                if in_degree[neighbor] == 0:
                    queue.append(neighbor)

        # If not all requests are ordered (cycle), append remaining
        remaining = [r.id for r in requests if r.id not in order]
        order.extend(remaining)

        return order

    # ── Helpers ────────────────────────────────────────────────────────

    @staticmethod
    def _is_pingfed_url(url: str) -> bool:
        """Detect if a URL looks like a PingFederate token endpoint."""
        url_lower = url.lower()
        return any(pattern in url_lower for pattern in _PINGFED_PATTERNS)

    @staticmethod
    def _detect_base_url(
        variables: list[Variable],
        requests: list[ApiRequest],
    ) -> Optional[str]:
        """Try to find the base URL from variables or request URLs."""
        for var in variables:
            if var.key.lower() in ("base_url", "baseurl", "base"):
                return str(var.value)
        return None

    @staticmethod
    def _generate_id(name: str, path: str) -> str:
        """Generate a deterministic short ID from name + path."""
        raw = f"{path}/{name}"
        return hashlib.md5(raw.encode()).hexdigest()[:12]
