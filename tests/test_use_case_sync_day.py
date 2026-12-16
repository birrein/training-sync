from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from training_sync.domain.garmin_activity import GarminActivity
from training_sync.renderers.garmin_daily import render_training_activities
from training_sync.renderers.weightxreps_text import (
    ParsedExercise,
    ParsedSetLine,
    ParsedTrainingDay,
    parse_weightxreps_text,
)
from training_sync.use_cases.sync_day import (
    SYNC_DAY_DEFAULT_SCOPE,
    PartialSyncFailure,
    SyncDependencies,
    apply_sync_plan,
    build_complete_training_day,
    preflight_sync_day,
    sync_day,
)
from training_sync.weightxreps.client import VerificationMismatch
from training_sync.weightxreps.exercise_mapping import ExerciseMapping
from training_sync.weightxreps.exercise_resolution import ExerciseResolutionRequired

DATE = "2026-07-03"


class _SnapshotResponse:
    status_code = 200

    def __init__(self, payload):
        self.payload = payload

    def json(self):
        return self.payload

    def raise_for_status(self):
        return None


class _SnapshotSession:
    def __init__(self, provider):
        self.provider = provider

    def post(self, _url, json, headers):
        self.provider.snapshot_calls += 1
        if self.provider.snapshot_error is not None:
            raise self.provider.snapshot_error
        return _SnapshotResponse({"data": {"jeditor": self.provider.remote_day}})


def _provider_day_from_rows(rows, exercise_ids):
    id_to_name = {value: name for name, value in exercise_ids.items()}
    did = []
    if rows and rows[0].get("on"):
        did.append({"__typename": "JEditorDayTag", "on": rows[0]["on"]})
    for row in rows:
        if "bw" in row:
            did.append({"__typename": "JEditorBWTag", "bw": row["bw"]})
        elif row.get("eid") is not None:
            sets = []
            for erow in row.get("erows", []):
                if erow["type"] == 0:
                    weight = erow["w"]
                    sets.append({
                        "v": weight["v"], "r": erow["r"], "s": erow["s"],
                        "rpe": erow.get("rpe", 0), "lb": weight.get("lb", 0),
                        "usebw": weight.get("usebw", 0), "type": 0,
                        "t": None, "d": None, "dunit": None, "c": erow.get("c"),
                    })
                else:
                    distance = erow.get("d") or {}
                    sets.append({
                        "v": 0, "r": erow["r"], "s": erow["s"], "rpe": 0,
                        "lb": 0, "usebw": 0, "type": erow["type"],
                        "t": erow.get("t"),
                        "d": distance.get("val") if isinstance(distance, dict) else distance,
                        "dunit": distance.get("unit") if isinstance(distance, dict) else erow.get("dunit"),
                        "c": erow.get("c"),
                    })
            did.append({"__typename": "JEditorEBlock", "e": row["eid"], "sets": sets})
    return {
        "baseBW": None,
        "exercises": [{"e": {"id": eid, "name": name}} for eid, name in id_to_name.items()],
        "did": did,
    }


def _provider_day_for_fixture(fixture_text, exercise_ids, *, bodyweight=71.4):
    parsed = parse_weightxreps_text(fixture_text)
    id_to_name = {value: name for name, value in exercise_ids.items()}
    did = [
        {"__typename": "JEditorDayTag", "on": parsed.date},
        {"__typename": "JEditorBWTag", "bw": bodyweight},
    ]
    for exercise in parsed.exercises:
        exercise_id = exercise_ids[exercise.name]
        sets = []
        physical = [
            (line, reps)
            for line in exercise.sets
            for reps in line.reps
        ]
        for index, (line, reps) in enumerate(physical):
            is_last = index == len(physical) - 1
            effort = line.effort
            rpe = 0
            if is_last and effort is not None:
                rpe = 10 - effort.value if effort.metric == "rir" else effort.value
            sets.append({
                "v": line.weight_kg, "r": reps, "s": 1, "rpe": rpe,
                "lb": 0, "usebw": int(line.uses_bodyweight), "type": 0,
                "t": None, "d": None, "dunit": None, "c": None,
            })
        did.append({"__typename": "JEditorEBlock", "e": exercise_id, "sets": sets})
    walking_id = exercise_ids["Walking"]
    did.append({
        "__typename": "JEditorEBlock", "e": walking_id,
        "sets": [{
            "v": 0, "r": 1, "s": 1, "rpe": 0, "lb": 0,
            "usebw": 0, "type": 2, "t": 600_000,
            "d": 12_500_000, "dunit": "km", "c": "Older walk context",
        }],
    })
    return {
        "baseBW": bodyweight,
        "exercises": [{"e": {"id": eid, "name": name}} for eid, name in id_to_name.items()],
        "did": did,
    }


def _snapshot_fixture_dependencies(tmp_path):
    fixture_path = Path(__file__).parent / "fixtures/strength-set-effort-anonymized.md"
    fixture = fixture_path.read_text(encoding="utf-8").replace("2026-01-01", DATE)
    exercise_ids = {
        **{f"Synthetic {name}": 1000 + index for index, name in enumerate(
            ("One", "Two", "Three", "Four", "Five", "Six", "Seven"), start=1
        )},
        "Running": 30,
        "Cycling": 40,
        "Walking": 50,
    }
    parsed = parse_weightxreps_text(fixture)
    assert len(parsed.exercises) == 7
    assert sum(len(line.reps) for exercise in parsed.exercises for line in exercise.sets) == 20
    remote_day = _provider_day_for_fixture(fixture, exercise_ids)
    running = activity(101, f"{DATE} 07:00:00", "running")
    running["activityName"] = "Morning Run"
    cycling = activity(102, f"{DATE} 18:00:00", "cycling")
    cycling["activityName"] = "Evening Ride"
    existing_run = render_training_activities(
        DATE, [GarminActivity.from_garmin(running)]
    ).replace("\n", "\r\n")
    prefix = "# Friday\r\n\r\n## ✅ Tasks\r\n- Keep task bytes\r\n\r\n## 🏃 Training\r\n"
    suffix = "\r\n\r\n## 📚 Reading & Study\r\n- Keep reading bytes\r\n\r\n## 🧘 Notes\r\nKeep note bytes\r\n"
    training = (
        "- Human training context\r\n"
        "```text\r\n" + fixture.replace("\n", "\r\n") + "\r\n```\r\n\r\n"
        + existing_run + "\r\n> Preserve this run context verbatim\r\n"
    )
    original = (prefix + training + suffix).encode("utf-8")
    vault = tmp_path / "vault"
    daily = vault / "daily/2026/07-July/2026-07-03-Friday.md"
    daily.parent.mkdir(parents=True)
    daily.write_bytes(original)
    garmin = FakeGarmin([cycling, running])
    weightxreps = SnapshotWeightxReps(
        remote_day=remote_day,
        exercise_ids=exercise_ids,
    )
    deps = SyncDependencies(
        garmin=garmin,
        weightxreps=weightxreps,
        vault_root=vault,
        mappings=[],
        user_id=None,
    )
    return deps, daily, original, fixture, prefix.encode(), suffix.encode(), running, cycling


