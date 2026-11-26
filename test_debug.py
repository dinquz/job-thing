import re

html = '''
<form>
    <input type="text" id="first_name" name="first_name">
    <textarea id="professional_summary" name="summary"></textarea>
</form>
'''

# Test the regex pattern for finding inputs
inputs = re.findall(r'<input[^>]*>', html, re.IGNORECASE)
print("Found inputs:", inputs)

for input_tag in inputs:
    print(f"\nProcessing: {input_tag}")
    
    # Try to extract id
    match = re.search(r'id=["\']([^"\']+)', input_tag)
    if match:
        print(f"  ID found: {match.group(1)}")
    else:
        print("  No ID found!")
