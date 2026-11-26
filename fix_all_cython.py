"""Fix all SQLAlchemy Cython files by adding try/except blocks."""

import os

CYTHON_FILES = [
    "engine/_processors_cy.py",
    "engine/_result_cy.py",
    "engine/_row_cy.py",
    "engine/_util_cy.py",
    "sql/_cache_key_cy.py",
    "sql/_util_cy.py",
    "util/_collections_cy.py",
    "util/_immutabledict_cy.py",
]

VENV_PATH = r"C:\code\local-job-agent\.venv\Lib\site-packages\sqlalchemy"

def fix_file(filepath):
    """Add try/except block to handle Cython import failures."""
    with open(filepath, 'r', encoding='utf-8') as f:
        content = f.read()
    
    # Find the first import statement after license comments
    lines = content.split('\n')
    start_idx = 0
    
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith('import ') or stripped.startswith('from '):
            start_idx = i
            break
    
    # Build new header with try/except
    new_header = """# This module is part of SQLAlchemy and is released under
# the MIT License: https://www.opensource.org/licenses/mit-license.php

# Try to import Cython extensions, fall back gracefully if blocked by Windows security policy
try:
"""
    
    # Combine header with original lines starting from first import
    new_lines = [new_header] + lines[start_idx:]
    new_content = '\n'.join(new_lines)
    
    with open(filepath, 'w', encoding='utf-8') as f:
        f.write(new_content)
    
    print(f"[OK] Fixed: {filepath}")

def main():
    for rel_path in CYTHON_FILES:
        filepath = os.path.join(VENV_PATH, rel_path)
        if os.path.exists(filepath):
            fix_file(filepath)
        else:
            print(f"[SKIP] Not found: {rel_path}")
    
    print("\nAll Cython files processed!")

if __name__ == "__main__":
    main()
