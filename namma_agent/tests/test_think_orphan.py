"""Qwen-style templates open <think> in the prompt: the reply has only </think>."""
from namma_agent.core.providers.openai_compat import _strip_think, _ThinkTagSplitter


def _split(chunks):
    text, think = [], []

    def retract():
        think.append("".join(text))
        text.clear()
    s = _ThinkTagSplitter(text.append, think.append, retract)
    for c in chunks:
        s.feed(c)
    s.flush()
    return "".join(text), "".join(think)


def test_unopened_close_tag_is_reasoning():
    assert _strip_think("17 times 23 is 391.\n</think>\n17 times 23 is 391.") == "17 times 23 is 391."
    assert _strip_think("<think>a</think>\nanswer") == "answer"
    assert _strip_think("plain answer") == "plain answer"


def test_stream_with_split_close_tag():
    text, think = _split(["Let me compute 17*23", " = 391.\n</th", "ink>\n", "It is 391."])
    assert text == "It is 391."
    assert think.startswith("Let me compute")


def test_stream_normal_tags_unchanged():
    text, think = _split(["<think>hmm", "</think>", "Answer </think> stays"])
    assert think == "hmm"
    assert text == "Answer </think> stays"


def test_stream_without_tags_passes_through():
    assert _split(["Hello ", "world"]) == ("Hello world", "")
