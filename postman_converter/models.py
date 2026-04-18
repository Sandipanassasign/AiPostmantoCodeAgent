"""
Pydantic data models representing the Normalized API Model.
These are the canonical internal representations used by all agents.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Optional
from pydantic import BaseModel, Field


# ── Enums ──────────────────────────────────────────────────────────────

class HttpMethod(str, Enum):
    GET = "GET"
    POST = "POST"
    PUT = "PUT"
    PATCH = "PATCH"
    DELETE = "DELETE"
    HEAD = "HEAD"
    OPTIONS = "OPTIONS"


class AuthType(str, Enum):
    NONE = "none"
    BEARER = "bearer"
    BASIC = "basic"
    API_KEY = "apikey"
    OAUTH2 = "oauth2"
    PING_FEDERATE = "pingfederate"


class VariableScope(str, Enum):
    ENVIRONMENT = "environment"
    COLLECTION = "collection"
    LOCAL = "local"
    GLOBAL = "global"


# ── Auth Models ────────────────────────────────────────────────────────

class AuthConfig(BaseModel):
    """Represents authentication configuration from a Postman request."""
    type: AuthType = AuthType.NONE
    token: Optional[str] = None
    token_url: Optional[str] = None        # For PingFederate / OAuth2
    client_id: Optional[str] = None
    client_secret: Optional[str] = None
    username: Optional[str] = None          # For Basic auth
    password: Optional[str] = None
    api_key_header: Optional[str] = None    # Header name for API key
    api_key_value: Optional[str] = None
    grant_type: Optional[str] = None        # e.g., "client_credentials"
    extra: dict[str, Any] = Field(default_factory=dict)


# ── Variable Models ────────────────────────────────────────────────────

class Variable(BaseModel):
    """A Postman variable (environment, collection, or local)."""
    key: str
    value: Any = ""
    scope: VariableScope = VariableScope.ENVIRONMENT
    description: Optional[str] = None


class VariableExtraction(BaseModel):
    """
    Represents a variable being extracted from a response.
    e.g., pm.environment.set("token", jsonData.access_token)
    """
    variable_name: str
    json_path: str                          # e.g., "access_token" or "data.accounts[0].id"
    scope: VariableScope = VariableScope.ENVIRONMENT


# ── Request / Response Models ──────────────────────────────────────────

class Header(BaseModel):
    key: str
    value: str
    disabled: bool = False
    description: Optional[str] = None


class QueryParam(BaseModel):
    key: str
    value: str
    disabled: bool = False


class RequestBody(BaseModel):
    """Request body with support for nested JSON."""
    mode: str = "raw"                       # raw, urlencoded, formdata, graphql
    raw: Optional[str] = None               # Raw JSON / XML string
    content_type: Optional[str] = None      # e.g., "application/json"
    urlencoded: list[dict[str, str]] = Field(default_factory=list)
    formdata: list[dict[str, Any]] = Field(default_factory=list)


class TestScript(BaseModel):
    """Represents a Postman test or pre-request script."""
    name: Optional[str] = None
    script_type: str = "test"               # "test" or "prerequest"
    raw_script: str = ""                    # Original Postman JS
    assertions: list[str] = Field(default_factory=list)
    variable_extractions: list[VariableExtraction] = Field(
        default_factory=list
    )


class ApiRequest(BaseModel):
    """A single parsed API request from the Postman collection."""
    id: str = ""
    name: str
    description: Optional[str] = None
    method: HttpMethod = HttpMethod.GET
    url: str
    headers: list[Header] = Field(default_factory=list)
    query_params: list[QueryParam] = Field(default_factory=list)
    body: Optional[RequestBody] = None
    auth: Optional[AuthConfig] = None
    pre_request_scripts: list[TestScript] = Field(default_factory=list)
    test_scripts: list[TestScript] = Field(default_factory=list)
    variable_extractions: list[VariableExtraction] = Field(
        default_factory=list
    )
    folder_path: str = ""                   # e.g., "Auth/Login"

    # Dependency tracking
    depends_on_variables: list[str] = Field(default_factory=list)
    produces_variables: list[str] = Field(default_factory=list)


# ── Collection-Level Models ───────────────────────────────────────────

class Folder(BaseModel):
    """A folder in the Postman collection (can be nested)."""
    name: str
    description: Optional[str] = None
    requests: list[ApiRequest] = Field(default_factory=list)
    subfolders: list[Folder] = Field(default_factory=list)
    auth: Optional[AuthConfig] = None       # Folder-level auth


class NormalizedCollection(BaseModel):
    """
    The Normalized API Model — the canonical output of the Parser Agent.
    All downstream agents consume this model.
    """
    name: str
    description: Optional[str] = None
    base_url: Optional[str] = None
    auth: Optional[AuthConfig] = None       # Collection-level auth

    variables: list[Variable] = Field(default_factory=list)
    folders: list[Folder] = Field(default_factory=list)
    requests: list[ApiRequest] = Field(default_factory=list)

    # Dependency graph: ordered list of request IDs
    execution_order: list[str] = Field(default_factory=list)

    # Metadata
    schema_version: str = "v2.1.0"
    total_requests: int = 0
    total_folders: int = 0


# ── Framework Blueprint ───────────────────────────────────────────────

class FrameworkBlueprint(BaseModel):
    """
    Captured patterns from an existing automation framework.
    Produced by the Framework Analyzer Agent.
    """
    framework_name: str = ""                # e.g., "RestAssured", "Playwright"
    language: str = ""                      # e.g., "java", "typescript"
    base_test_class: Optional[str] = None   # e.g., "BaseApiTest"
    base_test_import: Optional[str] = None  # e.g., "com.gdbank.tests.BaseApiTest"
    http_client_class: Optional[str] = None # e.g., "ApiHelper"
    assertion_style: str = ""               # e.g., "assertThat", "expect"
    config_mechanism: str = ""              # e.g., "properties", "yaml", "env"
    package_pattern: str = ""               # e.g., "com.gdbank.tests.{folder}"
    test_annotation: str = ""               # e.g., "@Test", "test()"
    directory_structure: dict[str, str] = Field(default_factory=dict)
    naming_convention: str = "camelCase"    # camelCase, snake_case, PascalCase
    sample_patterns: list[str] = Field(default_factory=list)

    # ── Enhanced fields for inject mode ──
    # Full source code of key reusable classes (BaseTest, AssertActions, etc.)
    reusable_classes: dict[str, str] = Field(default_factory=dict)
    # Relative path from project root to the test source root
    # e.g., "src/test/java" for Maven, "tests/" for pytest
    test_source_root: str = ""
    # Relative path from project root to the main source root
    # e.g., "src/main/java" for Maven
    main_source_root: str = ""
    # Existing test class paths for reference
    # e.g., ["com/thetestingacademy/tests/restfulbooker/crud/createBooking/TestCreateBooking.java"]
    existing_test_paths: list[str] = Field(default_factory=list)
    # The full relative path where new test folders should be placed.
    # Dynamically detected from existing test file locations.
    # e.g., "APIAutomation.../src/test/java/com/thetestingacademy/tests"
    # For Python: "tests/" — For Node: "src/tests/" etc.
    test_base_dir: str = ""


# ── Code Generation Output ────────────────────────────────────────────

class GeneratedFile(BaseModel):
    """A single file generated by the Translation Agent."""
    file_path: str                          # Relative path in the output project
    content: str
    language: str                           # "java", "typescript", etc.
    description: Optional[str] = None


class GeneratedTestSuite(BaseModel):
    """Complete output of the code generation pipeline."""
    files: list[GeneratedFile] = Field(default_factory=list)
    config_files: list[GeneratedFile] = Field(default_factory=list)
    auth_utilities: list[GeneratedFile] = Field(default_factory=list)
    framework: str = ""
    language: str = ""
    total_test_files: int = 0
    total_assertions: int = 0
