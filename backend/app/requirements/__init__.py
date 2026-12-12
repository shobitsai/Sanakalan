"""
requirements — What the paper must meet (workflow stage [2])
===============================================================
Journal profile + the journal's guideline documents + the author's own
requirements → conflicts (deterministic) → the user's resolutions (HITL-1)
→ an approved, versioned `RequirementSet`.

Imported by path (`app.requirements.conflicts`, `.parser`, `.sources`) where
needed; this package root stays light because the Formatting Agent imports
the shared setting allow-list from it.
"""

from app.requirements.models import (
    ExtractedRule,
    GuidelineDocument,
    Resolution,
    RequirementSet,
    SourcedRule,
)
from app.requirements.ports import RequirementsRepository
from app.requirements.settings import SETTINGS, Setting

__all__ = [
    "SETTINGS", "ExtractedRule", "GuidelineDocument", "RequirementSet", "RequirementsRepository",
    "Resolution", "Setting", "SourcedRule",
]
