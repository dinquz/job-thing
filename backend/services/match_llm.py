"""Local-model interpretation for the M3 matching engine.

The deterministic engine owns hard eligibility and qualification evidence.  The
model only interprets the job description and the candidate's experience, and
its answer is validated before anything is stored.  It is never allowed to add
a qualification that was not supplied, and its self-reported confidence is not
treated as a probability of an interview.
"""

from __future__ import annotations

import json
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field

from backend.config.settings import Settings
from backend.services.llm_client import (
    LLMNotConfigured,
    LLMOutputInvalid,
    LLMUnavailable,
    _completion_url,
    ensure_local_endpoint,
)

MAX_DESCRIPTION_CHARS = 8_000

SYSTEM_PROMPT = """You assess how well a candidate fits a job.

Use ONLY the candidate facts and job text in the user message. Never invent
experience, skills, degrees, certifications, employers, or achievements. If the
candidate data does not show something, say so; do not guess.

Return ONLY a JSON object with these keys:
- relevance_score: integer 0-100. This is an uncalibrated relevance estimate,
  not a probability of an interview.
- explanation: one short paragraph explaining the recommendation.
- relevant_experience: array of short strings. Each item must connect a
  candidate fact to a job requirement. Do not add experience the candidate
  data does not contain.
- concerns: array of short strings describing genuine gaps or risks.
- qualification_assessments: array of objects with keys qualification, status,
  evidence. Only assess qualifications listed in required_qualifications or
  preferred_qualifications. status must be "confirmed", "missing", or
  "unknown". "confirmed" requires explicit candidate evidence quoted in
  evidence. Do not rename or invent qualifications.

Do not add commentary, markdown, or keys that are not listed."""


class QualificationAssessment(BaseModel):
    """One model assessment of a supplied qualification."""

    model_config = ConfigDict(extra="ignore")

    qualification: str = Field(..., min_length=1, max_length=500)
    status: Literal["confirmed", "missing", "unknown"] = "unknown"
    evidence: str = Field(default="", max_length=1000)


class MatchAssessment(BaseModel):
    """Validated model output for one job."""

    model_config = ConfigDict(extra="ignore")

    relevance_score: int = Field(..., ge=0, le=100)
    explanation: str = Field(..., min_length=1, max_length=4000)
    relevant_experience: list[str] = Field(default_factory=list, max_length=20)
    concerns: list[str] = Field(default_factory=list, max_length=20)
    qualification_assessments: list[QualificationAssessment] = Field(
        default_factory=list, max_length=40
    )


def build_payload(
    *,
    candidate: dict[str, Any],
    job: dict[str, Any],
    required_qualifications: list[str],
    preferred_qualifications: list[str],
) -> dict[str, Any]:
    """The exact, bounded context sent to the local model."""
    return {
        "candidate": candidate,
        "job": {
            **job,
            "description": str(job.get("description") or "")[:MAX_DESCRIPTION_CHARS],
        },
        "required_qualifications": required_qualifications,
        "preferred_qualifications": preferred_qualifications,
    }


def assess_match(
    context: dict[str, Any], settings: Settings
) -> tuple[MatchAssessment, str | None]:
    """Ask the configured local model for a validated match assessment.

    Raises :class:`LLMError` subclasses on every failure mode.  The caller
    turns an invalid answer into an explicit error instead of guessing.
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
            {
                "role": "user",
                "content": json.dumps(context, ensure_ascii=False, sort_keys=True),
            },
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
        raise LLMOutputInvalid(
            "Local model response is not an OpenAI-style completion"
        ) from exc

    if not isinstance(content, str) or not content.strip():
        raise LLMOutputInvalid("Local model returned an empty match assessment")

    try:
        return MatchAssessment.model_validate_json(content), response_id
    except ValueError as exc:
        raise LLMOutputInvalid(
            f"Local model returned invalid match JSON: {exc}"
        ) from exc
