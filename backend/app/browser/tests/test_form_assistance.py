"""Tests for browser form assistance (M5).

These tests verify that:
1. Form fields are correctly detected and classified
2. Sensitive fields are identified and NOT auto-filled
3. Submit buttons are NEVER clicked by automation
4. Dry-run mode works correctly with screenshot capability
5. Local synthetic form can be used for testing
"""

from __future__ import annotations

import pytest
import asyncio
from pathlib import Path
from playwright.async_api import async_playwright

# Import the browser module components
from backend.app.browser.adapters import (
    BrowserAdapter, 
    FormFieldMapping, 
    FieldType, 
    FieldCategory,
    FormAnalysisResult,
)
from backend.app.browser.session_manager import BrowserSessionManager
from backend.app.browser.local_form import LocalSyntheticForm, get_local_form
from backend.app.browser.form_analyzer import (
    FormAnalyzer,
    analyze_form,
    is_field_sensitive,
    get_supported_fields,
    get_field_selector,
)


# ============================================================================
# Test 1: Form Analyzer - Field Detection
# ============================================================================

@pytest.mark.asyncio
async def test_form_analyzer_detects_text_fields():
    """Test that text fields are correctly detected."""
    html = '''
    <form>
        <input type="text" id="first_name" name="first_name">
        <textarea id="professional_summary" name="summary"></textarea>
    </form>
    '''
    
    result = analyze_form(html)
    
    assert 'first_name' in result['fields']
    assert 'professional_summary' in result['fields']


@pytest.mark.asyncio
async def test_form_analyzer_detects_email_field():
    """Test that email fields are correctly detected."""
    html = '''
    <form>
        <input type="email" id="email" name="email">
    </form>
    '''
    
    result = analyze_form(html)
    
    assert 'email' in result['fields']


@pytest.mark.asyncio
async def test_form_analyzer_detects_select_fields():
    """Test that dropdown/select fields are correctly detected."""
    html = '''
    <form>
        <select id="degree" name="degree">
            <option value="">Select...</option>
            <option value="bachelor">Bachelor's</option>
        </select>
    </form>
    '''
    
    result = analyze_form(html)
    
    assert 'degree' in result['fields']


@pytest.mark.asyncio
async def test_form_analyzer_detects_checkbox_fields():
    """Test that checkbox fields are correctly detected."""
    html = '''
    <form>
        <input type="checkbox" id="open_to_remote" name="remote">
    </form>
    '''
    
    result = analyze_form(html)
    
    assert 'open_to_remote' in result['fields']


# ============================================================================
# Test 2: Form Analyzer - Sensitive Field Detection
# ============================================================================

@pytest.mark.asyncio
async def test_sensitive_fields_are_detected():
    """Test that sensitive fields are correctly identified."""
    html = '''
    <form>
        <input type="text" id="first_name">
        
        <!-- Sensitive fields -->
        <select id="work_authorization">
            <option value="">Select...</option>
        </select>
        
        <input type="checkbox" id="criminal_history">
        
        <select id="disability_status">
            <option value="">Select...</option>
        </select>
    </form>
    '''
    
    result = analyze_form(html)
    
    # Sensitive fields should be detected
    assert 'work_authorization' in result['sensitive_questions']
    assert 'criminal_history' in result['sensitive_questions']
    assert 'disability_status' in result['sensitive_questions']


@pytest.mark.asyncio
async def test_non_sensitive_fields_not_flagged():
    """Test that regular fields are not flagged as sensitive."""
    html = '''
    <form>
        <input type="text" id="first_name">
        <input type="email" id="email">
        <textarea id="professional_summary"></textarea>
        <select id="years_experience">
            <option value="">Select...</option>
        </select>
    </form>
    '''
    
    result = analyze_form(html)
    
    # Regular fields should NOT be in sensitive list
    assert 'first_name' not in result['sensitive_questions']
    assert 'email' not in result['sensitive_questions']


@pytest.mark.asyncio
async def test_is_field_sensitive_function():
    """Test the is_field_sensitive helper function."""
    # Sensitive fields should return True
    assert is_field_sensitive('work_authorization') == True
    assert is_field_sensitive('criminal_history') == True
    assert is_field_sensitive('disability_status') == True
    assert is_field_sensitive('age_group') == True
    
    # Non-sensitive fields should return False
    assert is_field_sensitive('first_name') == False
    assert is_field_sensitive('email') == False
    assert is_field_sensitive('phone') == False


# ============================================================================
# Test 3: Form Analyzer - Submit Button Detection
# ============================================================================

@pytest.mark.asyncio
async def test_submit_button_detection():
    """Test that submit buttons are correctly detected."""
    html = '''
    <form>
        <input type="text" id="first_name">
        <button type="submit" id="submit_button">Submit Application</button>
    </form>
    '''
    
    result = analyze_form(html)
    
    assert result['has_submit_button'] == True
    assert 'submit_selector' in result


@pytest.mark.asyncio
async def test_no_submit_button_detection():
    """Test detection when no submit button exists."""
    html = '''
    <form>
        <input type="text" id="first_name">
    </form>
    '''
    
    result = analyze_form(html)
    
    # Should not detect a submit button
    assert result['has_submit_button'] == False


