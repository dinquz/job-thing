import sys
sys.path.insert(0, 'backend/app')

from browser.form_analyzer import FormAnalyzer

fa = FormAnalyzer()
result = fa.analyze_html('<form><input type="text" id="first_name"></form>')
print('Fields:', list(result['fields'].keys()))
print('Full result:', result)
