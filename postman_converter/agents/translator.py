"""
Translation Agent — the core code generator.
Uses the Framework Blueprint + Normalized API Model to produce
automation test code matching the user's existing framework patterns.
"""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Optional

from postman_converter.llm_provider import LLMProvider
from postman_converter.models import (
    ApiRequest,
    AuthConfig,
    AuthType,
    FrameworkBlueprint,
    GeneratedFile,
    GeneratedTestSuite,
    NormalizedCollection,
)

logger = logging.getLogger(__name__)


# ── System Prompts ─────────────────────────────────────────────────────

_BASE_SYSTEM_PROMPT = """\
You are an expert test automation engineer. Your job is to convert \
API request metadata into production-ready, executable test code.

Rules:
1. Generate COMPLETE, RUNNABLE code — no placeholders or TODOs.
2. Follow the framework patterns and conventions provided in the Blueprint.
3. Properly handle chained request dependencies (extract response values, pass to next request).
4. Generate proper assertions from the Postman test scripts.
5. Use environment variables / config for base URLs and secrets, never hardcode.
6. Generate proper auth handling (Bearer tokens, PingFederate OAuth2).
7. Preserve nested JSON structures exactly in request bodies.
8. Add meaningful comments for complex logic.

MANDATORY VALIDATION REQUIREMENTS (apply to EVERY generated test):
9. STATUS CODE VALIDATION: Every API call MUST assert the expected HTTP status code \
(e.g., 200, 201, 204, 400, 404). If the Postman test scripts specify an expected \
status, use that; otherwise default to the standard status for the HTTP method \
(POST=201, DELETE=204, GET/PUT/PATCH=200).
10. RESPONSE TIME VALIDATION: Every API call MUST measure and assert that the \
response time is below an acceptable threshold (e.g., under 2000ms or 5000ms). \
This is critical for performance benchmarking.
11. RESPONSE BODY ASSERTIONS: Use JsonPath / deep path expressions to validate \
specific fields in the response body. Do NOT just check status code — validate \
actual response content:
    - For JSON responses: assert key fields exist and have expected types/values
    - For nested JSON: use deep JsonPath expressions (e.g., "data.user.address.city")
    - For arrays: assert size, and validate elements using indexed or wildcard paths
    - For null checks: assert fields are not null when they should have values
12. NESTED JSON PAYLOADS: When the request body contains nested JSON objects or arrays, \
preserve the EXACT structure. Build the payload programmatically (using POJOs, maps, \
dicts, or object literals) — do NOT use raw string concatenation for nested JSON.
"""

_RESTASSURED_SYSTEM = """\
You are generating Java RestAssured test code.

Conventions:
- Use RestAssured's given/when/then fluent API
- Use @Test annotations (TestNG or JUnit 5 based on blueprint)
- Use a properties/YAML config for base URLs
- For chained requests: extract values from responses and store in class-level variables
- For PingFederate: create a separate auth utility class

ASSERTIONS (RestAssured-specific):
- STATUS CODE: Always validate with .then().statusCode(200) or .then().statusCode(HttpStatus.SC_CREATED)
- RESPONSE TIME: Always validate with .then().time(lessThan(2000L)) (Hamcrest matcher, milliseconds)
  Import: import static org.hamcrest.Matchers.lessThan;
- JSONPATH ASSERTIONS: Use .then().body("jsonPath", matcher) for ALL response field validations:
    .then().body("data.id", notNullValue())
    .then().body("data.user.name", equalTo("John"))
    .then().body("data.items.size()", greaterThan(0))
    .then().body("data.address.city", equalTo("New York"))
    .then().body("data.orders[0].total", equalTo(99.99f))
  For deeply nested paths: "level1.level2.level3.field"
  For arrays: "items.size()", "items[0].name", "items.findAll{it.active==true}.size()"
- EXTRACT VALUES for chaining: Use .extract().jsonPath().getString("data.token") or
  .extract().path("data.id") — always use JsonPath, never regex on response body
- Use Hamcrest matchers: equalTo(), notNullValue(), hasSize(), greaterThan(),
  containsString(), hasKey(), hasItem(), everyItem(), anyOf()
  Imports: import static org.hamcrest.Matchers.*;

NESTED JSON REQUEST BODIES:
- Build nested payloads using Java Maps or JSONObject — NEVER use raw string concatenation
- Example: Map<String, Object> body = new HashMap<>();
           Map<String, Object> address = new HashMap<>();
           address.put("city", "NYC");
           body.put("address", address);
  Or use a JSON library: new JSONObject().put("address", new JSONObject().put("city", "NYC"))
- For arrays in payload: use List.of() or Arrays.asList() for inline lists
"""

