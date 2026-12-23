"""LLM model provider initialization for PydanticAI."""

from google.genai.types import HttpRetryOptions
from pydantic_ai.models import Model
from pydantic_ai.models.google import GoogleModel
from pydantic_ai.providers.google import GoogleProvider

from app.config import get_gemini_api_keys, settings

# Current endpoints and stored legacy preferences.
MODEL_ALIASES: dict[str, str] = {
    "gemini-3-flash-preview": "gemini-3-flash-preview",
    "gemini-3-flash": "gemini-3-flash-preview",
    "gemini-3.5-flash-lite": "gemini-3.5-flash-lite",
    "gemini-flash-lite-latest": "gemini-flash-lite-latest",
    "gemini-2.0-flash": "gemini-3.5-flash-lite",
    "gemini-2.5-flash": "gemini-3.5-flash-lite",
    "gemini-2.0-flash-lite": "gemini-flash-lite-latest",
    "gemini-3.1-flash-lite-preview": "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite": "gemini-3.5-flash-lite",
    "gemini-3.8-flash": "gemini-3.8-flash",
    "gemini-3.7-flash": "gemini-3.7-flash",
    "gemini-3.6-flash": "gemini-3.7-flash",
    "gemini-flash-latest": "gemini-flash-latest",
}

FALLBACK_MODELS = ["gemini-3.5-flash-lite", "gemini-3.8-flash"]

# Display labels for UI and streaming telemetry
MODEL_DISPLAY_NAMES: dict[str, str] = {
    "gemini-3-flash-preview": "Gemini 3 Flash",
    "gemini-3-flash": "Gemini 3 Flash",
    "gemini-3.8-flash": "Gemini 3.8 Flash",
    "gemini-3.7-flash": "Gemini 3.7 Flash",
    "gemini-3.6-flash": "Gemini 3.6 Flash",
    "gemini-2.5-flash": "Gemini 2.5 Flash",
    "gemini-2.0-flash": "Gemini 2.0 Flash",
    "gemini-2.0-flash-lite": "Gemini 2.0 Flash Lite",
    "gemini-3.5-flash-lite": "Gemini 3.5 Flash Lite",
    "gemini-3.1-flash-lite-preview": "Gemini 3.1 Flash Lite",
    "gemini-3.1-flash-lite": "Gemini 3.1 Flash Lite",
    "gemini-flash-lite-latest": "Gemini Flash Lite",
    "gemini-flash-latest": "Gemini Flash",
}


class ModelConfigurationError(ValueError):
    """The selected provider cannot be initialized."""


def get_llm_model(model_name: str | None = None, api_key: str | None = None) -> Model:
    requested = model_name or settings.llm_model
    keys = get_gemini_api_keys()
    if requested not in MODEL_ALIASES or not (api_key or keys):
        raise ModelConfigurationError(
            "Check the Gemini model and API key configuration."
        )
    provider = GoogleProvider(
        api_key=api_key or keys[0], retry_options=HttpRetryOptions(attempts=1)
    )
    return GoogleModel(MODEL_ALIASES[requested], provider=provider)
