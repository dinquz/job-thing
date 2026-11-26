import sys
sys.path.insert(0, 'backend/app')

from browser.form_analyzer import analyze_form

html = '''
<form>
    <input type="text" id="first_name" name="first_name">
    <textarea id="professional_summary" name="summary"></textarea>
</form>
'''

result = analyze_form(html)

print(f"Result fields keys: {list(result['fields'].keys())}")
print(f"Full result: {result}")

assert 'first_name' in result['fields'], f"'first_name' not found in {result['fields']}"
assert 'professional_summary' in result['fields'], f"'professional_summary' not found in {result['fields']}"

print("\nAll assertions passed!")
