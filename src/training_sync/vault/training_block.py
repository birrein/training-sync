"""Read and update the ## 🏃 Training section in daily notes."""

import re

TRAINING_HEADING = "## 🏃 Training"


def extract_training_section(note_text: str) -> str:
    start, end = _section_bounds(note_text)
    return note_text[start:end].strip()


def training_section_has_content(note_text: str) -> bool:
    return bool(extract_training_section(note_text).strip())


def append_training_section_content(note_text: str, new_content: str) -> str:
    """Insert new content without normalizing any existing note text or line endings."""
    addition = new_content.strip(" \t\r\n")
    if not addition:
        return note_text
    start, end = _section_bounds(note_text)
    existing = note_text[start:end]
    trailing = re.search(r"(?:\r?\n[ \t]*)*\Z", existing)
    insertion = start + (trailing.start() if trailing else len(existing))
    prior = note_text[start:insertion]
    newline = "\r\n" if "\r\n" in existing else "\n"
    separator = "" if not prior else newline * 2
    addition = addition.replace("\r\n", "\n").replace("\n", newline)
    return note_text[:insertion] + separator + addition + note_text[insertion:]


def replace_training_section(note_text: str, new_content: str) -> str:
    start, end = _section_bounds(note_text)
    prefix = note_text[:start]
    suffix = note_text[end:]
    content = new_content.strip()
    newline = "\r\n" if "\r\n" in note_text else "\n"
    return f"{prefix}{content}{newline}{newline}{suffix.lstrip(chr(10) + chr(13))}"


def _section_bounds(note_text: str) -> tuple[int, int]:
    heading_match = re.search(
        rf"(?m)^{re.escape(TRAINING_HEADING)}\r?$",
        note_text,
    )
    if heading_match is None:
        raise ValueError("Training section not found")

    content_start = heading_match.end()
    if note_text.startswith("\r\n", content_start):
        content_start += 2
    elif note_text[content_start:content_start + 1] == "\n":
        content_start += 1

    next_heading = re.search(r"(?m)^## ", note_text[content_start:])
    if next_heading is None:
        return content_start, len(note_text)

    return content_start, content_start + next_heading.start()
