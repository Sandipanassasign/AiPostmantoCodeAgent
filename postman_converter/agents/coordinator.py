"""
Coordinator Agent — the main orchestrator that ties all agents together.
Implements the full pipeline: Sanitize → Parse → Analyze → Translate → Review → Package.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from postman_converter.config import AgentConfig
from postman_converter.llm_provider import LLMProvider
from postman_converter.models import (
    FrameworkBlueprint,
    GeneratedTestSuite,
    NormalizedCollection,
)
from postman_converter.agents.sanitizer import SanitizerAgent
from postman_converter.agents.parser import ParserAgent
from postman_converter.agents.framework_analyzer import FrameworkAnalyzerAgent
from postman_converter.agents.translator import TranslationAgent
from postman_converter.agents.reviewer import ReviewerAgent
from postman_converter.agents.packager import PackagerAgent

logger = logging.getLogger(__name__)


@dataclass
class PipelineResult:
    """Result of a full pipeline execution."""
    success: bool = False
    collection_name: str = ""
    total_requests: int = 0
    total_files_generated: int = 0
    output_path: str = ""
    sanitizer_findings: int = 0
    review_iterations: int = 0
    execution_time_seconds: float = 0.0
    errors: list[str] = field(default_factory=list)

    # Intermediate results for inspection
    normalized_collection: Optional[NormalizedCollection] = None
    blueprint: Optional[FrameworkBlueprint] = None
    suite: Optional[GeneratedTestSuite] = None


class CoordinatorAgent:
    """
    The man-in-the-middle orchestrator.
    Routes user input through the full agent pipeline.
    """

    def __init__(self, config: Optional[AgentConfig] = None):
        self.config = config or AgentConfig.from_env()

        # Validate config
        errors = self.config.validate()
        if errors:
            logger.warning("Config validation warnings: %s", errors)

        # Initialize LLM provider
        self._llm = LLMProvider(self.config)

        # Initialize agents
        self._sanitizer = SanitizerAgent()
        self._parser = ParserAgent()
        self._analyzer = FrameworkAnalyzerAgent(self._llm)
        self._translator = TranslationAgent(self._llm)
        self._reviewer = ReviewerAgent(
            self._llm,
            max_iterations=self.config.max_review_iterations,
        )
        self._packager = PackagerAgent()

    # ── Main Pipeline ──────────────────────────────────────────────────

    def run(
        self,
        postman_json: dict[str, Any] | str,
        target_framework: str = "restassured",
        target_language: str = "java",
        existing_project_path: Optional[str] = None,
        output_dir: str = "./output",
        skip_review: bool = False,
        on_step: Optional[callable] = None,
        environment_json: Optional[dict[str, Any]] = None,
        payload_files: Optional[list[dict[str, Any]]] = None,
    ) -> PipelineResult:
        """
        Execute the full conversion pipeline.

        Args:
            postman_json: Postman collection dict or file path
            target_framework: Target framework (restassured, playwright, etc.)
            target_language: Target language (java, typescript, etc.)
            existing_project_path: Path to existing framework (for Blueprint)
            output_dir: Output directory for generated files
            skip_review: Skip the review step (faster, less safe)
            on_step: Optional callback(step_index, step_name, status) for
                     live progress updates. status is one of:
                     "running", "done", "skipped", "error"
            environment_json: Postman environment export dict (optional)
            payload_files: List of {"name": filename, "data": parsed_json}
                           external payload files to attach to requests (optional)

        Returns:
            PipelineResult with all details
        """
        start_time = time.time()
        result = PipelineResult()
        self._packager = PackagerAgent(output_dir=output_dir)

        def _notify(step: int, name: str, status: str,
                    detail: str = "", metadata: Optional[dict] = None):
            logger.info("%-12s %s %s", f"[{status.upper()}]", name, detail)
            if on_step:
                on_step(step, name, status, detail, metadata or {})

        try:
            # Step 0: Load collection
            _notify(0, "Load Collection", "running")
            collection_data = self._load_collection(postman_json)

            # Merge environment variables into collection
            env_count = 0
            env_keys = []
            if environment_json:
                env_count = self._merge_environment(
                    collection_data, environment_json
                )
                env_keys = [
                    v.get("key") for v in environment_json.get("values", [])
                    if v.get("enabled", True) and v.get("key")
                ]

            # Merge external payload files into matching request bodies
            payload_count = 0
            payload_names = []
            if payload_files:
                payload_count = self._merge_payloads(
                    collection_data, payload_files
                )
                payload_names = [pf.get("name", "") for pf in payload_files]

            detail_parts = ["JSON loaded"]
            if env_count:
                detail_parts.append(f"{env_count} env vars merged")
            if payload_count:
                detail_parts.append(f"{payload_count} payloads attached")

            col_info = collection_data.get("info", {})
            col_vars = collection_data.get("variable", [])
            total_items = len(self._flatten_items(collection_data.get("item", [])))
            _notify(0, "Load Collection", "done", ", ".join(detail_parts), {
                "collection_name": col_info.get("name", "Unknown"),
                "schema": col_info.get("schema", "unknown"),
                "total_requests": total_items,
                "collection_variables": [v.get("key", "") for v in col_vars if isinstance(v, dict)],
                "env_variables_merged": env_keys,
                "payloads_attached": payload_names,
            })

            # Step 1: Sanitize
            _notify(1, "Sanitizer Agent", "running")
            sanitized = self._sanitizer.sanitize_collection(collection_data)
            result.sanitizer_findings = len(self._sanitizer.findings)
            findings_summary = []
            for f in self._sanitizer.findings[:20]:  # cap at 20
                findings_summary.append({
                    "path": f.get("path", ""),
                    "type": f.get("type", ""),
                    "preview": f.get("preview", ""),
                })
            _notify(1, "Sanitizer Agent", "done",
                    f"{result.sanitizer_findings} secrets redacted", {
                        "total_findings": result.sanitizer_findings,
                        "findings": findings_summary,
                    })

            # Step 2: Parse
            _notify(2, "Parser Agent", "running")
            normalized = self._parser.parse(sanitized)
            result.normalized_collection = normalized
            result.collection_name = normalized.name
            result.total_requests = normalized.total_requests

            requests_list = []
            for req in (normalized.requests + [
                r for folder in normalized.folders
                for r in folder.requests
            ]):
                requests_list.append({
                    "name": req.name,
                    "method": req.method.value,
                    "url": req.url[:80],
                    "has_body": req.body is not None,
                    "has_tests": len(req.test_scripts) > 0,
                    "depends_on": req.depends_on_variables,
                    "produces": req.produces_variables,
                })

            folders_list = [f.name for f in normalized.folders]
            _notify(2, "Parser Agent", "done",
                    f"{normalized.total_requests} requests, "
                    f"{normalized.total_folders} folders, "
                    f"{len(normalized.execution_order)} chained", {
                        "requests": requests_list,
                        "folders": folders_list,
                        "execution_order_count": len(normalized.execution_order),
                        "base_url": normalized.base_url or "not detected",
                        "auth_type": normalized.auth.type.value if normalized.auth else "none",
                    })

            # Step 3: Framework Analyzer
            blueprint = None
            analyzer_steps: list[dict] = []
            if existing_project_path:
                _notify(3, "Framework Analyzer Agent", "running")

                def _on_analyzer_detail(sub_step, message, data=None):
                    """Forward analyzer sub-steps to the main callback."""
                    step_info = {
                        "sub_step": sub_step,
                        "message": message,
                        "data": data or {},
                    }
                    analyzer_steps.append(step_info)
                    _notify(3, "Framework Analyzer Agent", "running",
                            f"[{sub_step}] {message}", {
                                "current_sub_step": sub_step,
                                "message": message,
                                "sub_step_data": data or {},
                                "steps_completed": len(analyzer_steps),
                            })

                blueprint = self._analyzer.analyze(
                    existing_project_path,
                    on_detail=_on_analyzer_detail,
                )
                result.blueprint = blueprint
                _notify(3, "Framework Analyzer Agent", "done",
                        f"{blueprint.framework_name} ({blueprint.language})", {
                            "framework": blueprint.framework_name,
                            "language": blueprint.language,
                            "base_test_class": blueprint.base_test_class,
                            "assertion_style": blueprint.assertion_style,
                            "config_mechanism": blueprint.config_mechanism,
                            "naming_convention": blueprint.naming_convention,
                            "test_base_dir": blueprint.test_base_dir,
                            "reusable_files": len(blueprint.reusable_classes),
                            "sample_patterns_count": len(blueprint.sample_patterns),
                            "analyzer_steps": analyzer_steps,
                        })

                if blueprint.framework_name != "unknown":
                    target_framework = blueprint.framework_name
                if blueprint.language != "unknown":
                    target_language = blueprint.language
            else:
                _notify(3, "Framework Analyzer Agent", "skipped",
                        "No existing project provided", {})

            # Step 4: Translate
            _notify(4, "Translator Agent", "running",
                    f"Generating {target_framework} ({target_language})")
            suite = self._translator.translate(
                collection=normalized,
                target_framework=target_framework,
                target_language=target_language,
                blueprint=blueprint,
            )

            files_detail = [
                {"path": f.file_path, "language": f.language,
                 "lines": f.content.count("\n") + 1}
                for f in suite.files
            ]
            auth_detail = [
                {"path": f.file_path, "language": f.language}
                for f in suite.auth_utilities
            ]
            _notify(4, "Translator Agent", "done",
                    f"{len(suite.files)} test files, "
                    f"{len(suite.auth_utilities)} auth utilities", {
                        "framework": target_framework,
                        "language": target_language,
                        "test_files": files_detail,
                        "auth_files": auth_detail,
                        "config_files": [f.file_path for f in suite.config_files],
                    })

            # Step 5: Review
            if not skip_review:
                _notify(5, "Reviewer Agent", "running",
                        f"Max {self.config.max_review_iterations} iterations")
                suite = self._reviewer.review_suite(suite)
                _notify(5, "Reviewer Agent", "done", "Self-healing complete", {
                    "max_iterations": self.config.max_review_iterations,
                    "files_reviewed": len(suite.files) + len(suite.auth_utilities),
                })
            else:
                _notify(5, "Reviewer Agent", "skipped", "Review disabled", {})

            result.suite = suite

            # Step 6: Package
            _notify(6, "Packager Agent", "running")
            if existing_project_path:
                written = self._packager.package_inject(
                    suite, existing_project_path
                )
                result.output_path = existing_project_path
                result.total_files_generated = len(written)
                _notify(6, "Packager Agent", "done",
                        f"{result.total_files_generated} files injected", {
                            "mode": "inject",
                            "target_path": existing_project_path,
                            "files_written": written,
                        })
            else:
                zip_path = self._packager.package_standalone(suite)
                result.output_path = zip_path
                result.total_files_generated = (
                    len(suite.files)
                    + len(suite.config_files)
                    + len(suite.auth_utilities)
                )
                all_paths = (
                    [f.file_path for f in suite.files]
                    + [f.file_path for f in suite.auth_utilities]
                    + [f.file_path for f in suite.config_files]
                )
                _notify(6, "Packager Agent", "done",
                        f"{result.total_files_generated} files packaged", {
                            "mode": "standalone",
                            "output_path": zip_path,
                            "files": all_paths,
                        })

            result.success = True

        except Exception as e:
            logger.error("Pipeline failed: %s", str(e), exc_info=True)
            result.errors.append(str(e))

        result.execution_time_seconds = round(
            time.time() - start_time, 2
        )

        self._log_summary(result)
        return result

    # ── Helpers ────────────────────────────────────────────────────────

    @staticmethod
    def _load_collection(
        source: dict[str, Any] | str,
    ) -> dict[str, Any]:
        """Load collection from dict or file path."""
        if isinstance(source, dict):
            return source
        if isinstance(source, str):
            path = Path(source)
            if path.exists():
                with open(path, "r", encoding="utf-8") as f:
                    return json.load(f)
            else:
                # Try parsing as JSON string
                try:
                    return json.loads(source)
                except json.JSONDecodeError:
                    raise FileNotFoundError(
                        f"Cannot load collection: {source}"
                    )
        raise ValueError(
            "postman_json must be a dict, file path, or JSON string"
        )

    @staticmethod
    def _merge_environment(
        collection: dict[str, Any],
        env_json: dict[str, Any],
    ) -> int:
        """
        Merge a Postman environment export into the collection's variables.

        Postman environment format:
        {
            "name": "My Env",
            "values": [
                {"key": "baseUrl", "value": "https://...", "enabled": true},
                ...
            ]
        }

        Returns count of variables merged.
        """
        env_values = env_json.get("values", [])
        if not env_values:
            return 0

        # Get existing collection variables (or create the list)
        existing_vars = collection.setdefault("variable", [])
        existing_keys = {
            v.get("key") for v in existing_vars if isinstance(v, dict)
        }

        merged = 0
        for entry in env_values:
            if not isinstance(entry, dict):
                continue
            if entry.get("enabled", True) is False:
                continue

            key = entry.get("key", "")
            value = entry.get("value", "")

            if not key:
                continue

            if key in existing_keys:
                # Override collection variable with environment value
                for v in existing_vars:
                    if isinstance(v, dict) and v.get("key") == key:
                        v["value"] = value
                        break
            else:
                existing_vars.append({
                    "key": key,
                    "value": value,
                    "description": f"From environment: {env_json.get('name', 'unknown')}",
                })
                existing_keys.add(key)

            merged += 1

        logger.info(
            "Merged %d variables from environment '%s'",
            merged, env_json.get("name", "unknown"),
        )
        return merged

    @staticmethod
    def _merge_payloads(
        collection: dict[str, Any],
        payload_files: list[dict[str, Any]],
    ) -> int:
        """
        Attach external JSON payload files to matching request bodies.

        Matching logic:
        - Payload filename (without extension) is compared to request names
        - A payload matches if the request name contains the filename (case-insensitive)
        - If no match, the payload is attached to the first POST/PUT/PATCH
          request that has no body

        Also makes all payload data available as collection variables
        for reference in the translation prompt.

        Returns count of payloads attached.
        """
        if not payload_files:
            return 0

        items = collection.get("item", [])
        all_items = CoordinatorAgent._flatten_items(items)
        attached = 0

        for pf in payload_files:
            pf_name = pf.get("name", "").rsplit(".", 1)[0].lower()  # strip extension
            pf_data = pf.get("data")
            if pf_data is None:
                continue

            payload_str = json.dumps(pf_data, indent=2)
            matched = False

            # Strategy 1: Match by name
            for item in all_items:
                item_name = item.get("name", "").lower()
                if pf_name and pf_name in item_name:
                    request = item.get("request", {})
                    request["body"] = {
                        "mode": "raw",
                        "raw": payload_str,
                        "options": {"raw": {"language": "json"}},
                    }
                    # Ensure Content-Type header
                    headers = request.get("header", [])
                    has_ct = any(
                        h.get("key", "").lower() == "content-type"
                        for h in headers if isinstance(h, dict)
                    )
                    if not has_ct:
                        headers.append({
                            "key": "Content-Type",
                            "value": "application/json",
                        })
                        request["header"] = headers
                    matched = True
                    attached += 1
                    logger.info(
                        "Attached payload '%s' to request '%s'",
                        pf.get("name"), item.get("name"),
                    )
                    break

            # Strategy 2: Attach to first POST/PUT/PATCH without a body
            if not matched:
                for item in all_items:
                    request = item.get("request", {})
                    method = request.get("method", "").upper()
                    body = request.get("body")
                    has_body = body and body.get("raw", "").strip()
                    if method in ("POST", "PUT", "PATCH") and not has_body:
                        request["body"] = {
                            "mode": "raw",
                            "raw": payload_str,
                            "options": {"raw": {"language": "json"}},
                        }
                        headers = request.get("header", [])
                        has_ct = any(
                            h.get("key", "").lower() == "content-type"
                            for h in headers if isinstance(h, dict)
                        )
                        if not has_ct:
                            headers.append({
                                "key": "Content-Type",
                                "value": "application/json",
                            })
                            request["header"] = headers
                        attached += 1
                        logger.info(
                            "Attached payload '%s' to bodyless request '%s'",
                            pf.get("name"), item.get("name"),
                        )
                        break

        return attached

    @staticmethod
    def _flatten_items(items: list[dict]) -> list[dict]:
        """Recursively flatten nested Postman items (folders → requests)."""
        result = []
        for item in items:
            if "item" in item:
                result.extend(CoordinatorAgent._flatten_items(item["item"]))
            else:
                result.append(item)
        return result

    @staticmethod
    def _log_summary(result: PipelineResult) -> None:
        """Log a final summary of the pipeline execution."""
        logger.info("═" * 60)
        logger.info("PIPELINE SUMMARY")
        logger.info("═" * 60)
        logger.info("Status:          %s", "✅ SUCCESS" if result.success else "❌ FAILED")
        logger.info("Collection:      %s", result.collection_name)
        logger.info("Total requests:  %d", result.total_requests)
        logger.info("Files generated: %d", result.total_files_generated)
        logger.info("Secrets redacted:%d", result.sanitizer_findings)
        logger.info("Output:          %s", result.output_path)
        logger.info("Time:            %.2fs", result.execution_time_seconds)
        if result.errors:
            for err in result.errors:
                logger.error("Error: %s", err)
        logger.info("═" * 60)
