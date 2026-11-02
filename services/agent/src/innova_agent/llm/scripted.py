"""`ScriptedProvider`: a chat provider that replays a script (tests and evals only, no network).

Each step is a `ChatReply`, an exception (raised, as a provider error), or a function of the
messages so far that returns a `ChatReply` (to word a final answer from the tool messages). After
the last step it answers with an empty reply. `seen` keeps the messages of every call.
"""

from collections.abc import Callable, Sequence
from typing import Any

from innova_agent.llm.provider import ChatReply, Message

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