def test_sync_fixture_append_preserves_note_and_remote_state_then_second_run_is_full_noop(
    monkeypatch, tmp_path
):
    deps, daily, original, fixture, prefix, suffix, running, _cycling = _snapshot_fixture_dependencies(tmp_path)
    original_run = render_training_activities(
        DATE, [GarminActivity.from_garmin(running)]
    ).replace("\n", "\r\n")
    writes = []
    original_write_bytes = Path.write_bytes
    original_write_text = Path.write_text

    def spy_write_bytes(path, data):
        if path == daily:
            writes.append((path, data))
        return original_write_bytes(path, data)

    def spy_write_text(path, data, *args, **kwargs):
        if path == daily:
            writes.append((path, data))
        return original_write_text(path, data, *args, **kwargs)

    monkeypatch.setattr(Path, "write_bytes", spy_write_bytes)
    monkeypatch.setattr(Path, "write_text", spy_write_text)
    first = sync_day(DATE, yes=True, deps=deps)
    first_bytes = daily.read_bytes()
    first_mtime = daily.stat().st_mtime_ns
    first_saves = [call for call in deps.weightxreps.writes if call[0] == "save"]
    first_verifies = deps.weightxreps.verify_calls

    assert first.weightxreps_verified is True
    assert len(first_saves) == 1
    assert first_verifies == 1
    assert len(writes) == 1
    assert first_bytes.startswith(prefix) and first_bytes.endswith(suffix)
    assert fixture.replace("\n", "\r\n").encode() in first_bytes
    assert original_run.encode() in first_bytes
    assert b"> Preserve this run context verbatim\r\n" in first_bytes
    assert first_bytes.count(b"- Morning Run") == 1
    assert first_bytes.count(b"- Evening Ride") == 1
    assert b"@ 71.4 bw" in first_bytes
    assert b"@warmup" in first_bytes and b"@4+ rir" in first_bytes
    assert first_bytes.count(b"## ") == original.count(b"## ")

    saved_rows = first_saves[0][1]
    strength_rows = [row for row in saved_rows if row.get("eid") in set(range(1001, 1008))]
    assert sum(set_row.get("s", 1) for row in strength_rows for set_row in row["erows"]) == 20
    assert all("Unconsolidated reps" not in str(row) for row in saved_rows)
    provider_strength_sets = [set_row for row in strength_rows for set_row in row["erows"]]
    assert all(set_row.get("type") == 0 for set_row in provider_strength_sets)
    assert all(set_row["s"] == 1 for set_row in provider_strength_sets)
    assert sum("rpe" in set_row for set_row in provider_strength_sets) == 17
    assert all("role" not in set_row and "c" not in set_row for set_row in provider_strength_sets)
    assert all(
        set_row.get("rpe") is None
        for row in strength_rows
        for set_row in row["erows"]
        if row["eid"] == 1001 and set_row["r"] == 5 and set_row["w"]["v"] == 20
    )
    assert any("omitted (warm-up role" in line for line in first.projection_diagnostics)
    assert any("omitted (lower-bound effort" in line for line in first.projection_diagnostics)
    assert {row.get("eid") for row in saved_rows if row.get("eid")} >= {30, 40, 50}
    walking = next(row for row in saved_rows if row.get("eid") == 50)
    assert walking["erows"][0]["c"] == "Older walk context"
    assert deps.weightxreps.verify_calls == 1

    writes.clear()
    result = sync_day(DATE, yes=True, deps=deps)

    assert result.weightxreps_verified is True
    assert result.remote_noop is True
    assert daily.read_bytes() == first_bytes
    assert daily.stat().st_mtime_ns == first_mtime
    assert writes == []
    assert len([call for call in deps.weightxreps.writes if call[0] == "save"]) == 1
    assert deps.weightxreps.verify_calls == 1


def test_fixture_sync_reuses_rounded_note_objective_on_second_run(monkeypatch, tmp_path):
    deps, daily, _original, _fixture, prefix, suffix, _running, cycling = (
        _snapshot_fixture_dependencies(tmp_path)
    )
    cycling["distance"] = 5003.2
    cycling["duration"] = 1800.123

    first = sync_day(DATE, yes=True, deps=deps)
    first_bytes = daily.read_bytes()
    first_mtime = daily.stat().st_mtime_ns
    saves_before_second = [call for call in deps.weightxreps.writes if call[0] == "save"]
    verifies_before_second = deps.weightxreps.verify_calls
    cycling_row = next(row for row in saves_before_second[0][1] if row.get("eid") == 40)
    cycling_set = cycling_row["erows"][0]

    assert first.daily_noop is False
    assert b"5.00km\r\n@ Duration: 00:30:00.1" in first_bytes
    assert first_bytes.startswith(prefix) and first_bytes.endswith(suffix)
    assert b"> Preserve this run context verbatim\r\n" in first_bytes
    assert cycling_set["t"] == 1_800_123
    assert cycling_set["d"] == {"val": 50_032_000, "unit": "km"}

    second = sync_day(DATE, yes=True, deps=deps)

    assert second.daily_noop is True
    assert second.remote_noop is True
    assert daily.read_bytes() == first_bytes
    assert daily.stat().st_mtime_ns == first_mtime
    assert len([call for call in deps.weightxreps.writes if call[0] == "save"]) == 1
    assert deps.weightxreps.verify_calls == verifies_before_second == 1


def test_remote_failure_when_note_is_already_current_does_not_claim_daily_was_written(tmp_path):
    recorded = activity(101, f"{DATE} 07:00:00", "running")
    rendered = render_training_activities(
        DATE, [GarminActivity.from_garmin(recorded)]
    )
    content = rendered + "\n> Keep this existing context"
    cause = RuntimeError("connection lost after request")
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[recorded],
        daily_content=content,
        save_error=cause,
    )
    original = daily.read_bytes()
    original_mtime = daily.stat().st_mtime_ns

    with pytest.raises(PartialSyncFailure) as exc:
        sync_day(DATE, yes=True, deps=deps)

    assert exc.value.daily_written is False
    assert str(exc.value) == (
        f"Partial sync failure for {DATE}: daily note unchanged at {daily}; "
        "Weight x Reps failed (remote outcome may be uncertain): connection lost after request"
    )
    assert daily.read_bytes() == original
    assert daily.stat().st_mtime_ns == original_mtime
    assert len(deps.weightxreps.writes) == 1
    assert deps.weightxreps.writes[0][0] == "save"


def test_preflight_fails_closed_on_same_title_existing_activity_with_changed_objective(tmp_path):
    recorded = activity(101, f"{DATE} 07:00:00", "running")
    recorded["activityName"] = "Morning Run"
    changed = dict(recorded)
    changed["distance"] = 4_000.0
    existing = render_training_activities(
        DATE, [GarminActivity.from_garmin(changed)]
    )
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[recorded],
        daily_content=existing,
        exercise_ids={"Running": 30},
    )
    original = daily.read_bytes()

    with pytest.raises(RuntimeError, match="Ambiguous existing Garmin entry.*objective differs"):
        preflight_sync_day(DATE, yes=True, deps=deps)

    assert daily.read_bytes() == original
    assert deps.weightxreps.writes == []