_PLAYWRIGHT_SYSTEM = """\
You are generating TypeScript Playwright API test code.

Conventions:
- Use Playwright's APIRequestContext for API testing
- Use test() blocks with descriptive names
- Use .env or playwright.config.ts for base URLs
- For chained requests: use test.step() or sequential test flow
- For PingFederate: create a separate auth helper module

ASSERTIONS (Playwright-specific):
- STATUS CODE: Always validate: expect(response.status()).toBe(200);
- RESPONSE TIME: Measure and assert response time for every request:
    const start = Date.now();
    const response = await request.get(url);
    const responseTime = Date.now() - start;
    expect(responseTime).toBeLessThan(2000);
- RESPONSE BODY ASSERTIONS: Parse JSON and validate specific fields using deep paths:
    const body = await response.json();
    expect(body.data.id).toBeDefined();
    expect(body.data.user.name).toBe('John');
    expect(body.data.items).toHaveLength(3);
    expect(body.data.address.city).toBe('New York');
    expect(body.data.orders[0].total).toBe(99.99);
  For nested checks: expect(body.level1.level2.level3.field).toBeTruthy();
  For arrays: expect(body.items.length).toBeGreaterThan(0);
  For null checks: expect(body.data.token).not.toBeNull();
- EXTRACT VALUES for chaining: const { id, token } = (await response.json()).data;

NESTED JSON REQUEST BODIES:
- Build nested payloads as TypeScript objects — NEVER use string concatenation:
    const payload = {
      user: { name: 'John', address: { city: 'NYC', zip: '10001' } },
      items: [{ id: 1, qty: 2 }]
    };
    await request.post(url, { data: payload });
"""

_AXIOS_SYSTEM = """\
You are generating JavaScript/TypeScript test code using Axios HTTP client with Jest.

Conventions:
- Use axios for HTTP requests (axios.get, axios.post, etc.)
- Use Jest describe/it/test blocks with descriptive names
- Use dotenv for environment variables (process.env.BASE_URL)
- For chained requests: use async/await with sequential calls in a single test
- For PingFederate: create a separate auth helper module that exports getToken()
- Use try/catch for error handling with meaningful error messages

ASSERTIONS (Axios + Jest-specific):
- STATUS CODE: Always validate: expect(response.status).toBe(200);
- RESPONSE TIME: Measure and assert response time for every request:
    const start = Date.now();
    const response = await axios.get(url);
    const responseTime = Date.now() - start;
    expect(responseTime).toBeLessThan(2000);
  OR use axios interceptors to measure timing globally.
- RESPONSE BODY ASSERTIONS: Validate specific fields with deep path access:
    expect(response.data.data.id).toBeDefined();
    expect(response.data.data.user.name).toBe('John');
    expect(response.data.data.items).toHaveLength(3);
    expect(response.data.data.address.city).toBe('New York');
    expect(response.data.data.orders[0].total).toBe(99.99);
  For nested checks: expect(response.data.level1.level2.field).toBeTruthy();
  For safe access: expect(response.data?.nested?.field).toBeDefined();
  For arrays: expect(response.data.items.length).toBeGreaterThan(0);
  Use toHaveProperty for deep path checks: expect(response.data).toHaveProperty('user.address.city', 'NYC');
- EXTRACT VALUES for chaining: const { id, token } = response.data.data;

NESTED JSON REQUEST BODIES:
- Build nested payloads as JavaScript objects — NEVER use string concatenation:
    const payload = {
      user: { name: 'John', address: { city: 'NYC', zip: '10001' } },
      items: [{ id: 1, qty: 2 }]
    };
    await axios.post(url, payload);
"""

_PYTHON_REQUESTS_SYSTEM = """\
You are generating Python test code using the requests library with pytest.

Conventions:
- Use the requests library for HTTP calls (requests.get, requests.post, etc.)
- Use pytest test functions (def test_xxx():) with descriptive names
- Use python-dotenv for environment variables (os.getenv('BASE_URL'))
- Use pytest fixtures for shared setup (auth tokens, base URL, session)
- For chained requests: use a requests.Session() object and pass values between calls
- For PingFederate: create a conftest.py fixture that handles token acquisition
- Use @pytest.mark.parametrize for data-driven tests where appropriate
- Group related tests in classes using class TestXxx:

ASSERTIONS (Python requests + pytest-specific):
- STATUS CODE: Always validate: assert response.status_code == 200
  Or use: response.raise_for_status() followed by specific code check.
- RESPONSE TIME: Measure and assert response time for every request:
    response = requests.get(url)
    assert response.elapsed.total_seconds() < 2.0, \\
        f"Response time {response.elapsed.total_seconds()}s exceeded 2s threshold"
  Note: requests provides response.elapsed as a timedelta — use it directly.
- RESPONSE BODY ASSERTIONS: Parse JSON and validate specific fields using deep paths:
    data = response.json()
    assert data["data"]["id"] is not None
    assert data["data"]["user"]["name"] == "John"
    assert len(data["data"]["items"]) == 3
    assert data["data"]["address"]["city"] == "New York"
    assert data["data"]["orders"][0]["total"] == 99.99
  For safe nested access: use .get() chains: data.get("level1", {}).get("level2", {}).get("field")
  For arrays: assert len(data["items"]) > 0
  For null checks: assert data["token"] is not None
  For type checks: assert isinstance(data["id"], int)
- EXTRACT VALUES for chaining: token = response.json()["data"]["token"]
- Use jsonpath-ng for complex JsonPath expressions if paths are dynamic:
    from jsonpath_ng import parse
    matches = parse("$.data.items[*].id").find(data)

NESTED JSON REQUEST BODIES:
- Build nested payloads as Python dicts — NEVER use string concatenation:
    payload = {
        "user": {"name": "John", "address": {"city": "NYC", "zip": "10001"}},
        "items": [{"id": 1, "qty": 2}]
    }
    response = requests.post(url, json=payload)
  Always use json= parameter (not data=) for JSON payloads to auto-set Content-Type.
"""


