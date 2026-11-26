"""Shared polite HTTP client for ATS providers.

It follows the existing ``job_sources`` client's rules: honest User-Agent,
per-host pacing, bounded retries, and ``Retry-After`` support.  ATS-specific
additions are a 20-second timeout, a 1 request/second/host floor, and a 6-hour
raw-response cache that ``--no-cache`` can bypass.
"""

from __future__ import annotations

import hashlib
import json
import random
import threading
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

USER_AGENT = "jobpuller/0.1 (+https://github.com/dinquz/job-thing)"
DEFAULT_TIMEOUT_SECONDS = 20.0
DEFAULT_RETRIES = 3
DEFAULT_MIN_INTERVAL_SECONDS = 1.0
DEFAULT_CACHE_TTL_SECONDS = 6 * 60 * 60


class AtsHttpClient:
    def __init__(
        self,
        cache_dir: Path | None = None,
        use_cache: bool = True,
        cache_ttl_seconds: float = DEFAULT_CACHE_TTL_SECONDS,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        max_retries: int = DEFAULT_RETRIES,
        min_interval_seconds: float = DEFAULT_MIN_INTERVAL_SECONDS,
        user_agent: str = USER_AGENT,
    ) -> None:
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.use_cache = bool(use_cache and self.cache_dir)
        self.cache_ttl_seconds = float(cache_ttl_seconds)
        self.timeout = float(timeout)
        self.max_retries = max(1, int(max_retries))
        self.min_interval_seconds = max(0.0, float(min_interval_seconds))
        self.user_agent = user_agent
        self._last_request_at: dict[str, float] = {}
        self._robots: dict[str, Any] = {}
        self._lock = threading.Lock()
        self.last_cache_hit = False
        self.last_stale_cache = False
        self.warnings: list[str] = []
        if self.cache_dir:
            self.cache_dir.mkdir(parents=True, exist_ok=True)

    # -- public API ------------------------------------------------------
    def get_json(self, url: str, headers: dict[str, str] | None = None) -> Any:
        return json.loads(self.get_text(url, headers=headers))

    def get_text(self, url: str, headers: dict[str, str] | None = None) -> str:
        return self._request("GET", url, None, headers)

    def post_json(
        self,
        url: str,
        body: dict[str, Any],
        headers: dict[str, str] | None = None,
    ) -> Any:
        return json.loads(self._request("POST", url, body, headers))

    def post_text(
        self,
        url: str,
        body: dict[str, Any],
        headers: dict[str, str] | None = None,
    ) -> str:
        return self._request("POST", url, body, headers)

    def clear_cache(self) -> int:
        if not self.cache_dir or not self.cache_dir.exists():
            return 0
        removed = 0
        for path in self.cache_dir.glob("*.cache"):
            path.unlink(missing_ok=True)
            removed += 1
        return removed

    def robots_allowed(self, url: str) -> bool:
        """Return ``False`` only when a parsed robots.txt disallows ``url``.

        A missing or unreadable robots.txt is treated as permissive, matching
        the discovery engine's behaviour.  Results are cached per host.
        """
        from urllib.robotparser import RobotFileParser

        parts = urlsplit(url)
        root = f"{parts.scheme}://{parts.netloc}"
        if root not in self._robots:
            parser = None
            try:
                text = self.get_text(f"{root}/robots.txt")
                parser = RobotFileParser()
                parser.parse(text.splitlines())
            except Exception:
                parser = None
            self._robots[root] = parser
        parser = self._robots[root]
        if parser is None:
            return True
        try:
            return parser.can_fetch("jobpuller", url)
        except Exception:
            return True

    # -- internals -------------------------------------------------------
    def _cache_key(self, method: str, url: str, body: dict[str, Any] | None) -> str:
        payload = json.dumps(
            {"method": method, "url": url, "body": body}, sort_keys=True, ensure_ascii=False
        )
        return hashlib.sha1(payload.encode("utf-8")).hexdigest()

    def _cache_path(self, key: str) -> Path | None:
        return (self.cache_dir / f"{key}.cache") if self.cache_dir else None

    def _read_cache(self, path: Path | None) -> tuple[str | None, bool]:
        """Return ``(body, is_fresh)``; ``(None, False)`` when absent/corrupt."""
        if not path or not path.exists():
            return None, False
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            body = payload.get("body")
            fetched = datetime.fromisoformat(payload["fetched_at"])
        except (OSError, ValueError, KeyError, TypeError):
            return None, False
        if not isinstance(body, str):
            return None, False
        age = (datetime.now(timezone.utc) - fetched).total_seconds()
        return body, age <= self.cache_ttl_seconds

    def _write_cache(self, path: Path | None, method: str, url: str, body: str) -> None:
        if not path or not self.use_cache:
            return
        payload = {
            "method": method,
            "url": url,
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "body": body,
        }
        try:
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        except OSError as exc:
            self.warnings.append(f"cache write failed for {url}: {exc}")

    def _pace(self, url: str) -> None:
        host = urlsplit(url).netloc.lower() or "default"
        with self._lock:
            last = self._last_request_at.get(host, 0.0)
            elapsed = time.monotonic() - last
            wait = self.min_interval_seconds - elapsed
            if wait <= 0:
                self._last_request_at[host] = time.monotonic()
                return
            self._last_request_at[host] = time.monotonic() + wait
        time.sleep(wait + random.uniform(0, 0.15))

    @staticmethod
    def _retry_after_seconds(value: str | None) -> float | None:
        if not value:
            return None
        value = value.strip()
        if value.isdigit():
            return float(value)
        try:
            when = parsedate_to_datetime(value)
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            return None

    def _request(
        self,
        method: str,
        url: str,
        body: dict[str, Any] | None,
        headers: dict[str, str] | None,
    ) -> str:
        key = self._cache_key(method, url, body)
        cache_path = self._cache_path(key)
        cached, fresh = self._read_cache(cache_path)
        if fresh and cached is not None:
            self.last_cache_hit = True
            return cached
        self.last_cache_hit = False

        data = None
        request_headers = {"User-Agent": self.user_agent, "Accept": "*/*"}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            request_headers["Content-Type"] = "application/json"
        if headers:
            request_headers.update(headers)
        request = Request(url, data=data, headers=request_headers, method=method)

        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            self._pace(url)
            try:
                with urlopen(request, timeout=self.timeout) as response:  # noqa: S310
                    raw = response.read().decode("utf-8", errors="replace")
                self._write_cache(cache_path, method, url, raw)
                return raw
            except HTTPError as exc:
                last_error = exc
                if exc.code != 429 and exc.code < 500:
                    raise
                if attempt >= self.max_retries:
                    break
                retry_after = self._retry_after_seconds(exc.headers.get("Retry-After") if exc.headers else None)
                delay = retry_after if retry_after is not None else min(2 ** attempt, 8)
                if exc.code == 429:
                    delay = max(delay, 2.0 * (attempt + 1))
                time.sleep(min(delay, 60.0))
            except (URLError, TimeoutError, OSError) as exc:
                last_error = exc
                if attempt >= self.max_retries:
                    break
                time.sleep(min(2 ** attempt, 8))

        # A stale cached response is better than a crashed run, but it is
        # explicitly reported so the caller does not mistake it for fresh data.
        if cached is not None:
            self.last_stale_cache = True
            self.warnings.append(
                f"using stale cache for {url} after {type(last_error).__name__ if last_error else 'failure'}"
            )
            return cached
        raise last_error if last_error else RuntimeError(f"request failed: {url}")
