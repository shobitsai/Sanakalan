"""
assistant.py — Content edits the user explicitly asked for
=============================================================
Formatting never changes wording on its own. These helpers run ONLY when
the user asked (a message such as "shorten the abstract" or "add a
limitations section", or an answer such as "Shorten the abstract with AI").
Each call returns the text of ONE thing — a rewritten part, a new section
or paragraph, a bibliography entry; content_parts.py puts it in place and
checks nothing else changed. The result is a new version the user can
compare and revert.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from langchain_core.messages import HumanMessage, SystemMessage

from app.llm import AbstractLLMProvider
from app.llm.text import plain_typography


class ContentAssistant(ABC):
    @abstractmethod
    async def condense(self, text: str, max_words: int) -> str:
        """Shorten `text` to at most `max_words` words, keeping its meaning."""

    @abstractmethod
    async def rewrite(self, text: str, instruction: str, part: str, content_format: str) -> str:
        """`text` (one part of the paper, e.g. 'the abstract') changed as `instruction` says."""

    @abstractmethod
    async def write(self, what: str, instruction: str, paper: str, content_format: str) -> str:
        """New text for `what` (e.g. 'a new section titled “Limitations”'); `paper` is read-only context."""

    @abstractmethod
    async def format_reference(self, details: str, examples: list[str]) -> str:
        """One bibliography entry from the user's `details`, in the style of the `examples`."""


_CONDENSE = """Shorten the following academic abstract to at most {max_words} words.
Keep every key finding, number, method name and technical term. Do not add claims, citations or
information that is not in the original. Keep the author's terminology. Return only the abstract text."""


_REWRITE = """You edit ONE part of a research paper: {part}.
Apply the author's instruction to the passage below and return ONLY the new passage — no title, no heading,
no quotes, no commentary.
Rules:
- Change only what the instruction asks; keep everything else as written.
- Keep every citation marker ([1], [2-4], \\cite{{...}}) and every number, unless the instruction says otherwise.
- Do not invent results, data, citations or claims that are not in the passage.
- {format_rule}"""

_WRITE = """You write {what} for the research paper given below as context.
Return ONLY the new text — no heading, no quotes, no commentary. The rest of the paper is not yours to change.
Rules:
- Base every statement on the paper itself. Do not invent results, data, numbers, experiments or claims.
- Where the author must supply specifics the paper does not contain, write a placeholder like [TODO: …].
- Cite only references that exist in the paper's reference list, using its markers ({cite_style}); never invent
  new citations.
- Match the paper's tone, terminology and tense.
- {format_rule}"""

_REFERENCE = """Format ONE bibliography entry from the details the author gave, in the same style as the example
entries. Use ONLY the given details — never invent authors, titles, venues, years, pages or DOIs; leave out what
is missing. Return only the entry text, with no number, label or bullet in front."""

_FORMAT_RULES = {
    "latex": "The passage is LaTeX: keep commands, math and environments intact and valid.",
    "plain": "The passage is plain text: do not add Markdown or LaTeX markup.",
}


class LLMContentAssistant(ContentAssistant):
    def __init__(self, llm_provider: AbstractLLMProvider) -> None:
        self._llm = llm_provider.get_chat_model()
        self._name = llm_provider.describe()

    def describe(self) -> str:
        return self._name

    async def condense(self, text: str, max_words: int) -> str:
        response = await self._llm.ainvoke([
            SystemMessage(content=_CONDENSE.format(max_words=max_words)),
            HumanMessage(content=text),
        ])
        return plain_typography(response.text.strip(), text)

    async def rewrite(self, text: str, instruction: str, part: str, content_format: str) -> str:
        format_rule = _FORMAT_RULES.get(content_format, _FORMAT_RULES["plain"])
        response = await self._llm.ainvoke([
            SystemMessage(content=_REWRITE.format(part=part, format_rule=format_rule)),
            HumanMessage(content=f"Instruction: {instruction}\n\nPassage:\n{text}"),
        ])
        return plain_typography(response.text.strip(), text)

    async def write(self, what: str, instruction: str, paper: str, content_format: str) -> str:
        cite_style = "\\cite{key}" if content_format == "latex" and "\\bibitem" in paper else "[n]"
        system = _WRITE.format(what=what, cite_style=cite_style,
                               format_rule=_FORMAT_RULES.get(content_format, _FORMAT_RULES["plain"]))
        response = await self._llm.ainvoke([
            SystemMessage(content=system),
            HumanMessage(content=f"What to write: {instruction}\n\n--- The paper (context only) ---\n{paper}"),
        ])
        return plain_typography(response.text.strip())

    async def format_reference(self, details: str, examples: list[str]) -> str:
        shown = "\n".join(f"- {example}" for example in examples) or "- (no other entries: use IEEE style)"
        response = await self._llm.ainvoke([
            SystemMessage(content=_REFERENCE),
            HumanMessage(content=f"Example entries:\n{shown}\n\nDetails from the author:\n{details}"),
        ])
        return plain_typography(response.text.strip().lstrip("-• ").strip(), details)
