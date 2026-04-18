"""
Configuration manager for the Postman to Automation Converter Agent.
Handles multi-provider LLM configuration (OpenAI, Amazon Bedrock, Azure OpenAI,
GCP AI Studio (API key) and GCP Vertex AI (enterprise / org accounts)).
"""

import os
from dataclasses import dataclass, field
from typing import Optional
from dotenv import load_dotenv


@dataclass
class OpenAIConfig:
    """OpenAI configuration."""
    api_key: str = ""
    model_id: str = "gpt-4o"
    temperature: float = 0.2
    max_tokens: int = 4096


@dataclass
class BedrockConfig:
    """Amazon Bedrock configuration."""
    access_key_id: str = ""
    secret_access_key: str = ""
    session_token: str = ""
    region: str = "us-east-1"
    model_id: str = "anthropic.claude-3-sonnet-20240229-v1:0"


@dataclass
class AzureOpenAIConfig:
    """Azure OpenAI configuration."""
    endpoint: str = ""
    api_key: str = ""
    deployment: str = "gpt-4o"
    api_version: str = "2024-02-01"


@dataclass
class GCPConfig:
    """
    Google Cloud Gemini configuration using a plain API key.
    The key is obtained from GCP Console (no AI Studio, no gcloud CLI needed):
      1. console.cloud.google.com
      2. Search 'Generative Language API' -> Enable
      3. APIs & Services -> Credentials -> + Create Credentials -> API key
      4. Paste the key (AIza...) into GOOGLE_API_KEY in .env
    """
    api_key: str = ""
    model_id: str = "gemini-2.5-flash"
    temperature: float = 0.2
    max_tokens: int = 4096


@dataclass
class VertexAIConfig:
    """
    Google Cloud Vertex AI configuration.
    Authentication is via Application Default Credentials (ADC) only.
    Service account key creation is not required (and may be blocked by org policy).

    To authenticate, run ONCE in a terminal:
        gcloud auth application-default login
    This stores credentials at:
        %APPDATA%/gcloud/application_default_credentials.json  (Windows)
    No AI Studio access required - works with any GCP org/managed account.
    """
    project: str = ""              # GCP project ID (required)
    location: str = "us-central1"  # Vertex AI region
    model_id: str = "gemini-2.5-flash"
    temperature: float = 0.2
    max_tokens: int = 4096


@dataclass
class AgentConfig:
    """Top-level agent configuration."""
    llm_provider: str = "openai"  # "openai", "bedrock", "azure_openai", "gcp", or "vertexai"
    openai: OpenAIConfig = field(default_factory=OpenAIConfig)
    bedrock: BedrockConfig = field(default_factory=BedrockConfig)
    azure_openai: AzureOpenAIConfig = field(default_factory=AzureOpenAIConfig)
    gcp: GCPConfig = field(default_factory=GCPConfig)
    vertexai: VertexAIConfig = field(default_factory=VertexAIConfig)
    postman_api_key: Optional[str] = None
    max_review_iterations: int = 3
    log_level: str = "INFO"

    @classmethod
    def from_env(cls, env_path: Optional[str] = None) -> "AgentConfig":
        """
        Load configuration from a .env file or environment variables.
        Bedrock is primary, Azure OpenAI is secondary.
        """
        if env_path:
            load_dotenv(env_path, override=True)
        else:
            load_dotenv(override=True)

        openai_cfg = OpenAIConfig(
            api_key=os.getenv("OPENAI_API_KEY", ""),
            model_id=os.getenv("OPENAI_MODEL_ID", "gpt-4o"),
            temperature=float(os.getenv("OPENAI_TEMPERATURE", "0.2")),
            max_tokens=int(os.getenv("OPENAI_MAX_TOKENS", "4096")),
        )

        bedrock = BedrockConfig(
            access_key_id=os.getenv("AWS_ACCESS_KEY_ID", ""),
            secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY", ""),
            session_token=os.getenv("AWS_SESSION_TOKEN", ""),
            region=os.getenv("AWS_REGION", "us-east-1"),
            model_id=os.getenv(
                "BEDROCK_MODEL_ID",
                "anthropic.claude-3-sonnet-20240229-v1:0"
            ),
        )

        azure = AzureOpenAIConfig(
            endpoint=os.getenv("AZURE_OPENAI_ENDPOINT", ""),
            api_key=os.getenv("AZURE_OPENAI_API_KEY", ""),
            deployment=os.getenv("AZURE_OPENAI_DEPLOYMENT_NAME", os.getenv("AZURE_OPENAI_DEPLOYMENT", "gpt-4o")),
            api_version=os.getenv("AZURE_OPENAI_API_VERSION", "2024-02-01"),
        )

        gcp = GCPConfig(
            api_key=os.getenv("GOOGLE_API_KEY", ""),
            model_id=os.getenv("GCP_MODEL_ID", "gemini-2.5-flash"),
            temperature=float(os.getenv("GCP_TEMPERATURE", "0.2")),
            max_tokens=int(os.getenv("GCP_MAX_TOKENS", "4096")),
        )

        vertexai = VertexAIConfig(
            project=os.getenv("VERTEXAI_PROJECT", ""),
            location=os.getenv("VERTEXAI_LOCATION", "us-central1"),
            model_id=os.getenv("VERTEXAI_MODEL_ID", "gemini-2.5-flash"),
            temperature=float(os.getenv("VERTEXAI_TEMPERATURE", "0.2")),
            max_tokens=int(os.getenv("VERTEXAI_MAX_TOKENS", "4096")),
        )

        return cls(
            llm_provider=os.getenv("LLM_PROVIDER", "openai"),
            openai=openai_cfg,
            bedrock=bedrock,
            azure_openai=azure,
            gcp=gcp,
            vertexai=vertexai,
            postman_api_key=os.getenv("POSTMAN_API_KEY"),
            max_review_iterations=int(
                os.getenv("MAX_REVIEW_ITERATIONS", "3")
            ),
            log_level=os.getenv("LOG_LEVEL", "INFO"),
        )

    def validate(self) -> list[str]:
        """Validate the configuration and return a list of errors."""
        errors = []
        if self.llm_provider == "openai":
            if not self.openai.api_key:
                errors.append("OPENAI_API_KEY is required for OpenAI")
        elif self.llm_provider == "bedrock":
            if not self.bedrock.access_key_id:
                errors.append("AWS_ACCESS_KEY_ID is required for Bedrock")
            if not self.bedrock.secret_access_key:
                errors.append("AWS_SECRET_ACCESS_KEY is required for Bedrock")
        elif self.llm_provider == "azure_openai":
            if not self.azure_openai.endpoint:
                errors.append("AZURE_OPENAI_ENDPOINT is required")
            if not self.azure_openai.api_key:
                errors.append("AZURE_OPENAI_API_KEY is required")
        elif self.llm_provider == "gcp":
            if not self.gcp.api_key:
                errors.append(
                    "GOOGLE_API_KEY is required for GCP Gemini. "
                    "Get one at https://aistudio.google.com/app/apikey"
                )
        elif self.llm_provider == "vertexai":
            if not self.vertexai.project:
                errors.append(
                    "VERTEXAI_PROJECT is required for Vertex AI. "
                    "Set it to your GCP project ID (find it in GCP Console top nav bar)."
                )
        else:
            errors.append(
                f"Invalid LLM_PROVIDER: '{self.llm_provider}'. "
                "Must be 'openai', 'bedrock', 'azure_openai', 'gcp', or 'vertexai'"
            )
        return errors
