# Planned Workout JSON Contract (`schema_version: 1`)

This document is the canonical reference for the versioned JSON input accepted by `training-sync garmin workout` (`preview`, `create`, `update`, and `calendar replace`).

Validated by `src/training_sync/domain/planned_workout.py`. Unknown fields are rejected.

## CLI workflow

```bash
# Recommended: validate JSON, resolve exercises, and inspect expanded steps (no Garmin write)
training-sync garmin workout preview workout.json

# Publish template and optionally schedule it on a local date (without --yes, acts as dry-run)
training-sync garmin workout create workout.json --date 2026-12-17 --yes

# Read back the saved Garmin template to verify groups, loads, reps, instructions, and rests
# (omit --summary to inspect the raw Garmin JSON DTO)
training-sync garmin workout show WORKOUT_ID --summary
```

`create --yes` runs the same schema and catalog validation before uploading, so `preview` is optional technically, but recommended to verify exercise mappings and repeat-group expansion before creating a template in Garmin Connect.

## Top-level fields

| Field | Required | Type / Values | Notes |
| --- | --- | --- | --- |
| `schema_version` | Yes | `1` (integer) | Must be `1`. |
| `key` | Yes | non-empty string | Stable idempotency key for the local journal. Changing a plan under an existing key is a conflict. |
| `name` | Yes | non-empty string | Workout title shown in Garmin Connect. |
| `sport` | Yes | `"strength_training"` \| `"cycling"` \| `"running"` | Determines whether `exercises` or `blocks` is required. |
| `context` | No | `"indoor"` \| `"outdoor"` | Optional. Conflicts with a disagreeing `indoor` boolean. |
| `indoor` | No | boolean | Shorthand for `context` (`true` → `"indoor"`, `false` → `"outdoor"`). |
| `date` | No | `"YYYY-MM-DD"` | Optional ISO date metadata. Scheduling on Garmin calendar still requires `--date` on `create`. |
| `warmup` | No | object | Optional generic top-level warm-up step (`until`, `seconds`/`meters`, optional `description`, optional `target`). Separate from exercise-specific strength approach sets. |
| `exercises` | If `strength_training` | non-empty array | Valid only for `strength_training`. Max 1,000 expanded physical sets per plan. |
| `blocks` | If `cycling`/`running` | non-empty array | Valid only for `cycling` or `running`. |
| `provenance` | No | any JSON value | Optional local metadata; excluded from execution hash. |

## Strength workouts (`exercises[]`)

Each entry in `exercises` accepts:

| Field | Required | Type / Values | Notes |
| --- | --- | --- | --- |
| `name` | Yes | non-empty string | Exercise name resolved via shared catalog/mappings and Garmin's public native catalog. |
| `garmin_name` | No | non-empty string | Explicit user-authorized Garmin override. |
| `description` | No | non-empty string | Appended to step notes (useful for execution cues). |
| `sets` | Yes | non-empty array | Ordered set definitions (see below). |
| `rest_between_sets` | Required if >1 set | termination (`time` or `lap`) | Rest between consecutive sets of this exercise. |
| `rest_after_exercise` | Yes | termination (`time` or `lap`) | Transition rest after the last set (replaces `rest_between_sets`, never additive). Also required after the final exercise for watch editing. |
| `sides` | No | `["left", "right"]` | Only when separate-side Garmin steps are explicitly requested. Omit for standard combined-side unilateral sets. |
| `rest_between_sides` | If `sides` is set | termination (`time` or `lap`) \| `null` | Required key when `sides` is present; disallowed otherwise. |

### `sets[]` entries

| Field | Required | Type / Values | Notes |
| --- | --- | --- | --- |
| `role` | No | `"work"` (default) \| `"warmup"` | Use `"warmup"` for native Garmin Warm up / approach sets. Equal sets never group across `warmup`/`work`. |
| `repeat` | No | positive integer (default `1`) | Repeats the complete set entry. |
| `reps` | Mutually exclusive with `termination` | positive integer | Rep-terminated set. |
| `termination` | Mutually exclusive with `reps` | `{"until": "time", "seconds": N}` or `{"until": "lap"}` | Time- or lap-terminated strength set. |
| `load` | Yes | load object | See below. |
| `description` | No | non-empty string | Optional per-set note. |

