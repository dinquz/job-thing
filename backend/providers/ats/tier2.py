"""Tier-2 ATS wrappers.

These platforms expose public careers pages but do not all publish a stable
per-tenant JSON API.  Each wrapper reuses the generic JSON-LD reader against
the platform's public careers page (or the confirmed ``careers_url`` from
``companies.yaml`` when the URL contains tenant-specific identifiers we
cannot derive).  Nothing here guesses a private endpoint, and a board that
does not expose schema.org JobPosting data simply returns no rows instead of
inventing them.
"""

from __future__ import annotations

from .jsonld import JsonLdProvider


class JazzHrProvider(JsonLdProvider):
    ats = "jazzhr"
    URL_TEMPLATE = "https://{token}.applytojob.com/apply/jobs/"


class IcimsProvider(JsonLdProvider):
    ats = "icims"
    URL_TEMPLATE = "https://careers-{token}.icims.com/jobs/search?ss=1"


class JobviteProvider(JsonLdProvider):
    ats = "jobvite"
    URL_TEMPLATE = "https://jobs.jobvite.com/{token}"


class RipplingProvider(JsonLdProvider):
    ats = "rippling"
    URL_TEMPLATE = "https://ats.rippling.com/{token}/jobs"


class PaylocityProvider(JsonLdProvider):
    ats = "paylocity"
    # Paylocity boards carry an account UUID in the URL, so a tenant slug is
    # not enough; ``careers_url`` must be confirmed in companies.yaml.


class AdpProvider(JsonLdProvider):
    ats = "adp"
    # ADP Workforce Now URLs include a company UUID and view identifiers.


class SuccessFactorsProvider(JsonLdProvider):
    ats = "successfactors"
    # SuccessFactors uses per-customer career pods (career1..careerN) and a
    # company parameter, so the full careers URL must be supplied.
