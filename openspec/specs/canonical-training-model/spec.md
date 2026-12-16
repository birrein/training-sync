# Purpose

Define the provider-neutral canonical model for completed training activities, strength imports, exercise identity, provenance, effort observations, and remote replicas.

## Requirements

### Requirement: Represent completed activities independently of providers
The system SHALL represent a completed activity with provider-neutral identity, local start time, activity type, duration, supported objective summaries, optional strength content, provenance, and references to source artifacts without exposing a provider payload as the canonical interface.

#### Scenario: Garmin activity becomes canonical
- **WHEN** a completed Garmin activity has been decoded and its objective fields validated
- **THEN** the canonical activity contains normalized values and Garmin provenance while Garmin-only payload fields remain behind the Garmin adapter

#### Scenario: Dense telemetry remains a source artifact
- **WHEN** an original FIT file contains heart-rate, GPS, or other dense streams
- **THEN** the canonical activity references the original artifact without requiring every sample to be copied into the canonical model

### Requirement: Distinguish imported strength evidence from completed activity
The system MUST represent screenshot-derived or file-derived strength evidence as a strength import until the corresponding Garmin activity has been updated and read back successfully.

#### Scenario: Fitbod screenshots are imported
- **WHEN** exercises, sets, repetitions, and loads are extracted from Fitbod screenshots
- **THEN** the system creates a strength import and does not yet claim that a completed canonical activity exists

#### Scenario: Garmin verification promotes the import
- **WHEN** the strength import is applied to Garmin and Garmin read-back matches the expected title, exercise order, active sets, repetitions, and loads
- **THEN** the verified Garmin result can become the canonical completed activity

#### Scenario: Garmin verification fails
- **WHEN** Garmin read-back does not match the expected strength import
- **THEN** the system retains the import as unverified evidence and MUST NOT synchronize it downstream as a completed activity

### Requirement: Represent strength structure and load without provider leakage
The system SHALL preserve ordered exercises and sets, set role, repetitions, and structured load forms including mass, bodyweight, assistance, resistance, and non-load primer work.

#### Scenario: Mixed strength session is normalized
- **WHEN** a session contains weighted rows, bodyweight dips, band-assisted chin-ups, warm-ups, and primer sets
- **THEN** the canonical strength session preserves their order and distinct load and set roles without inventing kilograms for non-mass work

### Requirement: Preserve effort at its observed scope
The system MUST represent effort at set, exercise, or session scope with provenance and MUST NOT expand it to a more granular scope. Each parsed physical set MUST store at most one tagged exact RIR, lower-bound RIR, or historical exact RPE; absence MUST remain distinct from RIR 0. A completed set's role MUST remain unknown unless explicitly marked `@warmup`; warm-up MUST be effort-free.

#### Scenario: RIR and warm-up annotations are parsed per physical set
- **WHEN** a daily strength line ends in `@0 rir`, `@4+ rir`, historical RPE, or `@warmup`
- **THEN** the parser attaches the tagged effort or explicit role to that physical set and round-trips it without expanding effort to neighboring sets

#### Scenario: Contradictory or malformed terminal markers are rejected
- **WHEN** a set line contains multiple terminal markers, malformed RIR syntax, or RIR outside 0–999
- **THEN** parsing fails with exercise, physical-set, and note-line context before a preview can produce destination rows

#### Scenario: Serialized comments cannot be mistaken for terminal markers
- **WHEN** a strength comment is classified as terminal effort/role syntax by the daily parser in its rendered context
- **THEN** the renderer uses a structurally delimited quoted comment field; spaced legacy comment-prefix literals remain ordinary comments and ordinary legacy comments remain unchanged
- **AND** ambiguous spaced `~comment~...` text is preserved literally by default; only callers that know a block came from the earlier renderer may explicitly opt into read-only decoding, which places decoded text in the comment and never interprets it as effort or role

#### Scenario: Consolidated legacy rows remain unmarked
- **WHEN** a legacy row consolidates multiple physical sets without an annotation, or with historical RPE
- **THEN** the parser preserves order and multiplicity; historical RPE remains row-scoped, while new RIR or warm-up markers on consolidated rows are rejected

#### Scenario: Exercise-level RIR is supplied
- **WHEN** the user reports `chin-up RIR 1` for the exercise but not for each set
- **THEN** the canonical model stores one exercise-scoped RIR observation and does not assert that every set had RIR 1

