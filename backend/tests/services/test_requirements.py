"""Phase 3: guidelines, the Requirements stage (HITL-1) and approved, versioned requirement sets."""

import fitz
import pytest

from app.decisions import DecisionStatus
from app.services.errors import GuidelineNotFoundError, GuidelineParsingError, GuidelineUnreadableError
from app.versions import TEX
from app.workflow.models import WorkflowStatus
from tests.samples import PAPER
from tests.stubs import FakeGuidelineParser

GUIDE = ("Instructions for authors.\n\nThe abstract should not exceed 150 words.\n\n"
         "Manuscripts are limited to 10 pages.\n\nPlease use an 11 pt font for the body text.")
RULES = [
    ("abstract_max_words", "150", "The abstract should not exceed 150 words."),
    ("max_pages", "10", "Manuscripts are limited to 10 pages."),
    ("font_size_pt", "11", "Please use an 11 pt font for the body text."),
    ("max_pages", "12", "keep my paper to at most 12 pages"),  # the author's own requirement
    ("max_pages", "8", "Manuscripts are limited to 8 pages."),
]


async def _paper(ws, journal="generic"):
    session = await ws.sessions.create(journal_id=journal)
    await ws.intake.add_text(session.id, PAPER)
    return session


async def _decide(ws, session_id, by_key):
    pending = await ws.workflow.decisions(session_id, pending_only=True)
    await ws.workflow.decide(session_id, {d.id: by_key(d) if callable(by_key) else by_key.get(d.key) for d in pending})
    return await ws.workflow.wait(session_id)


async def _pending(ws, session_id):
    return {d.key: d for d in await ws.workflow.decisions(session_id, pending_only=True)}


async def _run(ws, session_id, **options):
    await ws.workflow.start(session_id, **options)
    await ws.workflow.wait(session_id)


# ── guidelines ────────────────────────────────────────────────

async def test_guidelines_keep_only_rules_with_their_source_sentence(make_workspace):
    parser = FakeGuidelineParser(RULES)
    ws = make_workspace(guideline_parser=parser)
    session = await _paper(ws)
    guide = await ws.requirements.add_text(session.id, GUIDE, "Author guide")
    assert [(r.setting, r.value, r.origin) for r in guide.rules] == [
        ("abstract_max_words", 150, "guideline"), ("max_pages", 10, "guideline"), ("font_size_pt", 11, "guideline")]
    assert guide.rules[0].quote == "The abstract should not exceed 150 words." and guide.rules[0].source == "Author guide"
    assert parser.read == [GUIDE]
    assert [g.id for g in await ws.requirements.guidelines(session.id)] == [guide.id]

    nothing = await ws.requirements.add_text(session.id, "Submit via the online portal.")
    assert nothing.rules == [] and "No formatting rule" in nothing.notes[0] and nothing.label == "Pasted guidelines"

    await ws.requirements.remove(session.id, nothing.id)
    with pytest.raises(GuidelineNotFoundError):
        await ws.requirements.remove(session.id, nothing.id)


async def test_guideline_files_and_errors(make_workspace):
    ws = make_workspace(guideline_parser=FakeGuidelineParser(RULES))
    session = await _paper(ws)
    document = fitz.open()
    document.new_page().insert_text((72, 72), "Manuscripts are limited to 10 pages.")
    pdf = await ws.requirements.add_file(session.id, "guide.pdf", document.tobytes())
    assert (pdf.kind, pdf.label, [r.value for r in pdf.rules]) == ("pdf", "guide.pdf", [10])
    text = await ws.requirements.add_file(session.id, "guide.md", GUIDE.encode())
    assert text.kind == "text" and len(text.rules) == 3

    for bad in [("guide.docx", b"PK..."), ("scan.pdf", b"%PDF-1.4 broken")]:
        with pytest.raises(GuidelineUnreadableError):
            await ws.requirements.add_file(session.id, *bad)
    with pytest.raises(GuidelineUnreadableError):
        await ws.requirements.add_text(session.id, "   ")

    failing = make_workspace(guideline_parser=FakeGuidelineParser(error=RuntimeError("rate limited")))
    other = await _paper(failing)
    with pytest.raises(GuidelineParsingError):
        await failing.requirements.add_text(other.id, GUIDE)
    assert await failing.requirements.guidelines(other.id) == []


# ── the Requirements stage ────────────────────────────────────

