"""
Framework Analyzer Agent — scans an existing automation codebase
and produces a FrameworkBlueprint describing its patterns.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Optional

from postman_converter.llm_provider import LLMProvider
from postman_converter.models import FrameworkBlueprint

logger = logging.getLogger(__name__)

# ── File extension → language mapping ─────────────────────────────────

_LANG_MAP = {
    ".java": "java",
    ".ts": "typescript",
    ".js": "javascript",
    ".py": "python",
    ".cs": "csharp",
    ".kt": "kotlin",
    ".rb": "ruby",
    ".go": "go",
}

# ── Framework detection markers ───────────────────────────────────────

_FRAMEWORK_MARKERS = {
    "restassured": [
        "io.restassured",
        "RestAssured",
        "given()",
        ".when()",
        ".then()",
    ],
    "playwright": [
        "@playwright",
        "playwright",
        "page.goto",
        "request.newContext",
        "APIRequestContext",
    ],
    "axios": ["axios", "axios.get", "axios.post"],
    "requests": ["import requests", "requests.get", "requests.post"],
    "karate": ["karate", "Feature:", "Scenario:"],
    "cypress": ["cy.", "cypress", "describe("],
    "testng": ["@Test", "org.testng", "TestNG"],
    "junit": ["@Test", "org.junit", "JUnit"],
    "pytest": ["def test_", "pytest", "@pytest"],
    "jest": ["describe(", "it(", "expect(", "jest"],
}

_SYSTEM_PROMPT = """\
You are a senior test automation architect. Analyze the following code samples \
from an existing test automation framework and produce a structured analysis. \
Focus on identifying:
1. The primary testing framework (RestAssured, Playwright, Axios, etc.)
2. The programming language
3. Base test class patterns (inheritance, setup/teardown)
4. HTTP client patterns (wrapper classes, helper methods)
5. Assertion style (assertThat, assertEquals, expect, etc.)
6. Configuration loading (properties files, YAML, env vars)
7. Package/directory naming conventions
8. Test naming conventions (camelCase, snake_case, etc.)

