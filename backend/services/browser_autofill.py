"""Playwright form filling for the one-click application flow.

This module fills a real application form from the local applicant profile and
then stops.  It never clicks submit, never presses Enter in a form, and never
attempts to solve or bypass a CAPTCHA or login.  If a page is protected, the
result says so and the human finishes it in the visible browser.
"""

from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from sqlalchemy.orm import Session

from backend.config.settings import Settings
from backend.database.models import ApplicationAttempt
from backend.database.session import build_engine, build_session_factory, init_db
from backend.services.form_mapping import (
    FieldDescriptor,
    FillAction,
    build_fill_plan,
    choose_option,
)
from backend.services.profile_service import profile_snapshot

_COLLECT_FIELDS_JS = r"""
() => {
  const nodes = Array.from(document.querySelectorAll('input, textarea, select'));
  const out = [];
  let idx = 0;
  const textOf = (el) => ((el && (el.innerText || el.textContent)) || '').trim();
  const isVisible = (el) => {
    if (el.type === 'hidden') return false;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden') return false;
    if (el.type === 'file') return true;
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  };
  for (const el of nodes) {
    if (!isVisible(el)) continue;
    // Hidden required sentinels used by custom selects are not real controls.
    if (el.getAttribute('aria-hidden') === 'true' || el.getAttribute('tabindex') === '-1') continue;
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute('type') || (tag === 'input' ? 'text' : tag)).toLowerCase();
    if (['hidden', 'submit', 'button', 'reset', 'image', 'password', 'search'].includes(type)) continue;

    let label = '';
    if (el.labels && el.labels.length) label = Array.from(el.labels).map(textOf).join(' ');
    if (!label && el.getAttribute('aria-labelledby')) {
      label = el.getAttribute('aria-labelledby').split(/\s+/)
        .map((id) => textOf(document.getElementById(id))).join(' ');
    }
    if (!label) {
      const wrapping = el.closest('label');
      if (wrapping) label = textOf(wrapping);
    }
    if (!label) {
      const prev = el.previousElementSibling;
      if (prev && ['label', 'span', 'div', 'p', 'strong'].includes(prev.tagName.toLowerCase())) {
        label = textOf(prev);
      }
    }

    const key = 'data-lja-field-' + idx;
    el.setAttribute(key, '1');
    const options = tag === 'select'
      ? Array.from(el.options).map((o) => ({ value: o.value, label: (o.text || '').trim(), selected: o.selected }))
      : (type === 'radio' ? [{ value: el.value || '', label: (label || el.value || '').trim() }] : []);
    out.push({
      key,
      tag,
      type,
      name: el.getAttribute('name') || '',
      id: el.id || '',
      placeholder: el.getAttribute('placeholder') || '',
      label: label.trim(),
      aria_label: el.getAttribute('aria-label') || '',
      autocomplete: el.getAttribute('autocomplete') || '',
      required: !!el.required || el.getAttribute('aria-required') === 'true',
      disabled: !!el.disabled,
      readonly: !!el.readOnly,
      value: el.value || '',
      checked: !!el.checked,
      options,
      multiple: !!el.multiple,
      combobox: el.getAttribute('role') === 'combobox' || el.classList.contains('select__input'),
    });
    idx++;
  }
  return out;
}
"""

