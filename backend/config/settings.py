"""Application settings.

All settings use the ``LJA_`` environment prefix and can be supplied via a
local ``.env`` file. The application is local-only by default.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Runtime configuration for the backend."""

    model_config = SettingsConfigDict(
        env_prefix="LJA_",
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "Local Job Agent"
    app_version: str = "0.1.0"
    environment: str = "development"

    # Bind to loopback by default. Do not expose this app publicly.
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)

    data_dir: Path = PROJECT_ROOT / "data"
    database_url: str | None = None

    # Local OpenAI-compatible model server. Never point this at a cloud
    # provider for candidate data.
    llm_base_url: str = "http://127.0.0.1:1234/v1"
    llm_model: str = ""
    llm_timeout_seconds: float = Field(default=60.0, gt=0)

    frontend_origin: str = "http://127.0.0.1:5173"
    log_level: str = "INFO"

    # How long a one-click application may keep the review browser open
    # before the helper closes it.  The human still submits manually.
    apply_review_timeout_seconds: int = Field(default=1800, ge=60, le=86400)

    # Public Greenhouse job boards to watch (comma-separated). These are
    # companies that publish their boards publicly; override freely.
    # All boards verified live against boards-api.greenhouse.io.
    greenhouse_boards: str = (
        "censys,huntress,cloudflare,okta,gitlab,databricks,coinbase,verkada,"
        "anthropic,stripe,airbnb,figma,pinterest,reddit,datadog,elastic,"
        "mongodb,netskope,zscaler,sumologic,recordedfuture,dragos,bishopfox,"
        "tailscale,twilio,vercel,dropbox,robinhood,affirm,brex,instacart,"
        "gusto,duolingo,discord,asana,scaleai,"
        # Additional high-comp employers (verified live 2026-12-04).
        "samsara,toast,rubrik,flexport,qualtrics,block,lyft,intercom,nuro,"
        "chime,upstart,sofi,pagerduty,newrelic,checkr,airtable,cockroachlabs,"
        "betterment,circleci,lattice,liftoff,mixpanel,medium"
    )

    # Title words that mark seniority tracks to exclude from results.
    title_exclude_words: str = (
        "manager,director,head of,vp,vice president,staff,principal,"
        "distinguished,chief,ciso,cto,ceo,coo,cfo,president,supervisor"
    )

    # Job-posting age window in hours. Only postings at least this old
    # (min) and no older than max are kept. Default 0-72: everything
    # from just-posted through 3 days old. The seen-jobs registry (not
    # a minimum age) is what keeps just-published jobs from repeating
    # across runs.
    min_age_hours: float = 0.0
    max_age_hours: float = 72.0

    # Per-employer extended lookback.  NVIDIA posts security roles in bursts
    # and its US-remote engineering roles are routinely 2-3 weeks old, so it
    # gets a 14-day window while every other source stays at 72h.  The
    # dashboard reads the same values through backend.services.search_policy.
    nvidia_max_age_hours: float = 336.0
    extended_lookback_enabled: bool = True

    # Security-title relevance gate.  "shadow" tags rows and counts what
    # would be dropped without changing the export; "enforce" rejects them;
    # "off" disables the check entirely.
    relevance_mode: str = "shadow"

    # Opt-in seniority words.  "Lead" and "Fellow" are legitimate senior-IC
    # security titles, so they are excluded only when explicitly enabled.
    exclude_lead_titles: bool = False
    exclude_fellow_titles: bool = False

    # Workday pagination.  Large tenants (NVIDIA, Intel) publish hundreds of
    # jobs; 20 pages x 20 rows is enough to reach the end of a filtered
    # US-remote result set.
    workday_max_pages: int = 30
    workday_page_size: int = 20
    # Apply Workday's own country=US and location-type=Remote facets when the
    # tenant exposes them.  This is what makes deep pagination worthwhile.
    workday_use_facets: bool = True
    # Cap per-posting detail fetches and wall-clock time so a run stays
    # polite and always finishes: partial work is reported, not lost.
    workday_max_detail_fetches: int = 80
    workday_time_budget_seconds: int = 300
    workday_detail_budget_seconds: int = 300

    # Public Lever postings APIs to watch (company slugs, comma-separated).
    lever_boards: str = "spotify,palantir,anchorage"

    # Public Ashby job-board APIs to watch (company slugs, comma-separated).
    # All boards verified live against api.ashbyhq.com.
    ashby_boards: str = (
        "openai,linear,supabase,notion,vanta,ramp,posthog,"
        "hex,sierra,persona,sardine,column,unit,method,synctera,"
        "decagon,elevenlabs,harvey,runway,"
        # Additional high-comp / AI employers (verified live 2026-12-04).
        "perplexity,cohere,langchain,modal,suno,replit,e2b,warp,character,"
        "resend,railway,mintlify,clerk"
    )

    # Workday career sites, entries as "tenant@host/site" (comma-separated).
    workday_boards: str = (
        "nvidia@nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite,"
        "intel@intel.wd1.myworkdayjobs.com/External,"
        # Additional high-comp employers (verified live 2026-12-04).
        "salesforce@salesforce.wd12.myworkdayjobs.com/External_Career_Site,"
        "adobe@adobe.wd5.myworkdayjobs.com/external_experienced,"
        "workday@workday.wd5.myworkdayjobs.com/Workday,"
        "zoom@zoom.wd5.myworkdayjobs.com/Zoom,"
        "mastercard@mastercard.wd1.myworkdayjobs.com/CorporateCareers,"
        "capitalone@capitalone.wd12.myworkdayjobs.com/Capital_One,"
        "snapchat@snapchat.wd1.myworkdayjobs.com/Snap,"
        "crowdstrike@crowdstrike.wd5.myworkdayjobs.com/CrowdStrikeCareers"
    )

    # ATS ingestion (jobpuller).  Raw responses are cached for six hours by
    # default; --no-cache bypasses the cache for a run.
    ats_cache_dir: Path | None = None
    ats_cache_ttl_hours: float = Field(default=6.0, ge=0)
    ats_out_dir: Path = PROJECT_ROOT / "out"
    ats_companies_path: Path = PROJECT_ROOT / "companies.yaml"
    ats_filters_path: Path = PROJECT_ROOT / "filters.yaml"
    ats_timeout_seconds: float = Field(default=20.0, gt=0)
    ats_max_retries: int = Field(default=3, ge=1, le=10)
    ats_min_interval_seconds: float = Field(default=1.0, ge=0)
    ats_user_agent: str = "jobpuller/0.1 (+https://github.com/dinquz/job-thing)"

    @property
    def resolved_data_dir(self) -> Path:
        """Return the data directory as an absolute path."""
        path = self.data_dir.expanduser()
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        return path.resolve()

    @property
    def resolved_database_url(self) -> str:
        """Return the SQLAlchemy database URL."""
        if self.database_url:
            return self.database_url
        return f"sqlite:///{(self.resolved_data_dir / 'job_app.db').as_posix()}"

    @property
    def sqlite_path(self) -> Path | None:
        """Return the SQLite file path when the database is SQLite."""
        prefix = "sqlite:///"
        url = self.resolved_database_url
        if not url.startswith(prefix):
            return None
        return Path(url[len(prefix) :])

    @property
    def greenhouse_board_list(self) -> list[str]:
        """Parsed list of Greenhouse boards to watch."""
        return [b.strip() for b in self.greenhouse_boards.split(",") if b.strip()]

    @property
    def lever_board_list(self) -> list[str]:
        """Parsed list of Lever company slugs to watch."""
        return [b.strip() for b in self.lever_boards.split(",") if b.strip()]

    @property
    def ashby_board_list(self) -> list[str]:
        """Parsed list of Ashby company slugs to watch."""
        return [b.strip() for b in self.ashby_boards.split(",") if b.strip()]

    @property
    def workday_board_list(self) -> list[str]:
        """Parsed list of Workday ``tenant@host/site`` entries to watch."""
        return [b.strip() for b in self.workday_boards.split(",") if b.strip()]

    @property
    def title_exclude_list(self) -> set[str]:
        """Parsed set of title words marking roles to exclude."""
        return {w.strip().lower() for w in self.title_exclude_words.split(",") if w.strip()}

    @property
    def resolved_ats_cache_dir(self) -> Path:
        """Directory holding raw ATS response caches."""
        path = self.ats_cache_dir or (self.resolved_data_dir / "cache" / "ats")
        path = path.expanduser()
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        return path.resolve()

    @property
    def resolved_ats_out_dir(self) -> Path:
        path = self.ats_out_dir.expanduser()
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        return path.resolve()

    @property
    def resolved_companies_path(self) -> Path:
        path = self.ats_companies_path.expanduser()
        return path if path.is_absolute() else (PROJECT_ROOT / path).resolve()

    @property
    def resolved_filters_path(self) -> Path:
        path = self.ats_filters_path.expanduser()
        return path if path.is_absolute() else (PROJECT_ROOT / path).resolve()

    @property
    def relevance_mode_normalized(self) -> str:
        """One of ``off``/``shadow``/``enforce``; invalid values fall back to shadow."""
        mode = (self.relevance_mode or "shadow").strip().lower()
        return mode if mode in {"off", "shadow", "enforce"} else "shadow"

    @property
    def age_overrides(self) -> dict[str, float]:
        """Per-employer age limits shared with the dashboard."""
        overrides: dict[str, float] = {}
        if self.extended_lookback_enabled:
            overrides["nvidia"] = float(self.nvidia_max_age_hours)
        return overrides

    def max_age_hours_for_source(self, source: str, company: str = "") -> float:
        """Maximum publication age for one posting's source."""
        from backend.services.search_policy import max_age_hours_for

        return max_age_hours_for(source, company, self.age_overrides)

    @property
    def llm_configured(self) -> bool:
        return bool(self.llm_model.strip())

    def ensure_directories(self) -> None:
        """Create local data directories if they do not exist."""
        self.resolved_data_dir.mkdir(parents=True, exist_ok=True)
        (self.resolved_data_dir / "uploads").mkdir(parents=True, exist_ok=True)
        (self.resolved_data_dir / "generated").mkdir(parents=True, exist_ok=True)
        (self.resolved_data_dir / "exports").mkdir(parents=True, exist_ok=True)

    def get_db(self):
        """Dependency for FastAPI database sessions."""
        db = self.get_local_session()
        try:
            yield db
        finally:
            db.close()

    def get_local_session(self):
        """Create a new local database session."""
        from backend.database.session import build_engine, build_session_factory
        engine = build_engine(self)
        factory = build_session_factory(engine)
        return factory()


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
