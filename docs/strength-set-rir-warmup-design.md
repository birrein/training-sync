# Approved design: set-level RIR and explicit warm-up preservation

**Decision:** implement one end-to-end feature that records effort on physical strength sets, preserves explicit warm-up roles locally, projects only safely representable effort to Weight x Reps (WxR), and reconciles without guessing. The user approved incremental implementation through the in-session choice `approve_design_start_implementation`; this document is the accepted detailed engineering evidence.

## Problem

The daily strength parser currently supports set-level WxR RPE but has no set-level RIR grammar or completed-set role preservation. Effort can become detached from its physical set, while warm-ups may be treated as work or lost during reconciliation. Manual daily-block entry is the reliable first step. Automated planning-table import is deferred, and Garmin data is only usable where its objective set evidence has actually been obtained and verified.

## Context and evidence

### Repository evidence (read-only)

- `src/training_sync/domain/training.py` has `ParsedSetLine.rpe`, generic immutable `EffortObservation` with scope/provenance, and strength value types. Generic observations are not currently attached to parsed physical set lines.
- `src/training_sync/renderers/weightxreps_text.py` parses/renders the daily strength grammar, handles RPE, and validates round-trip.
- `src/training_sync/weightxreps/jeditor.py` projects compatible effort per physical set; effort-bearing provider rows remain single sets.
- `src/training_sync/weightxreps/client.py` requests and normalizes RPE for read-back; remote snapshots expand consolidated counts into repeated local reps.
- `src/training_sync/use_cases/sync_day.py` preflights, resolves exercise IDs, reconciles literal set lists, rebuilds the daily block, writes local before remote, then verifies. A provider failure after local write is a partial result, not a distributed transaction.
- `src/training_sync/vault/training_block.py` strips section whitespace during extraction/replacement; byte preservation needs deliberate design.
- `src/training_sync/domain/planned_workout.py` has planned strength `warmup`/`work` roles. This does not classify completed activity sets.
- `src/training_sync/garmin/import_strength.py:73-88` calls the existing `get_activity_exercise_sets` client method for import verification/preservation. This establishes client/endpoint plumbing, not the semantics or completeness of completed-event set payloads, role classification, or safe pairing to daily-note sets. Normal `sync` does not currently use this method as a set normalizer.
- `src/training_sync/garmin/activity.py` decodes activity-list summaries (metrics/metadata), not set-level evidence.
- `src/training_sync/data/exercise_catalog.toml` is the shared exercise identity source; no second alias table should be introduced.
- Active specs: `openspec/specs/canonical-training-model/spec.md` defines effort scopes/provenance; `openspec/specs/weightxreps-cardio-sync/spec.md` specifies per-physical-set effort projection and keeps historical consolidated RPE row-scoped. Reconcile/update them in the approved implementation slices.

The supplied read-only review of private materials is represented here only as aggregate evidence: 7 exercise headings, 20 physical sets, 2 warm-ups, 18 effective sets, 18 sets with RIR notation (17 exact and one lower bound). Earlier material uses set-level RPE; a planning table includes lower-bound and missing markers and a planned/executed load difference. No actual session content, private location, identifiers, dates, exercises, or loads are reproduced. These observations are not proof that every series can be matched automatically.

### Public provider evidence (not live-service proof)