_REQUIRED_EMPTY_JS = r"""
() => {
  const nodes = Array.from(document.querySelectorAll('input, textarea, select'));
  const out = [];
  const textOf = (el) => ((el && (el.innerText || el.textContent)) || '').trim();
  const isVisible = (el) => {
    if (el.type === 'hidden') return false;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden') return false;
    if (el.type === 'file') return true;
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  };
  for (const el of nodes) {
    if (!isVisible(el)) continue;
    const type = (el.getAttribute('type') || el.tagName.toLowerCase()).toLowerCase();
    if (['hidden', 'submit', 'button', 'reset', 'image', 'password', 'search'].includes(type)) continue;
    // react-select adds a hidden required sentinel; it stays empty even when
    // an option is chosen.  The visible selection is the real value.
    if (el.getAttribute('aria-hidden') === 'true' || el.getAttribute('tabindex') === '-1') continue;
    const required = !!el.required || el.getAttribute('aria-required') === 'true';
    if (!required) continue;
    if (el.getAttribute('role') === 'combobox' || el.classList.contains('select__input')) {
      const scope = el.closest('.select__value-container') || el.parentElement || el;
      if (scope.classList.contains('select__value-container--has-value') || scope.querySelector('.select__single-value')) continue;
    }
    let filled = false;
    if (type === 'checkbox' || type === 'radio') filled = !!el.checked;
    else if (type === 'file') filled = !!(el.files && el.files.length);
    else filled = !!(el.value || '').trim();
    if (filled) continue;
    let label = '';
    if (el.labels && el.labels.length) label = Array.from(el.labels).map(textOf).join(' ');
    if (!label) label = el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.getAttribute('name') || el.id || '';
    out.push(label.trim() || el.getAttribute('name') || el.id || 'required field');
  }
  return out;
}
"""

# Custom dropdowns (react-select and similar) render their options only while
# the control is open.  Read them at fill time instead of typing into the
# combobox's text box, which would leave the underlying value empty.
_COMBOBOX_OPTIONS_JS = r"""
(prefix) => {
  const visible = Array.from(document.querySelectorAll('[role="option"]')).filter((el) => {
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden') return false;
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  });
  const scoped = prefix
    ? visible.filter((el) => (el.id || '').startsWith(prefix))
    : visible;
  const chosen = scoped.length ? scoped : visible;
  return chosen.map((el) => ({
    value: el.id || (el.innerText || '').trim(),
    label: (el.innerText || '').trim(),
  }));
}
"""

_CAPTCHA_SELECTORS = (
    'iframe[src*="recaptcha" i]',
    'iframe[src*="hcaptcha" i]',
    'iframe[src*="turnstile" i]',
    '[class*="captcha" i]',
    '[id*="captcha" i]',
    '[data-sitekey]',
)

_LOGIN_URL_RE = re.compile(r"(?:/login|/signin|/sign-in|/auth|/sso|/account/login)", re.IGNORECASE)


@dataclass
class DiscoveredField:
    frame: Any
    field: FieldDescriptor


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def collect_fields(page: Any) -> list[DiscoveredField]:
    """Collect visible controls from the page and every accessible frame."""
    discovered: list[DiscoveredField] = []
    for frame in page.frames:
        try:
            raw_fields = frame.evaluate(_COLLECT_FIELDS_JS)
        except Exception:
            continue
        for raw in raw_fields or []:
            try:
                descriptor = FieldDescriptor.from_dict(raw)
            except Exception:
                continue
            if descriptor.key:
                discovered.append(DiscoveredField(frame=frame, field=descriptor))
    return discovered


