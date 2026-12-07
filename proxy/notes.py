from collections.abc import AsyncIterator

import httpx

import sarvam
from prompts import build_user_prompt

CHUNK_WORDS = 3_500
_TIMEOUT = httpx.Timeout(300.0)


def split_into_chunks(transcript: str, size: int = CHUNK_WORDS) -> list[str]:
    words = transcript.split()
    return [" ".join(words[start : start + size]) for start in range(0, len(words), size)]


def extract_headings(markdown: str) -> list[str]:
    return [line.lstrip("#").strip() for line in markdown.splitlines() if line.startswith("#")]


async def stream_notes(title: str, transcript: str) -> AsyncIterator[str]:
    """Yield the notes one part at a time. Raises SarvamError if a part fails."""
    chunks = split_into_chunks(transcript)
    covered: list[str] = []

    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        for number, chunk in enumerate(chunks, start=1):
            prompt = build_user_prompt(title, chunk, number, len(chunks), covered)
            text = await sarvam.generate(client, prompt)
            covered.extend(extract_headings(text))
            yield text + "\n\n"