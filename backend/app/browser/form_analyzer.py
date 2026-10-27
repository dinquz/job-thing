"""Form analyzer for detecting and classifying form fields (M5).

This module analyzes HTML forms to detect field types, required fields,
sensitive questions, and submit buttons. It supports the safety invariant
of never auto-filling sensitive data without explicit user approval.
"""

from __future__ import annotations

import re
from typing import Optional


class FormAnalyzer:
    """Analyzes HTML forms to detect fields, types, and sensitive content."""

    # Patterns for detecting field types
    TEXT_PATTERNS = [
        r'<input[^>]*type=["\']text["\'][^>]*id=["\']([^"\']+)',
        r'<textarea[^>]*id=["\']([^"\']+)',
    ]

    EMAIL_PATTERN = r'<input[^>]*type=["\']email["\'][^>]*id=["\']([^"\']+)'
    PHONE_PATTERN = r'<input[^>]*type=["\']tel["\'][^>]*id=["\']([^"\']+)'
    URL_PATTERN = r'<input[^>]*type=["\']url["\'][^>]*id=["\']([^"\']+)'

    # Patterns for detecting sensitive fields
    SENSITIVE_KEYWORDS = [
        'work authorization', 'criminal history', 'felony', 'arrested',
        'disability', 'medical', 'age group', 'demographic', 'race',
        'ethnicity', 'gender identity', 'sexual orientation', 'citizenship',
        'visa status', 'green card', 'social security number', 'ssn'
    ]

    # Patterns for detecting submit buttons
    SUBMIT_PATTERNS = [
        r'<button[^>]*type=["\']submit["\'][^>]*>',
        r'<input[^>]*type=["\']submit["\'][^>]*>',
        r'<form[^>]*action=["\'][^"\']*$',  # Forms without explicit submit
    ]

    def __init__(self):
        """Initialize the form analyzer."""
        self._compiled_patterns = {}
        for pattern in self.TEXT_PATTERNS:
            self._compiled_patterns['text'] = re.compile(pattern, re.IGNORECASE)
        self._compiled_patterns['email'] = re.compile(self.EMAIL_PATTERN, re.IGNORECASE)
        self._compiled_patterns['phone'] = re.compile(self.PHONE_PATTERN, re.IGNORECASE)
        self._compiled_patterns['url'] = re.compile(self.URL_PATTERN, re.IGNORECASE)

    def analyze_html(self, html_content: str) -> dict:
        """Analyze HTML content to detect form fields.

        Args:
            html_content: Raw HTML string of the form page

        Returns:
            Dictionary with field analysis results
        """
        result = {
            'fields': {},
            'required_fields': [],
            'unsupported_fields': [],
            'sensitive_questions': [],
            'has_submit_button': False,
            'submit_selector': None,
            'form_complete': False,
        }

        # Find all form elements (including standalone inputs not in forms)
        # First try to find content within <form> tags
        forms = re.findall(r'<form[^>]*>(.*?)</form>', html_content, re.DOTALL | re.IGNORECASE)
        
        if forms:
            for form_html in forms:
                fields = self._extract_fields(form_html)
                
                for field_name, field_info in list(fields.items()):
                    # Check if required
                    is_required = 'required' in field_info.get('attributes', {})
                    if is_required and field_name not in result['required_fields']:
                        result['required_fields'].append(field_name)

                    # Check if sensitive
                    if self._is_sensitive_field(field_name, field_info):
                        if field_name not in result['sensitive_questions']:
                            result['sensitive_questions'].append(field_name)

                    # Track unsupported fields
                    if field_info.get('type') == 'unsupported':
                        if field_name not in result['unsupported_fields']:
                            result['unsupported_fields'].append(field_name)

                    # Store the field in result
                    result['fields'][field_name] = field_info

                # Check for submit button within form
                has_submit, submit_selector = self._detect_submit_button(form_html)
                if has_submit:
                    result['has_submit_button'] = True
                    result['submit_selector'] = submit_selector
        
        else:
            # If no <form> tags found, analyze the entire HTML as potential form content
            fields = self._extract_fields(html_content)
            
            for field_name, field_info in list(fields.items()):
                is_required = 'required' in field_info.get('attributes', {})
                if is_required and field_name not in result['required_fields']:
                    result['required_fields'].append(field_name)

                if self._is_sensitive_field(field_name, field_info):
                    if field_name not in result['sensitive_questions']:
                        result['sensitive_questions'].append(field_name)

                if field_info.get('type') == 'unsupported':
                    if field_name not in result['unsupported_fields']:
                        result['unsupported_fields'].append(field_name)

                # Store the field in result
                result['fields'][field_name] = field_info
            
            # Also check for standalone submit buttons (not inside form tags)
            has_submit, submit_selector = self._detect_submit_button(html_content)
            if has_submit:
                result['has_submit_button'] = True
                result['submit_selector'] = submit_selector
        
        # Always check for standalone submit buttons in the entire HTML (even when forms exist)
        # This handles cases where submit button is outside <form> tags
        has_standalone_submit, standalone_selector = self._detect_submit_button(html_content)
        if has_standalone_submit:
            result['has_submit_button'] = True
            result['submit_selector'] = standalone_selector
        
        return result

    def _extract_fields(self, form_html: str) -> dict[str, dict]:
        """Extract field information from HTML.

        Args:
            form_html: HTML content of a form section (or standalone elements)

        Returns:
            Dictionary mapping field names to their metadata
        """
        fields = {}

        # Find all input elements (including standalone ones not in forms)
        inputs = re.findall(r'<input[^>]*>', form_html, re.IGNORECASE)
        for input_tag in inputs:
            field_name = self._extract_id(input_tag)
            if not field_name:
                continue

            field_type = self._detect_input_type(input_tag)
            attributes = self._extract_attributes(input_tag)

            fields[field_name] = {
                'type': field_type,
                'attributes': attributes,
                'selector': f'#{field_name}',
            }

        # Find textarea elements (including standalone ones not in forms)
        textareas = re.findall(r'<textarea[^>]*id=["\']([^"\']+)', form_html, re.IGNORECASE)
        for field_id in textareas:
            fields[field_id] = {
                'type': 'textarea',
                'attributes': {},
                'selector': f'#{field_id}',
            }

        # Find select elements (dropdowns) - including standalone ones not in forms
        selects = re.findall(r'<select[^>]*id=["\']([^"\']+)', form_html, re.IGNORECASE)
        for field_id in selects:
            fields[field_id] = {
                'type': 'select',
                'attributes': {},
                'selector': f'#{field_id}',
            }

        # Find checkbox elements (not radio) - including standalone ones not in forms
        checkboxes = re.findall(r'<input[^>]*type=["\']checkbox["\'][^>]*id=["\']([^"\']+)', form_html, re.IGNORECASE)
        for field_id in checkboxes:
            fields[field_id] = {
                'type': 'checkbox',
                'attributes': {},
                'selector': f'#{field_id}',
            }

        return fields

    def _extract_id(self, tag: str) -> Optional[str]:
        """Extract id attribute from a tag.

        Args:
            tag: HTML tag string

        Returns:
            Field name (id), or None if not found
        """
        # Try double quotes first
        match = re.search(r'id=["\']([^"\']+)', tag)
        if match:
            return match.group(1)

        # Try single quotes
        match = re.search(r"id=['\"]([^'\"]+)['\"]", tag)
        if match:
            return match.group(1)

        return None

    def _detect_input_type(self, tag: str) -> str:
        """Detect the type of an input element.

        Args:
            tag: HTML input tag string

        Returns:
            Field type as a string (text, email, phone, url, checkbox, etc.)
        """
        # Check for specific types first
        if re.search(r'type=["\']email["\']', tag, re.IGNORECASE):
            return 'email'
        if re.search(r'type=["\']tel["\']', tag, re.IGNORECASE):
            return 'phone'
        if re.search(r'type=["\']url["\']', tag, re.IGNORECASE):
            return 'url'

        # Default to text for non-specific inputs
        return 'text'

    def _extract_attributes(self, tag: str) -> dict:
        """Extract attributes from an HTML tag.

        Args:
            tag: HTML tag string

        Returns:
            Dictionary of attribute names to values
        """
        attrs = {}

        # Match double-quoted attributes
        for match in re.finditer(r'(\w+)=["\']([^"\']+)', tag):
            attrs[match.group(1)] = match.group(2)

        return attrs

    def _is_sensitive_field(self, field_name: str, field_info: dict) -> bool:
        """Check if a field is sensitive and should not be auto-filled.

        Args:
            field_name: Name of the field
            field_info: Field metadata dictionary

        Returns:
            True if the field is sensitive
        """
        # Check for sensitive keywords in field name
        field_lower = field_name.lower()
        for keyword in self.SENSITIVE_KEYWORDS:
            if keyword in field_lower:
                return True

        # Check specific sensitive field types
        sensitive_types = ['work_authorization', 'criminal_history', 
                          'disability_status', 'age_group', 'citizenship']
        if field_name in sensitive_types:
            return True

        return False

    def _detect_submit_button(self, form_html: str) -> tuple[bool, Optional[str]]:
        """Detect submit buttons in HTML.

        Args:
            form_html: HTML content of a form section

        Returns:
            Tuple of (has_submit, selector_or_none)
        """
        # Look for button type="submit"
        match = re.search(r'<button[^>]*type=["\']submit["\'][^>]*>(.*?)</button>', 
                         form_html, re.DOTALL | re.IGNORECASE)
        if match:
            # Try to extract id or class
            btn_id = re.search(r'id=["\']([^"\']+)', match.group(0))
            if btn_id:
                return True, f'#{btn_id.group(1)}'

            btn_class = re.search(r'class=["\']([^"\']+)["\']', match.group(0))
            if btn_class:
                # Extract first class name
                classes = btn_class.group(1).split()
                return True, f'.{classes[0]}'

        # Look for input type="submit"
        match = re.search(r'<input[^>]*type=["\']submit["\'][^>]*id=["\']([^"\']+)', 
                         form_html, re.IGNORECASE)
        if match:
            return True, f'#{match.group(1)}'

        # Look for forms without explicit submit (should be flagged as unsupported)
        if not match and 'action=' in form_html.lower():
            return False, None  # Form has action but no visible submit - flag as unsupported

        return False, None


