"""Objective matching and effort overlay for preserved strength exercises."""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from training_sync.domain.training import (
    ParsedExercise,
    ParsedSetLine,
    ParsedTrainingDay,
)


@dataclass(frozen=True)
class StrengthReconciliation:
    preserved: ParsedTrainingDay
    provider_projection: ParsedTrainingDay


def reconcile_strength_exercises(
    date: str,
    local: ParsedTrainingDay,
    remote: ParsedTrainingDay,
    exercise_ids: dict[str, int | None],
) -> StrengthReconciliation:
    local_groups = _exercises_by_id(local.exercises, exercise_ids)
    remote_groups = _exercises_by_id(remote.exercises, exercise_ids)
    projected_by_local: dict[int, list[ParsedExercise]] = {}

    for exercise_id in local_groups.keys() & remote_groups.keys():
        local_occurrences = local_groups[exercise_id]
        remote_occurrences = remote_groups[exercise_id]
        if len(local_occurrences) != len(remote_occurrences):
            raise RuntimeError(
                f"Ambiguous exercise occurrence count for {date}, exercise {exercise_id}: "
                f"local={len(local_occurrences)}, remote={len(remote_occurrences)}"
            )
        projected_by_local[exercise_id] = []
        for occurrence, (local_exercise, remote_exercise) in enumerate(
            zip(local_occurrences, remote_occurrences, strict=True), start=1
        ):
            local_sets = _physical_sets(local_exercise)
            remote_sets = _physical_sets(remote_exercise, reject_row_effort=True)
            if len(local_sets) != len(remote_sets):
                _objective_divergence(date, exercise_id, occurrence)
            projected_sets = []
            for ordinal, (local_set, remote_set) in enumerate(
                zip(local_sets, remote_sets, strict=True), start=1
            ):
                if _objective(local_set) != _objective(remote_set):
                    _objective_divergence(date, exercise_id, occurrence, ordinal)
                _reconcile_effort(date, exercise_id, occurrence, ordinal, local_set, remote_set)
                remote_effort = remote_set.effort
                effort = local_set.effort
                if (
                    (effort is None or effort.kind == "lower_bound")
                    and local_set.role != "warmup"
                    and remote_effort is not None
                ):
                    effort = remote_effort
                projected_sets.append(
                    ParsedSetLine(
                        weight_kg=local_set.weight_kg,
                        reps=local_set.reps,
                        uses_bodyweight=local_set.uses_bodyweight,
                        set_type=local_set.set_type,
                        duration_ms=local_set.duration_ms,
                        distance=local_set.distance,
                        distance_unit=local_set.distance_unit,
                        comment=local_set.comment,
                        effort=effort,
                        role=local_set.role,
                    )
                )
            projected_by_local[exercise_id].append(
                ParsedExercise(name=local_exercise.name, sets=projected_sets)
            )

    preserved = list(local.exercises)
    projection = []
    occurrence_indexes: dict[int, int] = {}
    local_ids = set(local_groups)
    for exercise in local.exercises:
        exercise_id = _resolved_exercise_id(exercise.name, exercise_ids)
        if exercise_id not in projected_by_local:
            projection.append(exercise)
            continue
        index = occurrence_indexes.get(exercise_id, 0)
        projection.append(projected_by_local[exercise_id][index])
        occurrence_indexes[exercise_id] = index + 1
    remote_only = [
        exercise
        for exercise in remote.exercises
        if _resolved_exercise_id(exercise.name, exercise_ids) not in local_ids
    ]
    preserved.extend(remote_only)
    projection.extend(remote_only)

    body_weight = local.body_weight_kg if local.body_weight_kg is not None else remote.body_weight_kg
    return StrengthReconciliation(
        preserved=ParsedTrainingDay(date=date, body_weight_kg=body_weight, exercises=preserved),
        provider_projection=ParsedTrainingDay(
            date=date, body_weight_kg=body_weight, exercises=projection
        ),
    )


def _reconcile_effort(
    date: str,
    exercise_id: int,
    occurrence: int,
    ordinal: int,
    local: ParsedSetLine,
    remote: ParsedSetLine,
) -> None:
    remote_effort = remote.effort
    if remote.row_effort is not None:
        raise RuntimeError(
            f"Ambiguous grouped remote RPE for {date}, exercise {exercise_id}, "
            f"occurrence {occurrence}, set {ordinal}; cannot safely preserve it"
        )
    if (
        remote_effort is None
        or remote_effort.metric != "rpe"
        or remote_effort.value == 0
    ):
        return
    if local.role == "warmup":
        raise RuntimeError(
            f"Local warm-up conflicts with nonzero remote RPE for {date}, "
            f"exercise {exercise_id}, occurrence {occurrence}, set {ordinal}"
        )
    local_effort = local.effort
    if local_effort is None:
        return
    value = Decimal(str(remote_effort.value))
    if local_effort.metric == "rpe":
        compatible = Decimal(str(local_effort.value)) == value
    elif local_effort.kind == "exact":
        mapped = Decimal(10) - Decimal(str(local_effort.value))
        compatible = (
            Decimal(1) <= mapped <= Decimal(10)
            and mapped * 2 == (mapped * 2).to_integral_value()
            and mapped == value
        )
    else:
        compatible = Decimal(10) - value >= Decimal(str(local_effort.value))
    if not compatible:
        raise RuntimeError(
            f"Local and remote effort conflict for {date}, exercise {exercise_id}, "
            f"occurrence {occurrence}, set {ordinal}: local={local_effort!r}, remote RPE={value:g}"
        )


def _physical_sets(
    exercise: ParsedExercise, *, reject_row_effort: bool = False
) -> list[ParsedSetLine]:
    expanded = []
    for line in exercise.sets:
        if line.set_type != 0:
            continue
        if line.row_effort is not None and reject_row_effort:
            raise RuntimeError(
                f"Ambiguous grouped remote RPE on {exercise.name}; cannot safely attribute it"
            )
        expanded.extend(
            ParsedSetLine(
                weight_kg=line.weight_kg,
                reps=(reps,),
                uses_bodyweight=line.uses_bodyweight,
                set_type=line.set_type,
                comment=line.comment,
                effort=line.effort,
                role=line.role,
            )
            for reps in line.reps
        )
    return expanded


def _objective(line: ParsedSetLine) -> tuple[int, float, bool, int]:
    return (line.set_type, line.weight_kg, line.uses_bodyweight, line.reps[0])


def _objective_divergence(
    date: str, exercise_id: int, occurrence: int, ordinal: int | None = None
) -> None:
    suffix = f", set {ordinal}" if ordinal is not None else ""
    raise RuntimeError(
        f"Local and remote objective sequence diverge for {date}, exercise {exercise_id}, "
        f"occurrence {occurrence}{suffix}"
    )


def _exercises_by_id(
    exercises: Sequence[ParsedExercise], exercise_ids: dict[str, int | None]
) -> dict[int, list[ParsedExercise]]:
    grouped: dict[int, list[ParsedExercise]] = {}
    for exercise in exercises:
        grouped.setdefault(_resolved_exercise_id(exercise.name, exercise_ids), []).append(exercise)
    return grouped


def _resolved_exercise_id(name: str, exercise_ids: dict[str, int | None]) -> int:
    exercise_id = exercise_ids.get(name)
    if exercise_id is None:
        raise RuntimeError(f"Exercise id resolution missing: {name}")
    return exercise_id