- WxR's public [`JEditorSaveRow` documentation](https://github.com/bandinopla/weightxreps-server/blob/HEAD/docs/JEditorSaveRow.md) describes scalar or array `rpe` on an `erow`.
- Public [`save-journal.js`](https://github.com/bandinopla/weightxreps-server/blob/HEAD/server/db/resolvers/save-journal.js) reads row RPE, stores it numerically, and uses `0` as server absence sentinel.
- Public client [`tokenizer.js`](https://github.com/bandinopla/weightxreps-client/blob/HEAD/src/componentes/journal/tokenizer.js) validates 1–10 in increments of 0.5. This is the compatibility envelope proposed for outbound conversion, not a claim the server enforces it.
- Public [`set-types.js`](https://github.com/bandinopla/weightxreps-client/blob/HEAD/src/data/set-types.js) uses type for reps/time/distance, not warm-up classification.

These sources establish public format capacity, not live-account behavior. No live account was read or changed. Garmin client plumbing exists as noted above, but completed-event payload semantics and pairing remain unverified.

## Objectives

1. Attach one typed effort and explicit role to each physical set without detached indexes.
2. Preserve historical RPE separately from exact/lower-bound RIR and absence.
3. Record warm-up only from explicit evidence; never infer it from load, prose, a plan, or provider omission.
4. Make provider conversion, retention, omission, and conflicts visible in preview.
5. Reconcile objective series identity/content before writes; separate domain equality, Markdown bytes, provider equivalence, and subset-compatible merge.

## Scope and exclusions

**Approved scope:** manual daily-block capture/round-trip; typed set effort/role; WxR projection and read-back; `training-sync sync DATE [--yes]` preflight/reconciliation and reporting; compatibility docs/specs/skills. The operating workflow remains manual: Garmin is the objective source, the user reports RIR in the daily strength block, and the user assigns it to the known effective set. No automated Garmin set import or planning-table ingestion/pairing is implemented. Fitbod import compatibility is legacy and Fitbod is not the current subjective RIR source. This is one user-visible feature; its first two engineering slices are not separately enabled flows.

**Excluded:** planning-table automation now; private-note edits; automatic Garmin completed-set classification; bulk migration; new dependencies or persistence layer; Rust/GPUI; changes to session RPE, Feel, recovery, or load-basis semantics; live account writes as routine tests.

Manual input uses Garmin for verified objective execution, but the existing activity client path is not an implemented automated set importer. The user reports subjective effort in the daily block and assigns it to the known effective set; enter only what is actually known. Never synthesize set order, RIR, role, or planned-to-executed pairing from activity summaries or a planning table. Planning-table ingestion remains a separate future approval. Fitbod-based import compatibility does not make Fitbod a current RIR source.

A future table importer must use the shared exercise catalog and effective-set ordinal, bind date/session identity, require explicit role evidence, and retain planned/executed order and load separately. It must treat blank/unknown fields as unknown (never RIR); reject or report reordered, extra, omitted, partial, or conflicting submitted/executed sets rather than guessing; and preserve unilateral series as one bilateral physical series only when explicit pairing evidence proves both extremities belong together. Count paired reps/load per side once, not twice. A planned-vs-executed load difference alone is not proof of conflicting objective executions; conflict means incompatible claims about the same execution. Ambiguous or partial matches fail closed.

## Functional requirements

1. **Typed per-set effort:** each physical set has no effort or exactly one tagged value: exact RIR, lower-bound RIR, or historical exact RPE. Exercise/session observations remain separate and are not expanded to each set.
2. **Compact grammar:** accept RIR spellings `@0 rir`, `@1 rir`, `@4+ rir`; accept the existing optional spacing immediately after `@`, such as `@ 1 rir`. Accept horizontal whitespace (one or more spaces or tabs) between the numeric token and `rir`; reject no whitespace there. Marker matching is case-insensitive. Trim horizontal whitespace around the annotation. The `@` marker is parsed only when its suffix is a recognized terminal effort or role token; pre-existing ordinary inline comments/annotations must continue to round-trip and must not be rejected merely because they contain `@`.
3. **RIR range and lexical rules:** ASCII nonnegative whole digits, optionally one terminal `+` (lower bound); integer 0–999 inclusive. No signs, decimal, exponent, Unicode digits, or internal numeric whitespace. The cap is local input/integrity validation, not a provider limit. Preserve current historical RPE lexical behavior; do not introduce a parser-level provider clamp.
4. **One terminal marker:** a set line can have at most one recognized terminal marker: one effort token (`@0 rir`, `@4+ rir`, or existing RPE form) OR one warm-up token `@warmup`. A non-effort set may explicitly use `@warmup`; do not introduce `@work` syntax unless separately approved. `@warmup` with any effort, two effort tokens, or repeated role token is contradictory and rejected. Legacy inline comments remain valid unless they form a recognized conflicting terminal marker.
5. **Warm-up meaning:** RIR implies effective work and therefore conflicts with warm-up. Warm-up has no effort annotation. Unmarked history stays unknown/unmarked, never silently becomes work or warm-up.
6. **Diagnostics and synthetic rejection patterns:** errors identify exercise, physical-set index, note line, and expected forms. Public-interface tests must include these exact annotation patterns on otherwise valid synthetic set lines (using neutral synthetic weights/reps): `@ 1 rir @warmup` (effort plus warm-up), `@warmup @1 rir` (warm-up plus effort), `@1 rir @2 rpe` (two efforts), `@1 rir @2 rir` (two RIR tokens), `@warmup @warmup` (duplicate role), `@-1 rir`, `@2.5 rir`, `@1e2 rir`, `@١ rir` (non-ASCII digit), and `@1000 rir`. Each fails with contextual diagnostics before any write. Accepted controls include `@0 rir`, `@ 1 rir`, `@4+ rir`, `@warmup`, plus ordinary legacy comments containing `@` that do not end in a recognized marker.
7. **Consolidation:** preserve existing safe consolidated legacy rows with multiplicity/order. Reject new RIR or warm-up markers on consolidated rows; retain historical consolidated RPE as parseable row-scoped evidence and never spread it over physical sets. For any per-set effort projection emit one `s=1` provider row per physical set. Reject consolidated warm-up lines with guidance until unambiguous semantics are designed.
8. **Projection:** exact RIR `n` may map to RPE `10-n` only if the result is in the public client envelope 1–10 by 0.5. Lower bounds and out-of-envelope values are omitted with explicit reasons; do not clamp or silently lose precision. Historical RPE remains RPE, never reverse-converted. WxR has no role field; warm-up role is locally retained but omitted remotely, not encoded as a type/comment surrogate.
9. **Read-back:** normalize remote RPE omission/zero only at adapter boundary. Verify ordered expanded physical sets, reps, load representation, projected effort, and unaffected activity fields. This verifies provider projection, not local note equality or warm-up role.
10. **Preflight:** all validation, matching, and projection checks complete before mutation. Preview performs no writes. Invalid/ambiguous data leaves both destinations and mutation counters unchanged.

## Domain invariants

- Stable physical order, reps, load, load basis, role evidence, and effort remain attached to each set.
- One effort tag maximum per set. RIR exact, RIR lower-bound, historical RPE, and missing are distinct; missing is not zero.
- `@warmup` is explicit and effort-free. No `@work` marker is proposed. No role inference from planned workouts or load magnitude.
- Source line/index are diagnostic context, not semantic equality. Provenance is independent of the observation value.
- Session RPE, Feel, recovery and load basis stay separate.
- Provider projection can be a subset; successful remote verification cannot erase local-only evidence.

## Design decisions and alternatives

| Choice | Advantages | Costs / risks | Recommendation |
|---|---|---|---|
| Independent optional `rir` and `rpe` fields | Simple compatibility | Allows contradictory dual values; lower-bound semantics awkward | Reject |
| Immutable tagged effort value (metric, exact/bound kind, value, provenance) | Prevents invalid combinations; compact and set-attached | Requires adapters for `ParsedSetLine.rpe` and migration of callers/comparisons | **Choose**, retaining legacy constructor/access compatibility where practical without dual canonical storage |
| Generic `EffortObservation` as only per-set store | Reuses scope/provenance model | Detached indexes can become stale across reorder/merge | Keep for exercise/session and transition compatibility, not sole per-set storage |
| Arbitrary role string | Minimal implementation | Invalid values accepted | Use validated role representation; historical role can be unknown |

## Compatibility with existing data

- Lines without recognized effort/role markers remain legacy/unmarked; ordinary inline comments retain current behavior.
- Existing RPE stays RPE and retains current accepted parser syntax. Projection range is evaluated separately and must not silently clamp or lose precision.
- Consolidated rows without effort remain supported and compare by expanded order/multiplicity. New RIR/warm-up annotations on consolidated rows fail closed; historical consolidated RPE remains readable as row-scoped evidence and is never attributed to physical sets.
- Existing planned sets with omitted role continue to mean planned `work`; that convention does not default completed historical sets to work.
- Only remote read-back maps omitted/zero RPE to absence. Local effort is not rewritten to provider sentinels.
- Existing `sync` target scope remains vault and WxR.

## Reconciliation strategy

### Comparisons

1. **Domain semantics:** typed effort/role evidence and objective expanded physical-set sequence.
2. **Markdown bytes:** retain exact text/comments for untouched spans; current section trimming must not broaden changes when the section is rewritten.
3. **Provider projection:** compare ordered representable fields with remote omission/zero normalization.
4. **Subset merge:** compatible subjective evidence may exist on only one side without overwriting the other.

### Matching and merge

- Resolve canonical exercise identity through the shared catalog/mapping; match occurrence/order and expanded objective sequence one-to-one. Compare reps and provider load representation (including bodyweight semantics). No weight-only matching and no remote overwrite of local execution.
- Local exact RIR with equivalent convertible remote RPE is compatible; retain local RIR and projected RPE. Remote absence can be filled in the outbound projection.
- Remote-only effort on an objectively matched local set may remain remote when local effort is absent; do not fill the local blank. Preserve existing remote-only exercise behavior. A remote last-set-only observation does not overwrite known local per-set RIR, and missing remote effort does not conflict with local evidence. Preserve same-day cardio and personal daily comments while reconciling strength.
- Lower-bound, out-of-envelope, and warm-up evidence is omitted from WxR with preview explanation; it is not deleted locally.
- Provably incompatible remote effort conflicts. A lower bound must be evaluated against the set of exact values consistent with its bound after the declared mapping; plausibility alone is not equivalence. If a changed projection would omit prior nonzero remote effort, report that loss and require the established replacement confirmation.
- WxR's absent role is not itself a conflict. A local warm-up paired with remote nonzero RPE is a safety conflict: do not silently treat the remote effort as the warm-up's effort or erase it. Surface it for resolution before writes.
- Duplicate/ambiguous matches or objective divergence fail preflight. Retain existing bodyweight checks, cardio and multi-activity behavior, and safe legacy consolidation.
- If the observed remote snapshot changes after planning but before apply, discard the plan, perform no writes, and report that no remote status/convergence claim can be made; rebuild from a fresh snapshot only through an explicit retry. Do not claim atomicity across local and remote systems. For a stable snapshot, compare before mutation and skip unchanged targets; retain current local-first order and partial-failure reporting unless a separately approved design changes it. Always read back after remote save; never blindly repeat uncertain writes.

## Acceptance criteria

All gates are intended as executable, public-interface tests during implementation:

- [ ] A synthetic anonymized fixture preserves 7 exercise headings and 20 physical sets: 2 warm-ups, 18 effective sets; of those 18, 17 exact RIR and one lower bound. No real note text/identifiers are included.
- [ ] Fixtures cover bodyweight, mixed load types, compressed/consolidated rows, decimal historical RPE, partial/missing annotations, legacy `@` comments, and each accepted/rejected grammar pattern listed above.
- [ ] Regression fixture: same objectively matched remote session has RPE only on the last physical sets; local evidence includes exact RIR, lower-bound RIR, explicit warm-ups, and mixed-day activity/comments. It verifies compatible evidence, conflicts, projection omissions, and preservation of unrelated activity/comment content.
- [ ] Preview reports all retained/converted/omitted evidence and performs zero local or remote writes; rejection tests assert exact CLI status/output and unchanged target bytes/provider calls/counters.
- [ ] First approved sync changes only intended destinations and fields; it preserves local-only warm-up/bounds, projects only compatible effort, keeps all 20 physical sets remotely, and reports any unavailable role/effort representation. Provider may omit some effort and all roles, but must not collapse or lose physical sets.
- [ ] No silent precision loss: every value not exactly representable under the declared mapping is omitted with reason, never rounded/clamped without approval.
- [ ] A second sync against unchanged snapshots is byte-for-byte no-op for local and remote targets, produces zero writes, and raises no phantom conflict.
- [ ] Snapshot change between preflight and apply results in no writes and no claim of remote status.
- [ ] Existing bodyweight, cardio, multi-activity, consolidation and `sync` target-scope behavior passes preservation tests.
- [ ] No automated Garmin set-import claim until payload semantics and matching evidence are separately verified.

## Test strategy

Implementation test plan: test first through public parser/renderer, preview, CLI, and fake provider interfaces. RED demonstrates each specified failure; GREEN passes; PRESERVE tests cover touched behavior. Assert exact status/exit, stdout/stderr, note/remote bytes, provider calls and counters. Use fresh system-temp state, never real private notes or live provider writes. Exercise stable-snapshot first sync and byte-for-byte second sync, plus changed-snapshot no-write behavior. Provider tests must assert all physical rows remain, even where role or effort cannot project. If shared parsing/serialization affects sibling commands, compare previous and new behavior in an isolated scratch copy. Run only focused and then explicitly authorized suite/quality commands.

## Risks

- RIR-to-RPE is convention-based, not identity; original metric must remain locally authoritative. Advice may compare effort distributions and comparable sets, but must not infer objective load or session feelings from RIR; explicit warm-ups are excluded from working progression and unknown roles remain unknown.
- WxR's public compatibility envelope may change and does not prove live behavior.
- WxR cannot store warm-up role; role omission is expected, while nonzero remote effort paired with local warm-up is a conflict requiring resolution.
- Existing literal-list merge and whitespace stripping need narrowly scoped improvements.
- Unmarked history cannot be classified reliably.
- Garmin client endpoint plumbing exists, but returned completed-event set semantics, role, ordering, and pair identity still require evidence.
- A cross-system write sequence is not atomic; preflight/no-op skipping/read-back reduce risk but cannot provide distributed atomicity. Report partial outcomes and never imply otherwise.

## Incremental implementation plan

1. **Local model and grammar:** finalize immutable tagged effort and role, compatibility adapter, terminal token rules and byte-preserving edits; update canonical/format specs. Add grammar, boundary, contradiction, legacy RPE/comment, consolidation and round-trip tests.
2. **Projection and verification:** add preview accounting, exact convertible mapping, one-row-per-physical-set effort projection, omission reasons and read-back normalization. Update WxR spec. Fake provider tests assert precision and all physical sets.
3. **Reconciliation and CLI:** add objective matching, subset merge, ambiguity/divergence checks, stable-snapshot validation, unchanged-target skipping and local byte no-op. Preserve partial failure behavior; verify preview, first sync, second sync and changed snapshot with fakes.
4. **Compatibility guidance:** update README, relevant format/OpenSpec, `AGENTS.md` and applicable skills. Run authorized focused, differential and full quality checks. Garmin set discovery/table import remain separate approval topics.

## References

- Repository: `src/training_sync/domain/training.py`, `src/training_sync/renderers/weightxreps_text.py`, `src/training_sync/weightxreps/jeditor.py`, `src/training_sync/weightxreps/client.py`, `src/training_sync/use_cases/sync_day.py`, `src/training_sync/vault/training_block.py`, `src/training_sync/domain/planned_workout.py`, `src/training_sync/garmin/activity.py`, `src/training_sync/garmin/import_strength.py`, `src/training_sync/data/exercise_catalog.toml`.
- Specs: `openspec/specs/canonical-training-model/spec.md`; `openspec/specs/weightxreps-cardio-sync/spec.md`.
- Public references: [JEditorSaveRow](https://github.com/bandinopla/weightxreps-server/blob/HEAD/docs/JEditorSaveRow.md), [server resolver](https://github.com/bandinopla/weightxreps-server/blob/HEAD/server/db/resolvers/save-journal.js), [client tokenizer](https://github.com/bandinopla/weightxreps-client/blob/HEAD/src/componentes/journal/tokenizer.js), [set types](https://github.com/bandinopla/weightxreps-client/blob/HEAD/src/data/set-types.js).