@pytest.mark.parametrize("failure", ["changed_snapshot", "read_failure"])
def test_sync_apply_rejects_changed_or_unreadable_remote_snapshot_before_any_write(
    tmp_path, failure
):
    deps, daily, original, *_rest = _snapshot_fixture_dependencies(tmp_path)
    plan = preflight_sync_day(DATE, yes=True, deps=deps)
    if failure == "changed_snapshot":
        deps.weightxreps.remote_day["did"].append({
            "__typename": "JEditorEBlock", "e": 50,
            "sets": [{"v": 0, "r": 1, "s": 1, "rpe": 0, "lb": 0,
                      "usebw": 0, "type": 1, "t": 60_000, "d": None,
                      "dunit": None, "c": "New remote walk"}],
        })
        expected = "changed after sync preflight"
    else:
        deps.weightxreps.snapshot_error = OSError("snapshot read unavailable")
        expected = "Cannot re-read Weight x Reps day before apply"

    with pytest.raises(RuntimeError, match=expected):
        apply_sync_plan(plan, deps=deps)

    assert daily.read_bytes() == original
    assert not [call for call in deps.weightxreps.writes if call[0] == "save"]


def test_sync_day_default_scope_excludes_newly_configured_providers():
    assert SYNC_DAY_DEFAULT_SCOPE.providers == ("vault", "weightxreps")
    assert SYNC_DAY_DEFAULT_SCOPE.all_configured is False


def activity(activity_id: int, start: str, type_key: str = "running") -> dict:
    return {
        "activityId": activity_id,
        "activityName": f"Activity {activity_id}",
        "startTimeLocal": start,
        "activityType": {"typeKey": type_key},
        "duration": 1800.0,
        "distance": 5000.0,
    }


class FakeGarmin:
    def __init__(self, activities):
        self.activities = activities
        self.calls = []

    def get_activities_by_date(self, start, end):
        self.calls.append((start, end))
        return self.activities


class FakeWeightxReps:
    def __init__(
        self,
        *,
        existing=False,
        exercise_ids=None,
        save_error=None,
        verification_error=None,
        remote_preserved=None,
        remote_snapshot_error=None,
    ):
        self.existing = existing
        self.exercise_ids_map = {
            "Running": 30,
            "Cycling": 40,
            "Walking": 50,
            "Swimming": 60,
            "Rowing": 70,
            "Cardio": 80,
        }
        self.exercise_ids_map.update(exercise_ids or {})
        self.calls = []
        self.writes = []
        self.save_error = save_error
        self.verification_error = verification_error
        self.remote_preserved = remote_preserved or ParsedTrainingDay(
            date=DATE,
            body_weight_kg=None,
        )
        self.remote_snapshot_error = remote_snapshot_error

    def remote_day_snapshot(self, date):
        self.calls.append(("remote_day_snapshot", date))
        if self.remote_snapshot_error is not None:
            raise self.remote_snapshot_error
        return SimpleNamespace(
            preserved=self.remote_preserved,
            has_content=self.existing,
        )

    def day_has_content(self, date):
        self.calls.append(("day_has_content", date))
        return self.existing

    def exercise_ids(self, date):
        self.calls.append(("exercise_ids", date))
        return self.exercise_ids_map

    def exercise_catalog(self, user_id):
        self.calls.append(("exercise_catalog", user_id))
        return self.exercise_ids_map

    def save_jeditor(self, rows):
        self.writes.append(("save", rows))
        if self.save_error is not None:
            raise self.save_error

    def verify_day(self, date, rows):
        self.writes.append(("verify", date, rows))
        if self.verification_error is not None:
            raise self.verification_error


class SnapshotWeightxReps(FakeWeightxReps):
    def __init__(self, *, remote_day, exercise_ids, snapshot_error=None):
        super().__init__(existing=True, exercise_ids=exercise_ids)
        self.remote_day = remote_day
        self.snapshot_error = snapshot_error
        self.snapshot_calls = 0
        self.verify_calls = 0

    def _client(self):
        from training_sync.weightxreps.client import WeightxRepsClient

        return WeightxRepsClient("fake", session=_SnapshotSession(self))

    def remote_day_snapshot(self, date):
        self.calls.append(("remote_day_snapshot", date))
        return self._client().remote_day_snapshot(date)

    def exercise_ids(self, date):
        return self._client().exercise_ids(date)

    def exercise_catalog(self, user_id):
        return self._client().exercise_catalog(user_id)

    def save_jeditor(self, rows):
        self.writes.append(("save", rows))
        self.remote_day = _provider_day_from_rows(rows, self.exercise_ids_map)

    def verify_day(self, date, rows):
        self.verify_calls += 1
        self.writes.append(("verify", date, rows))
        self._client().verify_day(date, rows)


def fake_dependencies(
    tmp_path: Path,
    *,
    activities,
    daily_content="",
    create_daily=True,
    existing_remote=False,
    exercise_ids=None,
    mappings=None,
    user_id=None,
    save_error=None,
    verification_error=None,
    remote_preserved=None,
    remote_snapshot_error=None,
):
    vault = tmp_path / "vault"
    daily = vault / "daily/2026/07-July/2026-07-03-Friday.md"
    if create_daily:
        daily.parent.mkdir(parents=True)
        daily.write_text(
            f"# Friday\n\n## 🏃 Training\n{daily_content}\n\n## 📚 Reading & Study\n",
            encoding="utf-8",
        )
    garmin = FakeGarmin(activities)
    weightxreps = FakeWeightxReps(
        existing=existing_remote,
        exercise_ids=exercise_ids,
        save_error=save_error,
        verification_error=verification_error,
        remote_preserved=remote_preserved,
        remote_snapshot_error=remote_snapshot_error,
    )
    deps = SyncDependencies(
        garmin=garmin,
        weightxreps=weightxreps,
        vault_root=vault,
        mappings=mappings or [],
        user_id=user_id,
    )
    return deps, daily


def assert_no_writes(deps, daily, original=None):
    assert deps.weightxreps.writes == []
    if original is not None:
        assert daily.read_text(encoding="utf-8") == original


def test_garmin_activity_normalizes_required_and_optional_fields():
    normalized = GarminActivity.from_garmin(
        {
            **activity(10, "2026-07-03 07:00:00", "cycling"),
            "averageHR": "148",
            "maxHR": 171,
            "elevationGain": "158.5",
            "avgPower": 177.9,
            "calories": "530",
            "activityTrainingLoad": "84.2",
        }
    )

    assert normalized == GarminActivity(
        activity_id=10,
        name="Activity 10",
        start_time="2026-07-03 07:00:00",
        type_key="cycling",
        duration_ms=1_800_000,
        distance_m=5000.0,
        average_hr=148,
        max_hr=171,
        elevation_gain_m=158.5,
        average_power_w=177,
        calories=530,
        training_load=84.2,
    )


def test_garmin_activity_accepts_missing_optional_values():
    raw = activity(10, "2026-07-03 07:00:00")
    raw["distance"] = None

    normalized = GarminActivity.from_garmin(raw)

    assert normalized.distance_m is None
    assert normalized.average_hr is None
    assert normalized.max_hr is None
    assert normalized.elevation_gain_m is None
    assert normalized.average_power_w is None
    assert normalized.calories is None
    assert normalized.training_load is None


@pytest.mark.parametrize("start_time", [None, "", "2026-07-03", "03-07-2026 07:00:00", "not-a-time"])
def test_garmin_activity_rejects_missing_or_malformed_local_start_time(start_time):
    raw = activity(10, "2026-07-03 07:00:00")
    raw["startTimeLocal"] = start_time

    with pytest.raises(ValueError, match="startTimeLocal"):
        GarminActivity.from_garmin(raw)


