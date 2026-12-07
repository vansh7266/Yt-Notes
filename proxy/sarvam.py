import asyncio
import os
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


@dataclass(frozen=True)
class GenerationResult:
    """Generated Markdown text and token counts for a single chunk."""

    content: str
    input_tokens: int
    output_tokens: int
    total_tokens: int


async def generate(client: httpx.AsyncClient, user_prompt: str) -> GenerationResult:
    payload = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        "max_tokens": MAX_OUTPUT_TOKENS,
    }
    headers = {"api-subscription-key": os.environ["SARVAM_API_KEY"]}

    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = await client.post(API_URL, headers=headers, json=payload)
        except httpx.HTTPError:
            raise SarvamError("Could not reach the AI service.") from None
        if response.status_code in RETRY_STATUSES and attempt < MAX_ATTEMPTS:
            await asyncio.sleep(5 * attempt)
            continue
        if response.status_code == 402:
            raise SarvamError("The AI credits are used up.")
        if response.status_code >= 400:
            raise SarvamError(f"The AI service returned an error ({response.status_code}).")
        result = _extract_result(response.json(), user_prompt)
        if result is not None:
            return result
        if attempt == MAX_ATTEMPTS:
            raise SarvamError(
                "The model returned no text (its token budget may have been used up while thinking)."
            )
    raise SarvamError("The AI service did not return a response.")


def _to_non_negative_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return max(0, int(value))
    return None


def _extract_result(data: dict, user_prompt: str) -> GenerationResult | None:
    choice = data["choices"][0]
    content = (choice["message"].get("content") or "").strip()
    if not content:
        return None
    if choice.get("finish_reason") == "length":
        content += "\n\n> ⚠️ This part was cut off because it hit the length limit."

    usage = data.get("usage") or {}
    input_tokens = _to_non_negative_int(usage.get("prompt_tokens"))
    output_tokens = _to_non_negative_int(usage.get("completion_tokens"))
    total_tokens = _to_non_negative_int(usage.get("total_tokens"))

    if input_tokens is None:
        input_tokens = round(len(user_prompt.split()) * 1.3)
    if output_tokens is None:
        output_tokens = round(len(content.split()) * 1.3)
    if total_tokens is None:
        total_tokens = input_tokens + output_tokens

    return GenerationResult(
        content=content,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=total_tokens,
    )
