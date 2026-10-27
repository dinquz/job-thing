"""Integration module for filling application forms (M5).

This module provides the main interface for filling application forms using
the BrowserAdapter, integrating with approved M4 drafts and safety guards.
"""

from __future__ import annotations

import asyncio
from typing import Optional
from pathlib import Path

# Import browser components
from .adapters import (
    BrowserAdapter, 
    FormFieldMapping, 
    FieldType, 
    FieldCategory,
)
from .session_manager import BrowserSessionManager
from .local_form import get_local_form


class FormFiller:
    """Main interface for filling application forms with safety guards."""

    def __init__(self):
        """Initialize the form filler."""
        self._manager = None
        self._adapter = None
        self._dry_run_mode = True  # Default to dry-run mode

    async def initialize(self, headless: bool = False) -> None:
        """Initialize browser session.

        Args:
            headless: Whether to run browser in headless mode (default: False for debugging)
        """
        self._manager = BrowserSessionManager()
        await self._manager.start(headless=headless)
        self._adapter = BrowserAdapter(page=self._manager.page)

    async def close(self) -> None:
        """Close browser session."""
        if self._manager:
            await self._manager.stop()

    @property
    def dry_run_mode(self) -> bool:
        """Check if in dry-run mode (default)."""
        return self._dry_run_mode

    @dry_run_mode.setter
    def dry_run_mode(self, value: bool) -> None:
        """Enable/disable dry-run mode.

        Args:
            value: True for dry-run (no actual filling), False for real filling
        """
        self._dry_run_mode = value
        if self._adapter:
            self._adapter.dry_run_mode = value

    async def fill_from_draft(
        self, 
        draft_data: dict[str, str],
        target_url: Optional[str] = None,
    ) -> bool:
        """Fill a form from M4 draft data.

        This is the main entry point for filling forms. It will:
        1. Analyze the form structure (if URL provided)
        2. Fill only non-sensitive fields
        3. NEVER click submit button (hard guard enforced)
        4. Take screenshot if in dry-run mode

        Args:
            draft_data: Dictionary of field_name -> value from M4 drafts
            target_url: Optional URL to navigate to before filling

        Returns:
            True if filling completed successfully, False otherwise
        """
        try:
            # Navigate to form if URL provided
            if target_url and self._adapter:
                await self._adapter.goto(target_url)

            # Fill each field from draft data
            for field_name, value in draft_data.items():
                # Skip sensitive fields (safety check)
                if self._is_sensitive_field(field_name):
                    continue

                # Get the selector for this field
                selector = self._get_field_selector(field_name)

                # Fill the field using adapter
                result = await self._adapter.fill_text_field(selector, value)

                if not result:
                    print(f"Warning: Could not fill field {field_name}")
                    return False

            # CRITICAL SAFETY CHECK - Never click submit
            self._adapter.assert_no_submit_click("form_fill")

            # Take screenshot in dry-run mode
            if self._dry_run_mode and self._adapter:
                await self._adapter.take_screenshot()

            return True

        except Exception as e:
            print(f"Error filling form from draft: {e}")
            return False

    async def fill_local_form(
        self, 
        field_values: dict[str, str],
    ) -> bool:
        """Fill the local synthetic test form.

        Args:
            field_values: Dictionary of field_name -> value to fill

        Returns:
            True if filling completed successfully
        """
        try:
            # Get the local form instance
            local_form = get_local_form()

            # Navigate to the form page
            await self._adapter.goto(local_form.get_form_url())

            # Fill each field
            for field_name, value in field_values.items():
                # Skip sensitive fields
                if self._is_sensitive_field(field_name):
                    continue

                selector = local_form.get_field_selector(field_name)
                result = await self._adapter.fill_text_field(selector, value)

                if not result:
                    print(f"Warning: Could not fill field {field_name}")
                    return False

            # CRITICAL SAFETY CHECK - Never click submit
            self._adapter.assert_no_submit_click("local_form_fill")

            # Take screenshot in dry-run mode
            if self._dry_run_mode and self._adapter:
                await self._adapter.take_screenshot()

            return True

        except Exception as e:
            print(f"Error filling local form: {e}")
            return False

    def _is_sensitive_field(self, field_name: str) -> bool:
        """Check if a field is sensitive and should not be auto-filled.

        Args:
            field_name: Name of the field to check

        Returns:
            True if the field is sensitive
        """
        # List of known sensitive fields that should never be auto-filled
        sensitive_fields = [
            'work_authorization',
            'criminal_history', 
            'felony_conviction',
            'arrested',
            'disability_status',
            'medical_condition',
            'age_group',
            'demographic_info',
            'race_ethnicity',
            'gender_identity',
            'sexual_orientation',
            'citizenship_status',
            'visa_status',
            'green_card_holder',
            'social_security_number',
            'ssn',
        ]

        return field_name in sensitive_fields

    def _get_field_selector(self, field_name: str) -> str:
        """Get the Playwright selector for a field by name.

        Args:
            field_name: Logical field name (e.g., 'first_name')

        Returns:
            CSS/Playwright selector string
        """
        # Default pattern: use field name as CSS id selector
        return f'#{field_name}'


async def fill_application_form(
    draft_data: dict[str, str],
    target_url: Optional[str] = None,
    headless: bool = False,
) -> bool:
    """Convenience function to fill an application form from M4 drafts.

    This is the main entry point for filling forms with all safety guards
    and dry-run mode enabled by default.

    Args:
        draft_data: Dictionary of field_name -> value from M4 drafts
        target_url: Optional URL to navigate to before filling
        headless: Whether to run browser in headless mode (default: False)

    Returns:
        True if filling completed successfully, False otherwise
    """
    filler = FormFiller()
    
    try:
        await filler.initialize(headless=headless)
        
        # Fill the form
        success = await filler.fill_from_draft(draft_data, target_url)
        
        return success
        
    finally:
        await filler.close()


async def fill_local_test_form(
    field_values: dict[str, str],
    headless: bool = False,
) -> bool:
    """Convenience function to fill the local synthetic test form.

    Args:
        field_values: Dictionary of field_name -> value to fill
        headless: Whether to run browser in headless mode (default: False)

    Returns:
        True if filling completed successfully
    """
    filler = FormFiller()
    
    try:
        await filler.initialize(headless=headless)
        
        # Fill the local form
        success = await filler.fill_local_form(field_values)
        
        return success
        
    finally:
        await filler.close()


# ============================================================================
# Example usage with M4 draft data structure
# ============================================================================

if __name__ == '__main__':
    import asyncio
    
    # Example M4 draft data structure (from approved application preparation)
    m4_draft_data = {
        'first_name': 'John',
        'last_name': 'Doe',
        'email': 'john.doe@example.com',
        'phone': '+1-555-123-4567',
        'current_role': 'Senior Software Engineer',
        'years_experience': '6-10',
        'professional_summary': 'Experienced software engineer with expertise in...',
        
        # These would be skipped (sensitive fields)
        # 'work_authorization': 'US Citizen',  # NOT filled automatically
        # 'criminal_history': False,           # NOT filled automatically
    }

    async def example():
        print("Starting form fill from M4 draft...")
        
        success = await fill_application_form(
            draft_data=m4_draft_data,
            target_url='http://localhost:8000/forms/application',  # Example URL
            headless=False,  # Set to True for production use
        )
        
        if success:
            print("Form filled successfully (stopped before submit)")
        else:
            print("Failed to fill form")

    asyncio.run(example())