def test_preflight_reads_daily_note_once_for_snapshot_and_decode(monkeypatch, tmp_path):
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[activity(1, "2026-07-03 07:00:00")],
        daily_content="""```text
2026-07-03

#Barbell Row
51kg x 12, 12, 12
```""",
        exercise_ids={"Barbell Row": 20},
    )
    original_read_bytes = Path.read_bytes
    reads = []

    def observed_read_bytes(path):
        if path == daily:
            reads.append(path)
        return original_read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", observed_read_bytes)

    preflight_sync_day(DATE, yes=True, deps=deps)

    assert reads == [daily]


def test_preflight_orders_every_activity_and_does_not_write(tmp_path):
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[
            activity(30, "2026-07-03 18:00:00"),
            activity(20, "2026-07-03 07:00:00"),
            activity(10, "2026-07-03 07:00:00"),
        ],
    )
    original = daily.read_text(encoding="utf-8")

    plan = preflight_sync_day(DATE, yes=True, deps=deps)

    assert [item.activity_id for item in plan.activities] == [10, 20, 30]
    assert deps.garmin.calls == [(DATE, DATE)]
    assert_no_writes(deps, daily, original)


@pytest.mark.parametrize("activity_count", [1, 2])
def test_preflight_accepts_one_or_multiple_activities_without_writing(tmp_path, activity_count):
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[activity(index, f"2026-07-03 0{index}:00:00") for index in range(1, activity_count + 1)],
    )
    original = daily.read_text(encoding="utf-8")

    plan = preflight_sync_day(DATE, yes=True, deps=deps)

    assert len(plan.activities) == activity_count
    assert_no_writes(deps, daily, original)


def test_preflight_rejects_zero_activities_without_writing(tmp_path):
    deps, daily = fake_dependencies(tmp_path, activities=[])
    original = daily.read_text(encoding="utf-8")

    with pytest.raises(RuntimeError, match="No Garmin activities"):
        preflight_sync_day(DATE, yes=True, deps=deps)

    assert_no_writes(deps, daily, original)


def test_preflight_rejects_missing_daily_without_writing(tmp_path):
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[activity(1, "2026-07-03 07:00:00")],
        create_daily=False,
    )

    with pytest.raises(FileNotFoundError, match="Daily note not found"):
        preflight_sync_day(DATE, yes=True, deps=deps)

    assert_no_writes(deps, daily)
    assert not daily.exists()


def test_preflight_rejects_missing_training_heading_without_writing(tmp_path):
    deps, daily = fake_dependencies(tmp_path, activities=[activity(1, "2026-07-03 07:00:00")])
    daily.write_text("# Friday\n\n## 📚 Reading & Study\n", encoding="utf-8")
    original = daily.read_text(encoding="utf-8")

    with pytest.raises(ValueError, match="Training section not found"):
        preflight_sync_day(DATE, yes=True, deps=deps)

    assert_no_writes(deps, daily, original)


@pytest.mark.parametrize("near_miss", ["## 🏃 Training Plan", "## 🏃 Training extra", "### 🏃 Training"])
def test_preflight_rejects_near_miss_training_heading_without_writing(tmp_path, near_miss):
    deps, daily = fake_dependencies(tmp_path, activities=[activity(1, "2026-07-03 07:00:00")])
    daily.write_text(f"# Friday\n\n{near_miss}\n\n## 📚 Reading & Study\n", encoding="utf-8")
    original = daily.read_text(encoding="utf-8")

    with pytest.raises(ValueError, match="Training section not found"):
        preflight_sync_day(DATE, yes=True, deps=deps)

    assert_no_writes(deps, daily, original)


def test_preflight_rejects_existing_daily_content_without_yes_and_does_not_write(tmp_path):
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[activity(1, "2026-07-03 07:00:00")],
        daily_content="Already logged",
    )
    original = daily.read_text(encoding="utf-8")

    with pytest.raises(RuntimeError, match="--yes"):
        preflight_sync_day(DATE, yes=False, deps=deps)

    assert_no_writes(deps, daily, original)


def test_preflight_preserves_strength_while_replacing_daily_cardio_in_memory_with_yes(tmp_path):
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[activity(1, "2026-07-03 07:00:00")],
        daily_content="""```text
2026-07-03

#Known Exercise
10kg x 5
```""",
        exercise_ids={"Known Exercise": 10},
    )
    original = daily.read_text(encoding="utf-8")

    plan = preflight_sync_day(DATE, yes=True, deps=deps)

    assert plan.original_daily == original
    assert plan.updated_daily != original
    assert plan.updated_daily.count("#Known Exercise") == 1
    assert "- Activity 1" in plan.updated_daily
    assert plan.updated_daily.count("## 🏃 Training") == 1
    assert_no_writes(deps, daily, original)


def test_apply_writes_updated_daily_once_before_weightxreps(monkeypatch, tmp_path):
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[activity(1, "2026-07-03 07:00:00")],
    )
    plan = preflight_sync_day(DATE, yes=True, deps=deps)
    events = []
    original_write_bytes = Path.write_bytes

    def observed_write_bytes(path, data):
        events.append(("daily", path))
        return original_write_bytes(path, data)

    def observed_save(rows):
        events.append(("weightxreps", rows))

    monkeypatch.setattr(Path, "write_bytes", observed_write_bytes)
    monkeypatch.setattr(deps.weightxreps, "save_jeditor", observed_save)

    apply_sync_plan(plan, deps=deps)

    assert events == [
        ("daily", daily),
        ("weightxreps", list(plan.weightxreps_rows)),
    ]
    assert daily.read_text(encoding="utf-8") == plan.updated_daily


def test_apply_rejects_changed_local_snapshot_before_any_write(tmp_path):
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[activity(1, "2026-07-03 07:00:00")],
    )
    plan = preflight_sync_day(DATE, yes=True, deps=deps)
    daily.write_text("changed after preflight", encoding="utf-8")

    with pytest.raises(RuntimeError, match="Daily note changed after sync preflight"):
        apply_sync_plan(plan, deps=deps)

    assert daily.read_text(encoding="utf-8") == "changed after preflight"
    assert deps.weightxreps.writes == []


def test_apply_rejects_changed_remote_snapshot_before_any_write(tmp_path):
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[activity(1, "2026-07-03 07:00:00")],
    )
    plan = preflight_sync_day(DATE, yes=True, deps=deps)
    deps.weightxreps.existing = True

    with pytest.raises(RuntimeError, match="Weight x Reps day changed after sync preflight"):
        apply_sync_plan(plan, deps=deps)

    assert deps.weightxreps.writes == []
    assert daily.read_text(encoding="utf-8") == plan.original_daily


def test_apply_skips_daily_write_when_planned_bytes_are_unchanged(monkeypatch, tmp_path):
    deps, _daily = fake_dependencies(
        tmp_path,
        activities=[activity(1, "2026-07-03 07:00:00")],
    )
    plan = preflight_sync_day(DATE, yes=True, deps=deps)
    unchanged = replace(plan, updated_daily=plan.original_daily)
    monkeypatch.setattr(
        Path,
        "write_bytes",
        lambda *args, **kwargs: pytest.fail("unchanged daily bytes must not be written"),
    )

    apply_sync_plan(unchanged, deps=deps)

    assert deps.weightxreps.writes[0][0] == "save"


def test_apply_returns_verified_result_after_matching_remote_readback(tmp_path):
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[activity(1, "2026-07-03 07:00:00")],
    )
    plan = preflight_sync_day(DATE, yes=True, deps=deps)

    result = apply_sync_plan(plan, deps=deps)

    assert result.weightxreps_verified is True
    assert deps.weightxreps.writes == [
        ("save", list(plan.weightxreps_rows)),
        ("verify", DATE, list(plan.weightxreps_rows)),
    ]
    assert daily.read_text(encoding="utf-8") == plan.updated_daily


