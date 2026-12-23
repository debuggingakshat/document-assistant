import json
import os
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_BACKEND_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    supabase_url: str = Field(min_length=1)
    supabase_anon_key: str = Field(min_length=1)
    supabase_service_role_key: str = Field(min_length=1)
    database_url: str = Field(min_length=1)

    # LLM configuration (Google Gemini free tier)
    gemini_api_key: str = Field(default="")
    google_api_key: str = Field(default="")
    openai_api_key: str = Field(default="")
    llm_provider: Literal["gemini"] = "gemini"
    llm_model: str = Field(default="gemini-3.5-flash-lite")

    # The deployed vector column and corpus require this exact embedding space.
    embedding_provider: Literal["google"] = "google"
    embedding_model: Literal["gemini-embedding-001"] = "gemini-embedding-001"
    embedding_dimensions: int = Field(default=768, ge=768, le=768)

    allowed_origins: Annotated[list[str], NoDecode] = Field(min_length=1)

    @field_validator("allowed_origins", mode="before")
    @classmethod
    def parse_allowed_origins(cls, value: object) -> object:
        if isinstance(value, str):
            value = json.loads(value) if value.lstrip().startswith("[") else value.split(",")
        if isinstance(value, list):
            return [o.strip().removesuffix("/") if isinstance(o, str) else o for o in value]
        return value

    @field_validator("allowed_origins")
    @classmethod
    def validate_origins(cls, origins: list[str]) -> list[str]:
        for origin in origins:
            url = urlsplit(origin)
            if (
                url.scheme not in ("https", "http")
                or not url.hostname
                or url.username is not None
                or url.port == 0
                or origin.endswith(":")
                or any(c in origin for c in "*?#\\")
                or any(char.isspace() for char in origin)
                or url.path or url.query or url.fragment
            ):
                raise ValueError("CORS requires explicit HTTP or HTTPS origins")
        return origins

    def gemini_keys(self) -> list[str]:
        for raw in (self.gemini_api_key, self.google_api_key):
            keys = list(dict.fromkeys(k.strip() for k in raw.split(",") if k.strip()))
            if keys:
                return keys
        return []


settings = Settings()


def get_gemini_api_keys() -> list[str]:
    return settings.gemini_keys()


# Only mirror the first key to SDKs that expect a single credential.
if keys := get_gemini_api_keys():
    os.environ["GOOGLE_API_KEY"] = keys[0]
    os.environ["GEMINI_API_KEY"] = keys[0]

if settings.openai_api_key:
    os.environ["OPENAI_API_KEY"] = settings.openai_api_key
