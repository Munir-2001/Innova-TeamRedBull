"""`ScriptedProvider` and `ScriptedExtractor`: providers that replay a script (tests and evals
only, no network).

`ScriptedProvider` (chat): each step is a `ChatReply`, an exception (raised, as a provider
error), or a function of the messages so far that returns a `ChatReply` (to word a final answer
from the tool messages). After the last step it answers with an empty reply. `seen` keeps the
messages of every call.
"""

import json
from collections.abc import Callable, Sequence
from typing import Any

from steps.shared.llm.provider import FAKE_READING, ChatReply, Message

Step = ChatReply | BaseException | Callable[[list[Message]], ChatReply]


class ScriptedProvider:
    def __init__(self, steps: Sequence[Step], model: str = "scripted") -> None:
        self.model = model
        self._steps = list(steps)
        self._next = 0
        self.seen: list[list[Message]] = []
        self.tools: list[dict[str, Any]] = []

    def chat(
        self, messages: list[Message], tools: list[dict[str, Any]], timeout_s: float
    ) -> ChatReply:
        self.seen.append([dict(m) for m in messages])
        self.tools = tools
        if self._next >= len(self._steps):
            return ChatReply()
        step = self._steps[self._next]
        self._next += 1
        if isinstance(step, BaseException):
            raise step
        if isinstance(step, ChatReply):
            return step
        return step(messages)


Reading = str | dict[str, Any] | BaseException
ExtractStep = Reading | Callable[[str], Reading]


class ScriptedExtractor:
    """A `JsonExtractor` that replays a script (tests only, no network).

    Each step answers one `extract_json` call: a JSON string, a dict (dumped to JSON), an
    exception (raised), or a function of the user prompt returning one of those. After the last
    step it answers `FAKE_READING`. `seen` keeps every user prompt, `seen_system` every system
    prompt.
    """

    def __init__(self, steps: Sequence[ExtractStep], model: str = "scripted") -> None:
        self.model = model
        self._steps = list(steps)
        self._next = 0
        self.seen: list[str] = []
        self.seen_system: list[str] = []

    def extract_json(self, system: str, user: str, schema: dict[str, Any], timeout_s: float) -> str:
        self.seen.append(user)
        self.seen_system.append(system)
        step: ExtractStep = FAKE_READING
        if self._next < len(self._steps):
            step = self._steps[self._next]
            self._next += 1
        answer = step(user) if callable(step) else step
        if isinstance(answer, BaseException):
            raise answer
        return answer if isinstance(answer, str) else json.dumps(answer)