def test_apply_wraps_save_error_after_preserving_written_daily(tmp_path):
    cause = RuntimeError("remote save unavailable")
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[activity(1, "2026-07-03 07:00:00")],
        save_error=cause,
    )
    plan = preflight_sync_day(DATE, yes=True, deps=deps)

    with pytest.raises(PartialSyncFailure) as exc:
        apply_sync_plan(plan, deps=deps)

    assert exc.value.date == DATE
    assert exc.value.daily_path == daily
    assert exc.value.cause is cause
    assert exc.value.daily_written is True
    assert str(exc.value) == (
        f"Partial sync failure for {DATE}: daily written to {daily}; "
        "Weight x Reps failed: remote save unavailable"
    )
    assert daily.read_text(encoding="utf-8") == plan.updated_daily


def test_apply_wraps_verification_mismatch_with_details_and_preserves_daily(tmp_path):
    mismatch = VerificationMismatch(
        expected=[
            {
                "eid": 30,
                "sets": [
                    {"type": 2, "t": 1_800_000, "d": 50_000_000, "dunit": "km"}
                ],
            }
        ],
        observed=[
            {
                "eid": 30,
                "sets": [
                    {"type": 2, "t": 1_800_000, "d": 50_000_000, "dunit": "mi"}
                ],
            }
        ],
    )
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[activity(1, "2026-07-03 07:00:00")],
        verification_error=mismatch,
    )
    plan = preflight_sync_day(DATE, yes=True, deps=deps)

    with pytest.raises(PartialSyncFailure) as exc:
        apply_sync_plan(plan, deps=deps)

    assert exc.value.cause is mismatch
    assert "expected=" in str(exc.value)
    assert "observed=" in str(exc.value)
    assert daily.read_text(encoding="utf-8") == plan.updated_daily


def test_apply_retry_saves_identical_rows_after_partial_failure(tmp_path):
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[
            activity(20, "2026-07-03 18:00:00", "cycling"),
            activity(10, "2026-07-03 07:00:00", "running"),
        ],
        daily_content="""```text
2026-07-03

#Barbell Row
51kg x 12, 12, 12

#Running
2.50km
@ Duration: 00:15:00.0
@ Avg HR: 120
```""",
        exercise_ids={"Barbell Row": 20, "Running": 30, "Cycling": 40},
        save_error=RuntimeError("first save failed"),
    )

    plan = preflight_sync_day(DATE, yes=True, deps=deps)

    with pytest.raises(PartialSyncFailure):
        apply_sync_plan(plan, deps=deps)
    first_rows = deps.weightxreps.writes[0][1]
    deps.weightxreps.save_error = None

    retry_plan = preflight_sync_day(DATE, yes=True, deps=deps)
    result = apply_sync_plan(retry_plan, deps=deps)
    second_rows = deps.weightxreps.writes[1][1]

    assert first_rows == second_rows
    assert result.weightxreps_verified is True
    assert daily.read_text(encoding="utf-8").count("## 🏃 Training") == 1


def test_sync_day_retry_rebuilds_identical_full_day_from_retained_daily(tmp_path):
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[
            activity(20, "2026-07-03 18:00:00", "cycling"),
            activity(10, "2026-07-03 07:00:00", "running"),
        ],
        daily_content="""```text
2026-07-03
@ 71.4 bw

#Barbell Row
51kg x 12, 12, 12

#Running
2.50km
@ Duration: 00:15:00.0
@ Avg HR: 120
```""",
        exercise_ids={"Barbell Row": 20, "Running": 30, "Cycling": 40},
        save_error=RuntimeError("first save failed"),
    )

    with pytest.raises(PartialSyncFailure):
        sync_day(DATE, yes=True, deps=deps)
    first_rows = deps.weightxreps.writes[0][1]
    retained_daily = daily.read_text(encoding="utf-8")
    deps.weightxreps.save_error = None

    result = sync_day(DATE, yes=True, deps=deps)
    second_rows = deps.weightxreps.writes[1][1]

    assert first_rows[0] == {"bw": 71.4, "lb": 0}
    assert [row.get("eid") for row in first_rows if "eid" in row] == [20, 30, 40]
    assert second_rows == first_rows
    assert result.weightxreps_verified is True
    assert "@ 71.4 bw" in retained_daily
    assert "#Barbell Row" in retained_daily
    assert "2.50km" in retained_daily
    assert "@ Avg HR: 120" in retained_daily
    assert retained_daily.count("- Activity 10") == 1
    assert retained_daily.count("- Activity 20") == 1
    assert daily.read_text(encoding="utf-8") == retained_daily


def test_sync_day_directly_runs_preflight_apply_and_verification(tmp_path):
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[activity(1, "2026-07-03 07:00:00")],
    )

    result = sync_day(DATE, yes=True, deps=deps)

    assert result.daily_path == daily
    assert result.activity_count == 1
    assert result.weightxreps_verified is True
    assert [write[0] for write in deps.weightxreps.writes] == ["save", "verify"]


def test_preflight_rejects_existing_remote_content_without_yes_and_does_not_write(tmp_path):
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[activity(1, "2026-07-03 07:00:00")],
        existing_remote=True,
    )
    original = daily.read_text(encoding="utf-8")

    with pytest.raises(RuntimeError, match="--yes"):
        preflight_sync_day(DATE, yes=False, deps=deps)

    assert_no_writes(deps, daily, original)


def test_preflight_rejects_unresolved_exercises_without_writing(tmp_path):
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[activity(1, "2026-07-03 07:00:00")],
        daily_content="""```text
2026-07-03

#Unknown Exercise
10kg x 5
```""",
        exercise_ids={"Known Exercise": 10},
        mappings=[
            ExerciseMapping(
                weightxreps_name="Different Exercise",
                weightxreps_id=20,
                aliases=["Different Exercise"],
            )
        ],
    )
    original = daily.read_text(encoding="utf-8")

    with pytest.raises(ExerciseResolutionRequired):
        preflight_sync_day(DATE, yes=True, deps=deps)

    assert_no_writes(deps, daily, original)


def test_preflight_rejects_exercises_that_would_be_created_without_writing(tmp_path):
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[activity(1, "2026-07-03 07:00:00")],
        mappings=[
            ExerciseMapping(
                weightxreps_name="Running",
                weightxreps_id=None,
                aliases=["Running"],
                create_if_missing=True,
            )
        ],
        user_id=123,
    )
    deps.weightxreps.exercise_ids_map = {}
    original = daily.read_text(encoding="utf-8")

    with pytest.raises(RuntimeError, match="cannot create Weight x Reps exercises: Running"):
        preflight_sync_day(DATE, yes=True, deps=deps)

    assert_no_writes(deps, daily, original)


