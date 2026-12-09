import asyncio
import json
import logging
import time
from collections.abc import Mapping
from typing import Any
from typing import Literal
from typing import NotRequired
from typing import TypedDict

import httpx
from openai import AsyncOpenAI

from nephthys.utils.env import get_environ

type StructuredGuidance = str | dict[str, Any] | list[Any]

DEFAULT_BASE_URL = "https://ai.hackclub.com/proxy/v1"

# HACK_CLUB_AI_* are the old names, still read so existing deployments keep working
api_key = get_environ("AI_API_KEY") or get_environ("HACK_CLUB_AI_API_KEY")
base_url = (
    get_environ("AI_BASE_URL")
    or get_environ("HACK_CLUB_AI_BASE_URL")
    or DEFAULT_BASE_URL
).rstrip("/")

ai_client: AsyncOpenAI | None = (
    AsyncOpenAI(api_key=api_key, base_url=base_url) if api_key else None
)

FALLBACK_MODEL = get_environ("AI_FALLBACK_MODEL", "anthropic/claude-haiku-5.5")


def provider_routing(model: str) -> dict[str, Any]:
    """Extra request body that pins Anthropic models to Anthropic's own API
    (the Hack Club AI proxy passes it on to OpenRouter). Other models are
    routed as usual."""
    if model.startswith("anthropic/"):
        return {"provider": {"only": ["anthropic"], "allow_fallbacks": False}}
    return {}


HACK_CLUB_UP_URL = "https://ai.hackclub.com/up"
HEALTH_TTL = 60
HEALTH_TIMEOUT = 3
_health: tuple[float, bool] | None = None


async def ai_available() -> bool:
    """Whether the AI provider is reachable. Cached for HEALTH_TTL seconds."""
    global _health
    if not ai_client:
        return False
    now = time.monotonic()
    if _health is not None and now - _health[0] < HEALTH_TTL:
        return _health[1]
    try:
        if base_url == DEFAULT_BASE_URL:
            # Hack Club AI's /up reports 503 when it is out of credits or its
            # upstreams are failing; /models stays 200 in that case
            response = await _http_client.get(HACK_CLUB_UP_URL, timeout=HEALTH_TIMEOUT)
            up = response.status_code < 500
            if up:
                balance = response.json().get("balanceRemaining")
                up = response.json().get("status") != "down" and (
                    balance is None or balance > 0
                )
        else:
            response = await _http_client.get(
                f"{base_url}/models",
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=HEALTH_TIMEOUT,
            )
            up = response.status_code < 500
    except (httpx.HTTPError, ValueError):
        up = False
    if _health is None or _health[1] != up:
        logging.warning("AI provider is %s", "up" if up else "down")
    _health = (now, up)
    return up


class ChoiceQuestion(TypedDict):
    type: Literal["choice"]
    instructions: StructuredGuidance
    criteria: Mapping[str, StructuredGuidance | None]


class ChoiceAnswer(TypedDict):
    type: Literal["choice"]
    choice: str
    confidence: NotRequired[float]
    probabilities: NotRequired[dict[str, float]]


class DecisionsUsage(TypedDict):
    input_tokens: int
    output_tokens: int


class DecisionsResponse(TypedDict):
    model: str
    answers: dict[str, ChoiceAnswer]
    usage: DecisionsUsage


_http_client = httpx.AsyncClient(timeout=60)


async def decisions(
    model: str,
    state: str | dict | list,
    questions: dict[str, ChoiceQuestion],
) -> DecisionsResponse:
    """Asks Typesafe's Jev model (System One) to answer multiple-choice questions,
    falling back to a text model if Jev fails (e.g. out of credits)."""
    try:
        return await _jev_decisions(model, state, questions)
    except Exception as e:
        if not ai_client:
            raise
        logging.warning(f"Jev failed, falling back to {FALLBACK_MODEL}: {e}")
        return await _text_decisions(state, questions)


