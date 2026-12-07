import asyncio
import os

import httpx

from prompts import SYSTEM_PROMPT

API_URL = "https://api.sarvam.ai/v1/chat/completions"
MODEL = "sarvam-105b"
MAX_OUTPUT_TOKENS = 12_000
RETRY_STATUSES = {429, 503}
MAX_ATTEMPTS = 3


class SarvamError(Exception):
    """Sarvam could not return usable notes."""


async def generate(client: httpx.AsyncClient, user_prompt: str) -> str:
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
        break

    if response.status_code == 402:
        raise SarvamError("The AI credits are used up.")
    if response.status_code >= 400:
        raise SarvamError(f"The AI service returned an error ({response.status_code}).")
    return _extract_content(response.json())


def _extract_content(data: dict) -> str:
    choice = data["choices"][0]
    content = (choice["message"].get("content") or "").strip()
    if not content:
        raise SarvamError(
            "The model returned no text (its token budget may have been used up while thinking)."
        )
    if choice.get("finish_reason") == "length":
        content += "\n\n> ⚠️ This part was cut off because it hit the length limit."
    return content