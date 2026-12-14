"""Provider-neutral values for completed training activities.

These values deliberately carry only stable cross-provider concepts.  Provider
payloads and dense telemetry stay in their adapters or ``SourceArtifact``.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum


class LoadKind(StrEnum):
    MASS = "mass"
    BODYWEIGHT = "bodyweight"
    ASSISTANCE = "assistance"
    RESISTANCE = "resistance"
    NONE = "none"


class EffortScope(StrEnum):
    SET = "set"
    EXERCISE = "exercise"
    SESSION = "session"


@dataclass(frozen=True)
class Provenance:
    provider: str
    reference: str
    verified: bool = False
    derived_from: str | None = None


@dataclass(frozen=True)
class SourceArtifact:
    """Opaque source-file or provider-payload reference.

    ``reference`` is intentionally a locator, not the decoded provider payload.
    """

    kind: str
    reference: str
    content_type: str | None = None


@dataclass(frozen=True)
class Load:
    kind: LoadKind
    value: float | None = None
    unit: str | None = None

    def __post_init__(self) -> None:
        if self.kind is LoadKind.NONE:
            if self.value is not None or self.unit is not None:
                raise ValueError("A no-load set cannot include a value or unit")
        elif self.kind is LoadKind.BODYWEIGHT:
            if self.value is not None:
                raise ValueError("A bodyweight load cannot include a mass value")
        elif self.value is None:
            raise ValueError(f"{self.kind} load requires a value")

    @classmethod
    def bodyweight(cls) -> "Load":
        return cls(kind=LoadKind.BODYWEIGHT)

    @classmethod
    def none(cls) -> "Load":
        return cls(kind=LoadKind.NONE)


@dataclass(frozen=True)
class StrengthSet:
    order: int
    role: str
    reps: int | None
    load: Load


@dataclass(frozen=True)
class StrengthExercise:
    key: str
    name: str
    order: int
    sets: tuple[StrengthSet, ...]


@dataclass(frozen=True)
class StrengthWorkout:
    exercises: tuple[StrengthExercise, ...]


@dataclass(frozen=True)
class StrengthWorkoutImport:
    """Extracted strength evidence; it is not a completed activity."""

    date: str
    workout: StrengthWorkout
    provenance: Provenance
    title: str | None = None


# These retain the existing Weight x Reps grammar shape while their ownership
# moves out of the renderer.  The renderer re-exports them for compatibility.
@dataclass(frozen=True)
class SetEffort:
    """One typed, set-attached effort observation."""

    metric: str
    kind: str
    value: float

    def __post_init__(self) -> None:
        if self.metric not in {"rir", "rpe"}:
            raise ValueError("Set effort metric must be rir or rpe")
        if self.kind not in {"exact", "lower_bound"}:
            raise ValueError("Set effort kind must be exact or lower_bound")
        if self.metric == "rpe" and self.kind != "exact":
            raise ValueError("Historical RPE must be an exact value")
        if self.metric == "rir" and (
            not float(self.value).is_integer() or not 0 <= self.value <= 999
        ):
            raise ValueError("RIR must be a whole number between 0 and 999")


_RPE_UNSET = object()
_EFFORT_UNSET = object()


@dataclass(frozen=True, init=False)
class ParsedSetLine:
    weight_kg: float
    reps: tuple[int, ...]
    uses_bodyweight: bool
    set_type: int
    duration_ms: int | None
    distance: float | None
    distance_unit: str | None
    comment: str | None
    _effort_state: tuple[str, SetEffort] | None
    role: str | None

    def __init__(
        self,
        weight_kg: float = 0.0,
        reps: tuple[int, ...] = (),
        uses_bodyweight: bool = False,
        set_type: int = 0,
        duration_ms: int | None = None,
        distance: float | None = None,
        distance_unit: str | None = None,
        comment: str | None = None,
        rpe: float | None | object = _RPE_UNSET,
        *,
        effort: SetEffort | None | object = _EFFORT_UNSET,
        row_effort: SetEffort | None | object = _EFFORT_UNSET,
        role: str | None = None,
        _effort_state: tuple[str, SetEffort] | None | object = _EFFORT_UNSET,
    ) -> None:
        state = None if _effort_state is _EFFORT_UNSET else _effort_state
        set_effort = state[1] if state is not None and state[0] == "set" else None
        row_effort_value = state[1] if state is not None and state[0] == "row" else None
        explicit_effort = effort is not _EFFORT_UNSET
        explicit_row_effort = row_effort is not _EFFORT_UNSET

        if rpe is not _RPE_UNSET and (explicit_effort or explicit_row_effort):
            raise ValueError("Specify either legacy rpe or canonical effort, not both")
        if explicit_effort:
            if effort is not None and explicit_row_effort and row_effort is not None:
                raise ValueError("RPE must have only one canonical storage scope")
            set_effort = effort
            if effort is not None:
                row_effort_value = None
        if explicit_row_effort:
            row_effort_value = row_effort
            if row_effort is not None:
                set_effort = None

        if rpe is not _RPE_UNSET:
            current = set_effort or row_effort_value
            if rpe is None:
                if current is not None and current.metric == "rpe":
                    set_effort = None
                    row_effort_value = None
            elif current is not None:
                if current.metric != "rpe":
                    raise ValueError("Specify either legacy rpe or canonical effort, not both")
                replacement = SetEffort(metric="rpe", kind="exact", value=float(rpe))
                if row_effort_value is not None:
                    row_effort_value = replacement
                else:
                    set_effort = replacement
            elif _effort_state is not _EFFORT_UNSET and state is not None:
                raise ValueError("Specify either legacy rpe or canonical effort, not both")
            elif len(reps) > 1:
                row_effort_value = SetEffort(metric="rpe", kind="exact", value=float(rpe))
            else:
                set_effort = SetEffort(metric="rpe", kind="exact", value=float(rpe))

        if set_effort is not None and row_effort_value is not None:
            raise ValueError("RPE must have only one canonical storage scope")
        if row_effort_value is not None and (
            row_effort_value.metric != "rpe" or len(reps) <= 1
        ):
            raise ValueError("Historical row-scoped RPE cannot be narrowed to a physical set")
        if role not in {None, "warmup"}:
            raise ValueError("Completed set role must be warmup or unknown")
        if role == "warmup" and (set_effort is not None or row_effort_value is not None):
            raise ValueError("Warm-up sets cannot carry effort")

        canonical_state = (
            ("row", row_effort_value)
            if row_effort_value is not None
            else ("set", set_effort)
            if set_effort is not None
            else None
        )
        object.__setattr__(self, "weight_kg", weight_kg)
        object.__setattr__(self, "reps", reps)
        object.__setattr__(self, "uses_bodyweight", uses_bodyweight)
        object.__setattr__(self, "set_type", set_type)
        object.__setattr__(self, "duration_ms", duration_ms)
        object.__setattr__(self, "distance", distance)
        object.__setattr__(self, "distance_unit", distance_unit)
        object.__setattr__(self, "comment", comment)
        object.__setattr__(self, "_effort_state", canonical_state)
        object.__setattr__(self, "role", role)

    @property
    def effort(self) -> SetEffort | None:
        return self._effort_state[1] if self._effort_state and self._effort_state[0] == "set" else None

    @property
    def row_effort(self) -> SetEffort | None:
        return self._effort_state[1] if self._effort_state and self._effort_state[0] == "row" else None

    @property
    def set_effort(self) -> SetEffort | None:
        return self.effort

    @property
    def rpe(self) -> float | None:
        """Compatibility view for set RPE or historical consolidated-row RPE."""
        value = self.effort or self.row_effort
        return value.value if value and value.metric == "rpe" else None


@dataclass(frozen=True)
class ParsedExercise:
    name: str
    sets: list[ParsedSetLine] = field(default_factory=list)


@dataclass(frozen=True)
class ParsedTrainingDay:
    date: str
    body_weight_kg: float | None
    exercises: list[ParsedExercise] = field(default_factory=list)


@dataclass(frozen=True)
class EffortObservation:
    metric: str
    value: float
    scope: EffortScope
    provenance: Provenance
    exercise_key: str | None = None
    set_order: int | None = None

    def __post_init__(self) -> None:
        if self.scope is EffortScope.SESSION and (
            self.exercise_key is not None or self.set_order is not None
        ):
            raise ValueError("Session effort cannot identify an exercise or set")
        if self.scope is EffortScope.EXERCISE and self.exercise_key is None:
            raise ValueError("Exercise effort requires exercise_key")
        if self.scope is EffortScope.SET and (
            self.exercise_key is None or self.set_order is None
        ):
            raise ValueError("Set effort requires exercise_key and set_order")


@dataclass(frozen=True)
class CompletedActivity:
    key: str
    title: str
    activity_type: str
    local_start: datetime
    elapsed_duration_s: float
    active_duration_s: float | None
    provenance: Provenance
    objective_summary: Mapping[str, float | int | str] = field(default_factory=dict)
    strength: StrengthWorkout | None = None
    effort: tuple[EffortObservation, ...] = ()
    source_artifacts: tuple[SourceArtifact, ...] = ()


def promote_verified_strength_import(
    imported: StrengthWorkoutImport,
    *,
    activity_key: str,
    local_start: str | datetime,
    verified_garmin: Provenance,
) -> CompletedActivity:
    """Promote import evidence only after a verified Garmin read-back."""
    if verified_garmin.provider != "garmin" or not verified_garmin.verified:
        raise ValueError("Strength imports require verified Garmin read-back")
    start = datetime.fromisoformat(local_start) if isinstance(local_start, str) else local_start
    return CompletedActivity(
        key=activity_key,
        title=imported.title or "Strength",
        activity_type="strength_training",
        local_start=start,
        elapsed_duration_s=0,
        active_duration_s=None,
        provenance=verified_garmin,
        strength=imported.workout,
        source_artifacts=(
            SourceArtifact(kind="strength_import", reference=imported.provenance.reference),
        ),
    )
