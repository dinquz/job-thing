import sys
sys.path.insert(0, 'backend/app')

from browser.form_analyzer import analyze_form

html = '''
<form>
    <!-- Professional -->
    <input type="text" id="first_name">
    
    <!-- Sensitive (should be flagged) -->
    <select id="work_authorization"></select>
</form>
    
<button type="submit" id="submit_button">Submit</button>
'''

result = analyze_form(html)

print(f"Fields: {list(result['fields'].keys())}")
print(f"Has submit button: {result['has_submit_button']}")
print(f"Sensitive questions: {result['sensitive_questions']}")

# Debug the regex
import re
forms = re.findall(r'<form[^>]*>(.*?)</form>', html, re.DOTALL | re.IGNORECASE)
print(f"\nFound {len(forms)} form(s)")
for i, f in enumerate(forms):
    print(f"Form {i}: {repr(f[:200])}")

# Check for standalone buttons
buttons = re.findall(r'<button[^>]*type=["\']submit["\'][^>]*>(.*?)</button>', html, re.DOTALL | re.IGNORECASE)
print(f"\nFound {len(buttons)} submit button(s)")