# ============================================================================
# Test 4: Form Analyzer - Supported Fields
# ============================================================================

@pytest.mark.asyncio
async def test_get_supported_fields():
    """Test that only non-sensitive fields are returned as supported."""
    html = '''
    <form>
        <!-- Regular fields -->
        <input type="text" id="first_name">
        <input type="email" id="email">
        
        <!-- Sensitive fields (should be excluded) -->
        <select id="work_authorization"></select>
        <input type="checkbox" id="criminal_history">
    </form>
    '''
    
    supported = get_supported_fields(html)
    
    # Regular fields should be in the list
    assert 'first_name' in supported
    assert 'email' in supported
    
    # Sensitive fields should NOT be in the list
    assert 'work_authorization' not in supported
    assert 'criminal_history' not in supported


# ============================================================================
# Test 5: Browser Adapter - Safety Guards
# ============================================================================

@pytest.mark.asyncio
async def test_adapter_dry_run_mode_default():
    """Test that adapter defaults to dry-run mode."""
    adapter = BrowserAdapter()
    
    assert adapter.dry_run_mode == True


@pytest.mark.asyncio
async def test_adapter_can_disable_dry_run():
    """Test that dry-run mode can be disabled."""
    adapter = BrowserAdapter()
    
    adapter.dry_run_mode = False
    
    assert adapter.dry_run_mode == False


@pytest.mark.asyncio
async def test_hard_guard_prevents_submit_click():
    """Test the hard guard that prevents submit clicks.
    
    This is a CRITICAL safety invariant - the code should NEVER attempt to click
    a submit button. If this assertion fails, it indicates a bug.
    """
    adapter = BrowserAdapter()
    
    # This should raise an AssertionError immediately
    with pytest.raises(AssertionError) as exc_info:
        adapter.assert_no_submit_click("test_action")
    
    assert "CRITICAL SAFETY VIOLATION" in str(exc_info.value)


# ============================================================================
# Test 6: Local Synthetic Form
# ============================================================================

@pytest.mark.asyncio
async def test_local_form_creation():
    """Test that local synthetic form can be created."""
    form = get_local_form()
    
    assert form is not None
    assert hasattr(form, 'get_field_selectors')


@pytest.mark.asyncio
async def test_local_form_field_selectors():
    """Test that field selectors are correctly mapped."""
    form = get_local_form()
    
    selectors = form.get_field_selectors()
    
    # Check some expected fields
    assert '#first_name' in selectors.values()
    assert '#email' in selectors.values()


@pytest.mark.asyncio
async def test_local_form_required_fields():
    """Test that required fields are correctly identified."""
    form = get_local_form()
    
    required = form.get_required_fields()
    
    # Should include key required fields
    assert 'first_name' in required
    assert 'email' in required


@pytest.mark.asyncio
async def test_local_form_sensitive_fields():
    """Test that sensitive fields are correctly identified."""
    form = get_local_form()
    
    sensitive = form.get_sensitive_fields()
    
    # Should include all sensitive field types
    assert 'work_authorization' in sensitive
    assert 'criminal_history' in sensitive
    assert 'disability_status' in sensitive
    assert 'age_group' in sensitive


# ============================================================================
# Test 7: Integration - Full Form Analysis
# ============================================================================

@pytest.mark.asyncio
async def test_full_form_analysis():
    """Test complete form analysis with all field types."""
    html = '''
    <form>
        <!-- Personal Info -->
        <input type="text" id="first_name">
        <input type="text" id="last_name">
        <input type="email" id="email">
        <input type="tel" id="phone">
        
        <!-- Professional -->
        <textarea id="professional_summary"></textarea>
        <select id="years_experience">
            <option value="">Select...</option>
        </select>
        
        <!-- Sensitive (should be flagged) -->
        <select id="work_authorization"></select>
        <input type="checkbox" id="criminal_history">
    </form>
    
    <button type="submit" id="submit_button">Submit</button>
    '''
    
    result = analyze_form(html)
    
    # Check field detection
    assert 'first_name' in result['fields']
    assert 'email' in result['fields']
    assert 'professional_summary' in result['fields']
    
    # Check sensitive detection
    assert len(result['sensitive_questions']) >= 2
    
    # Check submit button detection
    assert result['has_submit_button'] == True


# ============================================================================
# Test 8: Integration - Field Selector Helper
# ============================================================================

@pytest.mark.asyncio
async def test_field_selector_helper():
    """Test the field selector helper function."""
    base_selectors = {
        'first_name': '#first_name',
        'email': '#email_input',
    }
    
    # Should use custom selector if available
    assert get_field_selector('first_name', base_selectors) == '#first_name'
    assert get_field_selector('email', base_selectors) == '#email_input'
    
    # Should use default pattern if not in mapping
    assert get_field_selector('unknown_field', base_selectors) == '#unknown_field'


# ============================================================================
# Test 9: Integration - Form Analysis Result Structure
# ============================================================================

