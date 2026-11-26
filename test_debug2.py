import re

html = '''
<form>
    <input type="text" id="first_name" name="first_name">
    <textarea id="professional_summary" name="summary"></textarea>
</form>
'''

# Test the regex pattern for finding forms
forms = re.findall(r'<form[^>]*>(.*?)</form>', html, re.DOTALL | re.IGNORECASE)
print("Found forms:", len(forms))
for i, form in enumerate(forms):
    print(f"\nForm {i}:")
    print(form[:200])

# Now test extracting inputs from the form content
if forms:
    for form_html in forms:
        print("\n\nExtracting fields from form HTML:")
        inputs = re.findall(r'<input[^>]*>', form_html, re.IGNORECASE)
        print("Found inputs:", inputs)
        
        for input_tag in inputs:
            field_name = re.search(r'id=["\']([^"\']+)', input_tag)
            if field_name:
                print(f"  Field found: {field_name.group(1)}")
