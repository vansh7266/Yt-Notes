from collections.abc import AsyncIterator
from dataclasses import dataclass

import httpx

import sarvam
from prompts import build_user_prompt
from sarvam import TokenUsage

CHUNK_WORDS = 2_500
_TIMEOUT = httpx.Timeout(30.0, read=300.0)


@dataclass
class UsageStats:
    """Mutable accumulator for token usage across streamed chunks."""

    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0


def split_into_chunks(transcript: str, size: int = CHUNK_WORDS) -> list[str]:
    words = transcript.split()
    return [" ".join(words[start : start + size]) for start in range(0, len(words), size)]


def extract_headings(markdown: str) -> list[str]:
    return [line.lstrip("#").strip() for line in markdown.splitlines() if line.startswith("#")]


async def stream_notes(
    title: str, transcript: str, stats: UsageStats | None = None
) -> AsyncIterator[str]:
    """Stream notes live token-by-token across chunks. Raises SarvamError on failure."""
    chunks = split_into_chunks(transcript)
    covered: list[str] = []

    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        for number, chunk in enumerate(chunks, start=1):
            prompt = build_user_prompt(title, chunk, number, len(chunks), covered)
            chunk_usage = TokenUsage()
            chunk_parts: list[str] = []

            async for delta in sarvam.stream_generate(client, prompt, usage_out=chunk_usage):
                chunk_parts.append(delta)
                yield delta

            if stats is not None:
                stats.input_tokens += chunk_usage.input_tokens
                stats.output_tokens += chunk_usage.output_tokens
                stats.total_tokens += chunk_usage.total_tokens

            covered.extend(extract_headings("".join(chunk_parts)))
            yield "\n\n"
