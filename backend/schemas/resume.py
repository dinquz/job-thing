"""Validated shapes for resume extraction (Milestone 1).

Both the deterministic parser and the optional local model produce a
:class:`ResumeExtraction`.  Everything that reaches the database passes through
this model first, so malformed model output is rejected instead of being stored
as a fact (DECISIONS.md D-013/D-014).
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_URL_RE = re.compile(r"^https?://", re.IGNORECASE)

PROFILE_FIELDS: tuple[str, ...] = (
    "first_name",
    "last_name",
    "full_name",
    "email",
    "phone",
    "linkedin_url",
    "github_url",
    "city",
    "state",
    "country",
    "professional_summary",
    "current_title",
    "current_company",
    "highest_degree",
    "field_of_study",
    "university",
)

NUMERIC_FIELDS: tuple[str, ...] = ("years_experience", "graduation_year")


class ResumeExtraction(BaseModel):
    """Structured resume content that is safe to persist.

    ``extra="ignore"`` keeps an over-eager model from injecting keys, and the
    validators drop values that are obviously wrong (bad email, non-numeric
    years) instead of guessing.
    """

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    first_name: str | None = None
    last_name: str | None = None
    full_name: str | None = None
    email: str | None = None
    phone: str | None = None
    linkedin_url: str | None = None
    github_url: str | None = None

    city: str | None = None
    state: str | None = None
    country: str | None = None

    professional_summary: str | None = None
    skills: list[str] = Field(default_factory=list)

    current_title: str | None = None
    current_company: str | None = None
    years_experience: float | None = None

    highest_degree: str | None = None
    field_of_study: str | None = None
    university: str | None = None
    graduation_year: int | None = None

    @field_validator(
        "first_name",
        "last_name",
        "full_name",
        "phone",
        "city",
        "state",
        "country",
        "professional_summary",
        "current_title",
        "current_company",
        "highest_degree",
        "field_of_study",
        "university",
        mode="before",
    )
    @classmethod
    def _blank_to_none(cls, value: Any) -> Any:
        if isinstance(value, str):
            text = value.strip()
            return text or None
        return value

    @field_validator("email", mode="before")
    @classmethod
    def _valid_email(cls, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        text = value.strip()
        if not text:
            return None
        return text if _EMAIL_RE.match(text) else None

    @field_validator("linkedin_url", "github_url", mode="before")
    @classmethod
    def _normalize_url(cls, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        text = value.strip()
        if not text:
            return None
        return text if _URL_RE.match(text) else f"https://{text}"

    @field_validator("skills", mode="before")
    @classmethod
    def _normalize_skills(cls, value: Any) -> Any:
        if value is None:
            return []
        if isinstance(value, str):
            parts = re.split(r"[,;\n]+", value)
        elif isinstance(value, (list, tuple, set)):
            parts = [str(item) for item in value]
        else:
            return []
        cleaned: list[str] = []
        seen: set[str] = set()
        for part in parts:
            skill = " ".join(str(part).split())
            if not skill or len(skill) > 60:
                continue
            key = skill.lower()
            if key in seen:
                continue
            seen.add(key)
            cleaned.append(skill)
        return cleaned

    @field_validator("years_experience", mode="before")
    @classmethod
    def _normalize_years(cls, value: Any) -> Any:
        if value is None or value == "":
            return None
        try:
            years = float(value)
        except (TypeError, ValueError):
            return None
        if years < 0 or years > 70:
            return None
        return round(years, 1)

    @field_validator("graduation_year", mode="before")
    @classmethod
    def _normalize_graduation_year(cls, value: Any) -> Any:
        if value is None or value == "":
            return None
        try:
            year = int(float(value))
        except (TypeError, ValueError):
            return None
        return year if 1950 <= year <= 2100 else None

    def as_fields(self) -> dict[str, Any]:
        """Flatten to candidate/profile field names (skills joined)."""
        data = self.model_dump(exclude_none=True)
        skills = data.pop("skills", [])
        data["skills"] = ", ".join(skills) if skills else None
        return data

    def is_empty(self) -> bool:
        return not any(
            value
            for key, value in self.model_dump().items()
            if key != "skills"
        ) and not self.skills