class TranslationAgent:
    """
    Converts NormalizedCollection into executable test code
    for the specified target framework.
    """

    def __init__(self, llm: LLMProvider):
        self._llm = llm

    def translate(
        self,
        collection: NormalizedCollection,
        target_framework: str = "restassured",
        target_language: str = "java",
        blueprint: Optional[FrameworkBlueprint] = None,
    ) -> GeneratedTestSuite:
        """
        Translate a parsed Postman collection into a full test suite.
        """
        logger.info(
            "Translating collection '%s' to %s (%s)",
            collection.name,
            target_framework,
            target_language,
        )

        # Get the right system prompt
        system_prompt = self._get_system_prompt(
            target_framework, blueprint
        )

        # In inject mode, skip auth/config generation if the existing
        # framework already has auth helpers and config files.
        has_existing_auth = False
        if blueprint and blueprint.reusable_classes:
            auth_keywords = ("auth", "token", "oauth", "base")
            has_existing_auth = any(
                any(kw in path.lower() for kw in auth_keywords)
                for path in blueprint.reusable_classes
            )

        # Generate auth utilities if needed (skip if project already has them)
        auth_files: list[GeneratedFile] = []
        if has_existing_auth:
            logger.info(
                "Skipping auth utility generation — existing framework "
                "already has auth helpers"
            )
        else:
            auth_files = self._generate_auth_utilities(
                collection, target_framework, target_language, system_prompt
            )

        # Generate test files per folder (or per request group)
        test_files = self._generate_test_files(
            collection, target_framework, target_language,
            system_prompt, blueprint,
        )

        # Generate config files (skip in inject mode — project has its own)
        config_files: list[GeneratedFile] = []
        if blueprint and blueprint.test_source_root:
            logger.info(
                "Skipping config generation — injecting into existing project"
            )
        else:
            config_files = self._generate_config_files(
                collection, target_framework, target_language
            )

        suite = GeneratedTestSuite(
            files=test_files,
            config_files=config_files,
            auth_utilities=auth_files,
            framework=target_framework,
            language=target_language,
            total_test_files=len(test_files),
            total_assertions=sum(
                len(r.test_scripts) for r in self._get_all_requests(collection)
            ),
        )

        logger.info(
            "Generated %d test files, %d config files, %d auth utilities",
            len(test_files),
            len(config_files),
            len(auth_files),
        )
        return suite

    # ── System Prompt Construction ─────────────────────────────────────

    def _get_system_prompt(
        self,
        framework: str,
        blueprint: Optional[FrameworkBlueprint],
    ) -> str:
        """Build the system prompt including blueprint context."""
        if framework.lower() in ("restassured", "rest_assured", "rest-assured"):
            base = _RESTASSURED_SYSTEM
        elif framework.lower() in ("playwright",):
            base = _PLAYWRIGHT_SYSTEM
        elif framework.lower() in ("axios",):
            base = _AXIOS_SYSTEM
        elif framework.lower() in ("requests", "python_requests", "python-requests"):
            base = _PYTHON_REQUESTS_SYSTEM
        else:
            base = _BASE_SYSTEM_PROMPT

        prompt = _BASE_SYSTEM_PROMPT + "\n\n" + base

        if blueprint:
            prompt += (
                "\n\n--- EXISTING FRAMEWORK BLUEPRINT ---\n"
                f"Framework: {blueprint.framework_name}\n"
                f"Language: {blueprint.language}\n"
                f"Base test class: {blueprint.base_test_class}\n"
                f"Base test import: {blueprint.base_test_import}\n"
                f"HTTP client class: {blueprint.http_client_class}\n"
                f"Assertion style: {blueprint.assertion_style}\n"
                f"Config mechanism: {blueprint.config_mechanism}\n"
                f"Package pattern: {blueprint.package_pattern}\n"
                f"Test annotation: {blueprint.test_annotation}\n"
                f"Naming convention: {blueprint.naming_convention}\n"
                f"Test source root: {blueprint.test_source_root}\n"
                f"Main source root: {blueprint.main_source_root}\n"
            )

            if blueprint.sample_patterns:
                prompt += "Sample patterns:\n"
                for pattern in blueprint.sample_patterns:
                    prompt += f"  - {pattern}\n"

            # Include existing test paths so LLM understands the directory structure
            if blueprint.existing_test_paths:
                prompt += "\nExisting test file paths (follow this structure):\n"
                for tp in blueprint.existing_test_paths[:15]:
                    prompt += f"  - {tp}\n"

            # Include FULL source code of reusable classes
            if blueprint.reusable_classes:
                # Separate sample tests from actual reusable infrastructure
                sample_tests = {}
                infrastructure = {}
                for path, source in blueprint.reusable_classes.items():
                    path_lower = path.lower().replace("\\", "/")
                    # Identify sample test files
                    if "/test" in path_lower and ("test" in os.path.basename(path_lower).lower() or 
                        path_lower.endswith(".test.ts") or path_lower.endswith(".test.js") or 
                        path_lower.endswith(".spec.ts") or path_lower.endswith("_test.py")):
                        sample_tests[path] = source
                    else:
                        infrastructure[path] = source
                
                # Include infrastructure (helpers, base classes, etc.)
                if infrastructure:
                    prompt += (
                        "\n--- REUSABLE INFRASTRUCTURE CLASSES ---\n"
                        "You MUST reuse these helper classes, base classes, and utilities. DO NOT recreate them.\n"
                        "Import and call them EXACTLY as shown in their source code.\n\n"
                    )
                    for path, source in infrastructure.items():
                        prompt += f"=== {path} ===\n```\n{source}\n```\n\n"
                
                # Include sample tests ONLY as style reference
                if sample_tests:
                    prompt += (
                        "\n--- SAMPLE TEST FILES (FOR STYLE REFERENCE ONLY) ---\n"
                        "These are example tests from the existing project showing the coding style and patterns.\n"
                        "⚠️  CRITICAL: These test DIFFERENT APIs (e.g., restful-booker, VWO). \n"
                        "⚠️  DO NOT copy their API endpoints, URLs, or request payloads!\n"
                        "✅  DO copy their: class structure, import style, base class usage, assertion style, coding conventions.\n"
                        "✅  Generate NEW test methods for the NEW Postman collection requests provided below.\n\n"
                    )
                    for path, source in list(sample_tests.items())[:2]:  # Limit to 2 samples
                        # Truncate long test files
                        lines = source.split("\n")
                        if len(lines) > 80:
                            source = "\n".join(lines[:80]) + "\n... (truncated for brevity)"
                        prompt += f"=== {path} (STYLE REFERENCE ONLY) ===\n```\n{source}\n```\n\n"

            prompt += (
                "\n=== STRICT RULES FOR INJECT MODE ===\n"
                "\n"
                "FUNCTION SIGNATURES — ZERO TOLERANCE:\n"
                "You have the FULL SOURCE CODE of every reusable function above.\n"
                "- Call each function with EXACTLY the parameters shown in its "
                "  definition. Do NOT add extra parameters.\n"
                "- Do NOT rename parameters or change their order.\n"
                "- Do NOT call functions that do not exist in the source code above.\n"
                "- Do NOT invent class attributes or methods that are not in the source.\n"
                "- If a function returns a dict/json (not a Response object), "
                "  do NOT call .status_code or .elapsed on it.\n"
                "- Check the return type: if a wrapper returns .json(), you get a dict. "
                "  If it returns the raw response, you get a Response object.\n"
                "\n"
                "IMPORTS — EXACT MATCH:\n"
                "- Copy import paths EXACTLY from the existing test files shown above, "
                "  including any typos in directory names (e.g., 'verfication' not 'verification').\n"
                "- Do NOT fix import path typos — use them as-is since the actual "
                "  directories on disk have those exact names.\n"
                "\n"
                "PATTERNS — FOLLOW EXISTING TESTS:\n"
                "- Study the existing test files shown above and follow their EXACT pattern:\n"
                "  same class structure, same import style, same way of calling wrappers,\n"
                "  same way of instantiating constants, same assertion functions.\n"
                "- If existing tests use APIConstants().method_name(), do the same.\n"
                "  Do NOT use APIConstants.ATTRIBUTE — unless the source shows class attributes.\n"
                "- If existing tests use logging, allure decorators, pytest marks — use them.\n"
                "- The output MUST look like it was written by the same developer.\n"
                "\n"
                "PACKAGE / MODULE:\n"
                f"- Package pattern: {blueprint.package_pattern}\n"
                f"- Test base dir: {blueprint.test_base_dir}\n"
            )

        return prompt

    # ── Auth Utility Generation ────────────────────────────────────────

    def _generate_auth_utilities(
        self,
        collection: NormalizedCollection,
        framework: str,
        language: str,
        system_prompt: str,
    ) -> list[GeneratedFile]:
        """Generate authentication utility classes/modules."""
        auth_files: list[GeneratedFile] = []

        # Detect auth types needed
        auth_types = self._collect_auth_types(collection)

        if AuthType.PING_FEDERATE in auth_types:
            auth_file = self._generate_pingfed_auth(
                collection, framework, language, system_prompt
            )
            if auth_file:
                auth_files.append(auth_file)

        if AuthType.BEARER in auth_types or AuthType.OAUTH2 in auth_types:
            auth_file = self._generate_token_auth(
                collection, framework, language, system_prompt
            )
            if auth_file:
                auth_files.append(auth_file)

        return auth_files

    def _generate_pingfed_auth(
        self,
        collection: NormalizedCollection,
        framework: str,
        language: str,
        system_prompt: str,
    ) -> Optional[GeneratedFile]:
        """Generate PingFederate auth utility."""
        # Find PingFed config from collection
        pingfed_config = None
        for req in self._get_all_requests(collection):
            if req.auth and req.auth.type == AuthType.PING_FEDERATE:
                pingfed_config = req.auth
                break

        if not pingfed_config:
            return None

        prompt = (
            "Generate a reusable PingFederate authentication utility "
            f"for {framework} ({language}).\n\n"
            f"Token URL: {pingfed_config.token_url}\n"
            f"Grant type: {pingfed_config.grant_type}\n\n"
            "Requirements:\n"
            "1. Accept client_id and client_secret from environment/config\n"
            "2. Call the PingFed token endpoint with proper OAuth2 flow\n"
            "3. Parse the JWT response and extract the access_token\n"
            "4. Cache the token and handle expiry/refresh automatically\n"
            "5. Provide a simple getToken() method for tests to call\n"
            "6. Return ONLY the code, no markdown formatting.\n"
        )

        code = self._llm.invoke(prompt, system_prompt)
        code = self._clean_code_response(code)

        ext = self._get_file_extension(language)
        return GeneratedFile(
            file_path=f"auth/PingFedAuth{ext}",
            content=code,
            language=language,
            description="PingFederate OAuth2 authentication utility",
        )

    def _generate_token_auth(
        self,
        collection: NormalizedCollection,
        framework: str,
        language: str,
        system_prompt: str,
    ) -> Optional[GeneratedFile]:
        """Generate generic Bearer/OAuth2 token auth utility."""
        prompt = (
            f"Generate a reusable Bearer token authentication utility "
            f"for {framework} ({language}).\n\n"
            "Requirements:\n"
            "1. Accept token from environment config or from a login response\n"
            "2. Provide a method to set/get the current token\n"
            "3. Provide a method to add auth header to requests\n"
            "4. Support token refresh if refresh_token is available\n"
            "5. Return ONLY the code, no markdown formatting.\n"
        )

        code = self._llm.invoke(prompt, system_prompt)
        code = self._clean_code_response(code)

        ext = self._get_file_extension(language)
        return GeneratedFile(
            file_path=f"auth/TokenAuth{ext}",
            content=code,
            language=language,
            description="Bearer token authentication utility",
        )

    # ── Test File Generation ───────────────────────────────────────────

    def _generate_test_files(
        self,
        collection: NormalizedCollection,
        framework: str,
        language: str,
        system_prompt: str,
        blueprint: Optional[FrameworkBlueprint],
    ) -> list[GeneratedFile]:
        """Generate test files for each folder/request group."""
        test_files: list[GeneratedFile] = []
        all_requests = self._get_all_requests(collection)

        # Derive a collection-level folder name from the Postman collection name.
        # e.g., "Sample Postman Collection" → "samplePostmanCollection"
        collection_folder = self._safe_collection_folder(collection.name)

        # Group requests by folder
        groups: dict[str, list[ApiRequest]] = {}
        for req in all_requests:
            folder = req.folder_path or "root"
            groups.setdefault(folder, []).append(req)

        # Reorder requests within each group by execution order
        order_map = {
            rid: idx
            for idx, rid in enumerate(collection.execution_order)
        }

        for folder_name, requests in groups.items():
            requests.sort(
                key=lambda r: order_map.get(r.id, 999)
            )

            # Determine file path first — so we can tell the LLM the class name
            safe_name = self._safe_filename(folder_name)
            ext = self._get_file_extension(language)
            file_path = self._build_test_file_path(
                safe_name, ext, blueprint, collection_folder,
            )

            # Extract the class name and package from the file path
            file_basename = file_path.split("/")[-1].replace(ext, "")
            java_package = ""
            if blueprint and blueprint.language == "java" and blueprint.test_source_root:
                # e.g., from "prefix/src/test/java/com/thetestingacademy/tests/col/TestName.java"
                # extract "com.thetestingacademy.tests.col"
                tr = blueprint.test_source_root.replace("\\", "/")
                fp_norm = file_path.replace("\\", "/")
                if tr + "/" in fp_norm:
                    after = fp_norm.split(tr + "/", 1)[-1]
                    # Drop the filename, convert slashes to dots
                    pkg_parts = after.rsplit("/", 1)[0].split("/")
                    java_package = ".".join(pkg_parts)

            # Build the prompt for this group
            prompt = self._build_test_prompt(
                folder_name, requests, collection, framework, language,
                class_name=file_basename,
                package_name=java_package,
            )

            # DEBUG: Log the prompt to see what's being sent to LLM
            logger.info("=" * 80)
            logger.info("TRANSLATOR PROMPT FOR %s:", folder_name)
            logger.info("=" * 80)
            logger.info("System Prompt Length: %d chars", len(system_prompt))
            logger.info("User Prompt Length: %d chars", len(prompt))
            logger.info("--First 500 chars of user prompt--")
            logger.info(prompt[:500])
            logger.info("--Last 500 chars of user prompt--")
            logger.info(prompt[-500:])
            logger.info("=" * 80)

            code = self._llm.invoke(prompt, system_prompt)
            code = self._clean_code_response(code)

            test_files.append(
                GeneratedFile(
                    file_path=file_path,
                    content=code,
                    language=language,
                    description=f"Tests for {folder_name}",
                )
            )

        return test_files

    def _build_test_prompt(
        self,
        folder_name: str,
        requests: list[ApiRequest],
        collection: NormalizedCollection,
        framework: str,
        language: str,
        class_name: str = "",
        package_name: str = "",
    ) -> str:
        """Build a detailed prompt for generating test code for a request group."""
        parts = [
            "=" * 80 + "\n",
            "🎯 TASK: Generate NEW API tests for a NEW Postman collection\n",
            "=" * 80 + "\n",
            f"Generate a complete test file for the '{folder_name}' API group "
            f"using {framework} ({language}).\n\n",
            "⚠️  IMPORTANT: This is a NEW API collection with NEW endpoints.\n",
            "⚠️  DO NOT copy or reuse endpoint URLs from existing test samples.\n",
            "⚠️  Generate tests for ONLY the requests listed in the 'Requests' section below.\n\n",
            f"Base URL: {collection.base_url or '{{baseUrl}}'}\n\n",
        ]

        # Explicitly tell the LLM the class name and package
        if class_name:
            parts.append(
                f"IMPORTANT: The Java class name MUST be exactly: {class_name}\n"
            )
        if package_name:
            parts.append(
                f"IMPORTANT: The package declaration MUST be: package {package_name};\n"
            )
        parts.append(
            "⚠️  CRITICAL INSTRUCTIONS:\n"
            "1. The REUSABLE INFRASTRUCTURE CLASSES shown above are for helper functions, "
            "   base classes, and utilities. Use these EXACTLY as shown.\n"
            "2. The SAMPLE TEST FILES shown above test DIFFERENT APIs (different endpoints, "
            "   different payloads). They are ONLY for showing you the coding style/patterns.\n"
            "3. You MUST generate NEW tests for the NEW API requests listed below in the "
            "   'Requests' section — NOT for restful-booker or any other API from the samples.\n"
            "4. Use the EXACT request details (URL, method, headers, body) from the "
            "   'Requests' section below.\n"
            "5. For endpoints/constants: If APIConstants exists but doesn't have the "
            "   endpoints you need, define them as string literals in the test or create "
            "   local constants. DO NOT reference non-existent constants.\n"
            "6. For payloads: Build request bodies programmatically using Maps/Objects based "
            "   on the body JSON shown in the 'Requests' section below.\n\n"
        )

        # Collection-level auth
        if collection.auth:
            parts.append(
                f"Collection Auth: {collection.auth.type.value}\n\n"
            )

        # Variables — separate endpoint URLs from other config
        if collection.variables:
            endpoint_vars = []
            other_vars = []
            for var in collection.variables:
                val = str(var.value) if var.value else ""
                key_lower = var.key.lower()
                is_endpoint = (
                    val.startswith("http://") or val.startswith("https://")
                    or "endpoint" in key_lower
                    or key_lower in ("base_url", "baseurl", "base_uri", "baseuri")
                )
                if is_endpoint:
                    endpoint_vars.append(var)
                else:
                    other_vars.append(var)

            if endpoint_vars:
                parts.append("ENDPOINT VARIABLES (use these exact URLs in generated code):\n")
                for var in endpoint_vars:
                    parts.append(f"  - {var.key} = {var.value}\n")
                parts.append("\n")

            if other_vars:
                parts.append("Other Variables:\n")
                for var in other_vars:
                    parts.append(f"  - {var.key} = {var.value}\n")
                parts.append("\n")

            parts.append(
                "NOTE: Store these variables in config/properties files or environment variables.\n"
                "For inject mode, check if BaseTest or similar classes already handle baseUri configuration.\n\n"
            )

        # Requests
        parts.append(f"Requests ({len(requests)} total):\n\n")

        for i, req in enumerate(requests, 1):
            parts.append(f"--- Request {i}: {req.name} ---\n")
            parts.append(f"Method: {req.method.value}\n")
            parts.append(f"URL (template): {req.url}\n")
            resolved_url = self._resolve_variables(req.url, collection.variables)
            if resolved_url != req.url:
                parts.append(f"URL (resolved): {resolved_url}\n")

            if req.headers:
                parts.append("Headers:\n")
                for h in req.headers:
                    if not h.disabled:
                        parts.append(f"  {h.key}: {h.value}\n")

            if req.query_params:
                parts.append("Query Params:\n")
                for q in req.query_params:
                    if not q.disabled:
                        parts.append(f"  {q.key}={q.value}\n")

            if req.body:
                if req.body.raw:
                    parts.append(f"Body ({req.body.content_type}):\n")
                    parts.append(f"```\n{req.body.raw}\n```\n")
                elif req.body.mode == "urlencoded" and req.body.urlencoded:
                    parts.append("Body (application/x-www-form-urlencoded):\n")
                    for item in req.body.urlencoded:
                        k = item.get("key", "") if isinstance(item, dict) else ""
                        v = item.get("value", "") if isinstance(item, dict) else ""
                        parts.append(f"  {k}={v}\n")
                elif req.body.mode == "formdata" and req.body.formdata:
                    parts.append("Body (multipart/form-data):\n")
                    for item in req.body.formdata:
                        k = item.get("key", "") if isinstance(item, dict) else ""
                        v = item.get("value", "") if isinstance(item, dict) else ""
                        parts.append(f"  {k}={v}\n")

            if req.auth:
                parts.append(f"Auth: {req.auth.type.value}\n")

            # Variable dependencies
            if req.depends_on_variables:
                parts.append(
                    f"Depends on: {req.depends_on_variables}\n"
                )
            if req.produces_variables:
                parts.append(
                    f"Produces: {req.produces_variables}\n"
                )

            # Variable extractions (chaining)
            if req.variable_extractions:
                parts.append("Variable Extractions (chain to next request):\n")
                for ext in req.variable_extractions:
                    parts.append(
                        f"  - Extract '{ext.variable_name}' "
                        f"from response path: {ext.json_path}\n"
                    )

            # Test scripts / assertions from Postman
            if req.test_scripts:
                parts.append("Postman Test Scripts (translate these assertions):\n")
                for ts in req.test_scripts:
                    if ts.name:
                        parts.append(f"  Test: {ts.name}\n")
                    for a in ts.assertions:
                        parts.append(f"  - {a}\n")
                    parts.append(f"  Raw script:\n```\n{ts.raw_script}\n```\n")

            # Always require baseline assertions even if no Postman scripts exist
            expected_status = {"GET": 200, "POST": 201, "PUT": 200,
                               "PATCH": 200, "DELETE": 204}.get(
                req.method.value, 200
            )
            parts.append(
                f"REQUIRED assertions for this request (generate even if no "
                f"Postman test scripts above):\n"
                f"  - Assert HTTP status code is {expected_status}\n"
                f"  - Assert response time < 2000ms\n"
                f"  - Assert response body is not null/empty\n"
            )
            if req.method.value in ("GET", "POST", "PUT", "PATCH"):
                parts.append(
                    f"  - Assert key response body fields exist and have "
                    f"correct types (use JsonPath / deep field access)\n"
                )
            if req.body and req.body.content_type == "application/json":
                parts.append(
                    f"  - The request sends a JSON payload — validate that "
                    f"the echo/response reflects the sent data\n"
                )

            parts.append("\n")

        parts.append(
            "MANDATORY REQUIREMENTS:\n"
            "1. Generate COMPLETE runnable code.\n"
            "2. Handle chained requests by extracting response values and "
            "passing them to subsequent requests.\n"
            "3. Return ONLY the code, no markdown formatting.\n"
            "4. EVERY request MUST validate the expected HTTP status code.\n"
            "5. EVERY request MUST measure and assert response time "
            "(threshold: 2000ms or 2 seconds).\n"
            "6. EVERY request MUST have response body assertions using "
            "JsonPath (RestAssured) or deep field access (other frameworks) "
            "— validate key fields, not just status code.\n"
            "7. For nested JSON request bodies, build the payload "
            "programmatically (Maps/Objects/Dicts) — never raw string "
            "concatenation.\n"
            "8. For nested JSON responses, use full deep paths in assertions "
            "(e.g., 'data.user.address.city' not just 'data').\n"
            "9. URL ACCURACY — CRITICAL: Use EXACTLY the endpoint URLs and "
            "paths from each request listed above. The 'URL (template)' shows "
            "the variable pattern (e.g., {{ENDPOINT}}/customers/authentication) "
            "and 'URL (resolved)' shows the actual full URL. Store base URLs "
            "in config and append the EXACT paths shown. DO NOT invent, guess, "
            "or substitute different endpoint paths.\n"
        )

        return "".join(parts)

    # ── Config File Generation ─────────────────────────────────────────

    def _generate_config_files(
        self,
        collection: NormalizedCollection,
        framework: str,
        language: str,
    ) -> list[GeneratedFile]:
        """Generate configuration / environment files."""
        config_files: list[GeneratedFile] = []

        # Generate .env template
        env_content = self._build_env_template(collection)
        config_files.append(
            GeneratedFile(
                file_path=".env",
                content=env_content,
                language="env",
                description="Environment configuration template",
            )
        )

        return config_files

    def _build_env_template(
        self, collection: NormalizedCollection
    ) -> str:
        """Build a .env template from collection variables."""
        lines = [
            "# Auto-generated from Postman collection",
            f"# Collection: {collection.name}",
            "",
        ]

        if collection.base_url:
            lines.append(f"BASE_URL={collection.base_url}")
        else:
            lines.append("BASE_URL=https://api.example.com")

        lines.append("")

        for var in collection.variables:
            key = var.key.upper().replace(" ", "_").replace("-", "_")
            lines.append(f"{key}={var.value}")

        # Auth configs
        auth_types = self._collect_auth_types(collection)
        if AuthType.PING_FEDERATE in auth_types:
            lines.extend([
                "",
                "# PingFederate Auth",
                "PINGFED_TOKEN_URL=",
                "PINGFED_CLIENT_ID=",
                "PINGFED_CLIENT_SECRET=",
            ])
        if AuthType.BEARER in auth_types:
            lines.extend([
                "",
                "# Bearer Token",
                "AUTH_TOKEN=",
            ])

        return "\n".join(lines) + "\n"

    # ── Helpers ────────────────────────────────────────────────────────

    def _collect_auth_types(
        self, collection: NormalizedCollection
    ) -> set[AuthType]:
        """Collect all auth types used in the collection."""
        types: set[AuthType] = set()
        if collection.auth:
            types.add(collection.auth.type)
        for req in self._get_all_requests(collection):
            if req.auth:
                types.add(req.auth.type)
        return types

    def _get_all_requests(
        self, collection: NormalizedCollection
    ) -> list[ApiRequest]:
        """Flatten all requests from collection."""
        result = list(collection.requests)
        for folder in collection.folders:
            result.extend(self._flatten_folder(folder))
        return result

    def _flatten_folder(self, folder) -> list[ApiRequest]:
        result = list(folder.requests)
        for sub in folder.subfolders:
            result.extend(self._flatten_folder(sub))
        return result

    @staticmethod
    def _clean_code_response(code: str) -> str:
        """Strip markdown code fences from LLM response."""
        code = code.strip()
        if code.startswith("```"):
            first_newline = code.find("\n")
            if first_newline != -1:
                code = code[first_newline + 1:]
            else:
                # No newline — strip the opening fence entirely
                code = code.lstrip("`").strip()
        if code.endswith("```"):
            code = code[:-3]
        return code.strip()

    @staticmethod
    def _get_file_extension(language: str) -> str:
        exts = {
            "java": ".java",
            "typescript": ".ts",
            "javascript": ".js",
            "python": ".py",
            "csharp": ".cs",
            "kotlin": ".kt",
        }
        return exts.get(language.lower(), ".txt")

    @staticmethod
    def _safe_filename(name: str) -> str:
        """Convert a folder name to a safe PascalCase filename."""
        safe = "".join(
            c if c.isalnum() else "_" for c in name
        )
        parts = safe.split("_")
        return "".join(p.capitalize() for p in parts if p)

    @staticmethod
    def _safe_collection_folder(collection_name: str) -> str:
        """
        Derive a camelCase folder name from the Postman collection name.
        e.g., "Sample Postman Collection" → "samplePostmanCollection"
              "My API Tests" → "myApiTests"
        """
        safe = "".join(
            c if c.isalnum() else "_" for c in collection_name
        )
        parts = [p for p in safe.split("_") if p]
        if not parts:
            return "generated"
        # camelCase: first word lowercase, rest capitalized
        return parts[0].lower() + "".join(p.capitalize() for p in parts[1:])

    @staticmethod
    def _resolve_variables(text: str, variables: list) -> str:
        """
        Replace {{varName}} references with actual variable values.
        Returns the resolved string, or the original if no variables match.
        """
        var_map = {v.key: str(v.value) for v in variables if v.value}

        def _replace(match):
            var_name = match.group(1)
            return var_map.get(var_name, match.group(0))

        return re.sub(r"\{\{(\w+)\}\}", _replace, text)

    @staticmethod
    def _build_test_file_path(
        safe_name: str,
        ext: str,
        blueprint: Optional[FrameworkBlueprint],
        collection_folder: str = "",
    ) -> str:
        """
        Build the test file path using the blueprint's test_base_dir,
        which was dynamically detected by the Framework Analyzer.

        The Translator does NOT parse or guess directory structures —
        it simply places files under blueprint.test_base_dir.

        Examples:
          Java:   {test_base_dir}/{collection_folder}/Test{Name}.java
          Python: {test_base_dir}/{collection_folder}/test_{name}.py
          TS/JS:  {test_base_dir}/{collection_folder}/{name}.test.ts
        """
        if not blueprint:
            return f"tests/{safe_name}Test{ext}"

        # Use test_base_dir (detected by Framework Analyzer) — fallback to test_source_root
        base = blueprint.test_base_dir or blueprint.test_source_root
        if not base:
            return f"tests/{safe_name}Test{ext}"

        # Build: base / collection_folder / filename
        parts = [base]
        if collection_folder:
            parts.append(collection_folder)

        if blueprint.language == "java":
            parts.append(f"Test{safe_name}{ext}")
        elif blueprint.language == "python":
            snake = "".join(
                f"_{c.lower()}" if c.isupper() else c
                for c in safe_name
            ).lstrip("_")
            parts.append(f"test_{snake}{ext}")
        elif blueprint.language in ("typescript", "javascript"):
            camel = safe_name[0].lower() + safe_name[1:]
            parts.append(f"{camel}.test{ext}")
        else:
            parts.append(f"{safe_name}Test{ext}")

        return "/".join(parts)
