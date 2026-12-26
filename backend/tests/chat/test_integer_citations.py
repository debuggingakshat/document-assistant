"""Exercise Gemini's wire format without making a provider request."""

import json
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
from google import genai
from google.genai.types import HttpOptions
from pydantic_ai.models.google import GoogleModel
from pydantic_ai.providers.google import GoogleProvider

from app.assistant.agent import DocumentAgentDeps, create_document_agent
from app.retrieval.models import RetrievedPassage


@pytest.mark.anyio
@pytest.mark.parametrize(
    "first_draft",
    ["valid", "omitted", "unused", "missing_quote", "bad_keys", "figure", "surplus"],
)
async def test_gemini_integer_citations_round_trip(first_draft):
    passage = RetrievedPassage(
        chunk_id=uuid4(),
        document_id=uuid4(),
        ticker="AAPL",
        company_name="Apple",
        fiscal_year=2024,
        filing_type="10-K",
        filing_date="2024-11-01",
        chunk_index=0,
        text="Apple reported higher sales.",
        full_context_text="Apple reported higher sales.",
        rrf_score=0.1,
    )
    requests = []

    def respond(request):
        payload = json.loads(request.content)
        requests.append(payload)
        args = {
            "answer": [{"text": "Apple reported higher sales.", "citation_ids": [7]}],
            "citations": [
                {
                    "citation_id": 7,
                    "chunk_id": str(passage.chunk_id),
                    "ticker": "AAPL",
                    "fiscal_year": 2024,
                    "snippet": "@1",
                }
            ],
        }
        if len(requests) == 1 and first_draft in {"omitted", "unused"}:
            claim = args["answer"][0]
            if first_draft == "omitted":
                del claim["citation_ids"]
            else:
                claim["citation_ids"] = []
            source = args["citations"][0]
            args["citations"] = [dict(source, citation_id=i) for i in range(1, 10)]
        if len(requests) == 1:
            source = args["citations"][0]
            if first_draft == "missing_quote":
                del source["snippet"]
            if first_draft == "bad_keys":
                args["answer"][0]["citation_ids"] = list(range(1, 7))
                args["citations"] = [
                    dict(source, citation_id=i, snippet=f"@{i + 1}")
                    for i in range(1, 7)
                ]
            if first_draft in {"figure", "surplus"}:
                args["citations"].append(dict(source, citation_id=2))
            if first_draft == "figure":
                args["answer"][0]["text"] = "Apple reported sales of $42 million."
        call = {"name": "final_result", "args": args}
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {"role": "model", "parts": [{"functionCall": call}]},
                        "finishReason": "STOP",
                    }
                ]
            },
        )

    client = genai.Client(
        api_key="offline",
        http_options=HttpOptions(
            async_client_args={"transport": httpx.MockTransport(respond)}
        ),
    )
    try:
        model = GoogleModel(
            "gemini-3.5-flash-lite", provider=GoogleProvider(client=client)
        )
        result = await create_document_agent(model=model).run(
            "Apple sales?",
            deps=DocumentAgentDeps(retriever=Mock(), initial_passages=[passage]),
        )
    finally:
        await client.aio.aclose()
        client.close()
    assert len(requests) == (1 if first_draft in {"valid", "surplus"} else 2)
    if first_draft == "bad_keys":
        assert "Use only @N keys listed" in json.dumps(requests[1]["contents"][-1])
    if first_draft == "figure":
        feedback = json.dumps(requests[1]["contents"][-1])
        assert "Recheck figures cited with ID 7" in feedback
        assert "unused" not in feedback
    if first_draft == "missing_quote":
        assert "snippet" in json.dumps(requests[1]["contents"][-1])
    if first_draft == "unused":
        feedback = json.dumps(requests[1]["contents"][-1])
        assert "For each unused citation_id" in feedback
        assert "ID 1 ID 2 ID 3 ID 4 ID 5 and 4 more" in feedback
        assert "[^" not in feedback
    if first_draft == "omitted":
        assert "citation_ids" in json.dumps(requests[1]["contents"][-1])
    tools = requests[0]["tools"][0]["functionDeclarations"]
    output = next(tool for tool in tools if tool["name"] == "final_result")
    definitions = output["parameters_json_schema"]["$defs"]
    assert "citation_ids" in definitions["Claim"]["required"]
    reference = definitions["Claim"]["properties"]["citation_ids"]["items"]
    source = definitions["DraftCitation"]
    assert "citation_label" not in source["properties"]
    assert "snippet" in source["required"]
    assert "citation_id" in source["required"]
    for schema in (reference, source["properties"]["citation_id"]):
        assert schema["type"] == "integer"
        assert (schema["minimum"], schema["maximum"]) == (1, 2_147_483_647)
    assert "[^" not in json.dumps(requests[0]["systemInstruction"])
    assert result.output.answer == "Apple reported higher sales [^7]."
    assert len(result.output.citations) == 1
    assert result.output.citations[0].citation_label == "[^7]"
    assert result.output.citations[0].snippet == passage.text
