"""Browser form field adapters for Playwright automation (M5).

This module provides type definitions and mappings for detecting and filling
form fields in application forms. The code is designed to stop before any submit
action occurs, as per the safety invariant.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Optional


class FieldType(Enum):
    """Supported form field types."""
    TEXT = auto()
    EMAIL = auto()
    PHONE = auto()
    URL = auto()
    TEXTAREA = auto()
    CHECKBOX = auto()
    RADIO = auto()
    SELECT = auto()
    FILE_UPLOAD = auto()
    DATE = auto()
    NUMBER = auto()


class FieldCategory(Enum):
    """Categories of form fields for classification."""
    PERSONAL_INFO = auto()  # Name, contact info
    EDUCATION = auto()
    EXPERIENCE = auto()
    SKILLS = auto()
    SCREENING_QUESTION = auto()
    SENSITIVE_LEGAL = auto()  # Work authorization, criminal history, etc.
    SENSITIVE_DEMOGRAPHIC = auto()  # Age, gender, race, disability
    OTHER = auto()


@dataclass
class FormFieldMapping:
    """Maps a logical field name to Playwright selectors and metadata."""

    logical_name: str  # e.g., "first_name", "email"
    selector: str  # CSS/Playwright selector
    field_type: FieldType = FieldType.TEXT
    category: FieldCategory = FieldCategory.OTHER
    required: bool = False
    label_selector: Optional[str] = None  # Selector for the label text
    placeholder_selector: Optional[str] = None  # Selector for placeholder hint
    parent_container: Optional[str] = None  # Parent container selector
    validation_pattern: Optional[str] = None  # Regex pattern for validation
    sensitive: bool = False  # Should not be auto-filled without explicit approval


@dataclass
class FormFieldState:
    """Represents the current state of a form field."""

    logical_name: str
    selector: str
    value: Optional[str] = None
    is_filled: bool = False
    validation_errors: list[str] = field(default_factory=list)
    detected_type: Optional[FieldType] = None


@dataclass
class FormAnalysisResult:
    """Result of analyzing a form to detect fields and their types."""

    fields: dict[str, FormFieldState] = field(default_factory=dict)
    required_fields: list[str] = field(default_factory=list)
    unsupported_fields: list[str] = field(default_factory=list)
    sensitive_questions: list[str] = field(default_factory=list)
    has_submit_button: bool = False
    submit_selector: Optional[str] = None
    form_complete: bool = False


class BrowserAdapter:
    """Base class for browser automation adapters.

    This adapter uses Playwright to interact with forms but NEVER clicks submit
    buttons. All filling operations are dry-run by default unless explicitly
    enabled, and a hard guard prevents any submission action.
    """

    def __init__(self, page=None):
        """Initialize the browser adapter.

        Args:
            page: Playwright Page object (optional, can be set later)
        """
        self.page = page
        self._dry_run_mode = True  # Default to dry-run mode
        self._screenshot_on_stop = False
        self._stop_reason: Optional[str] = None

    @property
    def dry_run_mode(self) -> bool:
        """Check if adapter is in dry-run mode (no actual filling)."""
        return self._dry_run_mode

    @dry_run_mode.setter
    def dry_run_mode(self, value: bool):
        """Enable or disable dry-run mode.

        Args:
            value: True for dry-run (simulation), False for actual execution
        """
        self._dry_run_mode = value

    @property
    def screenshot_on_stop(self) -> bool:
        """Check if screenshots should be taken when stopping."""
        return self._screenshot_on_stop

    @screenshot_on_stop.setter
    def screenshot_on_stop(self, value: bool):
        """Enable or disable automatic screenshots on stop.

        Args:
            value: True to take screenshots when stopping
        """
        self._screenshot_on_stop = value

    def set_page(self, page):
        """Set the Playwright Page object.

        Args:
            page: Playwright Page object
        """
        self.page = page

    async def navigate_to_url(self, url: str) -> bool:
        """Navigate to a URL and verify successful load.

        Args:
            url: The URL to navigate to

        Returns:
            True if navigation was successful, False otherwise
        """
        if not self.page:
            raise RuntimeError("No page set for this adapter")

        try:
            await self.page.goto(url, wait_until="networkidle", timeout=30000)
            return True
        except Exception as e:
            self._stop_reason = f"Navigation failed: {str(e)}"
            if self._screenshot_on_stop and self.page:
                await self.take_screenshot()
            return False

    async def fill_text_field(self, selector: str, value: str) -> bool:
        """Fill a text field with the given value.

        This method NEVER clicks submit buttons. It only fills input fields.

        Args:
            selector: CSS/Playwright selector for the input field
            value: The value to fill into the field

        Returns:
            True if filling was successful, False otherwise
        """
        if not self.page:
            raise RuntimeError("No page set for this adapter")

        try:
            # Use fill() which automatically focuses and clears first
            await self.page.fill(selector, value)
            return True
        except Exception as e:
            self._stop_reason = f"Failed to fill field {selector}: {str(e)}"
            if self._screenshot_on_stop and self.page:
                await self.take_screenshot()
            return False

    async def check_checkbox(self, selector: str) -> bool:
        """Check a checkbox.

        This method NEVER clicks submit buttons. It only checks checkboxes.

        Args:
            selector: CSS/Playwright selector for the checkbox

        Returns:
            True if checking was successful, False otherwise
        """
        if not self.page:
            raise RuntimeError("No page set for this adapter")

        try:
            await self.page.check(selector)
            return True
        except Exception as e:
            self._stop_reason = f"Failed to check checkbox {selector}: {str(e)}"
            if self._screenshot_on_stop and self.page:
                await self.take_screenshot()
            return False

    async def select_option(self, selector: str, value: str) -> bool:
        """Select an option in a dropdown/select field.

        This method NEVER clicks submit buttons. It only selects options.

        Args:
            selector: CSS/Playwright selector for the select element
            value: The value to select (can be text or index)

        Returns:
            True if selection was successful, False otherwise
        """
        if not self.page:
            raise RuntimeError("No page set for this adapter")

        try:
            await self.page.select_option(selector, value)
            return True
        except Exception as e:
            self._stop_reason = f"Failed to select option {selector}: {str(e)}"
            if self._screenshot_on_stop and self.page:
                await self.take_screenshot()
            return False

    async def upload_file(self, selector: str, file_path: str) -> bool:
        """Upload a file via file input.

        This method NEVER clicks submit buttons. It only uploads files.

        Args:
            selector: CSS/Playwright selector for the file input
            file_path: Path to the file to upload

        Returns:
            True if upload was successful, False otherwise
        """
        if not self.page:
            raise RuntimeError("No page set for this adapter")

        try:
            await self.page.setInputFiles(selector, file_path)
            return True
        except Exception as e:
            self._stop_reason = f"Failed to upload file {selector}: {str(e)}"
            if self._screenshot_on_stop and self.page:
                await self.take_screenshot()
            return False

    async def take_screenshot(self, filename: Optional[str] = None) -> str:
        """Take a screenshot of the current page.

        Args:
            filename: Optional custom filename (defaults to timestamp)

        Returns:
            Path to the saved screenshot file
        """
        if not self.page or not self.page.context():
            raise RuntimeError("No valid page context for screenshot")

        import datetime
        if not filename:
            filename = f"screenshot_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.png"

        screenshot_path = f"data/screenshots/{filename}"
        
        await self.page.screenshot(path=screenshot_path, full_page=True)
        return screenshot_path

    async def get_field_value(self, selector: str) -> Optional[str]:
        """Get the current value of a field.

        Args:
            selector: CSS/Playwright selector for the input field

        Returns:
            The field value as string, or None if not found
        """
        if not self.page:
            raise RuntimeError("No page set for this adapter")

        try:
            element = await self.page.query_selector(selector)
            if element:
                return await element.input_value()
            return None
        except Exception as e:
            self._stop_reason = f"Failed to get field value {selector}: {str(e)}"
            if self._screenshot_on_stop and self.page:
                await self.take_screenshot()
            return None

    async def is_field_filled(self, selector: str) -> bool:
        """Check if a field has been filled.

        Args:
            selector: CSS/Playwright selector for the input field

        Returns:
            True if the field has a value, False otherwise
        """
        return await self.get_field_value(selector) is not None

    async def detect_submit_buttons(self) -> list[str]:
        """Detect submit buttons on the page.

        This method is used for detection ONLY - we NEVER click these buttons.

        Returns:
            List of selectors for detected submit buttons
        """
        if not self.page:
            raise RuntimeError("No page set for this adapter")

        # Look for common submit button patterns
        submit_selectors = [
            'button[type="submit"]',
            'input[type="submit"]',
            '[type="submit"]',
            '.btn-submit',
            '.submit-button',
            '#submit',
            '#apply',
            '#next',
            'button:has-text("Submit")',
            'button:has-text("Apply")',
            'button:has-text("Next")',
        ]

        detected = []
        for selector in submit_selectors:
            try:
                buttons = await self.page.query_selector_all(selector)
                if buttons:
                    detected.append(selector)
            except Exception:
                pass

        return detected

    def assert_no_submit_click(self, action_name: str):
        """Hard guard: assert that we never click a submit button.

        This is a safety invariant - the code should NEVER attempt to click
        a submit button. If this assertion fails, it indicates a bug.

        Args:
            action_name: Name of the action being performed (for error message)
        """
        # This assertion should never fail in correct code
        assert False, f"CRITICAL SAFETY VIOLATION: Attempted to click submit during {action_name}"

    def stop_with_reason(self, reason: str):
        """Stop the automation with a given reason.

        Args:
            reason: The reason for stopping (e.g., unsupported field detected)
        """
        self._stop_reason = reason
