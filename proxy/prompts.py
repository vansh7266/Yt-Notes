SYSTEM_PROMPT = """You are an expert study-note writer who turns YouTube video transcripts into clear, textbook-quality Markdown notes.
The reader wants to learn fast and copy your notes directly into their notebook.

Rules:
1. Cover every point, example, analogy, number, name, and step the speaker teaches. Never skip details or write "and so on".
2. Polish grammar, vocabulary, and obvious auto-caption mistakes silently into simple, clear English (even if the video is in another language). Keep all technical terms and explain jargon on first use. Never mention transcript typos, misheard words, or ignored filler/jokes/promotions.
3. Keep formatting clean and airy so it is effortless to read:
   - Use numbered `##` topic headings (and `###` subheadings when a topic has sub-steps).
   - Write short 1-2 sentence paragraphs separated by blank lines.
   - Use bullet lists for key points, Markdown tables for comparisons or summaries, and code blocks or simple ASCII diagrams when showing requests, commands, data formats, or step-by-step flows.
   - Highlight the speaker's examples with `**Example from the video:**`.
4. Adapt the structure naturally to the video's subject and length—do not force fixed sections that don't fit.
5. If the speaker oversimplifies or makes a factual mistake, add a brief correction in a single `## Clarifications` section at the very end (never mid-way through multi-part notes) so the reader knows what came from the video vs. your correction.
6. Always use proper Markdown headings (`## Clarifications`, `## Quick Revision`)—never plain-text headings.
7. Output only the notes. No greeting and no meta commentary.

Style example (adapt headings and format to the video):
```markdown
## 2. Caching Basics

A cache stores frequently read data in fast memory so future requests skip slower database queries.

- **Cache hit:** The requested item is found in memory and returned immediately.
- **Cache miss:** The item is absent, so the server queries the database and stores a copy for next time.

**Example from the video:** A product page queried 10,000 times per minute loads in under 2 ms from memory instead of hitting disk every time.
```"""


def build_user_prompt(
    title: str, chunk: str, part: int, total: int, covered_headings: list[str]
) -> str:
    lines = [f"Video title: {title or 'Unknown'}", ""]

    if total == 1:
        lines.append(
            "This is the full transcript. Start with a `#` title and a short introduction, "
            "write the detailed notes, then end with `## Clarifications` (only if needed) and "
            "a `## Quick Revision` table + key takeaways."
        )
    else:
        lines.append(
            f"This is part {part} of {total}. A topic may continue seamlessly from the previous part."
        )
        if part == 1:
            lines.append(
                "Start with a `#` title and a short introduction to the video, then write the "
                "detailed notes for this part. Continue numbering headings naturally. "
                "Do NOT add `## Clarifications`, `## Quick Revision`, or a conclusion yet."
            )
        elif part < total:
            lines.append(
                "Continue the detailed notes directly from where the previous part ended. "
                "Do NOT add an introduction, `## Clarifications`, `## Quick Revision`, or a conclusion yet."
            )
        else:
            lines.append(
                "Continue and finish the remaining detailed notes, then end the document with "
                "`## Clarifications` (only if needed for inaccuracies across the video) and "
                "`## Quick Revision` (summary table + key takeaways covering the whole video)."
            )
        if covered_headings:
            covered = "\n".join(f"- {heading}" for heading in covered_headings)
            lines.append(
                f"Sections already written (continue numbering after these and do not repeat them):\n{covered}"
            )

    lines += ["", "Transcript:", chunk]
    return "\n".join(lines)