"""All configuration comes from environment variables (or a local .env file).

On AWS the same names are injected into each container: plain values from the task
definition, secrets from Secrets Manager.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, SecretStr, StringConstraints, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from rcc_graph.embedding.descriptions import EmbedScope


class Neo4jSettings(BaseModel):
    uri: str
    user: str = "neo4j"
    password: SecretStr
    database: str = "neo4j"
    query_timeout_s: float = Field(default=15.0, gt=0)
    write_timeout_s: float = Field(default=300.0, gt=0)
    max_concurrency: int = Field(default=16, ge=1)


class ApiKey(BaseModel):
    """Only the SHA-256 of a key is configured, never the key itself."""

    id: str
    sha256: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
    role: Literal["reader", "admin"] = "reader"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="RCC_", env_file=".env", env_file_encoding="utf-8", extra="ignore")

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    business_timezone: str = "America/New_York"

    # Storage: file:///path for local use, s3://bucket[/prefix] on AWS
    object_store: str = "file:///data"

    # Neo4j (flat variables: RCC_NEO4J_URI, ...)
    neo4j_uri: str = ""
    neo4j_user: str = "neo4j"
    neo4j_password: SecretStr = SecretStr("")
    neo4j_database: str = "neo4j"
    neo4j_max_concurrency: int = Field(default=16, ge=1)

    # Ingestion
    google_service_account_json: SecretStr = SecretStr("")
    customer_key: SecretStr = SecretStr("")
    fetch_workers: int = Field(default=3, ge=1, le=8)
    max_shrink_percent: float = Field(default=20.0, ge=0, le=100)

    # Text extraction
    extract_text: bool = True
    # Tried in order until one yields a grounded fact. The supplied snapshot was built with this pair;
    # TinyLlama alone reproduces only a quarter of its text-derived facts.
    chat_models: list[Literal["TinyLlama", "Qwen"]] = Field(default=["TinyLlama", "Qwen"], min_length=1)
    model_call_limit: int = Field(default=0, ge=0)

    # Embeddings and retention
    embed_scope: EmbedScope = "Entities"
    embedder_url: str = "http://localhost:8001"
    keep_revisions_neo4j: int = Field(default=3, ge=2)
    keep_revisions_storage: int = Field(default=10, ge=2, le=15)

    # API
    api_keys: list[ApiKey] = Field(default_factory=list)
    auth_disabled: bool = False
    revision_poll_s: float = Field(default=30.0, gt=0)
    max_concurrent_requests: int = Field(default=32, ge=1)
    pipeline_state_machine_arn: str = ""

    @field_validator("business_timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        ZoneInfo(value)
        return value

    @property
    def neo4j(self) -> Neo4jSettings:
        if not self.neo4j_uri or not self.neo4j_password.get_secret_value():
            raise ValueError("RCC_NEO4J_URI and RCC_NEO4J_PASSWORD must be set")
        return Neo4jSettings(
            uri=self.neo4j_uri,
            user=self.neo4j_user,
            password=self.neo4j_password,
            database=self.neo4j_database,
            max_concurrency=self.neo4j_max_concurrency,
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
