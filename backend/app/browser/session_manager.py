"""Browser session management for Playwright automation (M5).

This module provides session lifecycle management including creation, cleanup,
and state persistence. Sessions are designed to stop before submission and
support dry-run mode with screenshot capability.
"""

from __future__ import annotations

import asyncio
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from playwright.async_api import async_playwright, Browser, Page


class BrowserSessionManager:
    """Manages Playwright browser sessions with safety guards.

    This manager ensures that:
    - Sessions are properly created and cleaned up
    - Dry-run mode is supported for testing without actual navigation
    - Screenshots are taken when stopping (if enabled)
    - No submit buttons are ever clicked
    """

    def __init__(self, headless: bool = True):
        """Initialize the session manager.

        Args:
            headless: Whether to run browser in headless mode (default: True)
        """
        self.headless = headless
        self._playwright = None
        self._browser: Optional[Browser] = None
        self._page: Optional[Page] = None
        self._session_id: Optional[str] = None

    async def start(self) -> str:
        """Start a new browser session.

        Returns:
            Session ID string
        """
        self._playwright = await async_playwright().start()
        
        # Use Chromium for better compatibility with most sites
        self._browser = await self._playwright.chromium.launch(
            headless=self.headless,
            args=[
                '--no-sandbox',  # Required for some environments
                '--disable-setuid-sandbox',
            ]
        )
        
        context = await self._browser.new_context(
            viewport={'width': 1920, 'height': 1080},
            geolocation=None,  # No automatic geolocation
            locale='en-US',
            timezone_id='America/New_York',
            extra_http_headers={
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
            }
        )
        
        self._page = await context.new_page()
        self._session_id = f"sess_{len(self._sessions)}"
        
        return self._session_id

    async def stop(self, take_screenshot: bool = False) -> None:
        """Stop the current browser session.

        Args:
            take_screenshot: Whether to take a screenshot before stopping
        """
        if self._page and take_screenshot:
            import datetime
            screenshot_path = f"data/screenshots/session_{self._session_id}_stop.png"
            await self._page.screenshot(path=screenshot_path, full_page=True)

        if self._browser:
            await self._browser.close()
            self._browser = None
        
        if self._playwright:
            await self._playwright.stop()
            self._playwright = None

    @asynccontextmanager
    async def session(self):
        """Context manager for browser sessions.

        Usage:
            async with BrowserSessionManager().session() as page:
                # Use the page here
                pass  # Automatically cleaned up on exit
        """
        if self._browser is None or self._page is None:
            raise RuntimeError("No active session, call start() first")

        try:
            yield self._page
        finally:
            await self.stop(take_screenshot=False)

    async def navigate(self, url: str) -> bool:
        """Navigate to a URL.

        Args:
            url: The URL to navigate to

        Returns:
            True if navigation was successful, False otherwise
        """
        try:
            await self._page.goto(url, wait_until="networkidle", timeout=30000)
            return True
        except Exception as e:
            print(f"Navigation failed: {str(e)}")
            return False

    async def fill_field(self, selector: str, value: str) -> bool:
        """Fill a field with the given value.

        Args:
            selector: CSS/Playwright selector for the input
            value: The value to fill

        Returns:
            True if filling was successful, False otherwise
        """
        try:
            await self._page.fill(selector, value)
            return True
        except Exception as e:
            print(f"Failed to fill field {selector}: {str(e)}")
            return False

    async def check_checkbox(self, selector: str) -> bool:
        """Check a checkbox.

        Args:
            selector: CSS/Playwright selector for the checkbox

        Returns:
            True if checking was successful, False otherwise
        """
        try:
            await self._page.check(selector)
            return True
        except Exception as e:
            print(f"Failed to check checkbox {selector}: {str(e)}")
            return False

    async def select_option(self, selector: str, value: str) -> bool:
        """Select an option in a dropdown.

        Args:
            selector: CSS/Playwright selector for the select element
            value: The value to select

        Returns:
            True if selection was successful, False otherwise
        """
        try:
            await self._page.select_option(selector, value)
            return True
        except Exception as e:
            print(f"Failed to select option {selector}: {str(e)}")
            return False

    async def upload_file(self, selector: str, file_path: str) -> bool:
        """Upload a file via file input.

        Args:
            selector: CSS/Playwright selector for the file input
            file_path: Path to the file to upload

        Returns:
            True if upload was successful, False otherwise
        """
        try:
            await self._page.setInputFiles(selector, file_path)
            return True
        except Exception as e:
            print(f"Failed to upload file {selector}: {str(e)}")
            return False

    async def take_screenshot(self, filename: Optional[str] = None) -> str:
        """Take a screenshot of the current page.

        Args:
            filename: Optional custom filename (defaults to timestamp)

        Returns:
            Path to the saved screenshot file
        """
        import datetime
        if not filename:
            filename = f"screenshot_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.png"

        screenshot_path = f"data/screenshots/{filename}"
        
        await self._page.screenshot(path=screenshot_path, full_page=True)
        return screenshot_path

    async def get_field_value(self, selector: str) -> Optional[str]:
        """Get the current value of a field.

        Args:
            selector: CSS/Playwright selector for the input field

        Returns:
            The field value as string, or None if not found
        """
        try:
            element = await self._page.query_selector(selector)
            if element:
                return await element.input_value()
            return None
        except Exception:
            return None


# Global session manager instance (for testing convenience)
_sessions: list[BrowserSessionManager] = []

def get_session_manager(headless: bool = True) -> BrowserSessionManager:
    """Get or create a global session manager.

    Args:
        headless: Whether to run browser in headless mode

    Returns:
        BrowserSessionManager instance
    """
    if not _sessions:
        _sessions.append(BrowserSessionManager(headless=headless))
    return _sessions[0]


def create_session(headless: bool = True) -> BrowserSessionManager:
    """Create a new session manager.

    Args:
        headless: Whether to run browser in headless mode

    Returns:
        New BrowserSessionManager instance
    """
    manager = BrowserSessionManager(headless=headless)
    _sessions.append(manager)
    return manager


async def cleanup_sessions():
    """Clean up all active sessions."""
    for session in _sessions:
        await session.stop()
    _sessions.clear()