def analyze_form(html_content: str) -> dict:
    """Convenience function to analyze HTML form content.

    Args:
        html_content: Raw HTML string of the form page

    Returns:
        Dictionary with field analysis results
    """
    analyzer = FormAnalyzer()
    return analyzer.analyze_html(html_content)


def get_field_selector(field_name: str, base_selectors: dict[str, str] = None) -> str:
    """Get a Playwright selector for a field by name.

    Args:
        field_name: Logical field name (e.g., 'first_name')
        base_selectors: Optional mapping of field names to selectors

    Returns:
        CSS/Playwright selector string
    """
    if base_selectors and field_name in base_selectors:
        return base_selectors[field_name]
    
    # Default pattern: use the field name as a CSS id selector
    return f'#{field_name}'


def is_field_sensitive(field_name: str) -> bool:
    """Check if a field is sensitive and should not be auto-filled.

    Args:
        field_name: Logical field name (e.g., 'first_name')

    Returns:
        True if the field is sensitive
    """
    analyzer = FormAnalyzer()
    return analyzer._is_sensitive_field(field_name, {'type': 'text', 'attributes': {}})


def get_supported_fields(html_content: str) -> list[str]:
    """Get a list of supported (non-sensitive) fields from HTML.

    Args:
        html_content: Raw HTML string of the form page

    Returns:
        List of field names that can be auto-filled
    """
    result = analyze_form(html_content)
    
    # Filter out sensitive and unsupported fields
    all_fields = set(result['fields'].keys())
    excluded = set(result['sensitive_questions'] + result['unsupported_fields'])
    
    return list(all_fields - excluded)