async def test_conflicts_are_resolved_by_the_user_then_used_by_formatting(make_workspace):
    ws = make_workspace(guideline_parser=FakeGuidelineParser(RULES))
    session = await _paper(ws)  # Generic: no venue chosen, its values are only defaults
    await ws.requirements.add_text(session.id, GUIDE, "Author guide")

    await _run(ws, session.id, autopilot=True, instructions="Please keep my paper to at most 12 pages.")
    # round 1, rule × rule: guideline and author disagree on pages (never autopilot); the rest fills gaps
    pending = await _pending(ws, session.id)
    assert set(pending) == {"rule:max_pages"}
    pages = pending["rule:max_pages"]
    assert [o.label for o in pages.options] == ["10 pages — Author guide", "12 pages — your requirements"]
    assert pages.recommended == "value0" and "limited to 10 pages" in pages.options[0].description
    gaps = {d.key: d for d in await ws.workflow.decisions(session.id) if d.answered_by == "autopilot"}
    assert {k: d.answer for k, d in gaps.items()} == {"rule:abstract_max_words": "apply", "rule:font_size_pt": "apply"}
    assert "replaces the default of Generic Academic Paper (12 pt)" in gaps["rule:font_size_pt"].reason
    run = await ws.workflow.latest(session.id)
    assert run.stage("requirements").summary == "1 decision(s) for you; autopilot answered 2."

    # round 2, rule × paper: the 175-word abstract breaks the 150-word limit just applied
    await _decide(ws, session.id, {"rule:max_pages": "value1"})
    pending = await _pending(ws, session.id)
    assert set(pending) == {"document:front_matter.abstract"}
    assert "175" in pending["document:front_matter.abstract"].prompt
    assert not pending["document:front_matter.abstract"].autopilot

    await _decide(ws, session.id, {"document:front_matter.abstract": "fix"})
    run = await ws.workflow.latest(session.id)
    assert run.stage("requirements").summary.startswith("Requirements v1: Generic Academic Paper")
    [approved] = await ws.requirements.requirement_sets(session.id)
    assert approved.number == 1 and approved.run_id == run.id
    assert approved.overrides == {"front_matter": {"abstract": {"max_words": 150}}, "layout": {"font_size_pt": 11},
                                  "limits": {"max_pages": 12}}
    assert sorted(r.key for r in approved.resolutions) == [
        "document:front_matter.abstract", "rule:abstract_max_words", "rule:font_size_pt", "rule:max_pages"]

    # formatting used the approved rules: it asks about the abstract (the kept 150-word limit), and sets 11 pt
    pending = await _pending(ws, session.id)
    assert {d.stage for d in pending.values()} == {"formatting"}
    await _decide(ws, session.id, lambda d: d.recommended or "Not applicable.")
    run = await ws.workflow.latest(session.id)
    formatted = await ws.versions.get(session.id, run.stage("formatting").version_id)
    tex = (await ws.versions.file(session.id, formatted.id, TEX)).data.decode()
    assert "11pt" in tex and "12pt" not in tex


async def test_a_venue_profile_is_binding_so_disagreeing_guidelines_are_a_conflict(make_workspace, catalog):
    ws = make_workspace(guideline_parser=FakeGuidelineParser(RULES))
    session = await _paper(ws, journal="ieee")
    ieee = catalog.resolve("ieee")
    assert ieee.layout.font_size_pt != 11
    await ws.requirements.add_text(session.id, GUIDE, "Author guide")
    await _run(ws, session.id, autopilot=True)
    font = (await _pending(ws, session.id))["rule:font_size_pt"]
    assert [o.label for o in font.options] == [f"{ieee.layout.font_size_pt} pt — {ieee.name}", "11 pt — Author guide"]
    assert font.recommended == "value1" and not font.autopilot  # the journal's own guidelines, but you decide
    assert font.prompt == "Which body font size should the paper follow?"


async def test_waiving_a_rule_for_this_paper(make_workspace):
    ws = make_workspace(guideline_parser=FakeGuidelineParser(RULES[:1]))
    session = await _paper(ws)
    await ws.requirements.add_text(session.id, GUIDE)
    await _run(ws, session.id)
    await _decide(ws, session.id, {"rule:abstract_max_words": "apply"})
    await _decide(ws, session.id, {"document:front_matter.abstract": "waive"})
    [approved] = await ws.requirements.requirement_sets(session.id)
    assert approved.overrides["front_matter"]["abstract"]["max_words"] is None
    assert list(await _pending(ws, session.id)) == ["plan.approve"]


