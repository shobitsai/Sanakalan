"""
Check registry — the default set of formatting checks, in report order.
Add a check: implement it in its category module and list it here.
"""

from app.validation.checks.base import FormattingCheck
from app.validation.checks.build import (
    CompilesCheck,
    MissingFilesCheck,
    OverfullBoxesCheck,
    UnresolvedReferencesCheck,
)
from app.validation.checks.citations import (
    CitationOrderCheck, CitationsResolveCheck, CitationStyleCheck, ReferencesCitedCheck,
)
from app.validation.checks.content import ContentPreservedCheck
from app.validation.checks.front_matter import (
    AbstractCheck,
    AuthorsCheck,
    HighlightsCheck,
    KeywordsCheck,
    SubjectClassificationCheck,
    TitleCheck,
)
from app.validation.checks.layout import (
    AnonymityCheck,
    BodyFontSizeCheck,
    ColumnsCheck,
    DocumentClassCheck,
    LineNumbersCheck,
    PaperSizeCheck,
)
from app.validation.checks.limits import FloatLimitCheck, PageLimitCheck, ReferenceLimitCheck, WordLimitCheck
from app.validation.checks.statements import MandatoryStatementsCheck
from app.validation.checks.structure import RequiredSectionsCheck, SectionOrderCheck


def default_checks() -> list[FormattingCheck]:
    return [
        # build
        CompilesCheck(), MissingFilesCheck(), UnresolvedReferencesCheck(), OverfullBoxesCheck(),
        # layout
        DocumentClassCheck(), PaperSizeCheck(), ColumnsCheck(), BodyFontSizeCheck(),
        LineNumbersCheck(), AnonymityCheck(),
        # structure
        RequiredSectionsCheck(), SectionOrderCheck(),
        # front matter
        TitleCheck(), AuthorsCheck(), AbstractCheck(), KeywordsCheck(),
        HighlightsCheck(), SubjectClassificationCheck(),
        # limits
        PageLimitCheck(), WordLimitCheck(), ReferenceLimitCheck(), FloatLimitCheck(),
        # citations & statements
        CitationStyleCheck(), CitationsResolveCheck(), ReferencesCitedCheck(), CitationOrderCheck(),
        MandatoryStatementsCheck(),
        # content
        ContentPreservedCheck(),
    ]


__all__ = ["FormattingCheck", "default_checks"]