### `load` object

- **Bodyweight:** `{"kind": "bodyweight"}` — must **not** include `kg` or `basis`.
- **Mass:** `{"kind": "mass", "kg": 62, "basis": "total"}` — `kg` is a nonnegative number; `basis` is `"total"` or `"per_hand"`.

### Common strength patterns

- **Approach sets with different rests than working sets:** put each approach with its own rest as a consecutive `exercises[]` entry with `"role": "warmup"` and `rest_after_exercise`.
- **Unilateral exercises (default combined-side):** keep `sides` omitted, set `basis: "per_hand"` when applicable, and put reps/load per side. One series counts both sides before resting.
- **Equal vs different transition rest:** when `rest_after_exercise` equals `rest_between_sets`, Garmin groups eligible sets with `skipLastRestStep=false`. When they differ, Garmin groups them with `skipLastRestStep=true` and emits `rest_after_exercise` once outside the group.

### Complete strength example

```json
{
  "schema_version": 1,
  "key": "2026-12-15-upper-body-1-push",
  "name": "Upper Body 1 - Push - 2026-12-15",
  "sport": "strength_training",
  "context": "indoor",
  "date": "2026-12-15",
  "exercises": [
    {
      "name": "Barbell Bench Press",
      "sets": [
        {"role": "warmup", "reps": 6, "load": {"kind": "mass", "kg": 40, "basis": "total"}}
      ],
      "rest_after_exercise": {"until": "time", "seconds": 90}
    },
    {
      "name": "Barbell Bench Press",
      "sets": [
        {"repeat": 4, "reps": 8, "load": {"kind": "mass", "kg": 62, "basis": "total"}}
      ],
      "rest_between_sets": {"until": "time", "seconds": 180},
      "rest_after_exercise": {"until": "time", "seconds": 180}
    },
    {
      "name": "Body-weight Dip",
      "sets": [
        {"repeat": 3, "reps": 11, "load": {"kind": "bodyweight"}}
      ],
      "rest_between_sets": {"until": "time", "seconds": 180},
      "rest_after_exercise": {"until": "time", "seconds": 120}
    },
    {
      "name": "Dumbbell Lateral Raise",
      "description": "Scapular plane (~20-30 degrees).",
      "sets": [
        {"repeat": 3, "reps": 13, "load": {"kind": "mass", "kg": 6.5, "basis": "per_hand"}}
      ],
      "rest_between_sets": {"until": "time", "seconds": 90},
      "rest_after_exercise": {"until": "time", "seconds": 60}
    }
  ]
}
```

## Endurance workouts (`blocks[]`)

Each entry in `blocks` accepts:

- `role` (required): `"warmup"` | `"work"` | `"recovery"` | `"cooldown"` | `"other"`
- `repeat` (optional): positive integer (default `1`)
- `description` (optional): non-empty string
- `steps` (required): non-empty array of step objects:
  - `termination` (required): `{"until": "time", "seconds": N}`, `{"until": "distance", "meters": N}`, or `{"until": "lap"}`
  - `role` (optional): defaults to the block's `role`
  - `label` / `description` (optional): non-empty string
  - `target` (optional): `{"kind": "<kind>", "<unit>": <number | {"min": N, "max": M}>}`
    - `"power"` → `"watts"`
    - `"pace"` → `"seconds_per_km"` (running only)
    - `"heart_rate"` → `"bpm"`
    - `"cadence"` → `"rpm"` (cycling only)

## Repository examples

- [examples/planned-strength.json](../examples/planned-strength.json)
- [examples/planned-cycling.json](../examples/planned-cycling.json)
- [examples/planned-running-power.json](../examples/planned-running-power.json)
