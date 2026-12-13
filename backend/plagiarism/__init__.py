"""
plagiarism — semantic plagiarism & originality checker (the reusable component).

    from plagiarism import analyze
    report = analyze(pdf_bytes, on_status=print)   # -> FinalReport

No web server, queue or Redis inside: server/ wraps this for the web app, and Sankalan can call
analyze() directly. Settings come from backend/.env (see plagiarism/config.py).
"""

from plagiarism.models import FinalReport
from plagiarism.pipeline import analyze

__all__ = ["analyze", "FinalReport"]