def test_preflight_preserves_strength_and_builds_one_structured_block_per_cardio_activity(tmp_path):
    running = activity(10, "2026-07-03 07:00:00", "running")
    running.update({"activityName": "Morning Run", "averageHR": 148})
    cycling = activity(20, "2026-07-03 18:00:00", "cycling")
    cycling.update({"activityName": "Zwift Ride", "elevationGain": 158})
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[cycling, running],
        daily_content="""```text
2026-07-03
@ 71.4 bw

#Chin Up
BW x 5, 5, 5

#Barbell Row
51kg x 12, 12, 12
```""",
        exercise_ids={"Chin Up": 10, "Barbell Row": 20, "Running": 30, "Cycling": 40},
    )
    original = daily.read_text(encoding="utf-8")

    plan = preflight_sync_day(DATE, yes=True, deps=deps)

    assert plan.weightxreps_rows == (
        {"bw": 71.4, "lb": 0},
        {"on": DATE},
        {
            "eid": 10,
            "erows": [{"w": {"v": 0.0, "lb": 0, "usebw": 1}, "r": 5, "s": 3, "type": 0}],
        },
        {
            "eid": 20,
            "erows": [{"w": {"v": 51.0, "lb": 0}, "r": 12, "s": 3, "type": 0}],
        },
        {
            "eid": 30,
            "erows": [
                {
                    "w": 0,
                    "r": 1,
                    "s": 1,
                    "type": 2,
                    "t": 1_800_000,
                    "d": {"val": 50_000_000, "unit": "km"},
                    "c": "Morning Run | Avg HR: 148",
                }
            ],
        },
        {
            "eid": 40,
            "erows": [
                {
                    "w": 0,
                    "r": 1,
                    "s": 1,
                    "type": 2,
                    "t": 1_800_000,
                    "d": {"val": 50_000_000, "unit": "km"},
                    "c": "Zwift Ride | Elev Gain: 158 m",
                }
            ],
        },
    )
    assert daily.read_text(encoding="utf-8") == original


def test_preflight_preserves_representable_remote_bodyweight_and_strength_missing_locally(tmp_path):
    remote = ParsedTrainingDay(
        date=DATE,
        body_weight_kg=72.3,
        exercises=[
            ParsedExercise(
                name="Barbell Row",
                sets=[ParsedSetLine(weight_kg=51.0, reps=(12, 12, 12))],
            )
        ],
    )
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[activity(1, "2026-07-03 07:00:00")],
        existing_remote=True,
        remote_preserved=remote,
        exercise_ids={"Barbell Row": 20},
    )
    original = daily.read_text(encoding="utf-8")

    plan = preflight_sync_day(DATE, yes=True, deps=deps)

    assert plan.weightxreps_rows[:3] == (
        {"bw": 72.3, "lb": 0},
        {"on": DATE},
        {
            "eid": 20,
            "erows": [{"w": {"v": 51.0, "lb": 0}, "r": 12, "s": 3, "type": 0}],
        },
    )
    assert "@ 72.3 bw" in plan.updated_daily
    assert "#Barbell Row" in plan.updated_daily
    assert_no_writes(deps, daily, original)


def test_preflight_aborts_before_writes_for_unrepresentable_remote_strength_with_empty_daily(tmp_path):
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[activity(1, "2026-07-03 07:00:00")],
        existing_remote=True,
        remote_snapshot_error=RuntimeError("remote strength is unrepresentable"),
    )
    original = daily.read_text(encoding="utf-8")

    with pytest.raises(RuntimeError, match="unrepresentable"):
        preflight_sync_day(DATE, yes=True, deps=deps)

    assert_no_writes(deps, daily, original)


@pytest.mark.parametrize(
    "remote",
    [
        ParsedTrainingDay(
            date=DATE,
            body_weight_kg=None,
            exercises=[
                ParsedExercise(
                    name="Chin Up",
                    sets=[
                        ParsedSetLine(
                            weight_kg=12.5,
                            reps=(5, 5, 5),
                            uses_bodyweight=True,
                        )
                    ],
                )
            ],
        ),
        ParsedTrainingDay(
            date=DATE,
            body_weight_kg=71.1234567,
            exercises=[],
        ),
    ],
    ids=["weighted-bodyweight", "high-precision-bodyweight"],
)
def test_preflight_rejects_remote_snapshot_that_cannot_round_trip_without_writes(tmp_path, remote):
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[activity(1, "2026-07-03 07:00:00")],
        existing_remote=True,
        remote_preserved=remote,
        exercise_ids={"Chin Up": 10},
    )
    original = daily.read_text(encoding="utf-8")

    with pytest.raises(ValueError, match="round-trip|unrepresentable"):
        preflight_sync_day(DATE, yes=True, deps=deps)

    assert_no_writes(deps, daily, original)


def test_fresh_retry_preserves_representable_remote_strength_after_partial_failure(tmp_path):
    remote = ParsedTrainingDay(
        date=DATE,
        body_weight_kg=72.3,
        exercises=[
            ParsedExercise(
                name="Barbell Row",
                sets=[ParsedSetLine(weight_kg=51.0, reps=(12, 12, 12))],
            )
        ],
    )
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[activity(1, "2026-07-03 07:00:00")],
        existing_remote=True,
        remote_preserved=remote,
        exercise_ids={"Barbell Row": 20},
        save_error=RuntimeError("first save failed"),
    )

    with pytest.raises(PartialSyncFailure):
        sync_day(DATE, yes=True, deps=deps)
    first_rows = deps.weightxreps.writes[0][1]
    deps.weightxreps.save_error = None

    result = sync_day(DATE, yes=True, deps=deps)
    second_rows = deps.weightxreps.writes[1][1]

    assert second_rows == first_rows
    assert result.weightxreps_verified is True
    retained = daily.read_text(encoding="utf-8")
    assert "@ 72.3 bw" in retained
    assert "#Barbell Row" in retained


@pytest.mark.parametrize(
    ("local_content", "remote"),
    [
        (
            """```text
2026-07-03
@ 71.4 bw
```""",
            ParsedTrainingDay(date=DATE, body_weight_kg=72.3),
        ),
        (
            """```text
2026-07-03

#Barbell Row
50kg x 12, 12, 12
```""",
            ParsedTrainingDay(
                date=DATE,
                body_weight_kg=None,
                exercises=[
                    ParsedExercise(
                        name="Barbell Row",
                        sets=[ParsedSetLine(weight_kg=51.0, reps=(12, 12, 12))],
                    )
                ],
            ),
        ),
    ],
    ids=["bodyweight-divergence", "strength-divergence"],
)
def test_preflight_aborts_before_writes_when_local_and_remote_preserved_state_diverge(
    tmp_path,
    local_content,
    remote,
):
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[activity(1, "2026-07-03 07:00:00")],
        daily_content=local_content,
        existing_remote=True,
        remote_preserved=remote,
        exercise_ids={"Barbell Row": 20},
    )
    original = daily.read_text(encoding="utf-8")

    with pytest.raises(RuntimeError, match="diverge"):
        preflight_sync_day(DATE, yes=True, deps=deps)

    assert_no_writes(deps, daily, original)


def test_preflight_builds_equal_weightxreps_rows_on_deterministic_retry(tmp_path):
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[
            activity(20, "2026-07-03 18:00:00", "cycling"),
            activity(10, "2026-07-03 07:00:00", "running"),
        ],
        daily_content="""```text
2026-07-03

#Barbell Row
51kg x 12, 12, 12
```""",
        exercise_ids={"Barbell Row": 20, "Running": 30, "Cycling": 40},
    )
    original = daily.read_text(encoding="utf-8")

    first = preflight_sync_day(DATE, yes=True, deps=deps)
    second = preflight_sync_day(DATE, yes=True, deps=deps)

    assert first.weightxreps_rows == second.weightxreps_rows
    assert daily.read_text(encoding="utf-8") == original


