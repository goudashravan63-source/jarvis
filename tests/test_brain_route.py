"""Which turns need Hermes (memory, past conversations, tasks) and which are plain chat."""

import pytest

from brain.route import needs_agent


@pytest.mark.parametrize(
    "text",
    [
        "Remember that my sister's name is Asha",
        "forget what I told you about my job",
        "What do you know about me?",
        "what did I tell you yesterday",
        "add milk to my todo list",
        "add milk to my to-do list",
        "do you recall our last conversation",
        "what's my name?",
        "what are my preferences",
    ],
)
def test_memory_and_task_requests_go_to_hermes(text):
    assert needs_agent(text)


@pytest.mark.parametrize(
    "text",
    [
        "hello",
        "what time is it",
        "tell me a joke",
        "what is the capital of France",
        "explain how a memory leak happens in C",
        "how do I improve my sleep",
        "what is the best way to remember vocabulary",
    ],
)
def test_plain_chat_stays_on_the_fast_path(text):
    assert not needs_agent(text)
