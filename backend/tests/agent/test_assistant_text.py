"""The content assistant puts only the model's text into the paper, whatever shape the reply has."""

from langchain_core.messages import AIMessage

from app.agent.assistant import LLMContentAssistant

# Gemini 3 replies are a list of content blocks; the text block carries a thought signature in `extras`.
GEMINI_REPLY = [{"type": "text", "text": "• Computing methodologies ~ Computer vision; Machine learning.",
                 "extras": {"signature": "EpUNCpINAVjVB3s+k8pgBRjd6Zqd31DIJg5jmlt7nP"}}]


class _Model:
    def __init__(self, content):
        self._content = content

    async def ainvoke(self, _messages):
        return AIMessage(content=self._content)


class _Provider:
    def __init__(self, content):
        self._content = content

    def get_chat_model(self):
        return _Model(self._content)

    def describe(self):
        return "Fake (test)"


async def test_a_reply_made_of_content_blocks_is_written_as_its_text_only():
    assistant = LLMContentAssistant(_Provider(GEMINI_REPLY))
    written = await assistant.write("CCS concepts", "Add the CCS concepts", "paper", "plain")
    assert written == "• Computing methodologies ~ Computer vision; Machine learning."
    rewritten = await assistant.rewrite("old text", "clearer", "the abstract", "plain")
    assert "signature" not in rewritten and "'type'" not in rewritten


async def test_a_plain_string_reply_still_works():
    assistant = LLMContentAssistant(_Provider("  A shorter abstract.  "))
    assert await assistant.condense("A much longer abstract than needed.", 10) == "A shorter abstract."


def test_leaked_reply_lists_are_unwrapped_and_other_text_is_left_alone():
    from app.llm.text import unwrap_content_blocks

    leaked = GEMINI_REPLY.__repr__()
    assert unwrap_content_blocks(f"Before. {leaked} After.") == \
        "Before. • Computing methodologies ~ Computer vision; Machine learning. After."
    for text in ("Plain text with [1] and {'type': 'x'}.", "[{'type': 'text', 'text': broken", ""):
        assert unwrap_content_blocks(text) == text
