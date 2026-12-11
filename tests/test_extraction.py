"""Gemini extraction. Uses the real SDK with a fake transport, so nothing leaves this machine."""

import asyncio
import base64
import json
import logging
import re
from datetime import date
from pathlib import Path

import httpx
import pytest
from google import genai
from google.genai import types

from referee_report_agent import extraction, telegram_bot
from referee_report_agent.diagnosis import PROBLEMS
from referee_report_agent.extraction import (
    ExtractionError,
    GeminiReader,
    cost_usd,
    parse,
    response_schema,
)
from referee_report_agent.laws import SendOffReason
from referee_report_agent.models import Source
from referee_report_agent.preprocessing import PreparedImage
from referee_report_agent.settings import Settings

PAGES = [PreparedImage(b"page-one", 10, 10), PreparedImage(b"page-two", 10, 10, page=2)]


def reading(value=None, confidence="high", illegible=False):
    return {"value": value, "confidence": confidence, "illegible": illegible}


def answer(**send_off) -> dict:
    player = {
        "team": "home",
        "jersey_number": reading("7"),
        "name": reading("Testy McTestface"),
        "registration_id": reading(None, "low", illegible=True),
    }
    return {
        "match": {"game_number": reading("1042"), "venue": reading("  ", "low")},
        "players": [player],
        "cautions": [],
        "send_offs": [{"player": player, "minute": reading(63), "reason": reading("violent_conduct"), **send_off}],
        "officials": {},
    }


def read(handler, *models):
    """Run GeminiReader against `handler(request) -> httpx.Response`."""
    options = types.HttpOptions(httpx_async_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    reader = GeminiReader(genai.Client(api_key="fake", http_options=options), models or ["gemini-3.8-flash"])
    return asyncio.run(reader.read(PAGES))


def reply(text: str, finish="STOP") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "candidates": [{"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": finish}],
            "usageMetadata": {"promptTokenCount": 4000, "candidatesTokenCount": 900, "thoughtsTokenCount": 100},
        },
    )


# --- the request ---


def test_request_carries_every_page_the_prompt_and_the_schema():
    sent = {}

    def handler(request):
        sent.update(url=str(request.url), body=json.loads(request.content))
        return reply(json.dumps(answer()))

    read(handler)
    body = sent["body"]
    assert "gemini-3.8-flash:generateContent" in sent["url"] and "fake" not in sent["url"]  # key is not in the URL
    parts = [part for content in body["contents"] for part in content["parts"]]
    assert [base64.urlsafe_b64decode(part["inlineData"]["data"]) for part in parts] == [b"page-one", b"page-two"]
    assert "Never infer" in body["systemInstruction"]["parts"][0]["text"]
    assert body["generationConfig"]["responseJsonSchema"] == response_schema()


def test_schema_requires_every_field_and_hides_source():
    schema = response_schema()

    def walk(node):
        if isinstance(node, dict):
            if "$ref" in node:
                assert set(node) == {"$ref"}
                assert node["$ref"].removeprefix("#/$defs/") in schema["$defs"]
            if "properties" in node:
                assert "source" not in node["properties"]
                assert node["required"] == list(node["properties"])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(schema)
    assert "Source" not in schema["$defs"]


# --- the answer ---


def test_reads_a_sheet_and_reports_usage(caplog):
    caplog.set_level(logging.INFO)
    result = read(lambda request: reply(json.dumps(answer())))
    send_off = result.gamesheet.send_offs[0]
    assert send_off.reason.value is SendOffReason.VIOLENT_CONDUCT
    assert send_off.minute.value == 63
    assert "send_offs[0].player.registration_id" in result.gamesheet.doubtful()
    assert (result.usage.input_tokens, result.usage.output_tokens) == (4000, 1000)  # thinking counts as output
    assert "input_tokens=4000" in caplog.text
    assert "McTestface" not in caplog.text


def test_contradictory_readings_become_questions():
    sheet = parse(json.dumps(answer(minute=reading(63, illegible=True))))
    assert sheet.send_offs[0].minute.value is None and sheet.send_offs[0].minute.illegible
    assert sheet.match.venue.value is None  # blank text is not a value


def test_ai_cannot_claim_to_be_the_referee():
    sheet = parse(json.dumps(answer(minute={**reading(63, "low"), "source": "referee"})))
    assert sheet.send_offs[0].minute.source is Source.AI
    assert sheet.send_offs[0].minute.needs_referee


# --- failures ---


def test_schema_mismatch_does_not_leak_sheet_content():
    with pytest.raises(ExtractionError, match="send_offs.0.minute") as error:
        parse(json.dumps(answer(minute=reading("Testy McTestface"))))
    assert "McTestface" not in str(error.value)
    assert error.value.__suppress_context__


def test_invalid_json_is_an_extraction_error():
    with pytest.raises(ExtractionError, match="not valid JSON"):
        parse('{"match": ')


