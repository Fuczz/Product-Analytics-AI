"""LLM backends for analytics wording: Google Gemini (default when a key exists), local Ollama, or none.

Only aggregated metrics are ever sent. The API key travels in the ``x-goog-api-key``
header and is never logged; log lines carry status codes and exception types only.

Configuration (environment):
    LLM_PROVIDER        gemini | ollama | none  (falls back to AI_INSIGHT_PROVIDER, then
                        auto: gemini if GEMINI_API_KEY is set, ollama if OLLAMA_BASE_URL is set)
    GEMINI_API_KEY      Google AI Studio key
    GEMINI_MODEL        default gemini-3.5-flash-lite
    GEMINI_BASE_URL     default https://generativelanguage.googleapis.com/v1beta
    OLLAMA_BASE_URL     local endpoint only (ollama, localhost, 127.0.0.1, host.docker.internal)
    OLLAMA_MODEL        default qwen2.5:3b
"""
from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx

logger = logging.getLogger("moc_market.llm")

PROVIDERS = ("gemini", "ollama", "none")
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
RETRY_STATUS = {429, 500, 503}
LOCAL_OLLAMA_HOSTS = {"ollama", "localhost", "127.0.0.1", "host.docker.internal"}


@dataclass(frozen=True)
class Backend:
    provider: str  # gemini | ollama | none
    model: str | None


def backend() -> Backend:
    """Resolve the configured provider and model without exposing any secret."""
    provider = (os.getenv("LLM_PROVIDER") or os.getenv("AI_INSIGHT_PROVIDER") or "").strip().lower()
    if provider not in PROVIDERS:
        if os.getenv("GEMINI_API_KEY", "").strip():
            provider = "gemini"
        elif os.getenv("OLLAMA_BASE_URL", "").strip():
            provider = "ollama"
        else:
            provider = "none"
    if provider == "gemini":
        if not os.getenv("GEMINI_API_KEY", "").strip():
            return Backend("none", None)
        return Backend("gemini", os.getenv("GEMINI_MODEL", "").strip() or DEFAULT_GEMINI_MODEL)
    if provider == "ollama":
        return Backend("ollama", os.getenv("OLLAMA_MODEL", "").strip() or "qwen2.5:3b")
    return Backend("none", None)


def generate_json(system: str, prompt: str, schema: dict) -> tuple[dict | None, Backend]:
    """Return (parsed JSON object, backend used) or (None, backend) on any failure."""
    chosen = backend()
    try:
        if chosen.provider == "gemini":
            return _gemini(system, prompt, schema, chosen.model or DEFAULT_GEMINI_MODEL), chosen
        if chosen.provider == "ollama":
            return _ollama(system, prompt, schema, chosen.model or "qwen2.5:3b"), chosen
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
        logger.warning("llm_request_failed provider=%s error=%s", chosen.provider, type(exc).__name__)
    except Exception as exc:  # never let the LLM path break the endpoint
        logger.warning("llm_request_failed provider=%s error=%s", chosen.provider, type(exc).__name__)
    return None, chosen


def _parse_object(content: str) -> dict:
    content = content.strip()
    data = json.loads(content[content.index("{"):content.rindex("}") + 1])
    if not isinstance(data, dict):
        raise ValueError("LLM output is not a JSON object")
    return data


def _gemini_schema(schema: dict) -> dict:
    """OpenAPI-subset copy for the older ``responseSchema`` field (no additionalProperties)."""
    if isinstance(schema, dict):
        out = {}
        for key, value in schema.items():
            if key == "additionalProperties":
                continue
            if key == "type" and isinstance(value, list):  # ["string","null"] -> nullable string
                types = [t for t in value if t != "null"]
                out["type"] = types[0] if types else "string"
                if "null" in value:
                    out["nullable"] = True
                continue
            out[key] = _gemini_schema(value)
        return out
    if isinstance(schema, list):
        return [_gemini_schema(item) for item in schema]
    return schema


def _gemini(system: str, prompt: str, schema: dict, model: str) -> dict:
    base = os.getenv("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
    url = f"{base}/models/{model}:generateContent"
    headers = {"x-goog-api-key": os.environ["GEMINI_API_KEY"].strip(), "Content-Type": "application/json"}
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json",
                             "responseJsonSchema": schema},
    }
    timeout = httpx.Timeout(float(os.getenv("GEMINI_TIMEOUT", "60")), connect=5.0)
    attempts = int(os.getenv("GEMINI_RETRIES", "2")) + 1
    tried_legacy_schema = False
    for attempt in range(attempts):
        response = httpx.post(url, headers=headers, json=body, timeout=timeout)
        if response.status_code == 400 and not tried_legacy_schema:
            # Older models reject responseJsonSchema; retry once with the OpenAPI-style field.
            tried_legacy_schema = True
            config = body["generationConfig"]
            config.pop("responseJsonSchema", None)
            config["responseSchema"] = _gemini_schema(schema)
            logger.info("gemini_schema_fallback status=400 model=%s", model)
            continue
        if response.status_code in RETRY_STATUS and attempt < attempts - 1:
            logger.info("gemini_retry status=%s attempt=%s", response.status_code, attempt + 1)
            time.sleep(min(2 ** attempt, 8))
            continue
        response.raise_for_status()
        payload = response.json()
        parts = payload["candidates"][0]["content"]["parts"]
        return _parse_object("".join(part.get("text", "") for part in parts))
    raise ValueError("Gemini retries exhausted")


def _ollama(system: str, prompt: str, schema: dict, model: str) -> dict:
    endpoint = os.getenv("OLLAMA_BASE_URL", "").strip().rstrip("/")
    host = urlparse(endpoint).hostname if endpoint else None
    if not endpoint or host not in LOCAL_OLLAMA_HOSTS:
        raise ValueError("OLLAMA_BASE_URL must point to a local host")
    response = httpx.post(endpoint + "/api/chat", timeout=httpx.Timeout(90.0, connect=3.0),
                          json={"model": model, "stream": False, "format": schema, "options": {"temperature": 0.2},
                                "messages": [{"role": "system", "content": system},
                                             {"role": "user", "content": prompt}]})
    response.raise_for_status()
    return _parse_object(response.json().get("message", {}).get("content", ""))