def detect_blockers(page: Any, discovered: list[DiscoveredField]) -> dict[str, Any]:
    """Report login/CAPTCHA/no-form conditions without trying to bypass them."""
    blockers: dict[str, Any] = {
        "captcha": False,
        "verification_required": False,
        "login_required": bool(_LOGIN_URL_RE.search(page.url or "")),
        "no_form": not discovered,
        "password_field": False,
        "notes": [],
    }

    for selector in _CAPTCHA_SELECTORS:
        try:
            candidates = page.locator(selector)
            for index in range(min(candidates.count(), 20)):
                candidate = candidates.nth(index)
                if not candidate.is_visible():
                    continue
                # Google's offscreen reCAPTCHA badge is present on many forms
                # but is not an interactive challenge to solve.
                in_badge = candidate.evaluate(
                    "el => !!el.closest('.grecaptcha-badge')"
                )
                if in_badge:
                    continue
                blockers["captcha"] = True
                break
            if blockers["captcha"]:
                break
        except Exception:
            continue

    try:
        password_inputs = page.locator('input[type="password"]')
        if password_inputs.count() > 0:
            blockers["password_field"] = True
            blockers["login_required"] = True
    except Exception:
        pass

    try:
        if any("challenges.cloudflare.com" in (frame.url or "") for frame in page.frames):
            blockers["verification_required"] = True
        body_text = (page.locator("body").inner_text(timeout=3000) or "").lower()
        if (
            "performing security verification" in body_text
            or "security service to protect against malicious bots" in body_text
        ):
            blockers["verification_required"] = True
    except Exception:
        pass

    if blockers["captcha"]:
        blockers["notes"].append(
            "A CAPTCHA is present. This app will not bypass it; solve it yourself in the browser."
        )
    if blockers["verification_required"]:
        blockers["notes"].append(
            "The site is running a security check before showing the form. "
            "Complete it in the browser, then review the fields yourself."
        )
    if blockers["login_required"]:
        blockers["notes"].append(
            "Sign-in is required. This app will not enter credentials or bypass authentication."
        )
    if blockers["no_form"]:
        blockers["notes"].append(
            "No application fields were detected. The posting may be a multi-step flow, an iframe, or a page that needs an account."
        )
    return blockers


def _locator(discovered: DiscoveredField) -> Any:
    return discovered.frame.locator(f'[{discovered.field.key}]')


def _apply_combobox(action: FillAction, discovered: DiscoveredField) -> tuple[bool, str]:
    """Open a custom dropdown, choose the matching option, never free-type."""
    option_input = _locator(discovered)
    try:
        option_input.click()
        field_id = discovered.field.id
        prefix = f"react-select-{field_id}-option-" if field_id else ""
        options = discovered.frame.evaluate(_COMBOBOX_OPTIONS_JS, prefix)
        if not options:
            # Some location fields are autocomplete boxes with no fixed list.
            # Typing is enough for those; react-select fields always expose
            # options, so this path cannot silently fake a dropdown choice.
            option_input.fill(action.value)
            if option_input.input_value() == action.value:
                return True, ""
            return False, "dropdown options were not visible"

        descriptor = FieldDescriptor(
            key=discovered.field.key,
            options=tuple(options),
        )
        answer_key = action.sensitive_key or action.profile_key
        option = choose_option(descriptor, action.value, answer_key)
        if option is None:
            option_input.evaluate("el => el.blur()")
            return False, f"no dropdown option matched: {action.value}"

        if option.startswith("react-select-"):
            discovered.frame.locator(f'[id="{option}"]').click()
        else:
            discovered.frame.get_by_role("option", name=option, exact=True).click()
        return True, ""
    except Exception as exc:  # noqa: BLE001 - report one field, keep going
        return False, str(exc)[:240]


def _apply_action(action: FillAction, discovered: DiscoveredField) -> tuple[bool, str]:
    locator = _locator(discovered)
    try:
        if action.kind == "combobox":
            return _apply_combobox(action, discovered)
        if action.kind == "file":
            locator.set_input_files(action.value)
        elif action.kind == "checkbox":
            truth = action.value.strip().lower() in {"yes", "y", "true", "1"}
            if truth:
                locator.check()
            else:
                locator.uncheck()
        elif action.kind == "select":
            if action.option_value is None:
                return False, "no matching option"
            locator.select_option(value=action.option_value)
        elif action.kind == "radio":
            locator.check()
        else:
            locator.fill(action.value)
        return True, ""
    except Exception as exc:  # noqa: BLE001 - report a field, keep going
        return False, str(exc)[:240]


def _missing_required(page: Any) -> list[str]:
    missing: list[str] = []
    seen: set[str] = set()
    for frame in page.frames:
        try:
            labels = frame.evaluate(_REQUIRED_EMPTY_JS)
        except Exception:
            continue
        for label in labels or []:
            clean = re.sub(r"\s+", " ", str(label)).strip()
            if clean and clean not in seen:
                seen.add(clean)
                missing.append(clean[:120])
    return missing