async def test_the_authors_own_requirements_join_the_conflicts(make_workspace):
    parser = FakeGuidelineParser(RULES)
    ws = make_workspace(guideline_parser=parser)
    session = await _paper(ws)
    await ws.requirements.add_text(session.id, "Manuscripts are limited to 10 pages.")
    await _run(ws, session.id, instructions="Please keep my paper to at most 12 pages.")
    assert parser.read[-1] == "Please keep my paper to at most 12 pages."
    pages = (await _pending(ws, session.id))["rule:max_pages"]
    assert [o.label for o in pages.options] == ["10 pages — Pasted guidelines", "12 pages — your requirements"]
    assert pages.recommended == "value0"
    request = next(m for m in await ws.sessions.messages(session.id) if "full workflow" in m.content)
    assert request.content.endswith("My requirements: Please keep my paper to at most 12 pages.")


async def test_unreadable_requirements_do_not_stop_the_run(make_workspace):
    ws = make_workspace(guideline_parser=FakeGuidelineParser(error=RuntimeError("down")))
    session = await _paper(ws)
    await ws.workflow.start(session.id, instructions="At most 12 pages.")
    events = await ws.workflow.wait(session.id)
    assert any("could not be read" in e.message for e in events if e.type == "warning")
    assert list(await _pending(ws, session.id)) == ["plan.approve"]


async def test_earlier_choices_are_reused_and_unchanged_requirements_keep_their_version(make_workspace):
    ws = make_workspace(guideline_parser=FakeGuidelineParser(RULES))
    session = await _paper(ws)
    guide = await ws.requirements.add_text(session.id, GUIDE)
    await _run(ws, session.id)
    await _decide(ws, session.id, lambda d: "apply")
    await _decide(ws, session.id, {"document:front_matter.abstract": "waive"})
    await ws.workflow.stop(session.id)

    # same guidelines, same paper: nothing is asked again and v1 still applies
    await _run(ws, session.id)
    assert list(await _pending(ws, session.id)) == ["plan.approve"]
    run = await ws.workflow.latest(session.id)
    assert "Requirements v1 (unchanged since v1)" in run.stage("requirements").summary
    assert len(await ws.requirements.requirement_sets(session.id)) == 1
    await ws.workflow.stop(session.id)

    # a new guideline changes a rule: only that conflict is asked again, and the result is v2
    await ws.requirements.remove(session.id, guide.id)
    await ws.requirements.add_text(session.id, "Manuscripts are limited to 8 pages.")
    await _run(ws, session.id)
    assert list(await _pending(ws, session.id)) == ["rule:max_pages"]
    await _decide(ws, session.id, {"rule:max_pages": "ignore"})
    sets = await ws.requirements.requirement_sets(session.id)
    assert [s.number for s in sets] == [2, 1] and sets[0].overrides == {}


async def test_chat_runs_follow_the_approved_requirements(make_workspace):
    ws = make_workspace(guideline_parser=FakeGuidelineParser(RULES[2:3]))
    session = await _paper(ws)
    await ws.requirements.add_text(session.id, GUIDE)
    await _run(ws, session.id)
    await _decide(ws, session.id, {"rule:font_size_pt": "apply"})
    await ws.workflow.stop(session.id)

    await ws.runs.start(session.id)
    await ws.runs.wait(session.id)
    latest = (await ws.versions.list(session.id))[-1]
    assert "11pt" in (await ws.versions.file(session.id, latest.id, TEX)).data.decode()


async def test_conflict_decisions_are_never_taken_by_autopilot(make_workspace):
    ws = make_workspace(guideline_parser=FakeGuidelineParser(RULES))
    session = await _paper(ws)
    await ws.requirements.add_text(session.id, GUIDE)
    await _run(ws, session.id, autopilot=True, instructions="Please keep my paper to at most 12 pages.")
    run = await ws.workflow.latest(session.id)
    assert run.status == WorkflowStatus.AWAITING_INPUT and run.current_stage == "requirements"
    pages = next(d for d in await ws.workflow.decisions(session.id) if d.key == "rule:max_pages")
    assert pages.status == DecisionStatus.PENDING
