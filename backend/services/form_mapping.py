"""Pure field classification for the one-click application filler.

No browser objects live here, so the mapping rules can be tested quickly and
reviewed without launching Playwright.  The browser layer only executes the
resulting plan.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

_UNSUPPORTED_TYPES = {
    "hidden",
    "submit",
    "button",
    "reset",
    "image",
    "password",
    "search",
    "captcha",
}

_SENSITIVE_PATTERNS: tuple[tuple[str, str], ...] = (
    ("work_authorization", r"authoriz|eligible to work|right to work|work permit|legally (?:able|allowed)|work status"),
    ("sponsorship_required", r"sponsor|visa"),
    ("criminal_history", r"criminal|felony|convict|arrest|background check"),
    ("disability_status", r"disabilit|handicap"),
    ("veteran_status", r"veteran|military service"),
    ("gender", r"\bgender\b|\bsex\b"),
    ("race_ethnicity", r"\brace\b|ethnic|hispanic|latino"),
    ("age_group", r"age group|date of birth|\bbirth\b|\bage\b"),
    ("citizenship", r"citizenship|citizen"),
    ("security_clearance", r"clearance|clearance level"),
    ("ssn", r"social security|\bssn\b"),
    ("work_schedule", r"compressed.*work schedule|(?:4|four)[ -]day work schedule"),
    ("previous_employment", r"previously worked at|worked at or consulted|consulted for"),
    ("employment_restrictions", r"employment agreements?|post.?employment restrictions?|non.?compete"),
)

_PROFILE_PATTERNS: tuple[tuple[str, str], ...] = (
    ("resume", r"resume|curriculum|\bcv\b|attach.*(?:resume|cv)"),
    ("email", r"e-?mail"),
    ("phone", r"phone|mobile|cell|telephone|contact number"),
    ("linkedin_url", r"linkedin"),
    ("github_url", r"github"),
    ("portfolio_url", r"portfolio|personal website|website|web site|homepage"),
    ("first_name", r"first name|given name|forename|\bfname\b"),
    ("last_name", r"last name|family name|surname|\blname\b"),
    ("full_name", r"full name|your name|applicant name|candidate name|legal name"),
    ("address_line2", r"address line 2|address 2|apt|apartment|suite|unit"),
    ("address_line1", r"address line 1|address 1|street address|mailing address|\baddress\b"),
    ("postal_code", r"postal|zip|postcode|post code"),
    ("city", r"\bcity\b|town"),
    ("country", r"\bcountry\b|nation"),
    ("state", r"\bstate\b|province|region"),
    ("current_company", r"current (?:company|employer)|present employer|employer name|\bcompany\b|organization"),
    ("current_title", r"current (?:title|role|position|job)|present title|job title|position title|\brole\b|\bposition\b"),
    ("years_experience", r"years? of experience|experience \(years\)|total experience|how many years"),
    ("graduation_year", r"graduation year|year graduated|year of graduation|class of"),
    ("university", r"university|college|school|institution"),
    ("field_of_study", r"field of study|major|discipline|area of study"),
    ("highest_degree", r"degree|education level|highest level of education|qualification"),
    ("skills", r"skills|technologies|technical skills|competencies"),
    ("cover_letter", r"cover letter|letter of interest|why do you want|why are you interested"),
    ("professional_summary", r"professional summary|summary|about you|about yourself|profile|bio|introduce yourself"),
    ("desired_salary", r"desired salary|expected salary|salary expectation|compensation expectation|desired compensation|expected pay|pay expectation"),
    ("available_start_date", r"start date|available start|earliest start|notice period|when can you start|availability"),
    ("work_preference", r"work preference|work arrangement|remote|hybrid|on-?site|in-?office"),
    ("willing_to_relocate", r"relocat"),
    ("full_name", r"^name$|\bname\b"),
    ("city", r"location|where are you based|current location"),
)

_YES_WORDS = {"yes", "y", "true", "1", "i do", "i have", "authorized"}
_NO_WORDS = {"no", "n", "false", "0", "i do not", "i have not"}

_US_STATES: dict[str, str] = {
    "al": "alabama", "ak": "alaska", "az": "arizona", "ar": "arkansas",
    "ca": "california", "co": "colorado", "ct": "connecticut", "de": "delaware",
    "fl": "florida", "ga": "georgia", "hi": "hawaii", "id": "idaho",
    "il": "illinois", "in": "indiana", "ia": "iowa", "ks": "kansas",
    "ky": "kentucky", "la": "louisiana", "me": "maine", "md": "maryland",
    "ma": "massachusetts", "mi": "michigan", "mn": "minnesota", "ms": "mississippi",
    "mo": "missouri", "mt": "montana", "ne": "nebraska", "nv": "nevada",
    "nh": "new hampshire", "nj": "new jersey", "nm": "new mexico", "ny": "new york",
    "nc": "north carolina", "nd": "north dakota", "oh": "ohio", "ok": "oklahoma",
    "or": "oregon", "pa": "pennsylvania", "ri": "rhode island", "sc": "south carolina",
    "sd": "south dakota", "tn": "tennessee", "tx": "texas", "ut": "utah",
    "vt": "vermont", "va": "virginia", "wa": "washington", "wv": "west virginia",
    "wi": "wisconsin", "wy": "wyoming", "dc": "district of columbia",
}

_COUNTRY_ALIASES = {
    "us": "united states",
    "usa": "united states",
    "u.s.": "united states",
    "u.s.a.": "united states",
    "america": "united states",
    "united states of america": "united states",
}

# Application forms use several labels for the same country.  Match any US
# spelling from any other US spelling (for example profile "US" against an
# option called "United States of America").
_US_COUNTRY_TERMS = frozenset(
    {
        "us",
        "usa",
        "u s",
        "u s a",
        "america",
        "united states",
        "united states of america",
    }
)
_US_COUNTRY_VARIANTS = (
    "us",
    "usa",
    "united states",
    "united states of america",
)


def _norm(value: Any) -> str:
    text = str(value or "").lower()
    text = text.replace("_", " ").replace("-", " ").replace("/", " ")
    text = re.sub(r"[^a-z0-9+.#\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _tokens(value: Any) -> set[str]:
    return {token for token in _norm(value).split() if token}


@dataclass(frozen=True)
class FieldDescriptor:
    """One form control discovered in a page or frame."""

    key: str
    tag: str = "input"
    type: str = "text"
    name: str = ""
    id: str = ""
    placeholder: str = ""
    label: str = ""
    aria_label: str = ""
    autocomplete: str = ""
    required: bool = False
    disabled: bool = False
    readonly: bool = False
    value: str = ""
    checked: bool = False
    options: tuple[dict[str, Any], ...] = ()
    multiple: bool = False
    combobox: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FieldDescriptor":
        options = data.get("options") or ()
        if isinstance(options, list):
            options = tuple(
                option if isinstance(option, dict) else {"value": str(option), "label": str(option)}
                for option in options
            )
        return cls(
            key=str(data.get("key") or ""),
            tag=str(data.get("tag") or "input").lower(),
            type=str(data.get("type") or "text").lower(),
            name=str(data.get("name") or ""),
            id=str(data.get("id") or ""),
            placeholder=str(data.get("placeholder") or ""),
            label=str(data.get("label") or ""),
            aria_label=str(data.get("aria_label") or ""),
            autocomplete=str(data.get("autocomplete") or ""),
            required=bool(data.get("required")),
            disabled=bool(data.get("disabled")),
            readonly=bool(data.get("readonly")),
            value=str(data.get("value") or ""),
            checked=bool(data.get("checked")),
            options=options,
            multiple=bool(data.get("multiple")),
            combobox=bool(data.get("combobox")),
        )

    @property
    def haystack(self) -> str:
        return _norm(
            " ".join(
                [
                    self.label,
                    self.aria_label,
                    self.placeholder,
                    self.name,
                    self.id,
                    self.autocomplete,
                ]
            )
        )

    @property
    def display_name(self) -> str:
        for candidate in (self.label, self.placeholder, self.aria_label, self.name, self.id):
            if candidate and candidate.strip():
                return re.sub(r"\s+", " ", candidate).strip()[:120]
        return self.key

    @property
    def has_value(self) -> bool:
        if self.type in {"checkbox", "radio"}:
            return self.checked
        if self.type == "file":
            return False
        return bool(self.value.strip())

    @property
    def is_control(self) -> bool:
        return not (self.disabled or self.readonly)


@dataclass(frozen=True)
class FieldMapping:
    profile_key: Optional[str]
    kind: str
    sensitive_key: Optional[str] = None


@dataclass(frozen=True)
class FillAction:
    field_key: str
    label: str
    kind: str
    value: str
    profile_key: Optional[str] = None
    sensitive: bool = False
    option_value: Optional[str] = None
    sensitive_key: Optional[str] = None


@dataclass
class FillPlan:
    actions: list[FillAction] = field(default_factory=list)
    missing_required: list[str] = field(default_factory=list)
    sensitive_pending: list[dict[str, str]] = field(default_factory=list)
    skipped: list[dict[str, str]] = field(default_factory=list)

    @property
    def filled_labels(self) -> list[str]:
        return [action.label for action in self.actions]


def classify_field(field: FieldDescriptor) -> Optional[FieldMapping]:
    """Map one form control to a profile value or a sensitive answer key."""
    if field.type in _UNSUPPORTED_TYPES:
        return None

    haystack = field.haystack
    kind = _kind_for(field)

    if field.type == "file":
        if re.search(r"resume|curriculum|\bcv\b", haystack):
            return FieldMapping(profile_key="resume", kind="file")
        return None

    for key, pattern in _SENSITIVE_PATTERNS:
        if re.search(pattern, haystack):
            return FieldMapping(profile_key=None, kind=kind, sensitive_key=key)

    for profile_key, pattern in _PROFILE_PATTERNS:
        if re.search(pattern, haystack):
            return FieldMapping(profile_key=profile_key, kind=kind)

    return None


def _kind_for(field: FieldDescriptor) -> str:
    if field.type == "file":
        return "file"
    if field.combobox:
        return "combobox"
    if field.tag == "select":
        return "select"
    if field.type == "checkbox":
        return "checkbox"
    if field.type == "radio":
        return "radio"
    return "text"


def _option_text(option: dict[str, Any]) -> str:
    return _norm(option.get("label") or option.get("value") or "")


def _option_value(option: dict[str, Any]) -> str:
    return str(option.get("value") if option.get("value") is not None else option.get("label") or "")


def _variants_for(profile_key: Optional[str], value: Any) -> list[str]:
    raw = str(value or "").strip()
    if not raw:
        return []
    lower = _norm(raw)
    variants = [raw, lower]

    if profile_key == "years_experience":
        variants.extend(_experience_variants(raw))
    elif profile_key == "highest_degree":
        variants.extend(_degree_variants(lower))
    elif profile_key == "work_preference":
        variants.extend(_work_preference_variants(lower))
    elif profile_key == "country":
        if lower in _US_COUNTRY_TERMS:
            variants.extend(_US_COUNTRY_VARIANTS)
        else:
            variants.append(_COUNTRY_ALIASES.get(lower, lower))
    elif profile_key == "state":
        variants.extend(_state_variants(lower))
    elif profile_key == "veteran_status":
        variants.extend(_yes_no_variants(lower))
        if _is_negative(lower):
            variants.append("i am not a protected veteran")
        else:
            variants.append("i identify as one or more of the classifications of a protected veteran")
    elif profile_key in {
        "willing_to_relocate",
        "sponsorship_required",
        "criminal_history",
        "work_authorization",
        "citizenship",
        "work_schedule",
        "previous_employment",
        "employment_restrictions",
        "disability_status",
        "race_ethnicity",
    }:
        variants.extend(_yes_no_variants(lower))

    # Deduplicate while preserving order.
    seen: set[str] = set()
    unique: list[str] = []
    for variant in variants:
        norm = _norm(variant)
        if norm and norm not in seen:
            seen.add(norm)
            unique.append(norm)
    return unique


def _experience_variants(raw: str) -> list[str]:
    try:
        years = float(raw)
    except (TypeError, ValueError):
        return [raw]
    if years < 3:
        return ["0-2", "0 to 2", "0 2", "entry level", "less than 3"]
    if years < 6:
        return ["3-5", "3 to 5", "3 5"]
    if years < 11:
        return ["6-10", "6 to 10", "6 10"]
    return ["10+", "10 or more", "more than 10", "10 plus"]


def _degree_variants(lower: str) -> list[str]:
    if "bachelor" in lower or lower in {"bs", "ba", "b.s.", "b.a."}:
        return ["bachelor", "bachelors", "bachelor's", "bs", "ba", "b.s.", "b.a.", "undergraduate"]
    if "master" in lower or lower in {"ms", "ma", "m.s.", "m.a.", "mba"}:
        return ["master", "masters", "master's", "ms", "ma", "m.s.", "m.a.", "mba", "graduate"]
    if "phd" in lower or "doctor" in lower:
        return ["phd", "doctorate", "doctoral", "d.phil"]
    if "associate" in lower:
        return ["associate", "associates", "associate's", "aa", "as"]
    if "high school" in lower or lower in {"ged", "diploma"}:
        return ["high school", "ged", "diploma"]
    return [lower]


def _work_preference_variants(lower: str) -> list[str]:
    if "remote" in lower:
        return ["remote", "work from home", "wfh", "telecommute"]
    if "hybrid" in lower:
        return ["hybrid", "partially remote", "flexible"]
    if "office" in lower or "onsite" in lower or "on-site" in lower:
        return ["onsite", "on-site", "in office", "in-office", "office"]
    return [lower]


def _state_variants(lower: str) -> list[str]:
    variants = [lower]
    if lower in _US_STATES:
        variants.append(_US_STATES[lower])
    for abbreviation, name in _US_STATES.items():
        if lower == name:
            variants.append(abbreviation)
    return variants


def _is_negative(lower: str) -> bool:
    """Recognise plain and spoken negatives such as 'I am not Hispanic'."""
    return bool(
        lower in _NO_WORDS
        or lower.startswith("no")
        or re.search(r"\bnot\b|\bnever\b|\bno\b", lower)
    )


def _yes_no_variants(lower: str) -> list[str]:
    if lower in _YES_WORDS or lower.startswith("yes") or (
        "citizen" in lower and not _is_negative(lower)
    ):
        return ["yes", "y", "true"]
    if _is_negative(lower):
        return ["no", "n", "false"]
    return [lower]


def _token_score(desired: str, option: str) -> float:
    desired_tokens = _tokens(desired)
    option_tokens = _tokens(option)
    if not desired_tokens or not option_tokens:
        return 0.0
    return len(desired_tokens & option_tokens) / len(desired_tokens)


def choose_option(field: FieldDescriptor, desired: Any, profile_key: Optional[str] = None) -> Optional[str]:
    """Pick the option value whose label/value best matches ``desired``."""
    options = [option for option in field.options if _option_text(option)]
    if not options:
        return None

    variants = _variants_for(profile_key, desired)
    if not variants:
        return None

    # Exact value or label match first.
    for variant in variants:
        for option in options:
            if _norm(option.get("value")) == variant or _option_text(option) == variant:
                return _option_value(option)

    # Starts-with / contains match.
    for variant in variants:
        for option in options:
            label = _option_text(option)
            if label.startswith(variant) or variant.startswith(label):
                return _option_value(option)
    for variant in variants:
        for option in options:
            label = _option_text(option)
            if variant in label or label in variant:
                return _option_value(option)

    # Token overlap fallback.
    best_option = None
    best_score = 0.0
    for variant in variants:
        for option in options:
            score = max(
                _token_score(variant, _option_text(option)),
                _token_score(variant, _norm(option.get("value"))),
            )
            if score > best_score:
                best_score = score
                best_option = option
    if best_option is not None and best_score >= 0.5:
        return _option_value(best_option)
    return None


def _checkbox_truth(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    lower = _norm(value)
    if lower in _YES_WORDS:
        return True
    if lower in _NO_WORDS:
        return False
    variants = _yes_no_variants(lower)
    return bool(variants) and variants[0] in _YES_WORDS


def build_fill_plan(
    fields: Iterable[FieldDescriptor],
    profile: dict[str, Any],
    approved_answers: dict[str, str],
    resume_path: Optional[str] = None,
) -> FillPlan:
    """Turn discovered fields + profile into a deterministic fill plan."""
    plan = FillPlan()
    seen_actions: set[str] = set()
    seen_missing: set[str] = set()
    seen_sensitive: set[str] = set()

    def add_missing(label: str) -> None:
        if label and label not in seen_missing:
            seen_missing.add(label)
            plan.missing_required.append(label)

    def add_skipped(field: FieldDescriptor, reason: str) -> None:
        plan.skipped.append({"field": field.display_name, "reason": reason})

    for field in fields:
        if not field.is_control:
            continue
        mapping = classify_field(field)
        if mapping is None:
            if field.required and not field.has_value:
                add_missing(field.display_name)
            continue

        if field.has_value and field.type not in {"checkbox", "radio"}:
            add_skipped(field, "already filled")
            continue

        if mapping.sensitive_key:
            answer = (approved_answers.get(mapping.sensitive_key) or "").strip()
            if not answer:
                if mapping.sensitive_key not in seen_sensitive:
                    seen_sensitive.add(mapping.sensitive_key)
                    plan.sensitive_pending.append(
                        {
                            "key": mapping.sensitive_key,
                            "field": field.display_name,
                            "reason": "Answer not approved on the profile page",
                        }
                    )
                continue

            if mapping.kind == "checkbox":
                action = FillAction(
                    field_key=field.key,
                    label=field.display_name,
                    kind="checkbox",
                    value="yes" if _checkbox_truth(answer) else "no",
                    sensitive=True,
                )
            elif mapping.kind in {"select", "radio", "combobox"}:
                # Custom dropdowns expose their options only while open, so
                # the browser layer picks the matching option at fill time.
                option = None
                if mapping.kind != "combobox":
                    option = choose_option(field, answer, mapping.sensitive_key)
                    if option is None:
                        add_skipped(field, f"approved answer did not match any option: {answer}")
                        continue
                action = FillAction(
                    field_key=field.key,
                    label=field.display_name,
                    kind=mapping.kind,
                    value=answer,
                    sensitive=True,
                    option_value=option,
                    sensitive_key=mapping.sensitive_key,
                )
            else:
                action = FillAction(
                    field_key=field.key,
                    label=field.display_name,
                    kind="text",
                    value=answer,
                    sensitive=True,
                )
            if field.key not in seen_actions:
                seen_actions.add(field.key)
                plan.actions.append(action)
            continue

        profile_key = mapping.profile_key
        if mapping.kind == "file":
            if resume_path:
                action = FillAction(
                    field_key=field.key,
                    label=field.display_name,
                    kind="file",
                    value=resume_path,
                    profile_key="resume",
                )
                if field.key not in seen_actions:
                    seen_actions.add(field.key)
                    plan.actions.append(action)
            elif field.required:
                add_missing(field.display_name or "Resume")
            continue

        value = profile.get(profile_key) if profile_key else None
        if value is None or (isinstance(value, str) and not value.strip()):
            if field.required:
                add_missing(field.display_name)
            continue

        if mapping.kind == "checkbox":
            truth = _checkbox_truth(value)
            if field.checked == truth:
                continue
            action = FillAction(
                field_key=field.key,
                label=field.display_name,
                kind="checkbox",
                value="yes" if truth else "no",
                profile_key=profile_key,
            )
        elif mapping.kind in {"select", "radio", "combobox"}:
            option = None
            if mapping.kind != "combobox":
                option = choose_option(field, value, profile_key)
                if option is None:
                    add_skipped(field, f"profile value did not match any option: {value}")
                    if field.required:
                        add_missing(field.display_name)
                    continue
            action = FillAction(
                field_key=field.key,
                label=field.display_name,
                kind=mapping.kind,
                value=str(value),
                profile_key=profile_key,
                option_value=option,
            )
        else:
            if field.type == "date" and not re.match(r"^\d{4}-\d{2}-\d{2}$", str(value)):
                add_skipped(field, "value is not a YYYY-MM-DD date")
                continue
            action = FillAction(
                field_key=field.key,
                label=field.display_name,
                kind="text",
                value=str(value),
                profile_key=profile_key,
            )

        if field.key not in seen_actions:
            seen_actions.add(field.key)
            plan.actions.append(action)

    return plan
