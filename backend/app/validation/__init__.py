"""
Formatting validation — deterministic checks of a compiled document
against the resolved journal requirements.

    FormattingValidator   validate(subject, scopes?) → ValidationReport
    ValidationSubject     manuscript + requirements + LaTeX + compile result
    ValidationLedger      which check family passed for which exact version
"""

from app.validation.checks import default_checks
from app.validation.ledger import CheckFamily, LedgerStatus, ValidationLedger, ValidationResult, latest_result
from app.validation.models import CheckScope, ValidationReport
from app.validation.subject import ValidationSubject
from app.validation.validator import FormattingValidator

__all__ = [
    "CheckFamily", "CheckScope", "FormattingValidator", "LedgerStatus", "ValidationLedger", "ValidationReport",
    "ValidationResult", "ValidationSubject", "default_checks", "latest_result",
]
