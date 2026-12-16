"""Project local physical strength sets into Weight x Reps rows."""

from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from training_sync.domain.training import ParsedSetLine, ParsedTrainingDay, SetEffort

WEIGHT_X_REPS_SET_TYPE = 0


@dataclass(frozen=True)
class EffortProjection:
    rows: list[dict[str, Any]]
    diagnostics: list[str]


def project_effort(day: ParsedTrainingDay) -> list[EffortProjection]:
    """Return one ordered provider projection per exercise occurrence."""
    projected: list[EffortProjection] = []
    for exercise in day.exercises:
        physical: list[tuple[ParsedSetLine, float | None, bool]] = []
        diagnostics: list[str] = []
        ordinal = 0
        for line in exercise.sets:
            if line.set_type != WEIGHT_X_REPS_SET_TYPE:
                continue
            _uniform_repetition_count(line.reps)
            for reps in line.reps:
                ordinal += 1
                effort = line.effort
                rpe, disposition = _project_value(effort)
                if line.role == "warmup":
                    rpe, disposition = None, "omitted (warm-up role is not represented by WxR)"
                elif line.row_effort is not None:
                    rpe = None
                    disposition = "omitted (historical RPE is row-scoped, not attributable to a physical set)"
                elif effort is None:
                    disposition = "effort missing; no RPE projected"
                physical.append((
                    ParsedSetLine(
                        weight_kg=line.weight_kg,
                        reps=(reps,),
                        uses_bodyweight=line.uses_bodyweight,
                        set_type=line.set_type,
                        comment=line.comment,
                    ),
                    rpe,
                    line.effort is None and line.row_effort is None and line.role is None,
                ))
                diagnostics.append(f"{exercise.name} set {ordinal}: {disposition}")

        rows: list[dict[str, Any]] = []
        index = 0
        while index < len(physical):
            set_line, rpe, can_consolidate = physical[index]
            row = {
                "w": _weight_payload(set_line),
                "r": set_line.reps[0],
                "s": 1,
                "type": WEIGHT_X_REPS_SET_TYPE,
            }
            if rpe is not None:
                row["rpe"] = rpe
                index += 1
            else:
                count = 1
                while index + count < len(physical):
                    next_line, next_rpe, next_can_consolidate = physical[index + count]
                    if (
                        not can_consolidate or not next_can_consolidate
                        or next_rpe is not None
                        or not _equivalent_unmarked(set_line, next_line)
                    ):
                        break
                    count += 1
                row["s"] = count
                index += count
            rows.append(row)
        projected.append(EffortProjection(rows, diagnostics))
    return projected


def _project_value(effort: SetEffort | None) -> tuple[float | None, str]:
    if effort is None:
        return None, ""
    if effort.kind != "exact":
        return None, "omitted (lower-bound effort is not an exact provider value)"
    value = Decimal(str(effort.value))
    candidate = Decimal(10) - value if effort.metric == "rir" else value
    if candidate < 1 or candidate > 10 or candidate * 2 != (candidate * 2).to_integral_value():
        reason = "RIR" if effort.metric == "rir" else "historical RPE"
        return None, f"omitted ({reason} is outside WxR's exact 1–10 half-step range)"
    if effort.metric == "rir":
        return float(candidate), f"converted exact RIR {value:g} to RPE {candidate:g}"
    return float(candidate), f"retained historical set RPE {candidate:g}"


def _uniform_repetition_count(reps: tuple[int, ...]) -> tuple[int, int]:
    counts = Counter(reps)
    if len(counts) != 1:
        raise ValueError(
            "different repetition counts must use one line per physical set; "
            "do not consolidate them"
        )
    return next(iter(counts.items()))


def _weight_payload(set_line: ParsedSetLine) -> dict[str, Any]:
    payload = {"v": set_line.weight_kg, "lb": 0}
    if set_line.uses_bodyweight:
        payload["usebw"] = 1
    return payload


def _equivalent_unmarked(left: ParsedSetLine, right: ParsedSetLine) -> bool:
    return (
        left.weight_kg == right.weight_kg
        and left.uses_bodyweight == right.uses_bodyweight
        and left.reps == right.reps
        and left.role is None
        and right.role is None
        and left.comment == right.comment
    )
