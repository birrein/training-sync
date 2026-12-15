"""Preview Weight x Reps rows from a vault daily note."""

from pathlib import Path
from typing import Any

from training_sync.renderers.weightxreps_text import (
    ParsedTrainingDay,
    parse_weightxreps_text,
)
from training_sync.vault.daily import daily_note_path
from training_sync.vault.training_block import (
    TRAINING_HEADING,
    extract_training_section,
)
from training_sync.weightxreps.exercise_mapping import ExerciseMapping
from training_sync.weightxreps.exercise_resolution import resolve_exercise_ids
from training_sync.weightxreps.jeditor import build_jeditor_rows


def preview_weightxreps_day_from_vault(
    vault_root: Path,
    date: str,
    exercise_ids: dict[str, int],
    exercise_mappings: list[ExerciseMapping] | None = None,
    catalog_source: str = "partial_jeditor",
    diagnostics: list[str] | None = None,
) -> list[dict[str, Any]]:
    parsed = load_weightxreps_day_from_vault(vault_root, date)
    resolved_exercise_ids = resolve_exercise_ids(
        date=date,
        exercise_names=[exercise.name for exercise in parsed.exercises],
        local_mappings=exercise_mappings or [],
        remote_exercise_ids=exercise_ids,
        catalog_source=catalog_source,
    )
    return build_jeditor_rows(parsed, resolved_exercise_ids, diagnostics=diagnostics)


def load_weightxreps_day_from_vault(vault_root: Path, date: str) -> ParsedTrainingDay:
    note_path = daily_note_path(vault_root, date)
    if not note_path.exists():
        raise FileNotFoundError(f"Daily note not found: {note_path}")

    note_text = note_path.read_text(encoding="utf-8")
    return load_weightxreps_day_from_text(note_text, date)


def load_weightxreps_day_from_text(note_text: str, date: str) -> ParsedTrainingDay:
    """Decode one already-read daily-note snapshot without reopening its path."""
    training_section = extract_training_section(note_text)
    heading_start = note_text.find(TRAINING_HEADING)
    section_start = note_text.find(training_section, heading_start + len(TRAINING_HEADING))
    section_line_offset = note_text[:section_start].count("\n")
    parsed_blocks = [
        parse_weightxreps_text(text_block, line_offset=section_line_offset + block_line_offset)
        for text_block, block_line_offset in _extract_text_blocks_with_offsets(training_section)
    ]
    parsed_date = parsed_blocks[0].date
    if any(block.date != parsed_date for block in parsed_blocks[1:]):
        raise ValueError("Training text blocks contain different dates")
    body_weights = [
        block.body_weight_kg
        for block in parsed_blocks
        if block.body_weight_kg is not None
    ]
    if any(body_weight != body_weights[0] for body_weight in body_weights[1:]):
        raise ValueError("Training text blocks contain different body weights")
    return ParsedTrainingDay(
        date=parsed_date,
        body_weight_kg=body_weights[0] if body_weights else None,
        exercises=[
            exercise
            for block in parsed_blocks
            for exercise in block.exercises
        ],
    )


def _extract_text_blocks(markdown: str) -> list[str]:
    return [block for block, _ in _extract_text_blocks_with_offsets(markdown)]


def _extract_text_blocks_with_offsets(markdown: str) -> list[tuple[str, int]]:
    fence = "```text"
    blocks: list[tuple[str, int]] = []
    search_start = 0
    while True:
        start = markdown.find(fence, search_start)
        if start == -1:
            break
        content_start = start + len(fence)
        end = markdown.find("```", content_start)
        if end == -1:
            raise ValueError("Training text block is not closed")
        content = markdown[content_start:end]
        leading_lines = len(content) - len(content.lstrip("\n \t"))
        line_offset = (
            markdown[:content_start].count("\n")
            + content[:leading_lines].count("\n")
        )
        blocks.append((content.strip(), line_offset))
        search_start = end + len("```")
    if not blocks:
        raise ValueError("Training text block not found")
    return blocks
