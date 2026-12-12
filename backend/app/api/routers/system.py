"""
system.py — What this deployment can do (for the UI and for operators)
=========================================================================
GET /system   app + LLM info, accepted upload formats, and which journal
              document classes the compiler can actually build right now.
"""

from fastapi import APIRouter
from pydantic import BaseModel

from app.api.dependencies import CompilerDep, ContainerDep, DocumentsDep, JournalsDep, SettingsDep
from app.formatting import CompilerCapabilities

router = APIRouter(tags=["System"])


class LLMInfo(BaseModel):
    provider: str  # the main model really in use (the first in its chain that has an API key)
    model: str
    chain: str = ""  # reasoning model → its backups, e.g. "OpenRouter (…) → Google Gemini (…) → Groq (…)"
    fast_chain: str = ""  # the fast model for quick edits → its backups


class DefaultJournal(BaseModel):
    journal_id: str
    article_type: str


class SystemInfo(BaseModel):
    name: str
    version: str
    environment: str
    llm: LLMInfo
    upload_formats: list[str]
    journals: int
    default_journal: DefaultJournal  # pre-selected in the journal picker (config: journals.default_profile)
    compiler: CompilerCapabilities


@router.get("/system", response_model=SystemInfo)
async def system_info(
    settings: SettingsDep, journals: JournalsDep, documents: DocumentsDep, compiler: CompilerDep,
    container: ContainerDep,
) -> SystemInfo:
    llm = container.llm_provider
    return SystemInfo(
        name=settings.app.name,
        version=settings.app.version,
        environment=settings.app.environment,
        llm=LLMInfo(provider=llm.get_provider_name(), model=llm.get_model_name(), chain=llm.describe(),
                    fast_chain=container.fast_llm_provider.describe()),
        upload_formats=documents.supported_extensions,
        journals=len(journals.list_journals()),
        default_journal=DefaultJournal(
            journal_id=journals.default_profile_id,
            article_type=journals.get_summary(journals.default_profile_id).default_article_type,
        ),
        compiler=await compiler.capabilities(journals.document_classes()),
    )