def fill_application_page(
    page: Any,
    profile: dict[str, Any],
    resume_path: Optional[str],
) -> dict[str, Any]:
    """Fill one page from the profile and return a report.

    The caller owns the browser.  No submit action exists here.
    """
    discovered = collect_fields(page)
    blockers = detect_blockers(page, discovered)

    plan = build_fill_plan(
        [item.field for item in discovered],
        profile,
        profile.get("approved_answers") or {},
        resume_path=resume_path,
    )

    by_key = {item.field.key: item for item in discovered}
    filled: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = list(plan.skipped)
    skipped_labels: set[str] = set()

    for action in plan.actions:
        item = by_key.get(action.field_key)
        if item is None:
            skipped.append({"field": action.label, "reason": "field disappeared before filling"})
            continue
        ok, error = _apply_action(action, item)
        if ok:
            filled.append(
                {
                    "field": action.label,
                    "kind": action.kind,
                    "sensitive": action.sensitive,
                }
            )
        else:
            skipped.append({"field": action.label, "reason": error or "fill failed"})
            if item.field.required:
                skipped_labels.add(action.label)

    missing_required = _missing_required(page)
    for label in [*plan.missing_required, *skipped_labels]:
        if label not in missing_required:
            missing_required.append(label)

    return {
        "filled": filled,
        "skipped": skipped,
        "missing_required": missing_required,
        "sensitive_pending": plan.sensitive_pending,
        "sensitive_filled": [item["field"] for item in filled if item.get("sensitive")],
        "blockers": blockers,
        "page_title": _safe_title(page),
        "url": page.url,
        "field_count": len(discovered),
    }


def _safe_title(page: Any) -> str:
    try:
        return (page.title() or "")[:200]
    except Exception:
        return ""


def take_screenshot(page: Any, settings: Settings, attempt_id: int) -> str:
    directory = settings.resolved_data_dir / "screenshots"
    directory.mkdir(parents=True, exist_ok=True)
    filename = f"apply_{attempt_id}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
    path = directory / filename
    page.screenshot(path=str(path), full_page=True)
    return str(path)


def _result_status(result: dict[str, Any]) -> tuple[str, str]:
    blockers = result.get("blockers") or {}
    if blockers.get("captcha"):
        return (
            "manual_review_required",
            "The form was filled as far as possible, but a CAPTCHA is present. Solve it yourself in the browser.",
        )
    if blockers.get("verification_required"):
        return (
            "manual_review_required",
            "The site is showing a security verification page instead of the application. "
            "Finish the check in the browser; nothing was submitted.",
        )
    if blockers.get("login_required"):
        return (
            "manual_review_required",
            "The page needs a sign-in. This app did not enter credentials. Sign in yourself in the browser, then fill the form.",
        )
    if blockers.get("no_form"):
        return (
            "manual_review_required",
            "No application fields were detected. The page may be multi-step or need an account.",
        )
    if result.get("missing_required") or result.get("sensitive_pending"):
        return (
            "needs_input",
            "The form was filled, but some required or sensitive questions still need you.",
        )
    return (
        "awaiting_review",
        "The form was filled. Review it in the browser and click Submit yourself. This app never submits.",
    )


def _update_attempt(
    session_factory: Any,
    attempt_id: int,
    **values: Any,
) -> None:
    with session_factory() as session:
        attempt = session.get(ApplicationAttempt, attempt_id)
        if attempt is None:
            return
        for key, value in values.items():
            setattr(attempt, key, value)
        attempt.updated_at = utcnow()
        session.commit()


def _is_close_requested(session_factory: Any, attempt_id: int) -> bool:
    with session_factory() as session:
        attempt = session.get(ApplicationAttempt, attempt_id)
        return bool(attempt and attempt.close_requested)


