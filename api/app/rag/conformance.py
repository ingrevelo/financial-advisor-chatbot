"""
Conformance helpers for contract B (api/app/rag/contract.py).

For this repository's tests and for the API role's mock pipeline: drain a
pipeline's stream with `collect_events`, then check the event order with
`validate_event_stream`.

    events = asyncio.run(collect_events(pipeline, "What were Apple's net sales?"))
    validate_event_stream(events)  # raises ContractViolation naming the invariant

Owner: RAG pipeline role.
"""

from collections.abc import Sequence
from typing import get_args

from app.rag.contract import (
    AnswerType,
    ConversationTurn,
    Done,
    PipelineEvent,
    RagPipeline,
    RetrievalFilters,
    Sources,
    Token,
)


class ContractViolation(AssertionError):
    """A stream of events that breaks invariant I1, I2 or I3 of `RagPipeline`."""


def _kind(event: object) -> str:
    return type(event).__name__


def validate_event_stream(events: Sequence[PipelineEvent]) -> None:
    """Check that `events` follows the event order of contract B.

    - I1: the first event is a `Sources`, and it is the only one.
    - I2: every event between `Sources` and `Done` is a `Token`, and its `text` is a `str`.
    - I3: the last event is a `Done`, it is the only one, and its `answer_type` is one
      of the three `AnswerType` values.

    Raises:
        ContractViolation: the first broken invariant, with a message that starts
            with its label, for example "I3 violated: the stream has no Done event...".
    """
    if not events:
        raise ContractViolation(
            "I1 violated: the stream has no events; it must start with one Sources event"
        )
    if not isinstance(events[0], Sources):
        raise ContractViolation(
            f"I1 violated: the first event is {_kind(events[0])}, expected Sources"
        )
    sources_count = sum(isinstance(event, Sources) for event in events)
    if sources_count > 1:
        raise ContractViolation(
            f"I1 violated: the stream has {sources_count} Sources events; "
            "exactly one is allowed, first"
        )
    done_indexes = [index for index, event in enumerate(events) if isinstance(event, Done)]
    if not done_indexes:
        raise ContractViolation(
            "I3 violated: the stream has no Done event; it must end with exactly one Done"
        )
    if len(done_indexes) > 1:
        raise ContractViolation(
            f"I3 violated: the stream has {len(done_indexes)} Done events; "
            "exactly one is allowed, last"
        )
    if done_indexes[0] != len(events) - 1:
        raise ContractViolation(
            f"I3 violated: the Done event at index {done_indexes[0]} is not the last event; "
            "nothing may follow Done"
        )
    answer_type = events[-1].answer_type
    if answer_type not in get_args(AnswerType):
        raise ContractViolation(
            f"I3 violated: the Done event carries answer_type {answer_type!r}; "
            f"expected one of: {', '.join(get_args(AnswerType))}"
        )
    for index, event in enumerate(events[1:-1], start=1):
        if not isinstance(event, Token):
            raise ContractViolation(
                f"I2 violated: the event at index {index} is {_kind(event)}; "
                "only Token events may come between Sources and Done"
            )
        if not isinstance(event.text, str):
            raise ContractViolation(
                f"I2 violated: the text of the Token at index {index} is {_kind(event.text)}, "
                "expected str"
            )


async def collect_events(
    pipeline: RagPipeline,
    question: str,
    history: Sequence[ConversationTurn] = (),
    filters: RetrievalFilters | None = None,
) -> list[PipelineEvent]:
    """Iterate `pipeline.stream_answer(question, history, filters)` to the end.

    Returns the events in the order they arrived. It does not check them: pass
    the result to `validate_event_stream`. A `RagError` raised by the stream
    propagates unchanged.
    """
    return [event async for event in pipeline.stream_answer(question, history, filters)]
