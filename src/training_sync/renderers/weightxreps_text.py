"""Parser for Weight x Reps-compatible text blocks."""

import base64
import re
from decimal import Decimal

from training_sync.domain.activity_classification import classify_activity_type
from training_sync.domain.training import (
    ParsedExercise,
    ParsedSetLine,
    ParsedTrainingDay,
    SetEffort,
)

DISTANCE_UNIT_KILOMETERS = "km"
_DURATION_PREFIX = "@ Duration: "
_COMMENT_FIELD = "~c~"
_DISTANCE_PATTERN = re.compile(r"^(?P<distance>\d+(?:\.\d+)?)\s*(?P<unit>km)$")


def render_strength_text(day: ParsedTrainingDay) -> str | None:
    """Render the parseable strength/body-weight subset of a training day."""

    strength_exercises = [
        exercise
        for exercise in day.exercises
        if all(set_line.set_type == 0 for set_line in exercise.sets)
    ]
    if day.body_weight_kg is None and not strength_exercises:
        return None

    lines = [day.date]
    if day.body_weight_kg is not None:
        lines.append(f"@ {day.body_weight_kg:g} bw")
    for exercise in strength_exercises:
        lines.extend(("", f"#{exercise.name}"))
        lines.extend(_render_strength_set_line(set_line) for set_line in exercise.sets)
    return "\n".join(lines)


def validate_strength_round_trip(day: ParsedTrainingDay) -> None:
    """Reject preserved state that the daily strength grammar would alter."""

    expected = ParsedTrainingDay(
        date=day.date,
        body_weight_kg=day.body_weight_kg,
        exercises=[
            exercise
            for exercise in day.exercises
            if all(set_line.set_type == 0 for set_line in exercise.sets)
        ],
    )
    rendered = render_strength_text(expected)
    observed = (
        parse_weightxreps_text(rendered)
        if rendered is not None
        else ParsedTrainingDay(date=day.date, body_weight_kg=None)
    )
    if observed != expected:
        raise ValueError(
            "Remote strength snapshot is unrepresentable by the daily grammar "
            f"without round-trip loss: expected={expected!r}, observed={observed!r}"
        )


def _terminal_suffix(set_line: ParsedSetLine) -> str:
    effort = set_line.effort or set_line.row_effort
    if effort is not None and effort.metric == "rpe":
        suffix = f" @{effort.value:g} rpe"
    elif set_line.effort is not None and set_line.effort.kind == "lower_bound":
        suffix = f" @{set_line.effort.value:g}+ rir"
    elif set_line.effort is not None:
        suffix = f" @{set_line.effort.value:g} rir"
    else:
        suffix = ""
    if set_line.role == "warmup":
        suffix += " @warmup"
    return suffix


def _comment_needs_encoding(set_line: ParsedSetLine, weight: str, reps: str) -> bool:
    if not set_line.comment:
        return False
    raw_line = f"{weight} x {reps} {set_line.comment}{_terminal_suffix(set_line)}"
    try:
        parsed = _parse_set_line(raw_line)
    except ValueError:
        return True
    return (
        parsed.comment != set_line.comment
        or parsed.effort != set_line.effort
        or parsed.row_effort != set_line.row_effort
        or parsed.role != set_line.role
    )


def _render_strength_set_line(set_line: ParsedSetLine) -> str:
    weight = "BW" if set_line.uses_bodyweight else f"{set_line.weight_kg:g}kg"
    reps = ", ".join(str(rep) for rep in set_line.reps)
    comment = set_line.comment
    if _comment_needs_encoding(set_line, weight, reps):
        encoded = base64.urlsafe_b64encode(comment.encode("utf-8")).decode("ascii").rstrip("=")
        suffix = _COMMENT_FIELD + encoded
    else:
        suffix = f" {comment}" if comment else ""
    suffix += _terminal_suffix(set_line)
    return f"{weight} x {reps}{suffix}"


def parse_weightxreps_text(
    text: str, *, line_offset: int = 0, decode_legacy_comments: bool = False
) -> ParsedTrainingDay:
    lines = [
        (line.strip(), index + line_offset)
        for index, line in enumerate(text.splitlines(), start=1)
    ]
    while lines and not lines[0][0]:
        lines.pop(0)
    while lines and not lines[-1][0]:
        lines.pop()
    date = lines[0][0].strip()
    body_weight = None
    exercises: list[ParsedExercise] = []
    current_name: str | None = None
    current_lines: list[tuple[str, int]] = []

    def finish_exercise() -> None:
        nonlocal current_name, current_lines
        if current_name is None:
            return
        exercise = _parse_exercise_block(
            current_name, current_lines, decode_legacy_comments=decode_legacy_comments
        )
        if exercise is not None:
            exercises.append(exercise)
        current_name = None
        current_lines = []

    for line, line_number in lines[1:]:
        if not line:
            continue
        if line.startswith("@ ") and current_name is None and line.endswith(" bw"):
            body_weight = float(line.removeprefix("@ ").removesuffix(" bw"))
            continue
        if line.startswith("#"):
            finish_exercise()
            current_name = line.removeprefix("#")
            continue
        if current_name is None:
            continue
        current_lines.append((line, line_number))

    finish_exercise()
    return ParsedTrainingDay(date=date, body_weight_kg=body_weight, exercises=exercises)


