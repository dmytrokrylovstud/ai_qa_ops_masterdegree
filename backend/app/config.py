import os
from functools import lru_cache


class Settings:
    openai_api_key: str = os.getenv("OPENAI_API_KEY", "")
    openai_model: str = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    # будь-який OpenAI-сумісний endpoint (Ollama, vLLM); порожньо = публічний OpenAI API
    openai_base_url: str = os.getenv("OPENAI_BASE_URL", "")
    request_timeout_seconds: float = float(os.getenv("REQUEST_TIMEOUT_SECONDS", "15"))
    # mongodb://... для реального сервера; порожньо = mongomock у пам'яті
    mongodb_uri: str = os.getenv("MONGODB_URI", "")
    mongodb_db: str = os.getenv("MONGODB_DB", "ai_qa_ops")
    llm_min_confidence: float = float(os.getenv("LLM_MIN_CONFIDENCE", "0.6"))


@lru_cache
def get_settings() -> Settings:
    return Settings()