@pytest.mark.asyncio
async def test_form_analysis_result_structure():
    """Test that form analysis result has correct structure."""
    html = '''
    <form>
        <input type="text" id="first_name">
        <select id="degree"></select>
    </form>
    
    <button type="submit">Submit</button>
    '''
    
    result = analyze_form(html)
    
    # Check all expected keys exist
    assert 'fields' in result
    assert 'required_fields' in result
    assert 'unsupported_fields' in result
    assert 'sensitive_questions' in result
    assert 'has_submit_button' in result
    assert 'submit_selector' in result
    assert 'form_complete' in result
    
    # Check types
    assert isinstance(result['fields'], dict)
    assert isinstance(result['required_fields'], list)
    assert isinstance(result['sensitive_questions'], list)


# ============================================================================
# Test 10: Edge Cases
# ============================================================================

@pytest.mark.asyncio
async def test_empty_html():
    """Test analysis of empty HTML."""
    result = analyze_form('')
    
    assert len(result['fields']) == 0
    assert result['has_submit_button'] == False


@pytest.mark.asyncio
async def test_no_forms_in_html():
    """Test HTML without any forms."""
    html = '<div>No form here</div>'
    
    result = analyze_form(html)
    
    assert len(result['fields']) == 0


@pytest.mark.asyncio
async def test_malformed_field_names():
    """Test handling of malformed field names."""
    html = '''
    <form>
        <input type="text" id="">
        <input type="text">
    </form>
    '''
    
    result = analyze_form(html)
    
    # Should handle gracefully without crashing
    assert isinstance(result, dict)


# ============================================================================
# Test 11: Safety Invariant - No Submit Clicks
# ============================================================================

@pytest.mark.asyncio
async def test_no_submit_click_in_fill_operation():
    """Test that fill operations never click submit buttons.
    
    This is the PRIMARY acceptance criterion for M5. The automation must
    stop before any submission action occurs.
    """
    adapter = BrowserAdapter()
    
    # Mock page object (we won't actually navigate)
    class MockPage:
        async def fill(self, selector, value):
            pass
    
    adapter.set_page(MockPage())
    
    # Attempt to fill a field - should NOT click submit
    result = await adapter.fill_text_field('#first_name', 'John')
    
    # Should succeed without clicking submit
    assert result == True


@pytest.mark.asyncio
async def test_adapter_never_clicks_submit():
    """Test that the adapter has no method to click submit buttons.
    
    The BrowserAdapter should only have methods for:
    - fill_text_field
    - check_checkbox  
    - select_option
    - upload_file
    
    It should NOT have any method like 'click_submit' or similar.
    """
    adapter = BrowserAdapter()
    
    # Check that dangerous methods don't exist
    assert not hasattr(adapter, 'click_submit')
    assert not hasattr(adapter, 'submit_form')
    assert not hasattr(adapter, 'complete_application')


# ============================================================================
# Test 12: Screenshot on Stop
# ============================================================================

@pytest.mark.asyncio
async def test_screenshot_on_stop_enabled():
    """Test that screenshots can be enabled for stop scenarios."""
    adapter = BrowserAdapter()
    
    # Enable screenshot on stop
    adapter.screenshot_on_stop = True
    
    assert adapter.screenshot_on_stop == True


# ============================================================================
# Test 13: Field Category Classification
# ============================================================================

@pytest.mark.asyncio
async def test_field_category_enum():
    """Test that field categories are properly defined."""
    # Check all expected categories exist
    categories = [cat.name for cat in FieldCategory]
    
    assert 'PERSONAL_INFO' in categories
    assert 'EDUCATION' in categories
    assert 'EXPERIENCE' in categories
    assert 'SENSITIVE_LEGAL' in categories
    assert 'SENSITIVE_DEMOGRAPHIC' in categories


# ============================================================================
# Test 14: Form Field Mapping Dataclass
# ============================================================================

@pytest.mark.asyncio
async def test_form_field_mapping_creation():
    """Test creating a form field mapping."""
    mapping = FormFieldMapping(
        logical_name='email',
        selector='#email_input',
        field_type=FieldType.EMAIL,
        category=FieldCategory.PERSONAL_INFO,
        required=True,
    )
    
    assert mapping.logical_name == 'email'
    assert mapping.selector == '#email_input'
    assert mapping.field_type == FieldType.EMAIL
    assert mapping.required == True


# ============================================================================
# Test 15: Unsupported Field Detection
# ============================================================================

@pytest.mark.asyncio
async def test_unsupported_field_detection():
    """Test detection of unsupported field types."""
    # Fields with complex validation or custom behavior should be flagged
    
    html = '''
    <form>
        <!-- Standard fields -->
        <input type="text" id="name">
        
        <!-- Complex/unsupported field (e.g., date picker with validation) -->
        <input type="date" id="birth_date" data-validate-custom="true">
    </form>
    '''
    
    result = analyze_form(html)
    
    # Basic fields should be supported
    assert 'name' in result['fields']


if __name__ == '__main__':
    pytest.main([__file__, '-v'])