def _parse_exercise_block(
    name: str,
    numbered_lines: list[tuple[str, int]],
    *,
    decode_legacy_comments: bool = False,
) -> ParsedExercise | None:
    lines = [line for line, _ in numbered_lines]
    duration_line = next((line for line in lines if line.startswith(_DURATION_PREFIX)), None)
    if duration_line is None:
        parsed_sets = []
        physical_set_count = 0
        for line, line_number in numbered_lines:
            if line.startswith("@ "):
                continue
            try:
                parsed_set = _parse_set_line(
                    line, decode_legacy_comments=decode_legacy_comments
                )
                parsed_sets.append(parsed_set)
                physical_set_count += len(parsed_set.reps)
            except ValueError as error:
                raise ValueError(
                    f"Exercise {name!r}, set {physical_set_count + 1}, note line {line_number}: {error}. "
                    "Expected weight x reps with @0 rir, @ 1 rir, @4+ rir, "
                    "@N rpe, or @warmup"
                ) from error
        return ParsedExercise(name=name, sets=parsed_sets)

    classification = classify_activity_type(name)
    if classification.local_only:
        return None
    name = classification.weightxreps_name
    if name is None:
        return None

    distance = None
    distance_unit = None
    comments: list[str] = []
    for line in lines:
        distance_match = _DISTANCE_PATTERN.fullmatch(line)
        if distance_match:
            distance = float(distance_match.group("distance"))
            distance_unit = distance_match.group("unit")
        elif line.startswith("@ ") and not line.startswith(_DURATION_PREFIX):
            comments.append(line.removeprefix("@ "))

    return ParsedExercise(
        name=name,
        sets=[
            ParsedSetLine(
                set_type=2 if distance is not None else 1,
                duration_ms=_parse_duration_ms(duration_line.removeprefix(_DURATION_PREFIX)),
                distance=distance,
                distance_unit=distance_unit,
                comment=" | ".join(comments) or None,
            )
        ],
    )


def _parse_duration_ms(value: str) -> int:
    hours_text, minutes_text, seconds_text = value.split(":", 2)
    total_seconds = (
        Decimal(hours_text) * 3600
        + Decimal(minutes_text) * 60
        + Decimal(seconds_text)
    )
    return int(total_seconds * 1000)