#### Scenario: Weight x Reps requires set RPE
- **WHEN** a Weight x Reps projection derives RPE 9 from an RIR 1 observation
- **THEN** the projected value records its derivation and the original RIR observation remains unchanged

#### Scenario: Global RPE is supplied
- **WHEN** the user reports a global session RPE
- **THEN** the system stores it separately from exercise or set effort and separately from Feel or recovery

### Requirement: Preserve historical RPE compatibility

The legacy `ParsedSetLine.rpe` constructor argument and read accessor MUST map
to one canonical effort value, not duplicate storage. Set-attached effort MUST
be exposed as `set_effort`; consolidated historical RPE MUST remain row-scoped.

#### Scenario: Consolidated legacy RPE stays row-scoped
- **WHEN** a legacy consolidated row carries RPE
- **THEN** it is not presented as effort on each expanded physical set

### Requirement: Capture subjective set effort without inference

The supported workflow MUST record user-reported RIR in the Obsidian daily
strength block and assign it to a known effective set. Garmin completed-set
import and planning-table ingestion/pairing are not implemented. Fitbod/import
compatibility MUST NOT be treated as a current subjective RIR source.

#### Scenario: Set effort is user reported
- **WHEN** the user provides RIR for a known completed effective set
- **THEN** the daily block records it on that set without inferring neighboring values or matching from a plan

#### Scenario: Garmin or a plan lacks set-level evidence
- **WHEN** only Garmin activity summaries or planning-table entries are available
- **THEN** the workflow does not claim automated set import or planned-to-executed pairing

### Requirement: Validate RIR lexical form

Exact and lower-bound RIR syntax MUST use ASCII whole digits 0–999, with one
optional terminal `+`. Decimal, signed, exponent, and non-ASCII digit forms are
invalid; historical fractional RPE remains supported.

#### Scenario: Exact and lower-bound values preserve their meaning
- **WHEN** the parser reads `@0 rir` or `@4+ rir`
- **THEN** it stores exact zero or lower-bound four respectively, distinct from omission

### Requirement: Resolve authority by field and retain provenance
The system MUST prefer an explicit current user correction, use verified Garmin execution for completed objective data, use vault evidence for subjective context, and MUST surface unresolved material conflicts instead of silently choosing a destination replica.

#### Scenario: Vault and Garmin provide different RIR information
- **WHEN** Garmin has no exercise RIR and the vault contains a current user-reported exercise RIR
- **THEN** the subjective observation comes from the vault while objective execution remains sourced from Garmin

#### Scenario: Destination differs from corrected Garmin
- **WHEN** a destination replica contains objective sets or duration that differ from the verified Garmin activity
- **THEN** the canonical activity retains Garmin objective data and the difference is exposed as replica drift

### Requirement: Use stable provider-neutral exercise identity
The system SHALL identify exercises with a stable local key, preferred name, aliases, and optional provider bindings, and MUST reject normalized keys, names, or aliases that ambiguously identify different exercises.

#### Scenario: One exercise has multiple provider identities
- **WHEN** `Chin Up` has Garmin, vault, and Weight x Reps names or IDs
- **THEN** all bindings resolve to one stable local exercise key

#### Scenario: Duplicate normalized alias is configured
- **WHEN** the same normalized alias points to two different local exercise keys
- **THEN** catalog validation fails before any local or remote training mutation

### Requirement: Migrate existing Weight x Reps mappings safely
The system MUST read the existing Weight x Reps-centered mapping format during migration and MUST create a backup and validate the neutral representation before writing a converted mapping.

#### Scenario: Existing mapping is used without mutation
- **WHEN** an existing mapping file is loaded only to resolve an exercise
- **THEN** the system can use it without forcing an immediate rewrite

#### Scenario: Mapping mutation triggers conversion
- **WHEN** a mapping operation needs to persist the neutral catalog format
- **THEN** the previous file is backed up, the converted catalog is validated, and the saved file is read back before success

### Requirement: Keep canonical activity separate from remote replicas
The system SHALL model each provider copy as an activity replica with provider identity, remote ID, external ID when available, source type, and observed state without treating replica deletion as deletion of the canonical activity.

#### Scenario: Intervals duplicate is deleted
- **WHEN** one Intervals.icu replica is deleted while the canonical Garmin activity is retained
- **THEN** only that replica changes lifecycle state and the canonical activity remains completed
