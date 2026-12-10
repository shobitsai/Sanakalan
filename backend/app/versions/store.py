"""
store.py — Immutable document versions
=========================================
Files go to object storage, metadata to the repository:

    papers/sessions/{session}/v1/{original file}     the upload — never overwritten
    outputs/sessions/{session}/v{n}/paper.tex|pdf    generated artifacts
    outputs/sessions/{session}/v{n}/manuscript.json  structured content of that version
    outputs/sessions/{session}/v{n}/report.json      validation of THAT version
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Optional

from app.db.base import WorkspaceRepository
from app.db.models import ArtifactRef, DocumentVersion, VersionKind
from app.documents import Manuscript
from app.storage.base import BaseArtifactStorage
from app.validation import ValidationReport

# Artifact names used across the app
SOURCE, MANUSCRIPT, TEX, PDF, REPORT = "source", "manuscript", "tex", "pdf", "report"

_JSON = "application/json"
MEDIA_TYPES = {
    TEX: "text/x-tex",
    PDF: "application/pdf",
    MANUSCRIPT: _JSON,
    REPORT: _JSON,
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


@dataclass(frozen=True)
class VersionFile:
    name: str  # artifact name (SOURCE, TEX, ...)
    filename: str  # object name inside the version folder
    data: bytes
    content_type: str


class VersionStore:
    def __init__(
        self,
        repository: WorkspaceRepository,
        storage: BaseArtifactStorage,
        papers_bucket: str,
        outputs_bucket: str,
    ) -> None:
        self._repository = repository
        self._storage = storage
        self._papers = papers_bucket
        self._outputs = outputs_bucket

    async def create(
        self,
        session_id: str,
        kind: VersionKind,
        journal_id: str,
        article_type: str,
        manuscript: Manuscript,
        files: tuple[VersionFile, ...] = (),
        parent_id: Optional[str] = None,
        summary: str = "",
        compiled: Optional[bool] = None,
        report: Optional[ValidationReport] = None,
        created_by_stage: Optional[str] = None,
        changed_sections: Optional[list[str]] = None,
    ) -> DocumentVersion:
        number = len(await self._repository.list_versions(session_id)) + 1
        version = DocumentVersion(
            session_id=session_id, number=number, kind=kind, parent_id=parent_id,
            journal_id=journal_id, article_type=article_type, summary=summary, compiled=compiled,
            created_by_stage=created_by_stage, changed_sections=changed_sections or [],
        )
        all_files = [*files, VersionFile(MANUSCRIPT, "manuscript.json", manuscript.model_dump_json().encode(), MEDIA_TYPES[MANUSCRIPT])]
        if report is not None:
            report = report.model_copy(update={"version_id": version.id})  # tie the result to THIS version
            all_files.append(VersionFile(REPORT, "report.json", report.model_dump_json().encode(), MEDIA_TYPES[REPORT]))
            version = version.model_copy(update={
                "validation_passed": report.passed,
                "error_count": report.error_count,
                "warning_count": report.warning_count,
            })

        artifacts: dict[str, ArtifactRef] = {}
        for file in all_files:
            bucket = self._papers if file.name == SOURCE else self._outputs
            key = f"sessions/{session_id}/v{number}/{file.filename}"
            await self._storage.upload_file(bucket, key, file.data, file.content_type)
            artifacts[file.name] = ArtifactRef(bucket=bucket, key=key, content_type=file.content_type)

        return await self._repository.add_version(version.model_copy(update={"artifacts": artifacts}))

    async def copy(
        self, source: DocumentVersion, kind: VersionKind, summary: str, created_by_stage: Optional[str] = None
    ) -> DocumentVersion:
        """A new version with the same content and files as `source` (e.g. the approved FINAL version).
        Its validation report is not carried over: a result belongs to the version it checked."""
        files = tuple([  # a list: wait inside a bare generator would make it asynchronous
            VersionFile(name, PurePosixPath(ref.key).name, await self.read(ref), ref.content_type)
            for name, ref in source.artifacts.items() if name not in (MANUSCRIPT, REPORT, SOURCE)
        ])
        return await self.create(
            source.session_id, kind, source.journal_id, source.article_type, await self.read_manuscript(source),
            files=files, parent_id=source.id, summary=summary, compiled=source.compiled,
            created_by_stage=created_by_stage,
        )

    async def purge(self, session_id: str) -> None:
        """Delete every stored file of a session (originals and outputs)."""
        prefix = f"sessions/{session_id}/"
        for bucket in (self._papers, self._outputs):
            for key in await self._storage.list_files(bucket, prefix):
                await self._storage.delete_file(bucket, key)

    async def list(self, session_id: str) -> list[DocumentVersion]:
        return await self._repository.list_versions(session_id)

    async def get(self, version_id: str) -> Optional[DocumentVersion]:
        return await self._repository.get_version(version_id)

    async def latest(self, session_id: str) -> Optional[DocumentVersion]:
        versions = await self._repository.list_versions(session_id)
        return versions[-1] if versions else None

    async def read(self, ref: ArtifactRef) -> bytes:
        return await self._storage.download_file(ref.bucket, ref.key)

    async def read_manuscript(self, version: DocumentVersion) -> Manuscript:
        return Manuscript.model_validate_json(await self.read(version.artifacts[MANUSCRIPT]))

    async def read_report(self, version: DocumentVersion) -> Optional[ValidationReport]:
        ref = version.artifacts.get(REPORT)
        return ValidationReport.model_validate_json(await self.read(ref)) if ref else None

    async def read_text(self, version: DocumentVersion, name: str) -> Optional[str]:
        ref = version.artifacts.get(name)
        return (await self.read(ref)).decode("utf-8") if ref else None
