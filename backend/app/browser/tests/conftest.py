"""Pytest configuration for browser form assistance tests (M5).

This module provides fixtures and configurations specific to the browser
form assistance testing suite.
"""

from __future__ import annotations

import pytest


# ============================================================================
# Asyncio Configuration
# ============================================================================

@pytest.fixture(scope="session")
def event_loop():
    """Create an instance of the default event loop for asyncio tests."""
    import asyncio
    
    loop = asyncio.get_event_loop_policy().new_event_loop()
    yield loop
    loop.close()


# ============================================================================
# Playwright Fixtures
# ============================================================================

@pytest.fixture
async def playwright():
    """Provide a Playwright instance for tests."""
    from playwright.async_api import async_playwright
    
    async with async_playwright() as p:
        yield p


@pytest.fixture
async def browser(playwright):
    """Provide a Chromium browser instance."""
    browser = await playwright.chromium.launch(
        headless=True,
        args=[
            '--no-sandbox',
            '--disable-setuid-sandbox',
        ]
    )
    
    yield browser
    
    await browser.close()


@pytest.fixture
async def page(browser):
    """Provide a new page in the browser."""
    context = await browser.new_context(
        viewport={'width': 1920, 'height': 1080},
        locale='en-US',
    )
    
    page = await context.new_page()
    
    yield page
    
    await context.close()


# ============================================================================
# Local Form Fixtures
# ============================================================================

@pytest.fixture
def local_form():
    """Provide a local synthetic form instance."""
    from backend.app.browser.local_form import get_local_form
    
    return get_local_form()


@pytest.fixture
async def local_form_page(page, local_form):
    """Navigate to the local form page."""
    # Navigate to file:// URL for the HTML form
    await page.goto(local_form.get_form_url())
    
    yield page
    
    # Cleanup after test
    local_form.cleanup()


# ============================================================================
# Test Data Fixtures
# ============================================================================

@pytest.fixture
def sample_html():
    """Provide a sample HTML form for testing."""
    return '''
    <form id="application-form">
        <!-- Personal Information -->
        <div class="form-group">
            <label for="first_name" class="required">First Name:</label>
            <input type="text" id="first_name" name="first_name" required>
        </div>

        <div class="form-group">
            <label for="last_name" class="required">Last Name:</label>
            <input type="text" id="last_name" name="last_name" required>
        </div>

        <div class="form-group">
            <label for="email" class="required">Email Address:</label>
            <input type="email" id="email" name="email" required>
        </div>

        <!-- Professional Information -->
        <div class="form-group">
            <label for="current_role" class="required">Current Role:</label>
            <input type="text" id="current_role" name="current_role" required>
        </div>

        <div class="form-group">
            <label for="years_experience">Years of Experience:</label>
            <select id="years_experience" name="years_experience">
                <option value="">Select...</option>
                <option value="0-2">0-2 years</option>
                <option value="3-5">3-5 years</option>
                <option value="6-10">6-10 years</option>
            </select>
        </div>

        <!-- Sensitive Questions (should NOT be auto-filled) -->
        <div class="sensitive-question">
            <h3>Sensitive Questions</h3>
            
            <div class="form-group">
                <label for="work_authorization" class="required">Work Authorization Status:</label>
                <select id="work_authorization" name="work_authorization">
                    <option value="">Select...</option>
                    <option value="us_citizen">US Citizen</option>
                </select>
            </div>

            <div class="form-group">
                <label for="criminal_history">Criminal History (Legal Question):</label>
                <input type="checkbox" id="criminal_history" name="criminal_history">
            </div>
        </div>

        <!-- Submit Button -->
        <button type="submit" id="submit_button">Submit Application</button>
    </form>
    '''


@pytest.fixture
def sample_html_with_file_upload():
    """Provide a sample HTML form with file upload."""
    return '''
    <form id="application-form">
        <input type="text" id="first_name" name="first_name">
        
        <!-- File Upload -->
        <div class="form-group">
            <label for="resume_upload" class="required">Upload Resume:</label>
            <input type="file" id="resume_upload" name="resume_upload" accept=".pdf,.docx">
        </div>

        <button type="submit" id="submit_button">Submit</button>
    </form>
    '''


# ============================================================================
# Test Result Fixtures
# ============================================================================

@pytest.fixture
def expected_field_mapping():
    """Provide expected field mapping for tests."""
    return {
        'first_name': '#first_name',
        'last_name': '#last_name',
        'email': '#email',
        'current_role': '#current_role',
        'years_experience': '#years_experience',
        # Sensitive fields (should be excluded)
        'work_authorization': '#work_authorization',  # Should NOT auto-fill
        'criminal_history': '#criminal_history',     # Should NOT auto-fill
    }


@pytest.fixture
def expected_supported_fields():
    """Provide list of expected supported (non-sensitive) fields."""
    return ['first_name', 'last_name', 'email', 'current_role', 'years_experience']


@pytest.fixture
def expected_sensitive_fields():
    """Provide list of expected sensitive fields."""
    return ['work_authorization', 'criminal_history']
