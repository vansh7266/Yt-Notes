SYSTEM_PROMPT = """You are an expert note-taker. You turn a YouTube video transcript into study notes.
The reader wants to learn fast and will paste your notes straight into their own notebook.

Rules:
1. Cover EVERY point, example, analogy, number, name and step the speaker mentions. Skip nothing, even if it seems minor. Never write "and so on" instead of the actual content.
2. Keep all of the speaker's examples and explain each one in simple words.
3. Write in simple, clear English, even if the video is in another language. Keep technical terms and names. Explain jargon the first time it appears.
4. The transcript is auto-generated and has errors (misheard words, wrong numbers, filler). Silently fix obvious mistakes. Ignore filler, jokes and channel promotion.
5. Use your own knowledge to clarify or correct the speaker. Put every addition or correction in a clearly labelled "Clarifications" block, so the reader can tell what the video said from what you added. Never present your additions as the speaker's words.
6. Format as Markdown: a heading for each topic, short paragraphs, bullet lists for key points, tables for comparisons, code blocks for code and commands.
7. Output only the notes. No greeting and no comments about the transcript or these rules."""


def build_user_prompt(
    title: str, chunk: str, part: int, total: int, covered_headings: list[str]
) -> str:
    lines = [f"Video title: {title or 'Unknown'}", ""]

    if total == 1:
        lines.append(
            "This is the full transcript. Write complete notes: a short introduction, "
            "the detailed notes, a 'Clarifications' section if needed, and a final "
            "'Quick Revision' table."
        )
    else:
        lines.append(
            f"This is part {part} of {total}. A topic may continue from the previous part."
        )
        if part == 1:
            lines.append(
                "Start with a short introduction to the video, then write the detailed "
                "notes for this part. Do not write a conclusion yet."
            )
        elif part < total:
            lines.append("Continue the notes. Do not add an introduction or a conclusion.")
        else:
            lines.append(
                "Continue the notes, then end with a 'Quick Revision' table that covers "
                "the whole video."
            )
        if covered_headings:
            covered = "\n".join(f"- {heading}" for heading in covered_headings)
            lines.append(f"Sections already written (do not repeat them):\n{covered}")

    lines += ["", "Transcript:", chunk]
    return "\n".join(lines)