def parse_text_answers(
    content: str, questions: dict[str, ChoiceQuestion]
) -> dict[str, ChoiceAnswer]:
    """Reads the fallback model's JSON reply. Providers don't all honour the
    strict schema, so anything malformed is left out (callers treat a missing
    answer as "no match") instead of failing the whole request."""
    try:
        raw = json.loads(content)
    except ValueError:
        logging.warning(f"{FALLBACK_MODEL} didn't reply with JSON: {content[:200]!r}")
        return {}
    if isinstance(raw, dict) and isinstance(raw.get("answers"), dict):
        raw = raw["answers"]
    if not isinstance(raw, dict):
        logging.warning(
            f"{FALLBACK_MODEL} replied with {type(raw).__name__}, not an object"
        )
        return {}
    # With one question, some models answer it directly: {"choice": ..., "confidence": ...}
    if len(questions) == 1 and "choice" in raw and next(iter(questions)) not in raw:
        raw = {next(iter(questions)): raw}

    answers: dict[str, ChoiceAnswer] = {}
    for key, question in questions.items():
        value = raw.get(key)
        # A bare string is just the choice; there is no confidence to report
        if isinstance(value, str):
            value = {"choice": value}
        if not isinstance(value, dict):
            continue
        choice = value.get("choice")
        if not isinstance(choice, str) or choice not in question["criteria"]:
            logging.warning(
                f"{FALLBACK_MODEL} gave an invalid {key} choice: {choice!r}"
            )
            continue
        answer = ChoiceAnswer(type="choice", choice=choice)
        confidence = value.get("confidence")
        if isinstance(confidence, (int, float)) and not isinstance(confidence, bool):
            answer["confidence"] = min(max(float(confidence), 0.0), 1.0)
        answers[key] = answer
    return answers


async def _text_decisions(
    state: str | dict | list, questions: dict[str, ChoiceQuestion]
) -> DecisionsResponse:
    assert ai_client
    schema = {
        "type": "object",
        "properties": {
            key: {
                "type": "object",
                "properties": {
                    "choice": {"type": "string", "enum": list(q["criteria"])},
                    "confidence": {"type": "number"},
                },
                "required": ["choice", "confidence"],
                "additionalProperties": False,
            }
            for key, q in questions.items()
        },
        "required": list(questions),
        "additionalProperties": False,
    }
    response = await ai_client.chat.completions.create(
        model=FALLBACK_MODEL,
        messages=[
            {
                "role": "system",
                "content": "Answer each question by picking exactly one choice from its criteria, using only the state. "
                "Give confidence from 0 to 1 that the choice is right. Reply with JSON only.",
            },
            {
                "role": "user",
                "content": json.dumps({"state": state, "questions": questions}),
            },
        ],
        response_format={
            "type": "json_schema",
            "json_schema": {"name": "decisions", "strict": True, "schema": schema},
        },
        temperature=0,
        extra_body=provider_routing(FALLBACK_MODEL),
    )
    content = response.choices[0].message.content or "{}"
    usage = response.usage
    return {
        "model": FALLBACK_MODEL,
        "answers": parse_text_answers(content, questions),
        "usage": {
            "input_tokens": usage.prompt_tokens if usage else 0,
            "output_tokens": usage.completion_tokens if usage else 0,
        },
    }


async def _jev_decisions(
    model: str,
    state: str | dict | list,
    questions: dict[str, ChoiceQuestion],
) -> DecisionsResponse:
    """Hack Club AI proxies this at `<AI_BASE_URL>/jev/systemone`.
    Raises `httpx.HTTPStatusError` on API error."""
    if not api_key:
        raise RuntimeError("AI_API_KEY is not set")
    for attempt in range(3):
        try:
            response = await _http_client.post(
                f"{base_url}/jev/systemone",
                headers={"Authorization": f"Bearer {api_key}"},
                json={"model": model, "state": state, "questions": questions},
            )
        except httpx.TransportError:
            if attempt == 2:
                raise
        else:
            if response.status_code < 500 or attempt == 2:
                break
        await asyncio.sleep(0.5 * 2**attempt)
    else:
        raise RuntimeError("unreachable")
    response.raise_for_status()
    return response.json()