def _parse_set_line(line: str, *, decode_legacy_comments: bool = False) -> ParsedSetLine:
    parts = [part.strip() for part in line.split(" x ", 1)]
    if len(parts) != 2:
        raise ValueError(f"Unsupported set line: {line}")
    weight_part, reps_part = parts
    encoded_comment = None
    comment_field = re.match(
        r"^(?P<reps>[+-]?\d+(?:\s*,\s*[+-]?\d+)*)~c~(?P<value>[A-Za-z0-9_-]*)(?:\s+(?P<tail>.*))?$",
        reps_part,
    )
    if comment_field:
        try:
            encoded_comment = base64.urlsafe_b64decode(
                comment_field.group("value") + "=" * (-len(comment_field.group("value")) % 4)
            ).decode("utf-8")
        except (ValueError, UnicodeDecodeError) as error:
            raise ValueError("Malformed encoded comment") from error
        reps_part = comment_field.group("reps")
        if comment_field.group("tail"):
            reps_part += " " + comment_field.group("tail")
    legacy_comment = re.match(
        r"^(?P<reps>[+-]?\d+(?:\s*,\s*[+-]?\d+)*)\s+~comment~(?P<value>.*)$",
        reps_part,
    )
    decoded_legacy_comment = None
    if legacy_comment:
        raw_value = legacy_comment.group("value")
        if decode_legacy_comments:
            try:
                if not re.fullmatch(r"[A-Za-z0-9_-]+", raw_value):
                    raise ValueError
                decoded_legacy_comment = base64.b64decode(
                    raw_value + "=" * (-len(raw_value) % 4), altchars=b"-_", validate=True
                ).decode("utf-8")
            except (ValueError, UnicodeDecodeError) as error:
                raise ValueError("Malformed legacy encoded comment") from error
        else:
            try:
                decoded = base64.b64decode(
                    raw_value + "=" * (-len(raw_value) % 4), altchars=b"-_", validate=True
                ).decode("utf-8")
            except (ValueError, UnicodeDecodeError):
                decoded = ""
            if decoded.startswith("@") and _is_terminal_marker(decoded[1:], preceding=" "):
                decoded_legacy_comment = f"~comment~{raw_value}"
        if decoded_legacy_comment is not None:
            reps_part = legacy_comment.group("reps")
    suffix_parts = reps_part.split("@")
    terminal_start = None
    if len(suffix_parts) > 1 and _is_terminal_marker(
        suffix_parts[-1].strip(), preceding=suffix_parts[-2]
    ):
        terminal_start = len(suffix_parts) - 1
        while terminal_start > 1 and _is_terminal_marker(
            suffix_parts[terminal_start - 1].strip(),
            preceding=suffix_parts[terminal_start - 2],
        ):
            terminal_start -= 1

    effort = None
    role = None
    if terminal_start is not None:
        reps_and_comment = "@".join(suffix_parts[:terminal_start]).strip()
        marker_texts = [part.strip() for part in suffix_parts[terminal_start:]]
        if len(marker_texts) != 1:
            raise ValueError("A set may have only one terminal effort or role marker")
        kind, value = _parse_terminal_marker(marker_texts[0])
        if kind == "warmup":
            role = "warmup"
        else:
            effort = value
    else:
        if re.search(r"@[0-9]+,[0-9]+[ \t]+rir\s*$", reps_part, re.IGNORECASE):
            raise ValueError("Malformed RIR decimal; use a whole-number RIR")
        reps_and_comment = reps_part

    reps_match = re.fullmatch(
        r"([+-]?\d+(?:\s*,\s*[+-]?\d+)*)(?:\s+(.*))?",
        reps_and_comment,
    )
    if not reps_match:
        raise ValueError(f"Unsupported set line: {line}")
    reps_text, comment = reps_match.group(1), reps_match.group(2)
    if comment and comment.lstrip().startswith(","):
        raise ValueError(f"Unsupported set line: {line}")
    if encoded_comment is not None:
        if comment is not None:
            raise ValueError("Encoded comment field cannot be combined with a raw comment")
        comment = encoded_comment
    elif decoded_legacy_comment is not None:
        if comment is not None:
            raise ValueError("Legacy encoded comment cannot be combined with a raw comment")
        comment = decoded_legacy_comment
    reps = tuple(int(rep.strip()) for rep in reps_text.split(","))
    row_effort = None
    if len(reps) > 1 and (effort is not None or role == "warmup"):
        if effort is not None and effort.metric == "rpe":
            row_effort, effort = effort, None
        else:
            raise ValueError("Effort or warm-up is not supported on a consolidated set line")
    args = {"reps": reps, "comment": comment, "effort": effort, "row_effort": row_effort, "role": role}
    if weight_part.upper() == "BW":
        return ParsedSetLine(weight_kg=0.0, uses_bodyweight=True, **args)
    if weight_part.endswith("kg"):
        return ParsedSetLine(weight_kg=float(weight_part.removesuffix("kg")), **args)
    raise ValueError(f"Unsupported set line: {line}")


def _is_terminal_marker(segment: str, *, preceding: str) -> bool:
    value = segment.strip()
    if re.fullmatch(r"warmup", value, re.IGNORECASE):
        return True
    if re.fullmatch(r"[0-9]+\+?[ \t]+rir", value, re.IGNORECASE):
        return True
    if re.fullmatch(
        r"[\d+\-][\w.+\-]*(?:\s+[\d+\-][\w.+\-]*)*\s*rir",
        value,
        re.IGNORECASE,
    ):
        return True
    # Historical RPE requires whitespace before @ and retains Python Unicode \d/\s.
    return bool(
        preceding[-1:].isspace()
        and re.fullmatch(r"\d+(?:\.\d+)?\s*rpe", value, re.IGNORECASE)
    )


def _parse_terminal_marker(segment: str) -> tuple[str, SetEffort | None]:
    if re.fullmatch(r"warmup", segment, re.IGNORECASE):
        return "warmup", None
    rir = re.fullmatch(r"([0-9]+)(\+?)[ \t]+rir", segment, re.IGNORECASE)
    if rir:
        value = int(rir.group(1))
        if value > 999:
            raise ValueError("RIR must be between 0 and 999")
        return "rir", SetEffort(
            metric="rir",
            kind="lower_bound" if rir.group(2) else "exact",
            value=value,
        )
    rpe = re.fullmatch(r"(\d+(?:\.\d+)?)\s*rpe", segment, re.IGNORECASE)
    if rpe:
        return "rpe", SetEffort(metric="rpe", kind="exact", value=float(rpe.group(1)))
    raise ValueError(f"Malformed terminal effort/role marker @{segment}")
