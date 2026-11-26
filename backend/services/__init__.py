"""Business logic.

Keep route handlers thin. Add one module per component from the architecture
document (resume parsing, matching, preparation, tracking, worker).
"""

from . import resume_parser
