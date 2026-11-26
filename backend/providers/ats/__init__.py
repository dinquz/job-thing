"""ATS provider registry.

Providers are registered in one dict keyed by ATS name.  The sync CLI,
discovery engine, and tests all resolve providers through :func:`get_provider`
so adding a platform is a one-line change here.
"""

from __future__ import annotations

from .ashby import AshbyProvider
from .bamboohr import BambooHrProvider
from .base import AtsProvider, CompanyConfig, JobRecord, clean_html, location_text, looks_remote, parse_datetime, salary_text, slugify, utcnow
from .breezy import BreezyProvider
from .greenhouse import GreenhouseProvider
from .http import AtsHttpClient
from .jsonld import JsonLdProvider
from .lever import LeverProvider
from .oracle_orc import OracleOrcProvider
from .personio import PersonioProvider
from .pinpoint import PinpointProvider
from .recruitee import RecruiteeProvider
from .rss import RssProvider
from .smartrecruiters import SmartRecruitersProvider
from .teamtailor import TeamtailorProvider
from .tier2 import (
    AdpProvider,
    IcimsProvider,
    JazzHrProvider,
    JobviteProvider,
    PaylocityProvider,
    RipplingProvider,
    SuccessFactorsProvider,
)
from .workable import WorkableProvider
from .workday import WorkdayProvider

PROVIDERS: dict[str, AtsProvider] = {
    # Tier 1: dedicated public APIs.
    "greenhouse": GreenhouseProvider(),
    "lever": LeverProvider(),
    "ashby": AshbyProvider(),
    "smartrecruiters": SmartRecruitersProvider(),
    "workable": WorkableProvider(),
    "workday": WorkdayProvider(),
    "recruitee": RecruiteeProvider(),
    "bamboohr": BambooHrProvider(),
    "breezy": BreezyProvider(),
    "teamtailor": TeamtailorProvider(),
    "personio": PersonioProvider(),
    "oracle_orc": OracleOrcProvider(),
    # Tier 2: public careers pages / feeds without a uniform per-tenant API.
    "jazzhr": JazzHrProvider(),
    "icims": IcimsProvider(),
    "jobvite": JobviteProvider(),
    "pinpoint": PinpointProvider(),
    "rippling": RipplingProvider(),
    "paylocity": PaylocityProvider(),
    "adp": AdpProvider(),
    "successfactors": SuccessFactorsProvider(),
    # Generic fallbacks.
    "jsonld": JsonLdProvider(),
    "rss": RssProvider(),
}

TIER1_ATS = (
    "greenhouse",
    "lever",
    "ashby",
    "smartrecruiters",
    "workable",
    "workday",
    "recruitee",
    "bamboohr",
    "breezy",
    "teamtailor",
    "personio",
    "oracle_orc",
)

TIER2_ATS = (
    "jazzhr",
    "icims",
    "jobvite",
    "pinpoint",
    "rippling",
    "paylocity",
    "adp",
    "successfactors",
)


def get_provider(ats: str) -> AtsProvider:
    """Return the registered provider or raise a clear configuration error."""
    key = (ats or "").strip().lower()
    try:
        return PROVIDERS[key]
    except KeyError as exc:
        known = ", ".join(sorted(PROVIDERS))
        raise ValueError(f"unknown ATS '{ats}'; known providers: {known}") from exc


def provider_names() -> list[str]:
    return sorted(PROVIDERS)


__all__ = [
    "AtsHttpClient",
    "AtsProvider",
    "CompanyConfig",
    "JobRecord",
    "PROVIDERS",
    "TIER1_ATS",
    "TIER2_ATS",
    "clean_html",
    "get_provider",
    "location_text",
    "looks_remote",
    "parse_datetime",
    "provider_names",
    "salary_text",
    "slugify",
    "utcnow",
]
