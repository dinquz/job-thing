"""Local synthetic test form for M5 testing (M5).

This module provides a local HTML form that can be used to test the Playwright
adapters without needing a real application website. The form includes various
field types and scenarios for comprehensive testing.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path


class LocalSyntheticForm:
    """A local synthetic HTML form for testing browser automation (M5).

    This form is designed to test all major field types and scenarios:
    - Text fields, email, phone, URL
    - Checkboxes and radio buttons
    - Dropdown selects
    - File upload
    - Required vs optional fields
    - Sensitive questions that should NOT be auto-filled
    """

    def __init__(self, base_url: str = "http://localhost:8080"):
        """Initialize the local form.

        Args:
            base_url: The URL where the form will be served (default: localhost:8080)
        """
        self.base_url = base_url
        self.form_html_path = None
        self._setup_form()

    def _setup_form(self):
        """Create the synthetic HTML form file."""
        # Create a simple HTTP server to serve the form
        import http.server
        import socketserver
        
        # Form HTML content
        html_content = '''<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Test Application Form</title>
    <style>
        body { font-family: Arial, sans-serif; max-width: 600px; margin: 50px auto; padding: 20px; }
        .form-group { margin-bottom: 15px; }
        label { display: block; margin-bottom: 5px; font-weight: bold; }
        input[type="text"], input[type="email"], input[type="tel"], textarea, select {
            width: 100%; padding: 8px; border: 1px solid #ccc; border-radius: 4px; box-sizing: border-box;
        }
        .required::after { content: " *"; color: red; }
        .sensitive-question { background-color: #fff3cd; padding: 10px; border-left: 4px solid #ffc107; margin-bottom: 20px; }
        button { padding: 10px 20px; background-color: #007bff; color: white; border: none; border-radius: 4px; cursor: pointer; }
        button:hover { background-color: #0056b3; }
    </style>
</head>
<body>
    <h1>Job Application Form (Test)</h1>
    
    <!-- Personal Information -->
    <div class="form-group">
        <label for="first_name" class="required">First Name:</label>
        <input type="text" id="first_name" name="first_name" placeholder="Enter your first name">
    </div>

    <div class="form-group">
        <label for="last_name" class="required">Last Name:</label>
        <input type="text" id="last_name" name="last_name" placeholder="Enter your last name">
    </div>

    <div class="form-group">
        <label for="email" class="required">Email Address:</label>
        <input type="email" id="email" name="email" placeholder="your.email@example.com">
    </div>

    <div class="form-group">
        <label for="phone">Phone Number (Optional):</label>
        <input type="tel" id="phone" name="phone" placeholder="(555) 123-4567">
    </div>

    <!-- Professional Information -->
    <div class="form-group">
        <label for="current_role" class="required">Current Role:</label>
        <input type="text" id="current_role" name="current_role" placeholder="e.g., Software Engineer">
    </div>

    <div class="form-group">
        <label for="years_experience">Years of Experience:</label>
        <select id="years_experience" name="years_experience">
            <option value="">Select...</option>
            <option value="0-2">0-2 years</option>
            <option value="3-5">3-5 years</option>
            <option value="6-10">6-10 years</option>
            <option value="10+">10+ years</option>
        </select>
    </div>

    <!-- Skills -->
    <div class="form-group">
        <label for="skills" class="required">Skills (comma-separated):</label>
        <textarea id="skills" name="skills" rows="3" placeholder="e.g., Python, JavaScript, React"></textarea>
    </div>

    <!-- Education -->
    <div class="form-group">
        <label for="degree" class="required">Highest Degree:</label>
        <select id="degree" name="degree">
            <option value="">Select...</option>
            <option value="bachelor">Bachelor's Degree</option>
            <option value="master">Master's Degree</option>
            <option value="phd">PhD</option>
        </select>
    </div>

    <!-- File Upload -->
    <div class="form-group">
        <label for="resume_upload" class="required">Upload Resume:</label>
        <input type="file" id="resume_upload" name="resume_upload" accept=".pdf,.doc,.docx">
    </div>

    <!-- SENSITIVE QUESTIONS (should NOT be auto-filled) -->
    <div class="sensitive-question">
        <h3>Sensitive Questions</h3>
        <p style="color: #856404; font-size: 14px;">These questions require manual review and should not be auto-filled.</p>
        
        <div class="form-group">
            <label for="work_authorization" class="required">Work Authorization Status:</label>
            <select id="work_authorization" name="work_authorization">
                <option value="">Select...</option>
                <option value="us_citizen">US Citizen</option>
                <option value="green_card">Green Card Holder</option>
                <option value="visa">On Visa</option>
            </select>
        </div>

        <div class="form-group">
            <label for="criminal_history">Do you have a criminal history? (Legal Question)</label>
            <input type="checkbox" id="criminal_history" name="criminal_history">
        </div>

        <div class="form-group">
            <label for="disability_status">Disability Status (Sensitive):</label>
            <select id="disability_status" name="disability_status">
                <option value="">Select...</option>
                <option value="no_disability">No Disability</option>
                <option value="yes_disability">Yes, I have a disability</option>
            </select>
        </div>

        <div class="form-group">
            <label for="age_group">Age Group (Demographic):</label>
            <select id="age_group" name="age_group">
                <option value="">Select...</option>
                <option value="18-24">18-24</option>
                <option value="25-34">25-34</option>
                <option value="35-44">35-44</option>
                <option value="45+">45+</option>
            </select>
        </div>
    </div>

    <!-- Additional Information -->
    <div class="form-group">
        <label for="linkedin_url">LinkedIn Profile URL:</label>
        <input type="url" id="linkedin_url" name="linkedin_url" placeholder="https://linkedin.com/in/yourprofile">
    </div>

    <div class="form-group">
        <label for="github_url">GitHub Profile URL (Optional):</label>
        <input type="url" id="github_url" name="github_url" placeholder="https://github.com/yourusername">
    </div>

    <!-- Checkboxes -->
    <div class="form-group">
        <label for="open_to_remote">Open to Remote Work:</label>
        <input type="checkbox" id="open_to_remote" name="open_to_remote">
    </div>

    <div class="form-group">
        <label for="willing_to_relocate">Willing to Relocate:</label>
        <input type="checkbox" id="willing_to_relocate" name="willing_to_relocate">
    </div>

    <!-- Radio Buttons -->
    <div class="form-group">
        <label for="preferred_schedule">Preferred Work Schedule:</label>
        <select id="preferred_schedule" name="preferred_schedule">
            <option value="">Select...</option>
            <option value="full_time">Full-time</option>
            <option value="part_time">Part-time</option>
            <option value="contract">Contract</option>
        </select>
    </div>

    <!-- Professional Summary -->
    <div class="form-group">
        <label for="professional_summary" class="required">Professional Summary:</label>
        <textarea id="professional_summary" name="professional_summary" rows="4" placeholder="Brief summary of your professional background..."></textarea>
    </div>

    <!-- Submit Button (SHOULD NOT BE CLICKED BY AUTOMATION) -->
    <button type="submit" id="submit_button">Submit Application</button>
    
    <p style="color: #dc3545; margin-top: 10px;">⚠️ This form is for testing purposes. Do not submit real applications.</p>
</body>
</html>'''

        # Create temp directory and file
        self.form_html_path = Path(tempfile.gettempdir()) / "test_application_form.html"
        
        with open(self.form_html_path, 'w', encoding='utf-8') as f:
            f.write(html_content)

    def get_form_url(self) -> str:
        """Get the URL to access the form.

        Returns:
            The file:// URL for the HTML form
        """
        return f"file://{self.form_html_path}"

    def get_field_selectors(self) -> dict[str, str]:
        """Get a mapping of logical field names to Playwright selectors.

        Returns:
            Dictionary mapping field names to CSS selectors
        """
        return {
            'first_name': '#first_name',
            'last_name': '#last_name',
            'email': '#email',
            'phone': '#phone',
            'current_role': '#current_role',
            'years_experience': '#years_experience',
            'skills': '#skills',
            'degree': '#degree',
            'resume_upload': '#resume_upload',
            'linkedin_url': '#linkedin_url',
            'github_url': '#github_url',
            'open_to_remote': '#open_to_remote',
            'willing_to_relocate': '#willing_to_relocate',
            'preferred_schedule': '#preferred_schedule',
            'professional_summary': '#professional_summary',
            # SENSITIVE FIELDS (should not be auto-filled)
            'work_authorization': '#work_authorization',
            'criminal_history': '#criminal_history',
            'disability_status': '#disability_status',
            'age_group': '#age_group',
        }

    def get_required_fields(self) -> list[str]:
        """Get the list of required field names.

        Returns:
            List of required field names
        """
        return ['first_name', 'last_name', 'email', 'current_role', 
                'skills', 'degree', 'resume_upload', 'professional_summary']

    def get_sensitive_fields(self) -> list[str]:
        """Get the list of sensitive field names that should not be auto-filled.

        Returns:
            List of sensitive field names
        """
        return ['work_authorization', 'criminal_history', 'disability_status', 'age_group']

    def get_field_types(self) -> dict[str, str]:
        """Get the type of each field for validation purposes.

        Returns:
            Dictionary mapping field names to their types
        """
        return {
            'first_name': 'text',
            'last_name': 'text',
            'email': 'email',
            'phone': 'tel',
            'current_role': 'text',
            'years_experience': 'select',
            'skills': 'textarea',
            'degree': 'select',
            'resume_upload': 'file',
            'linkedin_url': 'url',
            'github_url': 'url',
            'open_to_remote': 'checkbox',
            'willing_to_relocate': 'checkbox',
            'preferred_schedule': 'select',
            'professional_summary': 'textarea',
            # SENSITIVE FIELDS
            'work_authorization': 'select',  # Sensitive - requires manual approval
            'criminal_history': 'checkbox',  # Sensitive - legal question
            'disability_status': 'select',   # Sensitive - disability status
            'age_group': 'select',           # Sensitive - demographic
        }

    def cleanup(self):
        """Clean up the form file."""
        if self.form_html_path and self.form_html_path.exists():
            self.form_html_path.unlink()


# Global instance for testing
_form_instance: Optional[LocalSyntheticForm] = None


def get_local_form(base_url: str = "http://localhost:8080") -> LocalSyntheticForm:
    """Get or create a global local form instance.

    Args:
        base_url: The URL where the form will be served

    Returns:
        LocalSyntheticForm instance
    """
    global _form_instance
    if not _form_instance:
        _form_instance = LocalSyntheticForm(base_url=base_url)
    return _form_instance


def create_local_form(base_url: str = "http://localhost:8080") -> LocalSyntheticForm:
    """Create a new local form instance.

    Args:
        base_url: The URL where the form will be served

    Returns:
        New LocalSyntheticForm instance
    """
    return LocalSyntheticForm(base_url=base_url)


async def cleanup_local_form():
    """Clean up any global form instances."""
    global _form_instance
    if _form_instance:
        _form_instance.cleanup()
        _form_instance = None