@pytest.mark.parametrize(
    ("local_sets", "remote_sets", "message"),
    [
        (("10kg x 5 @2 rir",), (ParsedSetLine(weight_kg=10, reps=(4,)),), "diverge"),
        (("10kg x 5 @2 rir",), (ParsedSetLine(weight_kg=11, reps=(5,)),), "diverge"),
        (("10kg x 5, 6",), (ParsedSetLine(weight_kg=10, reps=(6,)), ParsedSetLine(weight_kg=10, reps=(5,))), "objective"),
        (("BW x 5",), (ParsedSetLine(weight_kg=0, reps=(5,)),), "objective"),
    ],
)
def test_preflight_rejects_objective_sequence_mismatch_before_writes(
    tmp_path, local_sets, remote_sets, message
):
    note_lines = "\n".join(local_sets)
    remote = ParsedTrainingDay(
        date=DATE,
        body_weight_kg=None,
        exercises=[ParsedExercise(name="Barbell Row", sets=list(remote_sets))],
    )
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[activity(1, "2026-07-03 07:00:00")],
        daily_content=f"```text\n{DATE}\n\n#Barbell Row\n{note_lines}\n```",
        existing_remote=True,
        remote_preserved=remote,
        exercise_ids={"Barbell Row": 20},
    )
    original = daily.read_text(encoding="utf-8")

    with pytest.raises(RuntimeError, match=message):
        preflight_sync_day(DATE, yes=True, deps=deps)

    assert_no_writes(deps, daily, original)


def test_preflight_matches_grouped_local_sets_and_projects_remote_effort_without_syncing_it_back(tmp_path):
    remote = ParsedTrainingDay(
        date=DATE,
        body_weight_kg=None,
        exercises=[
            ParsedExercise(
                name="Barbell Row",
                sets=[
                    ParsedSetLine(weight_kg=10, reps=(5,), effort=None),
                    ParsedSetLine(weight_kg=10, reps=(5,), effort=None),
                    ParsedSetLine(weight_kg=10, reps=(5,), rpe=8),
                ],
            )
        ],
    )
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[activity(1, "2026-07-03 07:00:00")],
        daily_content=f"```text\n{DATE}\n\n#Barbell Row\n10kg x 5\n10kg x 5\n10kg x 5 @2 rir\n```",
        existing_remote=True,
        remote_preserved=remote,
        exercise_ids={"Barbell Row": 20},
    )
    original = daily.read_text(encoding="utf-8")

    plan = preflight_sync_day(DATE, yes=True, deps=deps)

    row = next(row for row in plan.weightxreps_rows if row.get("eid") == 20)
    assert [set_row.get("rpe") for set_row in row["erows"]] == [None, 8.0]
    assert [set_row["s"] for set_row in row["erows"]] == [2, 1]
    assert "@2 rir" in plan.updated_daily
    assert "@8 rpe" not in plan.updated_daily
    assert_no_writes(deps, daily, original)

    apply_sync_plan(plan, deps=deps)
    saved_rows = deps.weightxreps.writes[0][1]
    saved_exercise = next(row for row in saved_rows if row.get("eid") == 20)
    assert [set_row.get("rpe") for set_row in saved_exercise["erows"]] == [None, 8.0]
    assert "@2 rir" in daily.read_text(encoding="utf-8")


def test_preflight_rejects_nonzero_remote_effort_paired_with_local_warmup(tmp_path):
    remote = ParsedTrainingDay(
        date=DATE,
        body_weight_kg=None,
        exercises=[ParsedExercise(name="Barbell Row", sets=[ParsedSetLine(weight_kg=10, reps=(5,), rpe=8)])],
    )
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[activity(1, "2026-07-03 07:00:00")],
        daily_content=f"```text\n{DATE}\n\n#Barbell Row\n10kg x 5 @warmup\n```",
        existing_remote=True,
        remote_preserved=remote,
        exercise_ids={"Barbell Row": 20},
    )
    original = daily.read_text(encoding="utf-8")

    with pytest.raises(RuntimeError) as exc:
        preflight_sync_day(DATE, yes=True, deps=deps)

    assert str(exc.value) == (
        f"Local warm-up conflicts with nonzero remote RPE for {DATE}, "
        "exercise 20, occurrence 1, set 1"
    )
    assert_no_writes(deps, daily, original)


def test_preflight_preserves_remote_only_strength_and_local_warmup_role(tmp_path):
    remote = ParsedTrainingDay(
        date=DATE,
        body_weight_kg=None,
        exercises=[
            ParsedExercise(name="Barbell Row", sets=[ParsedSetLine(weight_kg=10, reps=(5, 5))]),
            ParsedExercise(name="Goblet Squat", sets=[ParsedSetLine(weight_kg=12, reps=(8,))]),
        ],
    )
    deps, _daily = fake_dependencies(
        tmp_path,
        activities=[activity(1, "2026-07-03 07:00:00")],
        daily_content=f"```text\n{DATE}\n\n#Barbell Row\n10kg x 5 @warmup\n10kg x 5 @2 rir\n```",
        existing_remote=True,
        remote_preserved=remote,
        exercise_ids={"Barbell Row": 20, "Goblet Squat": 21},
    )

    plan = preflight_sync_day(DATE, yes=True, deps=deps)

    assert "#Goblet Squat" in plan.updated_daily
    assert "@warmup" in plan.updated_daily
    rows = {row["eid"]: row["erows"] for row in plan.weightxreps_rows if "eid" in row}
    assert rows[20][0]["s"] == 1
    assert rows[20][0].get("rpe") is None
    assert rows[21][0]["r"] == 8


def test_preflight_matches_exact_rir_to_provider_rpe_and_keeps_remote_absent_effort_missing(tmp_path):
    remote = ParsedTrainingDay(
        date=DATE,
        body_weight_kg=None,
        exercises=[
            ParsedExercise(
                name="Barbell Row",
                sets=[ParsedSetLine(weight_kg=10, reps=(5,), rpe=8), ParsedSetLine(weight_kg=10, reps=(5,))],
            )
        ],
    )
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[activity(1, "2026-07-03 07:00:00")],
        daily_content=f"```text\n{DATE}\n\n#Barbell Row\n10kg x 5 @2 rir\n10kg x 5\n```",
        existing_remote=True,
        remote_preserved=remote,
        exercise_ids={"Barbell Row": 20},
    )
    original = daily.read_text(encoding="utf-8")

    plan = preflight_sync_day(DATE, yes=True, deps=deps)

    row = next(row for row in plan.weightxreps_rows if row.get("eid") == 20)
    assert [set_row.get("rpe") for set_row in row["erows"]] == [8.0, None]
    assert_no_writes(deps, daily, original)


@pytest.mark.parametrize(
    ("remote_rpe", "compatible"),
    [(5, True), (7, False)],
)
def test_preflight_compares_lower_bound_against_remote_rpe_without_rewriting_bound(
    tmp_path, remote_rpe, compatible
):
    remote = ParsedTrainingDay(
        date=DATE,
        body_weight_kg=None,
        exercises=[
            ParsedExercise(
                name="Barbell Row",
                sets=[ParsedSetLine(weight_kg=10, reps=(5,), rpe=remote_rpe)],
            )
        ],
    )
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[activity(1, "2026-07-03 07:00:00")],
        daily_content=f"```text\n{DATE}\n\n#Barbell Row\n10kg x 5 @4+ rir\n```",
        existing_remote=True,
        remote_preserved=remote,
        exercise_ids={"Barbell Row": 20},
    )
    original = daily.read_text(encoding="utf-8")

    if compatible:
        plan = preflight_sync_day(DATE, yes=True, deps=deps)
        row = next(row for row in plan.weightxreps_rows if row.get("eid") == 20)
        assert row["erows"][0]["rpe"] == float(remote_rpe)
        assert "@4+ rir" in plan.updated_daily
        assert_no_writes(deps, daily, original)
    else:
        with pytest.raises(RuntimeError, match="effort conflict"):
            preflight_sync_day(DATE, yes=True, deps=deps)
        assert_no_writes(deps, daily, original)


