"""The council from configuration — each reviewer's own backups come before the general ones."""

from app.review.factory import build_review_council

NEMOTRON = "OpenRouter (nvidia/nemotron-3.5-super-vl:free)"
MUSE = "OpenRouter (meta/muse-ember-1.1:free)"
GEMINI = "Google Gemini (gemini-3.5-flash)"
GROQ = "Groq (openai/gpt-oss-120b)"


def _chains(council) -> list[str]:
    return [member.provider.describe() for member in council._reviewers]


def test_muse_backs_up_the_gemini_and_groq_reviewers(make_settings):
    council = build_review_council(make_settings(OPENROUTER_API_KEY="or-k", GEMINI_API_KEY="g-k", GROQ_API_KEY="q-k"))
    assert _chains(council) == [
        f"{NEMOTRON} → {GEMINI} → {GROQ}",
        f"{GEMINI} → {MUSE} → {GROQ}",
        f"{GROQ} → {MUSE} → {GEMINI}",
    ]
    # the backup is a reasoning model too: it gets a thinking budget, never "thinking off"
    muse = council._reviewers[1].provider._providers[1].get_chat_model()
    assert muse.extra_body == {"reasoning": {"max_tokens": 3276}}


def test_without_an_openrouter_key_the_reviewers_keep_their_other_backups(make_settings):
    council = build_review_council(make_settings(OPENROUTER_API_KEY="", GEMINI_API_KEY="g-k", GROQ_API_KEY="q-k"))
    assert _chains(council) == [f"{GEMINI} → {GROQ}", f"{GEMINI} → {GROQ}", f"{GROQ} → {GEMINI}"]
