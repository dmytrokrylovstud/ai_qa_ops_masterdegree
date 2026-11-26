import json
import threading
from typing import Any, Optional

from openai import OpenAI

from .config import get_settings


class LLMUnavailable(RuntimeError):
    pass


class UsageMeter:

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.calls = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.errors: list[str] = []

    def add(self, usage: Any) -> None:
        with self._lock:
            self.calls += 1
            if usage is not None:
                self.prompt_tokens += getattr(usage, "prompt_tokens", 0) or 0
                self.completion_tokens += getattr(usage, "completion_tokens", 0) or 0

    def snapshot(self) -> dict[str, int]:
        return {
            "calls": self.calls,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.prompt_tokens + self.completion_tokens,
            "errors": len(self.errors),
        }


_client: Optional[OpenAI] = None


# reasoning-моделі (gpt-5*, o-серія) приймають лише стандартну температуру
def _sampling(temperature: float) -> dict[str, Any]:
    model = get_settings().openai_model
    if model.startswith(("gpt-5", "o1", "o3", "o4")):
        extra = {"max_completion_tokens": MAX_OUTPUT_TOKENS}
        if not model.startswith("gpt-5-chat"):
            extra["reasoning_effort"] = "low"
        return {"extra_body": extra}
    return {"temperature": temperature, "max_tokens": MAX_OUTPUT_TOKENS}


MAX_OUTPUT_TOKENS = 8000


def client() -> OpenAI:
    global _client
    settings = get_settings()
    if not settings.openai_api_key and not settings.openai_base_url:
        raise LLMUnavailable(
            "Не задано OPENAI_API_KEY. Скопіюйте backend/.env.example у .env та вкажіть свій ключ."
        )
    if _client is None:
        kwargs: dict[str, Any] = {"api_key": settings.openai_api_key or "local", "timeout": 120.0, "max_retries": 2}
        if settings.openai_base_url:
            kwargs["base_url"] = settings.openai_base_url
        _client = OpenAI(**kwargs)
    return _client


def complete_json(
    system: str,
    messages: list[dict[str, str]],
    schema: dict[str, Any],
    schema_name: str,
    meter: Optional[UsageMeter] = None,
    temperature: float = 0.2,
    retries: int = 2,
) -> dict[str, Any]:
    settings = get_settings()
    last_error: Optional[Exception] = None
    for _ in range(retries + 1):
        completion = client().chat.completions.create(
            model=settings.openai_model,
            messages=[{"role": "system", "content": system}, *messages],
            response_format={
                "type": "json_schema",
                "json_schema": {"name": schema_name, "schema": schema, "strict": True},
            },
            **_sampling(temperature),
        )
        if meter is not None:
            meter.add(completion.usage)
        try:
            return json.loads(completion.choices[0].message.content)
        except (json.JSONDecodeError, TypeError) as exc:
            last_error = exc
    raise RuntimeError(f"LLM повернула невалідний JSON: {last_error}")


def complete_text(system: str, user: str, meter: Optional[UsageMeter] = None, temperature: float = 0.2) -> str:
    settings = get_settings()
    completion = client().chat.completions.create(
        model=settings.openai_model,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        **_sampling(temperature),
    )
    if meter is not None:
        meter.add(completion.usage)
    return (completion.choices[0].message.content or "").strip()
