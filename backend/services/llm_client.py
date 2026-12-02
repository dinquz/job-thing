"""Local OpenAI-compatible model access for resume extraction.

Only a loopback endpoint is ever contacted: resumes are candidate data and must
not leave the machine (AGENTS.md invariant 2, DECISIONS.md D-012).  Any
connection failure, timeout, or invalid payload raises a typed error so the
caller can fall back to the deterministic parser instead of guessing.
"""

from __future__ import annotations

from urllib.parse import urlparse

import httpx

from backend.config.settings import Settings
from backend.schemas.resume import ResumeExtraction

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "0.0.0.0"}

MAX_RESUME_CHARS = 12_000

SYSTEM_PROMPT = """You extract structured data from a resume.

Return ONLY a JSON object with these keys (use null when the resume does not
state the value, never guess):
first_name, last_name, full_name, email, phone, linkedin_url, github_url,
city, state, country, professional_summary, skills, current_title,
current_company, years_experience, highest_degree, field_of_study, university,
graduation_year.

Rules:
- skills is an array of short skill names that literally appear in the resume.
- years_experience is a number only if the resume states it or it can be
  summed from dated roles; otherwise null.
- professional_summary is one or two sentences taken from the resume, not
  invented.
- Do not add commentary, markdown, or keys that are not listed."""


class LLMError(RuntimeError):
    """Base class for local model failures."""


class LLMNotConfigured(LLMError):
    """No model name is configured."""


class LLMEndpointNotLocal(LLMError):
    """The configured endpoint is not loopback; refuse to send candidate data."""


class LLMUnavailable(LLMError):
    """The local server could not be reached or returned an HTTP error."""


class LLMOutputInvalid(LLMError):
    """The model answered with something that is not valid extraction JSON."""


def ensure_local_endpoint(base_url: str) -> None:
    """Reject any endpoint that is not on this machine."""
    host = (urlparse(base_url).hostname or "").lower()
    if host not in LOOPBACK_HOSTS:
        raise LLMEndpointNotLocal(
            f"Refusing to send resume data to non-local endpoint {base_url!r}. "
            "Set LJA_LLM_BASE_URL to a loopback address such as "
            "http://127.0.0.1:1234/v1."
        )


def _completion_url(base_url: str) -> str:
    return base_url.rstrip("/") + "/chat/completions"


def extract_resume(text: str, settings: Settings) -> tuple[ResumeExtraction, str | None]:
    """Ask the configured local model for structured resume fields.

    Returns ``(extraction, response_id)``.  Raises :class:`LLMError` subclasses
    on every failure mode; callers must fall back to deterministic parsing.
    """
    if not settings.llm_configured:
        raise LLMNotConfigured("No local model is configured (LJA_LLM_MODEL is empty)")

    ensure_local_endpoint(settings.llm_base_url)

    payload = {
        "model": settings.llm_model,
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": text[:MAX_RESUME_CHARS]},
        ],
    }

    try:
        with httpx.Client(timeout=settings.llm_timeout_seconds) as client:
            response = client.post(_completion_url(settings.llm_base_url), json=payload)
            response.raise_for_status()
    except httpx.TimeoutException as exc:
        raise LLMUnavailable(
            f"Local model timed out after {settings.llm_timeout_seconds:g}s"
        ) from exc
    except httpx.HTTPError as exc:
        raise LLMUnavailable(f"Local model request failed: {exc}") from exc

    try:
        body = response.json()
        content = body["choices"][0]["message"]["content"]
        response_id = body.get("id")
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise LLMOutputInvalid("Local model response is not an OpenAI-style completion") from exc

    if not isinstance(content, str) or not content.strip():
        raise LLMOutputInvalid("Local model returned an empty message")

    try:
        return ResumeExtraction.model_validate_json(content), response_id
    except ValueError as exc:
        raise LLMOutputInvalid(f"Local model returned invalid extraction JSON: {exc}") from exc
