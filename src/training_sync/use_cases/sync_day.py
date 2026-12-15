"""Preflight-first orchestration for one-day synchronization."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from training_sync.domain.activity_classification import classify_activity_type
from training_sync.domain.garmin_activity import GarminActivity
from training_sync.domain.reconciliation import SyncScope
from training_sync.garmin.activity import decode_activity
from training_sync.renderers.garmin_daily import render_training_activities
from training_sync.renderers.weightxreps_text import (
    DISTANCE_UNIT_KILOMETERS,
    ParsedExercise,
    ParsedSetLine,
    ParsedTrainingDay,
    parse_weightxreps_text,
    render_strength_text,
    validate_strength_round_trip,
)
from training_sync.use_cases.strength_reconciliation import (
    StrengthReconciliation,
    reconcile_strength_exercises,
)
from training_sync.use_cases.weightxreps_preview import load_weightxreps_day_from_text
from training_sync.vault.daily import daily_note_path
from training_sync.vault.training_block import (
    append_training_section_content,
    extract_training_section,
    training_section_has_content,
)
from training_sync.weightxreps.client import remote_snapshot_matches_rows
from training_sync.weightxreps.exercise_mapping import ExerciseMapping
from training_sync.weightxreps.exercise_resolution import resolve_exercise_ids
from training_sync.weightxreps.jeditor import build_jeditor_rows

# The legacy command is deliberately not the "all configured" reconciliation.
SYNC_DAY_DEFAULT_SCOPE = SyncScope.targets(("vault", "weightxreps"))


@dataclass(frozen=True)
class SyncDependencies:
    garmin: Any
    weightxreps: Any
    vault_root: Path
    mappings: list[ExerciseMapping]
    user_id: int | None


@dataclass(frozen=True)
class SyncPlan:
    date: str
    activities: tuple[GarminActivity, ...]
    daily_path: Path
    original_daily: str
    original_daily_bytes: bytes
    updated_daily: str
    weightxreps_rows: tuple[dict[str, Any], ...]
    remote_snapshot: Any
    remote_is_noop: bool
    projection_diagnostics: tuple[str, ...]


@dataclass(frozen=True)
class SyncResult:
    date: str
    daily_path: Path
    activity_count: int
    weightxreps_verified: bool
    projection_diagnostics: tuple[str, ...]
    daily_noop: bool
    remote_noop: bool


class PartialSyncFailure(RuntimeError):
    def __init__(self, date: str, daily_path: Path, cause: Exception) -> None:
        self.date = date
        self.daily_path = daily_path
        self.cause = cause
        super().__init__(
            f"Partial sync failure for {date}: daily written to {daily_path}; "
            f"Weight x Reps failed: {cause}"
        )


def build_complete_training_day(
    date: str,
    preserved: ParsedTrainingDay,
    activities: Sequence[GarminActivity],
    *,
    preserved_activities: Sequence[ParsedExercise] = (),
    exercise_ids: dict[str, int | None] | None = None,
) -> ParsedTrainingDay:
    exercises = [
        exercise
        for exercise in preserved.exercises
        if all(set_line.set_type == 0 for set_line in exercise.sets)
    ]
    activity_exercises = list(preserved_activities)
    for activity in activities:
        exercise = _activity_exercise(activity)
        if exercise is None:
            continue
        matching = [
            index for index, existing in enumerate(activity_exercises)
            if _same_activity_objective(existing, exercise, exercise_ids)
        ]
        if len(matching) > 1:
            raise RuntimeError(
                f"Ambiguous remote cardio match for Garmin activity {activity.activity_id}"
            )
        if matching:
            activity_exercises[matching[0]] = exercise
        else:
            activity_exercises.append(exercise)
    return ParsedTrainingDay(
        date=date,
        body_weight_kg=preserved.body_weight_kg,
        exercises=exercises + activity_exercises,
    )


def _activity_exercise(activity: GarminActivity) -> ParsedExercise | None:
    exercise_name = _activity_exercise_name(activity.type_key)
    if exercise_name is None:
        return None
    has_distance = activity.distance_m is not None
    return ParsedExercise(
        name=exercise_name,
        sets=[
            ParsedSetLine(
                set_type=2 if has_distance else 1,
                duration_ms=activity.duration_ms,
                distance=activity.distance_m / 1000 if has_distance else None,
                distance_unit=DISTANCE_UNIT_KILOMETERS if has_distance else None,
                comment=_activity_comment(activity),
            )
        ],
    )


def _same_activity_objective(
    left: ParsedExercise,
    right: ParsedExercise,
    exercise_ids: dict[str, int | None] | None,
) -> bool:
    same_exercise = left.name == right.name
    if exercise_ids is not None:
        same_exercise = (
            exercise_ids.get(left.name) is not None
            and exercise_ids.get(left.name) == exercise_ids.get(right.name)
        )
    if not same_exercise or len(left.sets) != len(right.sets):
        return False
    return all(
        (old.set_type, old.duration_ms, old.distance, old.distance_unit)
        == (new.set_type, new.duration_ms, new.distance, new.distance_unit)
        for old, new in zip(left.sets, right.sets, strict=True)
    )


def _activity_exercise_name(type_key: str) -> str | None:
    return classify_activity_type(type_key).weightxreps_name


def _activity_comment(activity: GarminActivity) -> str:
    parts = [activity.name]
    metrics = (
        ("Avg HR", activity.average_hr, ""),
        ("Max HR", activity.max_hr, ""),
        ("Elev Gain", activity.elevation_gain_m, " m"),
        ("Avg Power", activity.average_power_w, " W"),
        ("Calories", activity.calories, ""),
        ("Training Load", activity.training_load, ""),
    )
    parts.extend(
        f"{label}: {value:g}{suffix}"
        for label, value, suffix in metrics
        if value is not None
    )
    return " | ".join(parts)


def preflight_sync_day(date: str, *, yes: bool, deps: SyncDependencies) -> SyncPlan:
    raw_activities = deps.garmin.get_activities_by_date(date, date)
    activities = tuple(
        sorted(
            (decode_activity(raw) for raw in raw_activities),
            key=lambda activity: (activity.start_time, activity.activity_id),
        )
    )
    if not activities:
        raise RuntimeError(f"No Garmin activities found for {date}")

    note_path = daily_note_path(deps.vault_root, date)
    if not note_path.exists():
        raise FileNotFoundError(f"Daily note not found: {note_path}")

    original_daily_bytes = note_path.read_bytes()
    original_daily = original_daily_bytes.decode("utf-8")
    training_section = extract_training_section(original_daily)
    if training_section_has_content(original_daily) and not yes:
        raise RuntimeError(f"Daily training section for {date} has content; rerun with --yes to replace it")

    local_preserved = (
        load_weightxreps_day_from_text(original_daily, date)
        if "```text" in training_section
        else ParsedTrainingDay(date=date, body_weight_kg=None)
    )
    activity_exercise_names = [
        exercise_name
        for activity in activities
        if (exercise_name := _activity_exercise_name(activity.type_key)) is not None
    ]
    remote_snapshot = deps.weightxreps.remote_day_snapshot(date)
    validate_strength_round_trip(remote_snapshot.preserved)
    if remote_snapshot.has_content and not yes:
        raise RuntimeError(f"Weight x Reps day {date} has content; rerun with --yes to replace it")

    if deps.user_id is not None:
        exercise_ids = deps.weightxreps.exercise_catalog(deps.user_id)
        catalog_source = "full_catalog"
    else:
        exercise_ids = deps.weightxreps.exercise_ids(date)
        catalog_source = "partial_jeditor"

    preserved_exercise_names = [
        exercise.name
        for day in (local_preserved, remote_snapshot.preserved)
        for exercise in day.exercises
    ]
    resolved_exercise_ids = resolve_exercise_ids(
        date=date,
        exercise_names=preserved_exercise_names + activity_exercise_names,
        local_mappings=deps.mappings,
        remote_exercise_ids=exercise_ids,
        catalog_source=catalog_source,
    )
    exercises_to_create = [
        name for name, exercise_id in resolved_exercise_ids.items()
        if exercise_id is None
    ]
    if exercises_to_create:
        raise RuntimeError(
            "Integrated sync cannot create Weight x Reps exercises: "
            + ", ".join(exercises_to_create)
        )
    strength_reconciliation = _reconcile_preserved_training_day(
        date,
        local_preserved,
        remote_snapshot.preserved,
        resolved_exercise_ids,
    )
    remote_activity_exercises = _activity_exercises(remote_snapshot.preserved)
    provider_day = build_complete_training_day(
        date,
        strength_reconciliation.provider_projection,
        activities,
        preserved_activities=remote_activity_exercises,
        exercise_ids=resolved_exercise_ids,
    )
    additions = _safe_missing_note_material(
        original_daily,
        training_section,
        date,
        local_preserved,
        remote_snapshot.preserved,
        activities,
        resolved_exercise_ids,
    )
    updated_daily = append_training_section_content(original_daily, "\n\n".join(additions))
    projection_diagnostics: list[str] = []
    rows = tuple(
        build_jeditor_rows(
            provider_day, resolved_exercise_ids, diagnostics=projection_diagnostics
        )
    )

    return SyncPlan(
        date=date,
        activities=activities,
        daily_path=note_path,
        original_daily=original_daily,
        original_daily_bytes=original_daily_bytes,
        updated_daily=updated_daily,
        weightxreps_rows=rows,
        remote_snapshot=remote_snapshot,
        remote_is_noop=remote_snapshot_matches_rows(remote_snapshot, list(rows)),
        projection_diagnostics=tuple(projection_diagnostics),
    )


def _reconcile_preserved_training_day(
    date: str,
    local: ParsedTrainingDay,
    remote: ParsedTrainingDay,
    exercise_ids: dict[str, int | None],
) -> StrengthReconciliation:
    if (
        local.body_weight_kg is not None
        and remote.body_weight_kg is not None
        and local.body_weight_kg != remote.body_weight_kg
    ):
        raise RuntimeError(
            f"Local and remote bodyweight diverge for {date}: "
            f"local={local.body_weight_kg:g}, remote={remote.body_weight_kg:g}"
        )
    return reconcile_strength_exercises(
        date,
        ParsedTrainingDay(date=date, body_weight_kg=local.body_weight_kg, exercises=_strength_exercises(local)),
        ParsedTrainingDay(date=date, body_weight_kg=remote.body_weight_kg, exercises=_strength_exercises(remote)),
        exercise_ids,
    )


def _strength_exercises(day: ParsedTrainingDay) -> list[ParsedExercise]:
    return [
        exercise
        for exercise in day.exercises
        if all(set_line.set_type == 0 for set_line in exercise.sets)
    ]


def _activity_exercises(day: ParsedTrainingDay) -> list[ParsedExercise]:
    return [
        exercise
        for exercise in day.exercises
        if exercise.sets and all(set_line.set_type in {1, 2} for set_line in exercise.sets)
    ]


def _safe_missing_note_material(
    original_note: str,
    training_section: str,
    date: str,
    local: ParsedTrainingDay,
    remote: ParsedTrainingDay,
    activities: Sequence[GarminActivity],
    exercise_ids: dict[str, int | None],
) -> list[str]:
    local_strength_ids = {
        _resolved_exercise_id(exercise.name, exercise_ids)
        for exercise in _strength_exercises(local)
    }
    missing_strength = [
        exercise
        for exercise in _strength_exercises(remote)
        if _resolved_exercise_id(exercise.name, exercise_ids) not in local_strength_ids
    ]
    missing_bodyweight = (
        remote.body_weight_kg
        if local.body_weight_kg is None
        else None
    )
    additions: list[str] = []
    missing_strength_day = ParsedTrainingDay(
        date=date,
        body_weight_kg=missing_bodyweight,
        exercises=missing_strength,
    )
    rendered_strength = render_strength_text(missing_strength_day)
    if rendered_strength is not None:
        additions.append(f"```text\n{rendered_strength}\n```")

    missing_activities = _missing_note_activities(training_section, date, activities)
    if missing_activities:
        additions.append(render_training_activities(date, missing_activities))
    newline = "\r\n" if "\r\n" in training_section else "\n"
    return [addition.replace("\n", newline) for addition in additions]


def _missing_note_activities(
    training_section: str,
    date: str,
    activities: Sequence[GarminActivity],
) -> list[GarminActivity]:
    existing_entries: list[tuple[str, str, ParsedExercise | None, str | None]] = []
    current_titles = {activity.name for activity in activities}
    entries = re.finditer(
        r"(?ms)^- (?P<title>[^\r\n]+)\r?\n(?P<body>.*?)(?=^- [^\r\n]*(?:\r?\n)|\Z)",
        training_section,
    )
    for entry in entries:
        code = re.search(
            r"```text[ \t]*\r?\n(?P<content>.*?)\r?\n```",
            entry.group("body"),
            re.DOTALL,
        )
        if code is None:
            if entry.group("title") in current_titles:
                raise RuntimeError(
                    f"Ambiguous existing Garmin entry {entry.group('title')!r}; cannot parse its generated span"
                )
            continue
        try:
            parsed = parse_weightxreps_text(code.group("content"))
        except ValueError as exc:
            if entry.group("title") in current_titles:
                raise RuntimeError(
                    f"Ambiguous existing Garmin entry {entry.group('title')!r}: {exc}"
                ) from exc
            continue
        tag = next(
            (line[1:] for line in code.group("content").splitlines() if line.startswith("#")),
            None,
        )
        exercise = _note_activity_objective(code.group("content"), tag)
        existing_entries.append((entry.group("title"), parsed.date, exercise, tag))

    consumed: set[int] = set()
    represented = [False] * len(activities)
    for activity_index, activity in enumerate(activities):
        exact_matches = [
            index
            for index, (title, entry_date, exercise, tag) in enumerate(existing_entries)
            if index not in consumed
            and title == activity.name
            and entry_date == date
            and _existing_activity_matches(activity, exercise, tag)
        ]
        if len(exact_matches) > 1:
            raise RuntimeError(
                f"Ambiguous existing Garmin entries for {activity.name!r}; cannot match by activity ID"
            )
        if exact_matches:
            consumed.add(exact_matches[0])
            represented[activity_index] = True

    missing = []
    for index, activity in enumerate(activities):
        if represented[index]:
            continue
        conflicting = [
            entry_index
            for entry_index, entry in enumerate(existing_entries)
            if entry_index not in consumed
            and entry[0] == activity.name
            and entry[1] == date
        ]
        if conflicting:
            raise RuntimeError(
                f"Ambiguous existing Garmin entry {activity.name!r}; objective differs from Garmin"
            )
        missing.append(activity)
    return missing


def _note_activity_objective(
    content: str, tag: str | None
) -> ParsedExercise | None:
    duration_match = re.search(
        r"(?m)^@ Duration: ([0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9])\r?$", content
    )
    if tag is None or duration_match is None:
        return None
    hours, minutes, seconds = duration_match.group(1).split(":")
    duration_ms = int(
        (Decimal(hours) * 3600 + Decimal(minutes) * 60 + Decimal(seconds)) * 1000
    )
    distance_match = re.search(
        r"(?m)^(?P<distance>[0-9]+(?:\.[0-9]+)?)km\r?$", content
    )
    distance = float(distance_match.group("distance")) if distance_match else None
    return ParsedExercise(
        name=tag,
        sets=[
            ParsedSetLine(
                set_type=2 if distance is not None else 1,
                duration_ms=duration_ms,
                distance=distance,
                distance_unit=DISTANCE_UNIT_KILOMETERS if distance is not None else None,
            )
        ],
    )


def _activity_note_objective(activity: GarminActivity) -> ParsedExercise:
    tag = classify_activity_type(activity.type_key).daily_tag
    exercise = _activity_exercise(activity)
    if exercise is not None:
        return ParsedExercise(name=tag, sets=exercise.sets)
    has_distance = activity.distance_m is not None
    return ParsedExercise(
        name=tag,
        sets=[
            ParsedSetLine(
                set_type=2 if has_distance else 1,
                duration_ms=activity.duration_ms,
                distance=activity.distance_m / 1000 if has_distance else None,
                distance_unit=DISTANCE_UNIT_KILOMETERS if has_distance else None,
            )
        ],
    )


def _existing_activity_matches(
    activity: GarminActivity,
    existing: ParsedExercise | None,
    existing_tag: str | None,
) -> bool:
    expected = _activity_note_objective(activity)
    return (
        existing_tag == classify_activity_type(activity.type_key).daily_tag
        and existing is not None
        and _same_activity_objective(existing, expected, None)
    )


def _resolved_exercise_id(name: str, exercise_ids: dict[str, int | None]) -> int:
    exercise_id = exercise_ids.get(name)
    if exercise_id is None:
        raise RuntimeError(f"Exercise id resolution missing: {name}")
    return exercise_id


def write_daily(plan: SyncPlan) -> None:
    updated_bytes = plan.updated_daily.encode("utf-8")
    if updated_bytes != plan.original_daily_bytes:
        plan.daily_path.write_bytes(updated_bytes)


def apply_sync_plan(plan: SyncPlan, *, deps: SyncDependencies) -> SyncResult:
    try:
        current_daily = plan.daily_path.read_bytes()
    except OSError as exc:
        raise RuntimeError(f"Cannot re-read daily note before apply: {exc}") from exc
    if current_daily != plan.original_daily_bytes:
        raise RuntimeError(
            f"Daily note changed after sync preflight for {plan.date}; no destinations were written"
        )
    try:
        current_remote = deps.weightxreps.remote_day_snapshot(plan.date)
    except Exception as exc:
        raise RuntimeError(
            f"Cannot re-read Weight x Reps day before apply for {plan.date}; "
            "no destinations were written"
        ) from exc
    if not _same_remote_snapshot(plan.remote_snapshot, current_remote):
        raise RuntimeError(
            f"Weight x Reps day changed after sync preflight for {plan.date}; "
            "no destinations were written"
        )
    write_daily(plan)
    rows = list(plan.weightxreps_rows)
    if plan.remote_is_noop:
        return SyncResult(
            date=plan.date,
            daily_path=plan.daily_path,
            activity_count=len(plan.activities),
            weightxreps_verified=True,
            projection_diagnostics=plan.projection_diagnostics,
            daily_noop=plan.updated_daily.encode("utf-8") == plan.original_daily_bytes,
            remote_noop=True,
        )
    try:
        deps.weightxreps.save_jeditor(rows)
        deps.weightxreps.verify_day(plan.date, rows)
    except Exception as cause:
        raise PartialSyncFailure(plan.date, plan.daily_path, cause) from cause
    return SyncResult(
        date=plan.date,
        daily_path=plan.daily_path,
        activity_count=len(plan.activities),
        weightxreps_verified=True,
        projection_diagnostics=plan.projection_diagnostics,
        daily_noop=plan.updated_daily.encode("utf-8") == plan.original_daily_bytes,
        remote_noop=False,
    )


def _same_remote_snapshot(planned: Any, current: Any) -> bool:
    planned_evidence = getattr(planned, "comparison_evidence", None)
    current_evidence = getattr(current, "comparison_evidence", None)
    if planned_evidence is not None or current_evidence is not None:
        return planned_evidence == current_evidence
    return (
        getattr(planned, "preserved", None) == getattr(current, "preserved", None)
        and getattr(planned, "has_content", None) == getattr(current, "has_content", None)
    )


def sync_day(date: str, *, yes: bool, deps: SyncDependencies) -> SyncResult:
    # The compatibility entry point intentionally has no Intervals dependency.
    plan = preflight_sync_day(date, yes=yes, deps=deps)
    return apply_sync_plan(plan, deps=deps)
