"""
LLM Provider abstraction — provider-agnostic interface for
Amazon Bedrock, Azure OpenAI, GCP AI Studio (API key), and GCP Vertex AI.
Switch providers by changing LLM_PROVIDER in .env.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Optional

from postman_converter.config import AgentConfig

logger = logging.getLogger(__name__)


class LLMProvider:
    """
    Unified interface for LLM calls.
    Supports Amazon Bedrock and Azure OpenAI.
    """

    def __init__(self, config: AgentConfig):
        self.config = config
        self._client = None
        self._provider = config.llm_provider
        self._initialize()

    def _initialize(self) -> None:
        """Initialize the appropriate LLM client based on config."""
        if self._provider == "openai":
            self._init_openai()
        elif self._provider == "bedrock":
            self._init_bedrock()
        elif self._provider == "azure_openai":
            self._init_azure_openai()
        elif self._provider == "gcp":
            self._init_gcp()
        elif self._provider == "vertexai":
            self._init_vertexai()
        else:
            raise ValueError(
                f"Unsupported LLM provider: {self._provider}. "
                "Use 'openai', 'bedrock', 'azure_openai', 'gcp', or 'vertexai'."
            )

    def _init_openai(self) -> None:
        """Initialize OpenAI client via LangChain."""
        try:
            from langchain_openai import ChatOpenAI

            cfg = self.config.openai
            self._client = ChatOpenAI(
                model=cfg.model_id,
                api_key=cfg.api_key,
                temperature=cfg.temperature,
                max_tokens=cfg.max_tokens,
            )
            logger.info("OpenAI initialized: model=%s", cfg.model_id)
        except ImportError as e:
            raise ImportError(
                "OpenAI requires 'langchain-openai'. "
                "Install it: pip install langchain-openai"
            ) from e

    def _init_bedrock(self) -> None:
        """Initialize Amazon Bedrock client via LangChain."""
        try:
            from langchain_aws import ChatBedrock
            import boto3

            bedrock_cfg = self.config.bedrock
            # Use explicit credentials if provided, otherwise fall back to
            # boto3 default credential chain (AWS CLI, SSO, instance profile, etc.)
            session_kwargs = {"region_name": bedrock_cfg.region}
            if bedrock_cfg.access_key_id and bedrock_cfg.secret_access_key:
                session_kwargs["aws_access_key_id"] = bedrock_cfg.access_key_id
                session_kwargs["aws_secret_access_key"] = bedrock_cfg.secret_access_key
                if bedrock_cfg.session_token:
                    session_kwargs["aws_session_token"] = bedrock_cfg.session_token
            session = boto3.Session(**session_kwargs)
            bedrock_runtime = session.client("bedrock-runtime")

            self._client = ChatBedrock(
                client=bedrock_runtime,
                model_id=bedrock_cfg.model_id,
                model_kwargs={
                    "temperature": 0.2,
                    "max_tokens": 4096,
                },
            )
            logger.info(
                "Bedrock initialized: model=%s, region=%s",
                bedrock_cfg.model_id,
                bedrock_cfg.region,
            )
        except ImportError as e:
            raise ImportError(
                "Amazon Bedrock requires 'boto3' and 'langchain-aws'. "
                "Install them: pip install boto3 langchain-aws"
            ) from e

    def _init_azure_openai(self) -> None:
        """Initialize Azure OpenAI client via LangChain."""
        try:
            from langchain_openai import AzureChatOpenAI

            azure_cfg = self.config.azure_openai
            self._client = AzureChatOpenAI(
                azure_endpoint=azure_cfg.endpoint,
                api_key=azure_cfg.api_key,
                azure_deployment=azure_cfg.deployment,
                api_version=azure_cfg.api_version,
                max_tokens=4096,
            )
            logger.info(
                "Azure OpenAI initialized: deployment=%s",
                azure_cfg.deployment,
            )
        except ImportError as e:
            raise ImportError(
                "Azure OpenAI requires 'langchain-openai'. "
                "Install it: pip install langchain-openai"
            ) from e

    def _init_gcp(self) -> None:
        """Initialize Google Gemini ."""
        try:
            from langchain_google_genai import ChatGoogleGenerativeAI

            gcp_cfg = self.config.gcp
            self._client = ChatGoogleGenerativeAI(
                model=gcp_cfg.model_id,
                google_api_key=gcp_cfg.api_key,
                temperature=gcp_cfg.temperature,
                max_output_tokens=gcp_cfg.max_tokens,
                convert_system_message_to_human=True,
            )
            logger.info(
                "GCP Gemini initialized: model=%s",
                gcp_cfg.model_id,
            )
        except ImportError as e:
            raise ImportError(
                "GCP Gemini requires 'langchain-google-genai'. "
                "Install it: pip install langchain-google-genai"
            ) from e

    def _init_vertexai(self) -> None:
        """
        Initialize Google Vertex AI using Application Default Credentials (ADC).
        Service account keys are NOT used (blocked by org policy).

        One-time setup — run in any terminal:
            gcloud auth application-default login
        Then set VERTEXAI_PROJECT in .env to your GCP project ID.
        """
        try:
            from langchain_google_vertexai import ChatVertexAI

            vtx_cfg = self.config.vertexai
            self._client = ChatVertexAI(
                model_name=vtx_cfg.model_id,
                project=vtx_cfg.project,
                location=vtx_cfg.location,
                temperature=vtx_cfg.temperature,
                max_output_tokens=vtx_cfg.max_tokens,
            )
            logger.info(
                "Vertex AI (ADC) initialized: model=%s, project=%s, location=%s",
                vtx_cfg.model_id,
                vtx_cfg.project,
                vtx_cfg.location,
            )
        except Exception as e:
            if "google.auth.exceptions" in type(e).__module__ or "DefaultCredentialsError" in type(e).__name__:
                raise RuntimeError(
                    "Vertex AI: No credentials found. Run this command once in a terminal:\n"
                    "    gcloud auth application-default login\n"
                    "Then restart the app."
                ) from e
            if isinstance(e, ImportError):
                raise ImportError(
                    "Vertex AI requires 'langchain-google-vertexai'. "
                    "Install it: pip install langchain-google-vertexai"
                ) from e
            raise

    def invoke(self, prompt: str, system_prompt: Optional[str] = None) -> str:
        """
        Send a prompt to the LLM and return the response text.
        Optionally include a system prompt for role/context setting.
        """
        from langchain_core.messages import HumanMessage, SystemMessage

        messages = []
        if system_prompt:
            messages.append(SystemMessage(content=system_prompt))
        messages.append(HumanMessage(content=prompt))

        try:
            response = self._client.invoke(messages)
            return response.content
        except Exception as e:
            logger.error("LLM invocation failed: %s", str(e))
            raise

    def invoke_structured(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
    ) -> dict:
        """
        Send a prompt and attempt to parse the response as JSON.
        Useful for structured code generation outputs.
        """
        raw = self.invoke(prompt, system_prompt)

        # Strategy 1: Try parsing the raw response directly
        try:
            return json.loads(raw.strip())
        except json.JSONDecodeError:
            pass

        # Strategy 2: Extract JSON from markdown code blocks
        if "```json" in raw:
            start = raw.index("```json") + 7
            end = raw.find("```", start)
            if end != -1:
                candidate = raw[start:end].strip()
            else:
                candidate = raw[start:].strip()
            try:
                return json.loads(candidate)
            except json.JSONDecodeError:
                pass
        elif "```" in raw:
            start = raw.index("```") + 3
            newline = raw.find("\n", start)
            if newline != -1:
                start = newline + 1
            end = raw.find("```", start)
            if end != -1:
                candidate = raw[start:end].strip()
            else:
                candidate = raw[start:].strip()
            try:
                return json.loads(candidate)
            except json.JSONDecodeError:
                pass

        # Strategy 3: Find the outermost JSON object using brace matching
        first_brace = raw.find("{")
        if first_brace != -1:
            depth = 0
            in_string = False
            escape_next = False
            for i in range(first_brace, len(raw)):
                ch = raw[i]
                if escape_next:
                    escape_next = False
                    continue
                if ch == "\\":
                    if in_string:
                        escape_next = True
                    continue
                if ch == '"' and not escape_next:
                    in_string = not in_string
                    continue
                if not in_string:
                    if ch == "{":
                        depth += 1
                    elif ch == "}":
                        depth -= 1
                        if depth == 0:
                            candidate = raw[first_brace:i + 1]
                            try:
                                return json.loads(candidate)
                            except json.JSONDecodeError:
                                break

        logger.warning(
            "Failed to parse LLM response as JSON, "
            "returning raw string wrapped in dict"
        )
        return {"raw_response": raw}

    @property
    def provider_name(self) -> str:
        return self._provider