def run_application(attempt_id: int, settings: Settings) -> None:
    """Fill the attempt's job page in a visible browser and keep it open.

    This is called by ``scripts/apply_helper.py`` in a detached process.
    """
    settings.ensure_directories()
    engine = build_engine(settings)
    session_factory = build_session_factory(engine)
    init_db(engine, session_factory)

    try:
        with session_factory() as session:
            attempt = session.get(ApplicationAttempt, attempt_id)
            if attempt is None:
                print(f"Attempt {attempt_id} not found; exiting.")
                return
            job_url = attempt.job_url
            snapshot = profile_snapshot(session)

        resume_path = snapshot.get("resume_path")
        if not resume_path or not Path(resume_path).is_file():
            _update_attempt(
                session_factory,
                attempt_id,
                status="failed",
                message="No resume file is attached to the profile.",
                error="Resume file missing",
            )
            return

        _update_attempt(
            session_factory,
            attempt_id,
            status="filling",
            message="Opening the job page in a visible browser…",
        )

        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                headless=False,
                args=["--start-maximized"],
            )
            context = browser.new_context(
                viewport={"width": 1440, "height": 900},
                locale="en-US",
            )
            page = context.new_page()
            page.set_default_timeout(15000)

            disconnected = threading.Event()
            browser.on("disconnected", lambda _: disconnected.set())

            result: dict[str, Any] = {
                "filled": [],
                "skipped": [],
                "missing_required": [],
                "sensitive_pending": [],
                "sensitive_filled": [],
                "blockers": {},
                "page_title": "",
                "url": job_url,
                "field_count": 0,
            }

            try:
                page.goto(job_url, wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(2500)
                result = fill_application_page(page, snapshot, resume_path)
            except Exception as exc:  # noqa: BLE001 - keep the browser open for the human
                result["blockers"] = {
                    "captcha": False,
                    "verification_required": False,
                    "login_required": False,
                    "no_form": True,
                    "password_field": False,
                    "notes": [f"Navigation or form analysis failed: {str(exc)[:300]}"],
                }
                result["skipped"] = [
                    {"field": "page", "reason": str(exc)[:300]},
                ]

            try:
                screenshot = take_screenshot(page, settings, attempt_id)
            except Exception:
                screenshot = None

            status, message = _result_status(result)
            _update_attempt(
                session_factory,
                attempt_id,
                status=status,
                message=message,
                filled_fields=json.dumps(result.get("filled") or [], ensure_ascii=False),
                skipped_fields=json.dumps(result.get("skipped") or [], ensure_ascii=False),
                missing_required=json.dumps(result.get("missing_required") or [], ensure_ascii=False),
                sensitive_pending=json.dumps(result.get("sensitive_pending") or [], ensure_ascii=False),
                sensitive_filled=json.dumps(result.get("sensitive_filled") or [], ensure_ascii=False),
                screenshot_path=screenshot,
                error=None,
            )

            print(
                f"Attempt {attempt_id}: {status}; "
                f"filled={len(result.get('filled') or [])} "
                f"missing={len(result.get('missing_required') or [])} "
                f"sensitive_pending={len(result.get('sensitive_pending') or [])}"
            )

            # Leave the visible browser open for human review.  The helper
            # exits when the human closes it, when the board asks it to close,
            # or when the safety timeout expires.
            deadline = time.monotonic() + max(60, int(settings.apply_review_timeout_seconds))
            while not disconnected.is_set():
                if time.monotonic() > deadline:
                    print("Review timeout reached; closing browser.")
                    break
                if _is_close_requested(session_factory, attempt_id):
                    print("Close requested; closing browser.")
                    break
                time.sleep(1.0)

            try:
                browser.close()
            except Exception:
                pass

        with session_factory() as session:
            attempt = session.get(ApplicationAttempt, attempt_id)
            if attempt is not None and attempt.status in {
                "awaiting_review",
                "needs_input",
                "manual_review_required",
            }:
                attempt.status = "browser_closed"
                attempt.message = (
                    "Review browser closed. Nothing was submitted by this app."
                )
                attempt.updated_at = utcnow()
                session.commit()
    finally:
        engine.dispose()
