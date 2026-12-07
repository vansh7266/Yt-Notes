import asyncio
import json
import os
from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx

from prompts import SYSTEM_PROMPT

API_URL = "https://api.sarvam.ai/v1/chat/completions"
MODEL = "sarvam-105b"
MAX_OUTPUT_TOKENS = 24_000
RETRY_STATUSES = {429, 503}
MAX_ATTEMPTS = 3


class SarvamError(Exception):
    """Sarvam could not return usable notes."""


@dataclass
class TokenUsage:
    """Token counts recorded for a single Sarvam API call."""

    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0


def _to_non_negative_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return max(0, int(value))
    return None


def _finalize_usage(usage: dict | None, user_prompt: str, content: str, out: TokenUsage) -> None:
    usage = usage or {}
    input_tokens = _to_non_negative_int(usage.get("prompt_tokens"))
    output_tokens = _to_non_negative_int(usage.get("completion_tokens"))
    total_tokens = _to_non_negative_int(usage.get("total_tokens"))

    if input_tokens is None:
        input_tokens = round(len(user_prompt.split()) * 1.3)
    if output_tokens is None:
        output_tokens = round(len(content.split()) * 1.3)
    if total_tokens is None:
        total_tokens = input_tokens + output_tokens

    out.input_tokens = input_tokens
    out.output_tokens = output_tokens
    out.total_tokens = total_tokens


async def stream_generate(
    client: httpx.AsyncClient,
    user_prompt: str,
    usage_out: TokenUsage | None = None,
) -> AsyncIterator[str]:
    """Stream notes tokens from Sarvam with medium reasoning and exact usage tracking."""
    payload = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        "max_tokens": MAX_OUTPUT_TOKENS,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    headers = {"api-subscription-key": os.environ["SARVAM_API_KEY"]}

    for attempt in range(1, MAX_ATTEMPTS + 1):
        yielded_parts: list[str] = []
        raw_usage: dict | None = None
        cut_off = False

        try:
            async with client.stream("POST", API_URL, headers=headers, json=payload) as response:
                if response.status_code in RETRY_STATUSES and attempt < MAX_ATTEMPTS:
                    await response.aread()
                    await asyncio.sleep(5 * attempt)
                    continue
                if response.status_code == 402:
                    await response.aread()
                    raise SarvamError("The AI credits are used up.")
                if response.status_code >= 400:
                    await response.aread()
                    raise SarvamError(
                        f"The AI service returned an error ({response.status_code})."
                    )

                async for line in response.aiter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        event = json.loads(data_str)
                    except ValueError:
                        continue

                    if isinstance(event.get("usage"), dict):
                        raw_usage = event["usage"]

                    choices = event.get("choices") or []
                    if not choices:
                        continue
                    choice = choices[0]
                    if choice.get("finish_reason") == "length":
                        cut_off = True
                    delta = choice.get("delta") or {}
                    text = delta.get("content")
                    if text:
                        yielded_parts.append(text)
                        yield text
        except httpx.HTTPError:
            if yielded_parts:
                raise SarvamError("Connection interrupted while streaming notes.") from None
            if attempt < MAX_ATTEMPTS:
                await asyncio.sleep(5 * attempt)
                continue
            raise SarvamError("Could not reach the AI service.") from None

        full_text = "".join(yielded_parts).strip()
        if not full_text:
            if attempt < MAX_ATTEMPTS:
                continue
            raise SarvamError(
                "The model returned no text (its token budget may have been used up while thinking)."
            )

        if cut_off:
            notice = "\n\n> ⚠️ This part was cut off because it hit the length limit."
            full_text += notice
            yield notice

        if usage_out is not None:
            _finalize_usage(raw_usage, user_prompt, full_text, usage_out)
        return

    raise SarvamError("The AI service did not return a response.")
