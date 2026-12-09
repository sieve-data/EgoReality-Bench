"""Pin SDK requests and accounting for the configured benchmark models, offline."""

import dataclasses
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import pytest
from google.genai import types
from openai.types.responses import ResponseCompletedEvent, ResponseTextDeltaEvent
from pydantic import BaseModel

from egoreality.generation.clients import Credentials, make_client
from egoreality.generation.config import load_config
from egoreality.providers.base import FrameSequence, TimestampedJpeg
from egoreality.providers.gemini import GeminiGenerationSettings
from egoreality.providers.pool import ClientMeta

ROOT = Path(__file__).resolve().parents[1]
CONFIGS = sorted((ROOT / "configs").rglob("*.json"))
PINS = Path(__file__).with_name("provider_request_hashes.json")


class Answer(BaseModel):
    ok: bool


async def stream(items):
    for item in items:
        yield item


def serialize(value):
    if isinstance(value, BaseModel):
        return value.model_dump(mode="python", exclude_none=True)
    if isinstance(value, type) and issubclass(value, BaseModel):
        return value.model_json_schema()
    if dataclasses.is_dataclass(value):
        return dataclasses.asdict(value)
    if isinstance(value, bytes):
        return value.hex()
    raise TypeError(type(value))


async def capture(config_path, streaming, structured, frames, judge=False):
    requests = []
    deltas, completed, raw = [], [], []
    payload = '{"ok":true}'
    details = NS(
        cached_tokens=20,
        cache_write_tokens=0,
        cache_creation_input_tokens=0,
        audio_tokens=0,
        model_extra={},
    )
    usage = NS(
        input_tokens=100,
        output_tokens=12,
        input_tokens_details=details,
        output_tokens_details=NS(reasoning_tokens=2),
        prompt_tokens=100,
        completion_tokens=12,
        prompt_tokens_details=details,
        completion_tokens_details=NS(reasoning_tokens=2),
        model_extra={"cost": 0.001},
    )

    async def respond(**kwargs):
        requests.append(("responses", kwargs))
        result = NS(output_text=payload, usage=usage, status="completed")
        if not kwargs.get("stream"):
            return result
        return stream(
            [
                ResponseTextDeltaEvent.model_construct(delta=payload),
                ResponseCompletedEvent.model_construct(response=result),
            ]
        )

    async def chat(**kwargs):
        requests.append(("chat", kwargs))
        if kwargs.get("stream"):
            return stream(
                [
                    NS(
                        choices=[NS(delta=NS(content=payload), finish_reason="stop")],
                        usage=usage,
                    )
                ]
            )
        return NS(
            choices=[NS(message=NS(content=payload), finish_reason="stop")], usage=usage
        )

    async def gemini(**kwargs):
        requests.append(("gemini", kwargs))
        return types.GenerateContentResponse(
            candidates=[
                types.Candidate(
                    content=types.Content(parts=[types.Part(text=payload)]),
                    finish_reason="STOP",
                )
            ],
            usage_metadata=types.GenerateContentResponseUsageMetadata(
                prompt_token_count=100,
                candidates_token_count=10,
                thoughts_token_count=2,
                cached_content_token_count=20,
            ),
        )

    async def gemini_stream(**kwargs):
        return stream([await gemini(**kwargs)])

    class SDK:
        def __init__(self, **kwargs):
            self.responses = NS(create=respond)
            self.chat = NS(completions=NS(create=chat))

        def with_options(self, **kwargs):
            return self

        async def close(self):
            pass

    class Pool:
        def __init__(self, **kwargs):
            self.client = NS(
                aio=NS(
                    models=NS(
                        generate_content=gemini, generate_content_stream=gemini_stream
                    )
                )
            )

        async def get_client(self):
            return self.client, ClientMeta("test", "global")

        async def record_status(self, *args):
            pass

        async def close(self):
            pass

    config = load_config(config_path)
    if judge:
        config = config.model_copy(update={"model": "gemini-3.7-flash"})
    with (
        patch("openai.AsyncOpenAI", SDK),
        patch("egoreality.providers.pool.ClientPool", Pool),
    ):
        client = make_client(config, Credentials({config.route: "test"}, "test"))
        if judge:
            client = client.bound(
                await client.pin(),
                generation_settings=GeminiGenerationSettings("HIGH", 0, 1024),
                json_schema=True,
            )
        result = await client.generate(
            media=FrameSequence([TimestampedJpeg(b"frame", 0, label="00:00")])
            if frames
            else None,
            prompt="Describe the clip.",
            system_instruction="Annotate precisely.",
            response_schema=Answer if structured else None,
            temperature=config.temperature,
            max_output_tokens=1024,
            prompt_last=True,
            on_text_delta=deltas.append if streaming else None,
            on_raw_response=raw.append,
            on_response_completed=lambda model, value: completed.append((model, value)),
        )
        await client.close()
    assert result.parsed == {"ok": True}
    assert raw == [payload]
    assert deltas == ([payload] if streaming else [])
    assert len(completed) == 1
    value = {
        "requests": requests,
        "result": result,
        "completed": completed,
        "deltas": deltas,
        "raw": raw,
    }
    encoded = json.dumps(value, sort_keys=True, default=serialize)
    return hashlib.sha256(encoded.encode()).hexdigest()


CASES = [
    (p, s, j, f, False)
    for p in CONFIGS
    for s in (False, True)
    for j in (False, True)
    for f in (False, True)
]
JUDGE_CONFIG = next(p for p in CONFIGS if load_config(p).route == "vertex")
CASES += [(JUDGE_CONFIG, s, True, False, True) for s in (False, True)]


def case_key(case):
    path, *options = case
    return str(path.relative_to(ROOT)) + ":" + ":".join(map(str, options))


@pytest.mark.parametrize("case", CASES, ids=case_key)
async def test_provider_request_and_usage(case):
    expected = json.loads(PINS.read_text())
    assert await capture(*case) == expected[case_key(case)]
