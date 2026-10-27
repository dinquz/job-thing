"""Browser form assistance module (M5).

This module provides Playwright adapters for filling application forms,
with safety guards against sensitive data and submit button clicks.

Components:
- BrowserAdapter: Core field-filling logic with hard guard against submit clicks
- FormAnalyzer: Detects and classifies form fields, identifies sensitive content
- SessionManager: Manages Playwright session lifecycle
- LocalSyntheticForm: Test fixture for local HTML forms
- FormFiller: Integration interface for filling forms from M4 drafts
"""

from .adapters import (
    BrowserAdapter, 
    FormFieldMapping, 
    FieldType, 
    FieldCategory,
    FormAnalysisResult,
)
from .session_manager import BrowserSessionManager
from .local_form import LocalSyntheticForm, get_local_form
from .form_analyzer import (
    FormAnalyzer,
    analyze_form,
    is_field_sensitive,
    get_supported_fields,
    get_field_selector,
)
from .integration import FormFiller, fill_application_form, fill_local_test_form

__all__ = [
    # Core adapters
    'BrowserAdapter',
    'FormFieldMapping', 
    'FieldType',
    'FieldCategory',
    'FormAnalysisResult',
    
    # Session management
    'BrowserSessionManager',
    
    # Local test form
    'LocalSyntheticForm',
    'get_local_form',
    
    # Form analysis
    'FormAnalyzer',
    'analyze_form',
    'is_field_sensitive',
    'get_supported_fields',
    'get_field_selector',
    
    # Integration interface
    'FormFiller',
    'fill_application_form',
    'fill_local_test_form',
]
