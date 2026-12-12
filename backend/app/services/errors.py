"""errors.py — Workspace service errors (mapped to HTTP codes by the API)."""


class WorkspaceError(Exception):
    """Base class for workspace errors."""


class SessionNotFoundError(WorkspaceError):
    def __init__(self, session_id: str) -> None:
        super().__init__(f"Session '{session_id}' not found")


class VersionNotFoundError(WorkspaceError):
    def __init__(self, version_id: str) -> None:
        super().__init__(f"Version '{version_id}' not found")


class ArtifactNotFoundError(WorkspaceError):
    def __init__(self, version_number: int, name: str) -> None:
        super().__init__(f"Version {version_number} has no '{name}' file")


class NoDocumentError(WorkspaceError):
    def __init__(self) -> None:
        super().__init__("This session has no paper yet — upload a file or paste the text first")


class NotAwaitingInputError(WorkspaceError):
    def __init__(self) -> None:
        super().__init__("The agent is not waiting for answers in this session")


class RunInProgressError(WorkspaceError):
    def __init__(self) -> None:
        super().__init__("The agent is already working on this paper — wait for it to finish")


class AwaitingAnswersError(WorkspaceError):
    def __init__(self) -> None:
        super().__init__("The agent is waiting for your answers in the chat — answer them first")


class WorkflowInProgressError(WorkspaceError):
    def __init__(self) -> None:
        super().__init__("The workflow is running on this paper — finish or stop it first")


class NoWorkflowRunError(WorkspaceError):
    def __init__(self) -> None:
        super().__init__("This paper has no workflow run yet")


class NotAwaitingDecisionsError(WorkspaceError):
    def __init__(self) -> None:
        super().__init__("The workflow is not waiting for decisions")


class UnknownDecisionError(WorkspaceError):
    def __init__(self, ids: list[str]) -> None:
        super().__init__(f"Not a pending decision of this run: {', '.join(ids)}")


class InvalidDecisionAnswerError(WorkspaceError):
    def __init__(self, prompt: str, problem: str) -> None:
        super().__init__(f"“{prompt}”: {problem}")


class GuidelineNotFoundError(WorkspaceError):
    def __init__(self, guideline_id: str) -> None:
        super().__init__(f"Guideline '{guideline_id}' not found")


class GuidelineUnreadableError(WorkspaceError):
    """The guideline could not be read (bad link, unreachable page, empty, too long or not a PDF)."""


class GuidelineParsingError(WorkspaceError):
    def __init__(self) -> None:
        super().__init__("The language model could not read the guidelines right now — try again in a moment")


class ReviewNotFoundError(WorkspaceError):
    def __init__(self, review_id: str) -> None:
        super().__init__(f"Review '{review_id}' not found")