def test_truncated_answer_is_refused():
    with pytest.raises(ExtractionError, match="MAX_TOKENS"):
        read(lambda request: reply("{}", finish="MAX_TOKENS"))


def test_api_error_is_an_extraction_error():
    error = {"error": {"code": 403, "message": "bad key", "status": "PERMISSION_DENIED"}}
    with pytest.raises(ExtractionError, match="403 PERMISSION_DENIED"):
        read(lambda request: httpx.Response(403, json=error))


def test_network_failure_is_an_extraction_error():
    def handler(request):
        raise httpx.ConnectError("offline")

    with pytest.raises(ExtractionError, match="ConnectError"):
        read(handler)


def test_network_failure_through_the_sdks_own_transport():
    options = types.HttpOptions(base_url="http://127.0.0.1:9", timeout=3000)  # nothing listens on port 9
    reader = GeminiReader(genai.Client(api_key="fake", http_options=options), ["gemini-3.8-flash"])
    with pytest.raises(ExtractionError, match="could not reach Gemini"):
        asyncio.run(reader.read(PAGES))


# --- fallback models ---


def by_model(**outcomes):
    """A handler that answers by model name (a = first, b = second), and the list of models asked."""
    asked = []

    def handler(request):
        model = request.url.path.rpartition("/")[2].partition(":")[0]
        asked.append(model)
        outcome = outcomes[model]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    return handler, asked


def failure(code: int) -> httpx.Response:
    return httpx.Response(code, json={"error": {"code": code, "message": "no", "status": f"E{code}"}})


@pytest.mark.parametrize("first", [failure(503), failure(504), failure(429), failure(404), httpx.ReadTimeout("slow")])
def test_falls_back_to_the_next_model(first):
    handler, asked = by_model(a=first, b=reply(json.dumps(answer())))
    result = read(handler, "a", "b")
    assert asked == ["a", "b"]  # one attempt each, no retries of the overloaded model
    assert result.fallback and result.usage.model == "b"


def test_fallback_is_not_used_when_the_first_model_works():
    handler, asked = by_model(a=reply(json.dumps(answer())))
    assert not read(handler, "a", "b").fallback
    assert asked == ["a"]


def test_fallback_cannot_help_with_a_bad_key():
    handler, asked = by_model(a=failure(403))
    with pytest.raises(ExtractionError) as error:
        read(handler, "a", "b")
    assert error.value.problem == "gemini_key" and asked == ["a"]


def test_every_model_failing_names_them_all():
    handler, _ = by_model(a=failure(503), b=failure(429))
    with pytest.raises(ExtractionError, match="a: Gemini returned 503 E503; b: Gemini returned 429 E429") as error:
        read(handler, "a", "b", "a")
    assert error.value.problem == "gemini_busy"


def test_fallback_models_come_from_a_comma_separated_setting():
    assert Settings(_env_file=None, gemini_fallback_models="x, y,").gemini_fallback_models == ["x", "y"]
    assert Settings(_env_file=None, gemini_fallback_models="").gemini_fallback_models == []
    assert Settings(_env_file=None).gemini_fallback_models


# --- cost and settings ---


def test_cost_follows_the_price_change():
    assert cost_usd("gemini-3.8-flash", 1_000_000, 1_000_000, date(2026, 12, 31)) == pytest.approx(4.50)
    assert cost_usd("gemini-3.8-flash", 1_000_000, 1_000_000, date(2027, 1, 1)) == pytest.approx(9.00)
    assert cost_usd("some-new-model", 1, 1) is None


@pytest.mark.parametrize("key", [None, ""])
def test_no_reader_without_a_key(key):
    assert GeminiReader.from_settings(Settings(_env_file=None, gemini_api_key=key)) is None


def test_reader_is_built_from_settings():
    assert GeminiReader.from_settings(Settings(_env_file=None, gemini_api_key="fake")) is not None


# --- which problem it was, for the dashboard ---


@pytest.mark.parametrize(
    ("code", "message", "problem"),
    [
        (503, "high demand", "gemini_busy"),
        (429, "quota", "gemini_quota"),
        (403, "denied", "gemini_key"),
        (400, "API key not valid", "gemini_key"),
        (404, "no such model", "gemini_model"),
        (400, "bad schema", "gemini_error"),
    ],
)
def test_api_errors_are_classified(code, message, problem):
    body = {"error": {"code": code, "message": message, "status": "X"}}
    with pytest.raises(ExtractionError) as error:
        read(lambda request: httpx.Response(code, json=body))
    assert error.value.problem == problem


def test_every_problem_has_a_diagnosis():
    source = Path(extraction.__file__).read_text(encoding="utf-8") + Path(telegram_bot.__file__).read_text("utf-8")
    used = set(re.findall(r'(?:problem=|ExtractionError\(\s*|return |problem = )"([a-z_]+)"', source))
    assert "gemini_busy" in used and used <= set(PROBLEMS)
