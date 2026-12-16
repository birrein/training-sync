# Weight x Reps Format

Use this as the operational reference for the final block.

## Required shape

Put the final log in a fenced `text` block:

```text
2026-04-17
@ Duration: 58:53.0
@ Avg HR: 103
@ Max HR: 145
@ Calories: 246

#Pull-up
BW x 8, 8, 8

#Barbell Row
59kg x 10, 10, 10
```

## Capture workflow

Garmin remains the objective source for completed activity execution, but this
CLI does not automatically import Garmin's completed strength sets or assign
subjective effort. Record the user's reported RIR in the daily strength block
and attach it only to the known effective physical set. Do not ingest planning
tables automatically or infer which planned set became which executed set.
A completed Garmin activity with unverified set payload semantics is not set
import evidence. Fitbod-based strength import and effort instructions are
legacy compatibility only; Fitbod is not the current subjective RIR source.

## Set annotation grammar

Append at most one explicit terminal marker to an individual physical set:

```text
2026-06-13
@ 72 bw

#Synthetic Press
40kg x 8 @0 rir
45kg x 6 @4+ rir
50kg x 4 @warmup
BW x 8 @1 rir
42kg x 5 note: synthetic comment
35kg x 6, 6 @8.5 rpe
```

- `@N rir` records exact RIR. `N` is ASCII whole digits from 0 through 999;
  no sign, decimal, exponent, or Unicode digits. `@0 rir` means zero repetitions
  in reserve (no further reps in reserve): it is known effort, not absence. Omit
  the marker when effort is unknown.
- `@N+ rir` records a lower bound (`@4+ rir` means four or more), never an
  exact value. Decimal RIR and values above 999 are rejected.
- `@warmup` explicitly marks an effort-free warm-up. It indicates the marked
  series, not just a planned approach; do not infer it from a light load,
  ordering, or prose. Omitted markers leave historical role unknown, not
  implicitly work or warm-up. Warm-ups are not working progression evidence.
- Existing `@N rpe` remains supported, including fractional historical RPE.
  It is not rewritten as RIR. A set annotation is distinct from session RPE,
  Feel, and recovery.
- Do not combine multiple effort/role markers, or effort with `@warmup`. Put
  every per-set effort annotation on its own one-set line. New RIR or warm-up
  markers on consolidated rows are rejected. Historical consolidated RPE
  remains parseable as row-scoped evidence only; never attribute it to an
  individual physical set. Equivalent consecutive unmarked sets may be
  consolidated.
- For unilateral exercise records, one effective series includes both sides;
  count it once, with repetitions/load per side. Bodyweight sets use `BW`; the
  Weight x Reps JEditor export requires a bodyweight reference when `BW` is
  used. Supplying the `@ ... bw` tag near the top remains useful practice.

Examples below use synthetic dates, exercise names, and loads. The parser's
error context identifies exercise, physical-set index, and daily-note line.

## Rules

- First line: `YYYY-MM-DD`.
- `@` tags are optional. Include only values you actually know.
- Common useful tags for this workflow:
  - `@ Duration: HH:MM:SS.s`
  - `@ Avg HR: N`
  - `@ Max HR: N`
  - `@ Calories: N`
  - `@ 72 bw` when bodyweight is known and useful
- When exporting any `BW` exercise to the Weight x Reps JEditor, provide a
  bodyweight reference. Use the `@ ... bw` tag near the top; source it from
  Garmin Connect for that date, or the closest available weigh-in by calendar
  date when there is no same-day value.
- Exercise headings use `#Exercise Name`.
- Use `BW` for bodyweight work.
- Prefer compact weight notation with no space before `kg`, for example `11kg x 15, 15`.
- Preserve each physical set when reps differ or when any set-level RPE/RIR is
  recorded; put every annotated physical set on its own line and do not write
  mixed reps such as `12, 13` on one line.
- Attach a reported RPE/RIR only to the known set it describes. If the user reports one RIR for an exercise after training without specifying a set, it applies only to the final effective series; do not copy it to earlier sets. Explicit per-set values may appear on multiple separate lines.
- Consolidate only same-weight, same-rep sets that have no per-set RPE/RIR or warm-up role.
- If an exercise uses more than one weight, split it into multiple lines under the same heading.

## Formatting defaults for this workspace

- Prefer Garmin-normalized exercise names in the final block.
- This is the local daily-block format, not raw `weightxreps.net` text. `@N rir`
  and `@warmup` are local annotations; preview/push applies the documented safe
  RIR-to-RPE projection and does not send a warm-up role to the provider.
- When Garmin metrics are visible after saving, include them in the block.
- If a metric is not visible or not trustworthy, omit it instead of guessing.
- After a successful Weight x Reps write and read-back, return the direct journal URL for the authenticated user and date.

## Projection and reconciliation

Weight x Reps has no warm-up role or lower-bound RIR field. Preview/push keeps
all physical series in order but projects only exact effort that is safe to
represent: exact RIR maps to RPE `10 - RIR` only when the result is exactly
within 1–10 at half-step precision; compatible exact set RPE remains RPE.
Missing effort, lower bounds, out-of-range/off-step values, and warm-up roles
are visibly omitted from effort projection, never clamped or filled in.
Effort-bearing provider rows represent one physical set. Legacy consolidated
RPE is row-scoped and cannot be attributed to each physical set; it is not
exported as per-set effort and must not be copied across the group.

During sync, objective matching uses resolved exercise identity and ordered
physical repetitions/load (including bodyweight). Preserve more precise local
RIR, roles, comments, and other same-day activities when remote data has only
last-set effort or lacks those fields. A matching remote value can corroborate
local exact effort, but incompatible effort is a preflight conflict; remote
nonzero RPE paired with a local warm-up also conflicts. No-op means both
observed snapshots still match and no writes are needed. If remote save or
read-back fails after the local note update, this is a partial result: inspect
remote state before retrying; writes are not atomic across systems.

Legacy comment decoding is a read-only compatibility option for callers that
know the source used the older renderer. Literal text is preserved by default;
there is no standard CLI flag to enable legacy decoding. Do not opt in when
comment provenance is unknown.

## Workspace source of truth

If needed, compare against:

- The user-configured Obsidian Vault, relative note `300 Resources/Formato registro entrenamientos weightxreps.net.md`.
- Historical daily notes under the configured Vault's `daily/` directory.
