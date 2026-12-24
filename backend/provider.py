"""Optional standard review questions generated from public, fixed topic templates."""
import logging
import os
from threading import Lock
from time import monotonic

import httpx
from pydantic import BaseModel, Field


class ReviewQuestions(BaseModel):
    questions: list[str] = Field(min_length=1, max_length=3)


TOPICS = {
    "claims": "construction notice documentation completeness",
    "deviations": "construction delay evidence review",
    "documents": "verification of inconsistent construction records",
    "reports": "construction reporting completeness",
    "tasks": "construction action follow-up",
    "memory": "construction source provenance",
}
_cache = {}
_cache_lock = Lock()


def review_questions(topic: str) -> tuple[list[str], str]:
    """The only variable prompt component is a lookup into this fixed vocabulary."""
    key = os.getenv("OPENROUTER_API_KEY", "").strip()
    if not key or key == "your_api_key":
        return [], "unconfigured"
    if topic not in TOPICS:
        return [], "local"
    model = os.getenv("OPENROUTER_MODEL", "openai/gpt-4.1-mini")
    # Six approved topics have static prompts. Reuse each generic answer for a
    # day per worker/model and briefly suppress retries after provider failures.
    with _cache_lock:
        cached = _cache.get((model, topic))
        if cached and cached[0] > monotonic():
            return cached[1]
        result = _fetch(topic, key, model)
        _cache[(model, topic)] = monotonic() + (86400 if result[1] == "available" else 60), result
        return result


def _fetch(topic, key, model):
    try:
        timeout = max(1, min(25, float(os.getenv("OPENROUTER_TIMEOUT_SECONDS", "10"))))
        limit = max(64, min(300, int(os.getenv("OPENROUTER_MAX_TOKENS", "200"))))
        if os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1").rstrip("/") != "https://openrouter.ai/api/v1":
            return [], "invalid_configuration"
        with httpx.Client(timeout=timeout, transport=httpx.HTTPTransport(retries=1)) as client:
            result = client.post("https://openrouter.ai/api/v1/chat/completions",
                headers={"Authorization": "Bearer " + key},
                json={"model": model,
                      "temperature": 0, "max_tokens": limit, "response_format": {"type": "json_object"},
                      "messages": [{"role": "system", "content": "Return one or two short, generic questions a human reviewer could ask. Use JSON with a questions array of strings. Do not assert facts, legal rules, time limits or responsibilities."},
                                   {"role": "user", "content": TOPICS[topic]}]})
        if result.status_code != 200:
            return [], "unavailable"
        questions = ReviewQuestions.model_validate_json(result.json()["choices"][0]["message"]["content"]).questions
        if not all(4 <= len(q) <= 220 and q.endswith("?") and "\n" not in q and not any(ch.isdigit() for ch in q) for q in questions):
            return [], "invalid_response"
        return questions, "available"
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError):
        logging.getLogger(__name__).info("Review question provider unavailable")
        return [], "unavailable"
