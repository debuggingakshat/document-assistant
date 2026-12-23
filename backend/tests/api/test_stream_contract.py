import asyncio

import pytest

from app.api.chat import _safe_stream
from app.assistant.schemas import GroundedAnswer
from app.chat.streaming import format_ai_sdk_finish_part, format_ai_sdk_text_part
from app.grounding.validator import GroundingValidator

STOP = format_ai_sdk_finish_part()
TEXT = format_ai_sdk_text_part("résumé")


@pytest.mark.anyio
@pytest.mark.parametrize(
    "records",
    [
        [],
        [TEXT],
        [STOP],
        [format_ai_sdk_text_part("  "), STOP],
        [TEXT, STOP, STOP],
        [TEXT, STOP, TEXT],
        ["0:null\n", STOP],
        [TEXT, STOP, RuntimeError("private")],
    ],
)
async def test_invalid_producer_has_one_error_finish(records):
    async def parts():
        yield '2:[{"type":"user_message","messageId":"u"}]\n'
        yield '2:[{"type":"model_resolved","messageId":"a","actualModel":"test","requestedModel":"test","wasSwitched":false,"groundingFailed":false}]\n'
        for record in records:
            if isinstance(record, Exception):
                raise record
            yield record

    output = [part async for part in _safe_stream(parts())]
    assert [p for p in output if p.startswith("d:")] == [
        format_ai_sdk_finish_part("error")
    ]
    assert output[-2].startswith("3:") and "private" not in "".join(output)


@pytest.mark.anyio
async def test_cancellation_is_not_a_success_or_server_error():
    async def parts():
        yield '2:[{"type":"user_message","messageId":"u"}]\n'
        yield '2:[{"type":"model_resolved","messageId":"a","actualModel":"test","requestedModel":"test","wasSwitched":false,"groundingFailed":false}]\n'
        yield TEXT
        raise asyncio.CancelledError

    stream = _safe_stream(parts())
    await anext(stream)
    await anext(stream)
    assert await anext(stream) == TEXT
    with pytest.raises(asyncio.CancelledError):
        await anext(stream)


def test_blank_model_answer_is_withheld():
    result = GroundingValidator().validate(GroundedAnswer(answer="  "), [])
    assert not result.is_valid and result.sanitized_answer.strip()