def test_preflight_compares_historical_rpe_exactly_without_projection_clamping(tmp_path):
    remote = ParsedTrainingDay(
        date=DATE,
        body_weight_kg=None,
        exercises=[ParsedExercise(name="Barbell Row", sets=[ParsedSetLine(weight_kg=10, reps=(5,), rpe=12.5)])],
    )
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[activity(1, "2026-07-03 07:00:00")],
        daily_content=f"```text\n{DATE}\n\n#Barbell Row\n10kg x 5 @12.5 rpe\n```",
        existing_remote=True,
        remote_preserved=remote,
        exercise_ids={"Barbell Row": 20},
    )
    original = daily.read_text(encoding="utf-8")

    plan = preflight_sync_day(DATE, yes=True, deps=deps)

    row = next(row for row in plan.weightxreps_rows if row.get("eid") == 20)
    assert "rpe" not in row["erows"][0]
    assert "@12.5 rpe" in plan.updated_daily
    assert plan.projection_diagnostics == (
        "Barbell Row set 1: omitted (historical RPE is outside WxR's exact 1–10 half-step range)",
    )
    assert_no_writes(deps, daily, original)


def test_preflight_rejects_remote_grouped_effort_without_distributing_it(tmp_path):
    remote = ParsedTrainingDay(
        date=DATE,
        body_weight_kg=None,
        exercises=[ParsedExercise(name="Barbell Row", sets=[ParsedSetLine(weight_kg=10, reps=(5, 5), rpe=8)])],
    )
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[activity(1, "2026-07-03 07:00:00")],
        daily_content=f"```text\n{DATE}\n\n#Barbell Row\n10kg x 5, 5\n```",
        existing_remote=True,
        remote_preserved=remote,
        exercise_ids={"Barbell Row": 20},
    )
    original = daily.read_text(encoding="utf-8")

    with pytest.raises(RuntimeError, match="Ambiguous grouped remote RPE"):
        preflight_sync_day(DATE, yes=True, deps=deps)

    assert_no_writes(deps, daily, original)


def test_preflight_preserves_only_strength_from_prior_day():
    strength = ParsedExercise(
        name="Barbell Row",
        sets=[ParsedSetLine(weight_kg=51.0, reps=(12, 12, 12))],
    )
    prior_cardio = ParsedExercise(
        name="Running",
        sets=[ParsedSetLine(set_type=2, duration_ms=900_000, distance=2.5, distance_unit="km")],
    )
    preserved = ParsedTrainingDay(
        date=DATE,
        body_weight_kg=71.4,
        exercises=[strength, prior_cardio],
    )
    garmin_activity = GarminActivity.from_garmin(activity(10, "2026-07-03 07:00:00"))

    complete = build_complete_training_day(DATE, preserved, [garmin_activity])

    assert complete.exercises[0] == strength
    assert len(complete.exercises) == 2
    assert complete.exercises[1].name == "Running"
    assert complete.exercises[1].sets[0].duration_ms == 1_800_000


def test_build_complete_training_day_maps_virtual_ride_to_cycling():
    raw = activity(20, "2026-07-03 18:00:00", "virtual_ride")
    virtual_ride = GarminActivity.from_garmin(raw)
    preserved = ParsedTrainingDay(date=DATE, body_weight_kg=None)

    complete = build_complete_training_day(DATE, preserved, [virtual_ride])

    assert complete.exercises[0].name == "Cycling"


def test_build_complete_training_day_treats_strength_as_local_only_and_preserves_strength():
    strength = ParsedExercise(
        name="Barbell Row",
        sets=[ParsedSetLine(weight_kg=51.0, reps=(12, 12, 12))],
    )
    preserved = ParsedTrainingDay(
        date=DATE,
        body_weight_kg=71.4,
        exercises=[strength],
    )
    strength_activity = GarminActivity.from_garmin(
        activity(10, "2026-07-03 07:00:00", "strength_training")
    )
    running_activity = GarminActivity.from_garmin(
        activity(20, "2026-07-03 18:00:00", "running")
    )

    complete = build_complete_training_day(
        DATE,
        preserved,
        [strength_activity, running_activity],
    )

    assert complete.exercises[0] == strength
    assert [exercise.name for exercise in complete.exercises] == ["Barbell Row", "Running"]


def test_preflight_renders_strength_activity_without_planning_duplicate_weightxreps_cardio(tmp_path):
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[activity(10, "2026-07-03 07:00:00", "strength_training")],
        user_id=123,
    )
    deps.weightxreps.exercise_ids_map = {}
    original = daily.read_text(encoding="utf-8")

    plan = preflight_sync_day(DATE, yes=True, deps=deps)

    assert "#Strength_training" in plan.updated_daily
    assert plan.weightxreps_rows == ({"on": DATE},)
    assert_no_writes(deps, daily, original)


@pytest.mark.parametrize(
    ("type_key", "expected_name", "expected_eid"),
    [
        ("trail_running", "Running", 30),
        ("treadmill_running", "Running", 30),
        ("virtual_run", "Running", 30),
        ("indoor_cycling", "Cycling", 40),
        ("road_biking", "Cycling", 40),
        ("mountain_biking", "Cycling", 40),
        ("walking", "Walking", 50),
        ("lap_swimming", "Swimming", 60),
        ("indoor_rowing", "Rowing", 70),
        ("cardio", "Cardio", 80),
    ],
)
def test_preflight_maps_supported_non_run_cycle_activities_to_existing_exercises(
    tmp_path,
    type_key,
    expected_name,
    expected_eid,
):
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[activity(10, "2026-07-03 07:00:00", type_key)],
    )
    original = daily.read_text(encoding="utf-8")

    plan = preflight_sync_day(DATE, yes=True, deps=deps)

    assert plan.weightxreps_rows[1]["eid"] == expected_eid
    assert expected_name in deps.weightxreps.exercise_ids_map
    assert_no_writes(deps, daily, original)


@pytest.mark.parametrize("type_key", ["yoga", "soccer", "unknown_activity"])
def test_preflight_rejects_unsupported_garmin_activity_before_writes(tmp_path, type_key):
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[activity(10, "2026-07-03 07:00:00", type_key)],
    )
    original = daily.read_text(encoding="utf-8")

    with pytest.raises(RuntimeError, match="Unsupported Garmin activity"):
        preflight_sync_day(DATE, yes=True, deps=deps)

    assert_no_writes(deps, daily, original)


def test_preflight_rejects_unresolved_supported_activity_before_writes(tmp_path):
    deps, daily = fake_dependencies(
        tmp_path,
        activities=[activity(10, "2026-07-03 07:00:00", "walking")],
        user_id=123,
    )
    deps.weightxreps.exercise_ids_map = {}
    original = daily.read_text(encoding="utf-8")

    with pytest.raises(ExerciseResolutionRequired):
        preflight_sync_day(DATE, yes=True, deps=deps)

    assert_no_writes(deps, daily, original)
