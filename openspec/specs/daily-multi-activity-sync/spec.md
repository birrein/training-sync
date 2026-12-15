# daily-multi-activity-sync Specification

## Purpose
Define safe, deterministic reconciliation of every Garmin activity for one date into an existing Obsidian daily training section, including preflight validation, replacement confirmation, and retained-daily partial-failure behavior.

## Requirements
### Requirement: Fetch and stably order all activities

The system SHALL fetch every completed Garmin activity for the target date and SHALL order them by recorded start time with Garmin activity ID as a deterministic tie-breaker.

#### Scenario: Multiple activities on one date
- **WHEN** Garmin returns multiple completed activities for the target date in arbitrary response order
- **THEN** the system includes every activity exactly once in ascending start-time and activity-ID order

### Requirement: Reject an empty Garmin day before writes

The system MUST stop before any local or remote write when Garmin returns no completed activity for the target date.

#### Scenario: No activity exists
- **WHEN** Garmin returns zero completed activities for the target date
- **THEN** the command fails with a no-activity error and neither the daily nor Weight x Reps is written

### Requirement: Require an existing daily note

The system MUST resolve an already-existing daily note and training heading for the target date and MUST NOT create either one.

#### Scenario: Daily note is missing
- **WHEN** the target date has Garmin activities but its daily note does not exist
- **THEN** the command fails during preflight before any daily or Weight x Reps write

### Requirement: Merge ordered Garmin activities without replacing existing note spans

The system SHALL include every ordered Garmin activity in the existing `## 🏃 Training` section while preserving unrelated note bytes, existing fences, comments, metadata, and other activity sections. It SHALL append only safely missing strength/bodyweight/activity material or surgically change a uniquely identifiable generated span.

#### Scenario: Combined multi-activity rendering
- **WHEN** the date contains strength, running, and cycling activities
- **THEN** the updated daily contains one training section whose Garmin activity blocks follow stable Garmin order, while untouched note text remains byte-exact

#### Scenario: Equivalent generated activity already exists
- **WHEN** a uniquely represented Garmin activity already has an equivalent generated entry in the daily
- **THEN** the system keeps that entry and its surrounding human context without duplicating or rewriting it

#### Scenario: Existing activity match is ambiguous
- **WHEN** an existing same-title activity entry cannot be safely matched to the current Garmin objective fields
- **THEN** preflight reports the ambiguity and performs no local or remote write

### Requirement: Confirm mutation of populated destinations

The system MUST require `--yes` before applying a sync when the daily training section or Weight x Reps day already has content.

#### Scenario: Existing training content without confirmation
- **WHEN** either destination contains content and `--yes` is absent
- **THEN** the command stops before any daily or Weight x Reps write and reports that confirmation is required

#### Scenario: Existing training content with confirmation
- **WHEN** either destination contains content and `--yes` is present
- **THEN** the system applies only after all preflight checks pass, preserving unrelated daily note spans and safely retained remote activities

### Requirement: Complete all preflight checks before writing

The system MUST validate Garmin activities, stable ordering keys, the daily path and section, credentials, exercise resolution, confirmation requirements, and the complete expected Weight x Reps payload before its first write.

#### Scenario: Late preflight input is invalid
- **WHEN** Garmin and daily validation succeed but an exercise mapping is unresolved
- **THEN** the command fails without changing either destination

### Requirement: Revalidate snapshots and skip unchanged targets
The system MUST read the daily note from one byte snapshot, retain the observed Weight x Reps snapshot, and revalidate both before apply. It MUST skip the local write when resulting bytes are unchanged and MUST skip remote save/read-back when the ordered expected provider payload already matches the observed snapshot.

#### Scenario: Repeated sync has no drift
- **WHEN** a sync is repeated against unchanged daily and remote snapshots
- **THEN** it performs no local write, remote save, or post-save read-back and reports no phantom conflict

#### Scenario: Snapshot changes or cannot be read before apply
- **WHEN** either target differs from its preflight snapshot or its pre-apply read fails
- **THEN** the system performs no destination writes and reports that the plan must be rebuilt

### Requirement: Retain the daily on remote failure

The system SHALL update the daily before Weight x Reps and MUST retain the updated daily when the remote write or read-back verification fails. Strength reconciliation MUST preserve explicit local per-set effort, warm-up markers, comments, and same-day activities when the remote snapshot supplies only a last-set effort or omits subjective fields. It MUST NOT infer Garmin set-level effort or planned-to-executed pairing from activity summaries or planning tables.

#### Scenario: Weight x Reps fails after daily update
- **WHEN** all preflight checks pass, the daily additions succeed, and Weight x Reps then fails
- **THEN** the command reports a partial failure, preserves the updated daily, and directs the operator to inspect remote state before retrying

#### Scenario: Local per-set evidence is more precise than remote last-set effort
- **WHEN** Garmin provides objective execution, the daily has user-reported effort on known effective sets, and Weight x Reps has effort only on the final physical set
- **THEN** sync retains the local set-level values and daily comments, preserves same-day cardio, projects only safe remote-compatible effort, and reports incompatible effort as a preflight conflict without writing
