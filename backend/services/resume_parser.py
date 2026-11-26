"""Resume parsing service for Milestone 1.

Extracts structured data from uploaded resumes and creates verified candidate profiles.
Uses PyPDF2 for PDF extraction and regex-based text parsing for other formats.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session

from backend.database.models import (
    Candidate,
    Resume,
    VerifiedFact,
)


def extract_text_from_pdf(file_path: Path) -> str:
    """Extract text from a PDF file."""
    errors: list[str] = []

    # Preferred: pypdf (actively maintained successor of PyPDF2).
    try:
        from pypdf import PdfReader

        reader = PdfReader(str(file_path))
        text_parts = []
        for page in reader.pages:
            page_text = page.extract_text()
            if page_text:
                text_parts.append(page_text)
        if text_parts:
            return "\n".join(text_parts)
        errors.append("pypdf: no text extracted")
    except ImportError:
        errors.append("pypdf: not installed")

    try:
        from PyPDF2 import PdfReader

        reader = PdfReader(str(file_path))
        text_parts = []

        for page in reader.pages:
            page_text = page.extract_text()
            if page_text:
                text_parts.append(page_text)

        return "\n".join(text_parts)
    except ImportError:
        errors.append("PyPDF2: not installed")

    # Fallback: try pdfplumber or pymupdf
    try:
        import pdfplumber

        with pdfplumber.open(str(file_path)) as pdf:
            text_parts = []
            for page in pdf.pages:
                page_text = page.extract_text()
                if page_text:
                    text_parts.append(page_text)

            return "\n".join(text_parts)
    except ImportError:
        errors.append("pdfplumber: not installed")

    try:
        import fitz  # PyMuPDF

        doc = fitz.open(str(file_path))
        text_parts = []

        for page in doc:
            page_text = page.get_text()
            if page_text:
                text_parts.append(page_text)

        doc.close()
        return "\n".join(text_parts)
    except ImportError:
        errors.append("PyMuPDF: not installed")

    raise ValueError(
        "No PDF library available or text could not be extracted. "
        "Install one of: pypdf, PyPDF2, pdfplumber, or PyMuPDF. Attempts: "
        + "; ".join(errors)
    )


def extract_email(text: str) -> list[str]:
    """Extract email addresses from text."""
    pattern = r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}'
    return re.findall(pattern, text)


def extract_phone_numbers(text: str) -> list[str]:
    """Extract phone numbers from text."""
    # Common US phone patterns
    patterns = [
        r'\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}',  # (123) 456-7890 or 123-456-7890
        r'\+?1?[-.\s]?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}',  # With country code
    ]
    
    phones = []
    for pattern in patterns:
        phones.extend(re.findall(pattern, text))
    
    return list(set(phones))


def extract_links(text: str) -> list[str]:
    """Extract URLs from text."""
    pattern = r'https?://[^\s<>"{}|\\^`\[\]]+'
    return re.findall(pattern, text)


def extract_social_profiles(text: str) -> dict:
    """Extract LinkedIn and GitHub profiles from text."""
    linkedin_pattern = r'(?:linkedin\.com\/in\/)?[a-zA-Z0-9_-]+'
    github_pattern = r'github\.com\/[a-zA-Z0-9_-]+'
    
    linkedin_urls = [f"https://www.linkedin.com/in/{match}" for match in re.findall(linkedin_pattern, text)]
    github_urls = [f"https://github.com/{match}" for match in re.findall(github_pattern, text)]
    
    return {
        "linkedin": linkedin_urls[0] if linkedin_urls else None,
        "github": github_urls[0] if github_urls else None,
    }


def extract_experience(text: str) -> list[dict]:
    """Extract work experience entries from text."""
    experiences = []
    
    # Look for common patterns like "Job Title - Company" or "Company - Job Title"
    # This is a simplified pattern; real implementation would use NLP
    
    lines = text.split('\n')
    current_exp = {}
    
    for line in lines:
        line = line.strip()
        
        if not line or len(line) < 10:
            continue
        
        # Check if this looks like an experience entry
        if re.search(r'(Senior|Junior|Lead|Manager|Engineer|Developer|Analyst|Director)\s+\w+', line, re.IGNORECASE):
            if current_exp and 'company' in current_exp:
                experiences.append(current_exp)
            
            # Try to extract title and company from this line
            parts = re.split(r'[-—]', line)
            if len(parts) >= 2:
                current_exp['title'] = parts[0].strip()
                current_exp['company'] = parts[1].strip()
            else:
                current_exp['title'] = line
            
            # Look for dates in the next few lines
            date_pattern = r'(\d{4})\s*[-—]\s*(\d{4}|\w+)'
            matches = re.findall(date_pattern, '\n'.join(lines[lines.index(line):lines.index(line)+3]))
            
            if matches:
                current_exp['start_date'] = matches[0][0]
                current_exp['end_date'] = matches[0][1] if matches[0][1] != 'Present' else None
    
    if current_exp and 'company' in current_exp:
        experiences.append(current_exp)
    
    return experiences


def extract_education(text: str) -> list[dict]:
    """Extract education entries from text."""
    educations = []
    
    # Look for patterns like "Degree - University" or "University - Degree"
    lines = text.split('\n')
    current_edu = {}
    
    for line in lines:
        line = line.strip()
        
        if not line or len(line) < 10:
            continue
        
        # Check if this looks like an education entry
        edu_keywords = ['bachelor', 'master', 'phd', 'doctorate', 'associate', 'diploma']
        if any(keyword in line.lower() for keyword in edu_keywords):
            if current_edu and 'university' in current_edu:
                educations.append(current_edu)
            
            # Try to extract degree and university
            parts = re.split(r'[-—]', line)
            if len(parts) >= 2:
                current_edu['degree'] = parts[0].strip()
                current_edu['university'] = parts[1].strip()
            else:
                # Try to find degree and university in the whole line
                for keyword in edu_keywords:
                    if keyword in line.lower():
                        match = re.search(rf'{keyword}\s+\w+', line, re.IGNORECASE)
                        if match:
                            current_edu['degree'] = match.group()
                        
                        uni_match = re.search(r'(?:university|college|institute)\s+[a-zA-Z\s]+', line, re.IGNORECASE)
                        if uni_match:
                            current_edu['university'] = uni_match.group()
            
            break  # Usually education is at the end
    
    if current_edu and 'university' in current_edu:
        educations.append(current_edu)
    
    return educations


def parse_resume(file_path: Path, text_content: str) -> dict:
    """Parse resume content and extract structured data."""
    parsed_data = {
        "emails": extract_email(text_content),
        "phones": extract_phone_numbers(text_content),
        "links": extract_links(text_content),
        "social_profiles": extract_social_profiles(text_content),
        "experience": extract_experience(text_content),
        "education": extract_education(text_content),
    }
    
    # Try to extract personal info from the beginning of the document
    first_lines = text_content.split('\n')[:10]
    header_text = '\n'.join(first_lines)
    
    # Extract name (usually at the very top)
    name_match = re.search(r'(?:name|contact)\s*[:—]\s*(.+)', header_text, re.IGNORECASE)
    if not name_match:
        # Try to find a capitalized name pattern
        name_pattern = r'([A-Z][a-z]+\s+[A-Z][a-z]+)'
        name_match = re.search(name_pattern, header_text)
    
    if name_match:
        parsed_data["first_name"] = name_match.group(1).split()[0] if name_match.group(1).split() else None
        parsed_data["last_name"] = ' '.join(name_match.group(1).split()[1:]) if len(name_match.group(1).split()) > 1 else None
    
    # Try to extract location
    location_pattern = r'(?:location|based\s+in|currently\s+located)\s*[:—]\s*(.+)'
    loc_match = re.search(location_pattern, header_text, re.IGNORECASE)
    if loc_match:
        parsed_data["location"] = loc_match.group(1).strip()
    
    # Try to extract professional summary
    summary_pattern = r'(?:professional\s+summary|objective|profile)\s*[:—]\s*(.+?)(?:\n\n|\n{3,}|$)'
    summary_match = re.search(summary_pattern, text_content, re.IGNORECASE | re.DOTALL)
    if summary_match:
        parsed_data["summary"] = summary_match.group(1).strip()
    else:
        # Heading-style summary: a "Summary"/"Profile" line followed by a paragraph.
        summary_match = re.search(
            r'^(?:professional\s+)?(?:summary|objective|profile)\s*$\n(.+?)(?:\n\s*\n|\n{3,}|\Z)',
            text_content,
            re.IGNORECASE | re.MULTILINE | re.DOTALL,
        )
        if summary_match:
            parsed_data["summary"] = re.sub(r"\s+", " ", summary_match.group(1)).strip()

    # Try to extract skills section (inline "Skills: ..." format)
    skills_section = re.search(r'(?:skills|technical\s+skills)\s*[:—]\s*(.+?)(?:\n\n|\n{3,}|$)', text_content, re.IGNORECASE | re.DOTALL)
    if skills_section:
        parsed_data["raw_skills"] = skills_section.group(1).strip()
    else:
        # Heading-style skills block:
        #   Skills
        #   Programming Languages: C, Python
        #   Security: Nmap, Wireshark
        skills_section = re.search(
            r'^(?:technical\s+)?skills\s*$\n(.*?)(?:\n\s*\n|\Z)',
            text_content,
            re.IGNORECASE | re.MULTILINE | re.DOTALL,
        )
        if skills_section:
            block = skills_section.group(1)
            # Drop the "Category:" labels, keep the value lists.
            parts = re.split(r'[A-Za-z][A-Za-z &/]*:\s*', block)
            values = [p for p in parts if p.strip()]
            parsed_data["raw_skills"] = "\n".join(values)

    return parsed_data


def create_candidate_from_parsed(parsed_data: dict, resume_id: int, session: Session) -> Candidate:
    """Create a candidate profile from parsed resume data."""
    # Extract basic info
    first_name = parsed_data.get("first_name") or ""
    last_name = parsed_data.get("last_name") or ""
    full_name = f"{first_name} {last_name}".strip() if first_name and last_name else None
    
    emails = parsed_data.get("emails", [])
    phone = parsed_data.get("phones", [None])[0] if parsed_data.get("phones") else None
    social_profiles = parsed_data.get("social_profiles", {})
    
    # Get location info
    location = parsed_data.get("location", "")
    location_parts = re.split(r'[,—]', location) if location else []
    city = location_parts[0].strip() if len(location_parts) > 0 and location_parts[0] else None
    
    # Extract skills from raw_skills field
    raw_skills = parsed_data.get("raw_skills", "")
    skills_list = []
    if raw_skills:
        # Split by common delimiters (including newlines from block-style sections)
        skills_list = re.split(r'[,;\n]+', raw_skills)
        skills_list = [s.strip().lower() for s in skills_list if s.strip()]
    
    return Candidate(
        first_name=first_name,
        last_name=last_name,
        full_name=full_name,
        email=emails[0] if emails else None,
        phone=phone,
        linkedin_url=social_profiles.get("linkedin"),
        github_url=social_profiles.get("github"),
        location_city=city,
        professional_summary=parsed_data.get("summary"),
        skills="; ".join(skills_list) if skills_list else None,
        resume_id=resume_id,
    )


def create_verified_facts(parsed_data: dict, candidate: Candidate, resume: Resume, session: Session):
    """Create verified facts from parsed data."""
    fact_types = {
        "email": lambda x: x[0] if x else None,
        "phone": lambda x: x[0] if x else None,
        "linkedin": lambda x: x.get("linkedin"),
        "github": lambda x: x.get("github"),
    }
    
    # Create facts for contact info
    fact_id = 1
    
    if candidate.email:
        session.add(VerifiedFact(
            fact_type="email",
            fact_value=candidate.email,
            confidence_score=0.95,
            verified_by_llm=False,
            candidate_id=candidate.id,
            resume_id=resume.id,
        ))
    
    if candidate.phone:
        session.add(VerifiedFact(
            fact_type="phone",
            fact_value=candidate.phone,
            confidence_score=0.85,
            verified_by_llm=False,
            candidate_id=candidate.id,
            resume_id=resume.id,
        ))
    
    if candidate.linkedin_url:
        session.add(VerifiedFact(
            fact_type="linkedin",
            fact_value=candidate.linkedin_url,
            confidence_score=0.9,
            verified_by_llm=False,
            candidate_id=candidate.id,
            resume_id=resume.id,
        ))
    
    if candidate.github_url:
        session.add(VerifiedFact(
            fact_type="github",
            fact_value=candidate.github_url,
            confidence_score=0.9,
            verified_by_llm=False,
            candidate_id=candidate.id,
            resume_id=resume.id,
        ))
    
    # Create facts for skills
    if candidate.skills:
        skills = [s.strip() for s in re.split(r'[;\n]+', candidate.skills) if s.strip()]
        for skill in skills[:10]:  # Limit to first 10 skills
            session.add(VerifiedFact(
                fact_type="skill",
                fact_value=skill,
                confidence_score=0.8,
                verified_by_llm=False,
                candidate_id=candidate.id,
                resume_id=resume.id,
            ))


def parse_and_create_candidate(resume: Resume, session: Session) -> Candidate:
    """Parse a resume and create a candidate profile."""
    # Extract text from file
    if not Path(resume.file_path).exists():
        raise ValueError(f"Resume file not found: {resume.file_path}")
    
    file_path = Path(resume.file_path)
    
    try:
        if resume.mime_type == "application/pdf":
            text_content = extract_text_from_pdf(file_path)
        else:
            # For other formats, read as text
            with open(file_path, 'r', encoding='utf-8') as f:
                text_content = f.read()
    except Exception as e:
        raise ValueError(f"Failed to parse resume file: {e}")
    
    # Parse the content
    parsed_data = parse_resume(file_path, text_content)
    
    # Create candidate
    candidate = create_candidate_from_parsed(parsed_data, resume.id, session)
    session.add(candidate)
    session.flush()  # Get the ID
    
    # Create verified facts
    create_verified_facts(parsed_data, candidate, resume, session)
    
    return candidate
