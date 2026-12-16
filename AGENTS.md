# Repository instructions

## Branch naming

Use a branch prefix that reflects the type of work:

- `feature/` for new functionality
- `fix/` for bug fixes
- `hotfix/` for urgent production fixes
- `chore/` for maintenance and tooling
- `refactor/` for code restructuring without behavior changes
- `docs/` for documentation changes
- `test/` for test-only changes

Use the format:

```text
<type>/<scope>-<short-description>
```

Examples:

```text
fix/weightxreps-exercise-resolution
feature/multi-activity-sync
docs/update-readme
```

This convention applies to branch names only; it does not require adopting the full Gitflow workflow.

## Graphify

Graphify is disabled in this workspace. Do not run its CLI, query or update its index. Existing `graphify-out/` files are retained and must not be changed by Graphify.

## Garmin strength workout prescriptions

- Before authoring or publishing planned workout JSON, consult
  [the Planned Workout JSON Contract](docs/planned-workout-json.md) for exact
  `schema_version: 1` fields, rest/warmup structure, and CLI commands.
- Incorporate approach/warm-up sets only when the user explicitly requests them;
  do not add them automatically while planning or publishing a routine. For
  requested exercise-specific approaches, use set `role: "warmup"` so Garmin
  receives native Warm up steps with the exercise, repetitions/termination and
  load. Omitted role or `role: "work"` means working set. Do not infer a set's
  role from a light load or from text, and never group across role boundaries.
- Use normal sequential sets unless the user explicitly requests supersets.
- Group equivalent consecutive sets of the same exercise, repetitions, load,
  load basis and meaningful instructions into Garmin repeat groups. Keep
  warm-up/approach sets distinct from working sets; do not merge different
  prescriptions or manual-lap sets.
- For unilateral work, one series includes both arms/legs: repetitions and load
  are per side, and the prescribed rest follows both sides. Do not double the
  series or repetitions, or supply explicit `sides` to split each series into
  left/right steps, unless the user requests separate-side execution.
- Preserve every prescribed rest exactly. When the rest after an exercise
  differs from its inter-set rest, group the equal sets with
  `skipLastRestStep=true` and add the prescribed transition rest once outside
  the group. With equal rests, use `skipLastRestStep=false` without an extra
  transition. Retain an explicit timed or manual rest after the final workout
  set for watch editing; never invent durations or add both final rests.
- After publishing, read back and verify group counts, repetitions, load,
  combined-side instructions, skip-last-rest flags and the full expanded
  exercise/rest sequence before claiming success.
- Garmin is the objective source for completed strength execution; its activity
  summaries are not an automated set-import contract. Record user-reported
  per-set RIR in the Obsidian daily strength block and assign it only to the
  known effective set. Planning tables are not ingested automatically; never
  infer planned-to-executed pairing or use Fitbod as the current subjective
  source. Fitbod/import compatibility is legacy only and must be described as
  such.
- Completed-set annotations are explicit: `@N rir` accepts ASCII integers
  0–999, `@N+ rir` means a lower bound, and omission differs from `@0 rir`.
  Decimal RIR and values above 999 are invalid; historical decimal RPE remains
  valid under the existing grammar. Use `@warmup` only when explicitly known;
  never infer role from load or prose. It denotes an actual marked warm-up, not
  merely a planned approach. Unmarked historical sets remain role-unknown.
- Keep each effective physical series distinct when recording effort. An
  equivalent unilateral series includes both sides once; do not double series
  or reps. Bodyweight is still an objective load form. A consolidated legacy
  RPE remains scoped to that row and must not be copied to its physical sets.
  Historical comments/text remain literal unless the caller explicitly opts
  into legacy comment decoding with known provenance; there is no standard CLI
  flag for that read-only compatibility option.
- When interpreting progression, exclude explicitly marked warm-ups from
  working progression. Do not propagate effort or substitute an unknown value.
  Treat lower bounds as bounds, not exact values. Compare set-level effort
  distribution or genuinely comparable sets without inferring objective load,
  execution, session RPE, Feel, or recovery.
- In reconciliation, retain the daily's last-only or per-set effort and other
  same-day activity/comments when remote Weight x Reps has only a last-set
  observation. Local data has higher precision; omitted remote fields are not
  conflicts. A no-op requires unchanged verified snapshots; preflight conflicts
  must stop before writes. If local write succeeds and remote save/read-back
  fails, report the partial result and inspect remote state before retrying.
- Exercise-level RIR supplied after a workout applies only to the last series
  unless the user explicitly provides per-series values. Do not infer effort
  for previous series or count physical left/right records as extra series.

## Garmin Nutrition

- Before resolving, previewing, or logging foods, follow
  [the Garmin Nutrition procedure](docs/garmin-nutrition.md).