Return your analysis as a JSON object with these keys:
{
  "framework_name": "...",
  "language": "...",
  "base_test_class": "...",
  "base_test_import": "...",
  "http_client_class": "...",
  "assertion_style": "...",
  "config_mechanism": "...",
  "package_pattern": "...",
  "test_annotation": "...",
  "naming_convention": "...",
  "sample_patterns": ["pattern1", "pattern2"]
}
"""


class FrameworkAnalyzerAgent:
    """
    Scans an existing test automation project directory
    and produces a FrameworkBlueprint.
    """

    def __init__(self, llm: LLMProvider):
        self._llm = llm
        self._cache: dict[str, FrameworkBlueprint] = {}

    def analyze(
        self,
        project_path: str,
        force_refresh: bool = False,
        on_detail: Optional[callable] = None,
    ) -> FrameworkBlueprint:
        """
        Analyze a project directory and return a FrameworkBlueprint.

        Args:
            project_path: Path to the existing automation project.
            force_refresh: Bypass cache.
            on_detail: Optional callback(sub_step, message, data) for
                       real-time progress reporting during analysis.
        """
        cache_key = os.path.abspath(project_path)

        def _emit(sub_step: str, message: str, data: dict = None):
            logger.info("[Analyzer] %s: %s", sub_step, message)
            if on_detail:
                on_detail(sub_step, message, data or {})

        if not force_refresh and cache_key in self._cache:
            _emit("cache", "Returning cached blueprint")
            return self._cache[cache_key]

        _emit("start", f"Scanning project at {project_path}")

        # Step 1: Scan files and detect language/framework
        _emit("scan", "Scanning files, detecting languages and config files…")
        scan_result = self._scan_project(project_path)
        _emit("scan", "File scan complete", {
            "languages": scan_result.get("languages", {}),
            "config_files": [
                os.path.basename(c) for c in scan_result.get("config_files", [])
            ],
            "directories": list(scan_result.get("directory_structure", {}).keys()),
        })

        # Step 2: Collect representative code samples
        _emit("samples", "Collecting representative code samples…")
        samples = self._collect_samples(project_path, scan_result)
        _emit("samples", f"Collected {len(samples)} code samples", {
            "files": [s["path"] for s in samples],
        })

        # Step 3: Collect all reusable source files
        _emit("reusable", "Reading all reusable classes (src/main, base, asserts, POJOs, modules)…")
        reusable = self._collect_reusable_classes(project_path)
        # Categorize for display
        categories: dict[str, list[str]] = {}
        for path in reusable:
            p_lower = path.replace("\\", "/").lower()
            if "/pojo" in p_lower or "/model" in p_lower:
                categories.setdefault("POJOs / Models", []).append(path)
            elif "/module" in p_lower or "/payload" in p_lower or "/manager" in p_lower:
                categories.setdefault("Modules / Payload Managers", []).append(path)
            elif "/endpoint" in p_lower or "/constant" in p_lower or "/route" in p_lower:
                categories.setdefault("Endpoints / Constants", []).append(path)
            elif "/base" in p_lower or "/abstract" in p_lower:
                categories.setdefault("Base Classes", []).append(path)
            elif "/assert" in p_lower or "/verif" in p_lower:
                categories.setdefault("Assertion Helpers", []).append(path)
            elif "/test" in p_lower:
                categories.setdefault("Sample Tests", []).append(path)
            else:
                categories.setdefault("Other Utilities", []).append(path)
        _emit("reusable", f"Collected {len(reusable)} reusable files", {
            "total": len(reusable),
            "categories": {k: len(v) for k, v in categories.items()},
            "files_by_category": categories,
        })

        # Step 4: Detect source roots and existing test paths
        _emit("roots", "Detecting source roots and test directory structure…")
        source_info = self._detect_source_roots(project_path)
        _emit("roots", "Source roots detected", {
            "test_source_root": source_info.get("test_source_root", ""),
            "main_source_root": source_info.get("main_source_root", ""),
            "existing_test_count": len(source_info.get("existing_test_paths", [])),
        })

        # Step 5: Detect test_base_dir
        _emit("test_base", "Analyzing existing test locations to find test base directory…")
        test_base_dir = self._detect_test_base_dir(
            source_info.get("test_source_root", ""),
            source_info.get("existing_test_paths", []),
        )
        _emit("test_base", f"Test base dir: {test_base_dir}", {
            "test_base_dir": test_base_dir,
        })

        # Step 6: LLM analysis
        _emit("llm", "Sending code samples to LLM for pattern analysis…")
        blueprint = self._analyze_with_llm(
            samples + [{"path": k, "content": v} for k, v in reusable.items()],
            scan_result,
        )
        _emit("llm", "LLM analysis complete", {
            "framework": blueprint.framework_name,
            "language": blueprint.language,
            "base_test_class": blueprint.base_test_class,
            "assertion_style": blueprint.assertion_style,
            "package_pattern": blueprint.package_pattern,
            "naming_convention": blueprint.naming_convention,
        })

        # Enrich blueprint with structural info
        blueprint.reusable_classes = reusable
        blueprint.test_source_root = source_info.get("test_source_root", "")
        blueprint.main_source_root = source_info.get("main_source_root", "")
        blueprint.existing_test_paths = source_info.get("existing_test_paths", [])
        blueprint.test_base_dir = test_base_dir

        # Cache the result
        self._cache[cache_key] = blueprint
        _emit("done", "Blueprint generation complete", {
            "framework": blueprint.framework_name,
            "language": blueprint.language,
            "reusable_files": len(reusable),
            "test_base_dir": test_base_dir,
        })
        return blueprint

    # ── Internal Methods ───────────────────────────────────────────────

    def _scan_project(self, project_path: str) -> dict:
        """Scan the project to identify language and framework."""
        result = {
            "languages": {},
            "frameworks": {},
            "directory_structure": {},
            "config_files": [],
        }

        root = Path(project_path)
        if not root.exists():
            raise FileNotFoundError(
                f"Project path does not exist: {project_path}"
            )

        for file_path in root.rglob("*"):
            if file_path.is_dir():
                continue
            # Skip hidden / build directories
            parts = file_path.parts
            if any(
                p.startswith(".") or p in ("node_modules", "target", "build", "dist", "__pycache__", "venv")
                for p in parts
            ):
                continue

            ext = file_path.suffix.lower()
            if ext in _LANG_MAP:
                lang = _LANG_MAP[ext]
                result["languages"][lang] = (
                    result["languages"].get(lang, 0) + 1
                )

            # Detect config files
            if file_path.name in (
                "pom.xml", "build.gradle", "package.json",
                "tsconfig.json", "pytest.ini", "setup.py",
                "requirements.txt", "playwright.config.ts",
                "playwright.config.js",
            ):
                result["config_files"].append(str(file_path))

        # Record directory structure
        for child in root.iterdir():
            if child.is_dir() and not child.name.startswith("."):
                result["directory_structure"][child.name] = "directory"

        return result

    def _collect_samples(
        self, project_path: str, scan_result: dict
    ) -> list[dict[str, str]]:
        """Collect representative code samples (max 5 files, 150 lines each)."""
        samples: list[dict[str, str]] = []
        root = Path(project_path)
        max_samples = 5
        max_lines = 150

        # Prioritize test files
        test_patterns = ["**/test*", "**/Test*", "**/*Test*", "**/*test*", "**/*spec*", "**/*Spec*"]

        collected_paths: set[str] = set()

        for pattern in test_patterns:
            if len(samples) >= max_samples:
                break
            for fp in root.rglob(pattern):
                if len(samples) >= max_samples:
                    break
                if not fp.is_file():
                    continue
                if fp.suffix.lower() not in _LANG_MAP:
                    continue
                if str(fp) in collected_paths:
                    continue
                # Skip build artifacts
                parts_str = str(fp)
                if any(skip in parts_str for skip in ("node_modules", "target", "build", "__pycache__")):
                    continue

                try:
                    content = fp.read_text(encoding="utf-8", errors="ignore")
                    lines = content.splitlines()[:max_lines]
                    samples.append({
                        "path": str(fp.relative_to(root)),
                        "content": "\n".join(lines),
                    })
                    collected_paths.add(str(fp))
                except Exception:
                    continue

        # If we don't have enough test files, pick other source files
        if len(samples) < max_samples:
            for ext in _LANG_MAP:
                if len(samples) >= max_samples:
                    break
                for fp in root.rglob(f"*{ext}"):
                    if len(samples) >= max_samples:
                        break
                    if str(fp) in collected_paths:
                        continue
                    parts_str = str(fp)
                    if any(skip in parts_str for skip in ("node_modules", "target", "build", "__pycache__")):
                        continue
                    try:
                        content = fp.read_text(encoding="utf-8", errors="ignore")
                        lines = content.splitlines()[:max_lines]
                        samples.append({
                            "path": str(fp.relative_to(root)),
                            "content": "\n".join(lines),
                        })
                        collected_paths.add(str(fp))
                    except Exception:
                        continue

        return samples

    def _analyze_with_llm(
        self, samples: list[dict[str, str]], scan_result: dict
    ) -> FrameworkBlueprint:
        """Use the LLM to analyze code samples and produce a Blueprint."""
        # Build the prompt
        prompt_parts = [
            "Analyze the following existing test automation codebase.\n",
            f"Detected languages: {scan_result['languages']}\n",
            f"Config files found: {scan_result['config_files']}\n",
            f"Directory structure: {list(scan_result['directory_structure'].keys())}\n\n",
        ]

        for i, sample in enumerate(samples, 1):
            prompt_parts.append(
                f"--- File {i}: {sample['path']} ---\n"
                f"```\n{sample['content']}\n```\n\n"
            )

        prompt = "".join(prompt_parts)

        try:
            result = self._llm.invoke_structured(prompt, _SYSTEM_PROMPT)

            return FrameworkBlueprint(
                framework_name=result.get("framework_name", "unknown"),
                language=result.get("language", "unknown"),
                base_test_class=result.get("base_test_class"),
                base_test_import=result.get("base_test_import"),
                http_client_class=result.get("http_client_class"),
                assertion_style=result.get("assertion_style", ""),
                config_mechanism=result.get("config_mechanism", ""),
                package_pattern=result.get("package_pattern", ""),
                test_annotation=result.get("test_annotation", ""),
                naming_convention=result.get("naming_convention", "camelCase"),
                sample_patterns=result.get("sample_patterns", []),
                directory_structure=scan_result.get(
                    "directory_structure", {}
                ),
            )
        except Exception as e:
            logger.error("LLM analysis failed: %s", str(e))
            # Fallback: static analysis only
            return self._static_fallback(samples, scan_result)

    def _collect_reusable_classes(
        self, project_path: str
    ) -> dict[str, str]:
        """
        Collect ALL source files the LLM needs to understand and reuse:

        1. ALL files under src/main (endpoints, modules, POJOs, helpers)
           — these are 100% reusable infrastructure.
        2. Test support files (base test, assertions, conftest, fixtures)
           — identified by name patterns.
        3. A few sample test files — so the LLM learns the test structure.

        Returns {relative_path: full_source_code}.
        """
        reusable: dict[str, str] = {}
        root = Path(project_path)
        max_lines = 300

        _SKIP_DIRS = (
            "node_modules", "target", "build", "dist",
            "__pycache__", "venv", ".git",
        )

        def _should_skip(fp: Path) -> bool:
            return any(skip in str(fp) for skip in _SKIP_DIRS)

        def _read_file(fp: Path) -> None:
            try:
                content = fp.read_text(encoding="utf-8", errors="ignore")
                lines = content.splitlines()[:max_lines]
                rel_path = str(fp.relative_to(root))
                reusable[rel_path] = "\n".join(lines)
            except Exception:
                pass

        # ── 1. ALL non-test source files under src/ (or src/main/) ──
        # These are endpoints, modules, POJOs, helpers — all reusable.
        # Works for both Java (src/main/java/...) and Python (src/endpoints/...)
        _SOURCE_DIRS = ("src/main", "src", "lib", "src/lib", "app")
        _TEST_DIR_NAMES = {"test", "tests", "spec", "specs", "__tests__"}

        def _is_test_path(fp: Path) -> bool:
            """Check if a file is inside a test directory."""
            return any(p.lower() in _TEST_DIR_NAMES for p in fp.parts)

        for source_dir in _SOURCE_DIRS:
            # Check at root and one level deep (for nested project roots)
            candidates = [root / source_dir]
            for sub in root.iterdir():
                if sub.is_dir() and not sub.name.startswith("."):
                    candidates.append(sub / source_dir)

            for src_path in candidates:
                if not src_path.exists():
                    continue
                for fp in src_path.rglob("*"):
                    if not fp.is_file() or fp.suffix.lower() not in _LANG_MAP:
                        continue
                    if _should_skip(fp):
                        continue
                    # Skip __init__.py and test files — we handle those separately
                    if fp.name == "__init__.py":
                        continue
                    if _is_test_path(fp):
                        continue
                    _read_file(fp)

        # ── 2. Test support files (base, assert, helpers, conftest) ──
        _SUPPORT_PATTERNS = [
            "base", "basetest", "baseapi", "abstract",
            "assert", "assertaction", "asserthelper", "verification",
            "helper", "util", "utility", "common",
            "conftest", "fixture", "setup",
        ]
        for fp in root.rglob("*"):
            if not fp.is_file() or fp.suffix.lower() not in _LANG_MAP:
                continue
            if _should_skip(fp):
                continue
            stem = fp.stem.lower()
            if any(pat in stem for pat in _SUPPORT_PATTERNS):
                _read_file(fp)

        # ── 3. Sample test files (up to 3) for LLM to learn patterns ──
        #    **DISABLED IN INJECT MODE** - sample tests cause the LLM to copy
        #    existing tests instead of generating new ones for the Postman collection.
        #    We only include infrastructure (base classes, helpers, etc.)
        sample_tests_collected = 0
        max_sample_tests = 0  # Changed from 3 to 0 - no sample tests in inject mode
        _TEST_PATTERNS = ["**/Test*.java", "**/test_*.py", "**/*.test.ts",
                          "**/*.test.js", "**/*.spec.ts", "**/*Test.java"]
        for pattern in _TEST_PATTERNS:
            if sample_tests_collected >= max_sample_tests:
                break
            for fp in root.rglob(pattern):
                if sample_tests_collected >= max_sample_tests:
                    break
                if not fp.is_file() or _should_skip(fp):
                    continue
                rel = str(fp.relative_to(root))
                if rel not in reusable:  # don't duplicate
                    _read_file(fp)
                    sample_tests_collected += 1

        logger.info(
            "Collected %d reusable/reference files from %s",
            len(reusable), project_path,
        )
        return reusable

    def _detect_source_roots(
        self, project_path: str
    ) -> dict:
        """
        Detect test/main source roots and existing test file paths.
        Supports Maven, Gradle, Node, and Python project structures.

        If the given path has a nested subfolder that contains the actual
        project (e.g., a GitHub zip extraction with an extra wrapper dir),
        we detect and return paths relative to the given root.
        """
        root = Path(project_path)
        result = {
            "test_source_root": "",
            "main_source_root": "",
            "existing_test_paths": [],
        }

        # Try to find the actual project root — could be the given path
        # or a single subfolder that contains pom.xml / package.json / etc.
        actual_root = root
        project_markers = ("pom.xml", "build.gradle", "package.json",
                           "requirements.txt", "pytest.ini", "setup.py")
        if not any((root / m).exists() for m in project_markers):
            # Check one level of subdirectories
            subdirs = [d for d in root.iterdir() if d.is_dir()
                       and not d.name.startswith(".")]
            for sub in subdirs:
                if any((sub / m).exists() for m in project_markers):
                    actual_root = sub
                    logger.info(
                        "Actual project root detected at subfolder: %s",
                        actual_root.relative_to(root),
                    )
                    break

        # Prefix for paths relative to the user-provided root
        if actual_root == root:
            prefix = ""
        else:
            prefix = str(actual_root.relative_to(root)).replace("\\", "/") + "/"

        # Maven / Gradle standard layout
        for test_root in [
            "src/test/java", "src/test/kotlin", "src/test/scala",
            "src/test/groovy",
        ]:
            if (actual_root / test_root).exists():
                result["test_source_root"] = prefix + test_root
                break

        for main_root in [
            "src/main/java", "src/main/kotlin", "src/main/scala",
        ]:
            if (actual_root / main_root).exists():
                result["main_source_root"] = prefix + main_root
                break

        # Broader fallbacks — Python, Node, and non-standard layouts
        if not result["test_source_root"]:
            # Search for common test directory names, including nested under src/
            test_candidates = [
                "tests", "test", "spec", "__tests__",
                "src/tests", "src/test", "src/specs",
            ]
            for test_dir in test_candidates:
                if (actual_root / test_dir).exists():
                    result["test_source_root"] = prefix + test_dir
                    break

        # If still not found, search for any directory that contains test files
        if not result["test_source_root"]:
            for fp in actual_root.rglob("test_*.py"):
                # Found a Python test file — its grandparent with "test" in name is the root
                rel = fp.relative_to(actual_root)
                for i, part in enumerate(rel.parts[:-1]):
                    if "test" in part.lower():
                        test_dir = "/".join(rel.parts[:i + 1])
                        result["test_source_root"] = prefix + test_dir
                        break
                if result["test_source_root"]:
                    break

        # Detect main/source root for Python (src/ without tests/)
        if not result["main_source_root"]:
            src_path = actual_root / "src"
            if src_path.exists() and src_path.is_dir():
                result["main_source_root"] = prefix + "src"

        # Collect existing test file relative paths
        if result["test_source_root"]:
            test_root_path = root / result["test_source_root"]
            for fp in test_root_path.rglob("*"):
                if fp.is_file() and fp.suffix.lower() in _LANG_MAP:
                    rel = str(fp.relative_to(root))
                    result["existing_test_paths"].append(rel)

        logger.info(
            "Source roots: test=%s, main=%s, existing tests=%d",
            result["test_source_root"],
            result["main_source_root"],
            len(result["existing_test_paths"]),
        )
        return result

    @staticmethod
    def _detect_test_base_dir(
        test_source_root: str,
        existing_test_paths: list[str],
    ) -> str:
        """
        Dynamically detect the directory where test class folders live
        by analyzing existing test file locations.

        Works for ANY framework structure:
        - Java/Maven: finds "prefix/src/test/java/com/company/tests"
        - Python:     finds "tests/"
        - Node/TS:    finds "src/__tests__/" or "tests/"

        Algorithm:
        1. Strip test_source_root prefix from each existing test path
        2. Only consider actual test files (filter out support dirs
           like base/, asserts/, utils/ that are siblings of tests/)
        3. Find the common parent directory of the test files
        4. Return test_source_root + common_parent as the full path
        """
        if not test_source_root or not existing_test_paths:
            return test_source_root or ""

        tr_norm = test_source_root.replace("\\", "/").rstrip("/")

        # Support directories that should be excluded when detecting
        # the test base dir — these sit alongside the tests dir, not inside it
        _SUPPORT_DIR_NAMES = {
            "base", "asserts", "assert", "assertions", "helpers",
            "helper", "utils", "util", "common", "config",
            "setup", "fixtures", "support",
        }

        # Collect directory paths of test files (relative to test_source_root),
        # filtering out support directories
        relative_dirs: list[list[str]] = []
        for tp in existing_test_paths:
            tp_norm = tp.replace("\\", "/")
            if tr_norm + "/" not in tp_norm:
                continue
            after = tp_norm.split(tr_norm + "/", 1)[-1]
            parts = after.split("/")
            if len(parts) <= 1:
                continue
            # Skip if the first meaningful directory is a support dir
            # e.g., "com/company/base/BaseTest.java" → skip
            # but   "com/company/tests/orders/TestOrders.java" → keep
            dir_parts = parts[:-1]  # drop filename
            if dir_parts[-1].lower() in _SUPPORT_DIR_NAMES:
                continue
            relative_dirs.append(dir_parts)

        if not relative_dirs:
            return tr_norm

        # Find common prefix segments across test file directories
        common = list(relative_dirs[0])
        for dirs in relative_dirs[1:]:
            new_common = []
            for a, b in zip(common, dirs):
                if a == b:
                    new_common.append(a)
                else:
                    break
            common = new_common

        if common:
            return tr_norm + "/" + "/".join(common)

        return tr_norm

    def _static_fallback(
        self, samples: list[dict[str, str]], scan_result: dict
    ) -> FrameworkBlueprint:
        """Fallback blueprint using static analysis when LLM is unavailable."""
        # Detect framework from code content
        all_content = " ".join(s["content"] for s in samples)
        detected_framework = "unknown"
        for fw, markers in _FRAMEWORK_MARKERS.items():
            if any(m in all_content for m in markers):
                detected_framework = fw
                break

        # Detect primary language
        lang_counts = scan_result.get("languages", {})
        primary_lang = (
            max(lang_counts, key=lang_counts.get) if lang_counts else "unknown"
        )

        return FrameworkBlueprint(
            framework_name=detected_framework,
            language=primary_lang,
            directory_structure=scan_result.get("directory_structure", {}),
        )
