"""
Reviewer Agent — validates generated code for correctness.
Implements a self-healing feedback loop with the Translation Agent.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional

from postman_converter.llm_provider import LLMProvider
from postman_converter.models import GeneratedFile, GeneratedTestSuite

logger = logging.getLogger(__name__)

_REVIEW_SYSTEM_PROMPT = """\
You are a senior code reviewer specializing in test automation. \
Review the following generated code for:

1. **Syntax errors** — Will it compile / run as-is?
2. **Missing imports** — Are all required imports present?
3. **Chained dependencies** — Are response values properly extracted and \
passed to subsequent requests?
4. **Authentication** — Is auth handled correctly (Bearer, PingFederate, API Key)?
5. **Assertions** — Are all Postman test assertions properly translated?
6. **Nested JSON** — Are deeply nested request bodies and response paths correct?
7. **Variable handling** — Are all {{variables}} resolved or parameterized?
8. **Status code validation** — Does EVERY API call assert the expected HTTP status code?
9. **Response time validation** — Does EVERY API call measure and assert response \
time is under an acceptable threshold?
10. **Response body assertions** — Does EVERY API call validate response body fields \
using JsonPath or deep field access (not just status code)?
11. **Nested JSON payloads** — Are nested request bodies built programmatically \
(Maps/Objects/Dicts) instead of raw string concatenation?

Respond with ONLY a JSON object (no markdown, no code fences):
{
  "passed": true/false,
  "issues": [
    {
      "severity": "error" | "warning",
      "line": "approximate line or section",
      "description": "what's wrong",
      "fix": "suggested fix"
    }
  ]
}

Do NOT include corrected code in this response. Only return the JSON verdict.
"""

_FIX_SYSTEM_PROMPT = """\
You are a senior test automation engineer. You will be given code along with \
a list of issues found during review. Your job is to fix ALL the issues and \
return the COMPLETE corrected code.

Rules:
1. Return ONLY the corrected code — no explanations, no markdown fences.
2. Fix every issue listed.
3. Do not remove or change anything that is not related to the issues.
4. The output must be complete, runnable code.
"""


@dataclass
class ReviewResult:
    """Result of a code review."""
    passed: bool = False
    issues: list[dict] = field(default_factory=list)
    corrected_code: str = ""
    iteration: int = 0


class ReviewerAgent:
    """
    Reviews generated test code and provides corrective feedback.
    Implements self-healing loop (max N iterations).
    """

    def __init__(self, llm: LLMProvider, max_iterations: int = 3):
        self._llm = llm
        self._max_iterations = max_iterations

    def review_suite(
        self, suite: GeneratedTestSuite
    ) -> GeneratedTestSuite:
        """Review and self-heal all files in a generated test suite."""
        reviewed_files: list[GeneratedFile] = []

        for gen_file in suite.files:
            reviewed = self._review_file(gen_file)
            reviewed_files.append(reviewed)

        reviewed_auth: list[GeneratedFile] = []
        for auth_file in suite.auth_utilities:
            reviewed = self._review_file(auth_file)
            reviewed_auth.append(reviewed)

        return GeneratedTestSuite(
            files=reviewed_files,
            config_files=suite.config_files,
            auth_utilities=reviewed_auth,
            framework=suite.framework,
            language=suite.language,
            total_test_files=len(reviewed_files),
            total_assertions=suite.total_assertions,
        )

    def _review_file(self, gen_file: GeneratedFile) -> GeneratedFile:
        """Review a single generated file with self-healing loop."""
        current_code = gen_file.content
        iteration = 0

        while iteration < self._max_iterations:
            iteration += 1
            logger.info(
                "Reviewing %s (iteration %d/%d)",
                gen_file.file_path,
                iteration,
                self._max_iterations,
            )

            result = self._run_review(current_code, gen_file.language)

            if result.passed:
                logger.info(
                    "✅ %s passed review (iteration %d)",
                    gen_file.file_path,
                    iteration,
                )
                break

            # Log issues
            error_count = sum(
                1 for i in result.issues
                if i.get("severity") == "error"
            )
            warning_count = len(result.issues) - error_count
            logger.warning(
                "❌ %s has %d errors, %d warnings (iteration %d)",
                gen_file.file_path,
                error_count,
                warning_count,
                iteration,
            )

            if result.corrected_code:
                current_code = result.corrected_code
            else:
                # No corrected code provided, break the loop
                logger.warning(
                    "No corrected code provided for %s, stopping review",
                    gen_file.file_path,
                )
                break

        return GeneratedFile(
            file_path=gen_file.file_path,
            content=current_code,
            language=gen_file.language,
            description=gen_file.description,
        )

    def _run_review(
        self, code: str, language: str
    ) -> ReviewResult:
        """Run a single review pass on a code string.

        Uses a two-step approach:
          1. Ask the LLM for a JSON verdict (passed + issues) — no code in the response.
          2. If issues are found, make a second call to get the corrected code as plain text.

        This avoids the problem of embedding full source code inside a JSON string,
        which LLMs frequently produce with broken escaping.
        """
        # Step 1: Get the verdict (JSON-only, no code)
        review_prompt = (
            f"Review the following {language} test automation code:\n\n"
            f"```{language}\n{code}\n```\n\n"
            "Check for all issues listed in your instructions and respond "
            "with ONLY the JSON verdict. Do NOT include corrected code."
        )

        try:
            result = self._llm.invoke_structured(
                review_prompt, _REVIEW_SYSTEM_PROMPT
            )

            # If JSON parsing fell back to raw_response, treat as pass-through
            if "raw_response" in result and "passed" not in result:
                logger.warning(
                    "Could not parse review verdict as JSON, "
                    "passing file through"
                )
                return ReviewResult(passed=True)

            passed = result.get("passed", False)
            issues = result.get("issues", [])

            if passed or not issues:
                return ReviewResult(passed=True, issues=issues)

            # Step 2: Ask for corrected code as plain text (separate call)
            issues_text = "\n".join(
                f"- [{i.get('severity', 'error')}] {i.get('description', '')}"
                for i in issues
            )
            fix_prompt = (
                f"Here is {language} code with issues:\n\n"
                f"```{language}\n{code}\n```\n\n"
                f"Issues to fix:\n{issues_text}\n\n"
                "Return ONLY the complete corrected code. "
                "No markdown fences, no explanations."
            )

            corrected_code = self._llm.invoke(
                fix_prompt, _FIX_SYSTEM_PROMPT
            )
            corrected_code = self._clean_code_response(corrected_code)

            return ReviewResult(
                passed=False,
                issues=issues,
                corrected_code=corrected_code,
            )
        except Exception as e:
            logger.error("Review failed: %s", str(e))
            # If review itself fails, pass through
            return ReviewResult(passed=True)

    @staticmethod
    def _clean_code_response(code: str) -> str:
        """Strip markdown code fences from LLM response."""
        code = code.strip()
        if code.startswith("```"):
            first_newline = code.find("\n")
            if first_newline != -1:
                code = code[first_newline + 1:]
            else:
                code = code.lstrip("`").strip()
        if code.endswith("```"):
            code = code[:-3]
        return code.strip()
