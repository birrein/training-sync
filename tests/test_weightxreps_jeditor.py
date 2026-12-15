import pytest

from training_sync.renderers.weightxreps_text import (
    DISTANCE_UNIT_KILOMETERS,
    ParsedExercise,
    ParsedSetLine,
    ParsedTrainingDay,
)
from training_sync.weightxreps.jeditor import _set_line_to_erow, build_jeditor_rows


def test_build_jeditor_rows_uses_known_exercise_ids_and_bodyweight():
    day = ParsedTrainingDay(
        date="2026-06-19",
        body_weight_kg=71.4,
        exercises=[
            ParsedExercise(
                name="Chin Up",
                sets=[ParsedSetLine(weight_kg=0.0, reps=[5, 5, 5], uses_bodyweight=True)],
            ),
            ParsedExercise(
                name="Barbell Row",
                sets=[ParsedSetLine(weight_kg=51.0, reps=[12, 12, 12])],
            ),
        ],
    )

    rows = build_jeditor_rows(day, exercise_ids={"Chin Up": 10, "Barbell Row": 20})

    assert rows == [
        {"bw": 71.4, "lb": 0},
        {
            "on": "2026-06-19"
        },
        {
            "eid": 10,
            "erows": [{"w": {"v": 0.0, "lb": 0, "usebw": 1}, "r": 5, "s": 3, "type": 0}],
        },
        {
            "eid": 20,
            "erows": [{"w": {"v": 51.0, "lb": 0}, "r": 12, "s": 3, "type": 0}],
        },
    ]


def test_build_jeditor_rows_can_create_explicit_new_exercises():
    day = ParsedTrainingDay(
        date="2026-06-19",
        body_weight_kg=None,
        exercises=[
            ParsedExercise(
                name="New Lift",
                sets=[ParsedSetLine(weight_kg=10.0, reps=[8])],
            )
        ],
    )

    rows = build_jeditor_rows(day, exercise_ids={"New Lift": None})

    assert rows == [
        {
            "on": "2026-06-19"
        },
        {"newExercise": "New Lift"},
        {
            "eid": 0,
            "erows": [{"w": {"v": 10.0, "lb": 0}, "r": 8, "s": 1, "type": 0}],
        },
    ]


def test_build_jeditor_rows_rejects_missing_exercise_resolution():
    day = ParsedTrainingDay(
        date="2026-06-19",
        body_weight_kg=None,
        exercises=[
            ParsedExercise(
                name="New Lift",
                sets=[ParsedSetLine(weight_kg=10.0, reps=[8])],
            )
        ],
    )

    with pytest.raises(ValueError, match="Exercise id resolution missing: New Lift"):
        build_jeditor_rows(day, exercise_ids={})


def test_set_line_to_erow_encodes_distance_cardio_with_exact_supported_unit():
    distance_set = ParsedSetLine(
        set_type=2,
        duration_ms=3_620_000,
        distance=27.95,
        distance_unit=DISTANCE_UNIT_KILOMETERS,
        comment="Zwift Ride | Avg HR: 148 | Elev Gain: 158 m",
    )

    assert _set_line_to_erow(distance_set) == {
        "w": 0,
        "r": 1,
        "s": 1,
        "type": 2,
        "t": 3_620_000,
        "d": {"val": 279_500_000, "unit": "km"},
        "c": "Zwift Ride | Avg HR: 148 | Elev Gain: 158 m",
    }


def test_set_line_to_erow_encodes_duration_only_cardio_without_distance_fields():
    assert _set_line_to_erow(ParsedSetLine(set_type=1, duration_ms=1_800_000)) == {
        "w": 0,
        "r": 1,
        "s": 1,
        "type": 1,
        "t": 1_800_000,
    }
    assert _set_line_to_erow(
        ParsedSetLine(set_type=1, duration_ms=1_800_000, comment="Recovery Ride")
    ) == {
        "w": 0,
        "r": 1,
        "s": 1,
        "type": 1,
        "t": 1_800_000,
        "c": "Recovery Ride",
    }


def test_set_line_to_erow_preserves_strength_payload_shape():
    assert _set_line_to_erow(
        ParsedSetLine(weight_kg=51.0, reps=(12, 12, 12))
    ) == {"w": {"v": 51.0, "lb": 0}, "r": 12, "s": 3, "type": 0}
    assert _set_line_to_erow(
        ParsedSetLine(weight_kg=0.0, reps=(5, 5, 5), uses_bodyweight=True)
    ) == {"w": {"v": 0.0, "lb": 0, "usebw": 1}, "r": 5, "s": 3, "type": 0}
    assert _set_line_to_erow(
        ParsedSetLine(weight_kg=51.0, reps=(8,), rpe=9)
    ) == {"w": {"v": 51.0, "lb": 0}, "r": 8, "s": 1, "type": 0, "rpe": 9}


def test_set_line_to_erow_rejects_different_reps_in_one_consolidated_line():
    with pytest.raises(ValueError, match="different repetition counts"):
        _set_line_to_erow(ParsedSetLine(weight_kg=8.0, reps=(12, 13)))


def test_build_jeditor_rows_projects_effort_on_each_physical_set_in_order():
    day = ParsedTrainingDay(
        date="2026-06-19",
        body_weight_kg=None,
        exercises=[
            ParsedExercise(
                name="Barbell Row",
                sets=[
                    ParsedSetLine(weight_kg=51.0, reps=(8,), rpe=9),
                    ParsedSetLine(weight_kg=51.0, reps=(7,), rpe=8.5),
                ],
            )
        ],
    )

    rows = build_jeditor_rows(day, exercise_ids={"Barbell Row": 20})
    assert rows[-1]["erows"] == [
        {"w": {"v": 51.0, "lb": 0}, "r": 8, "s": 1, "type": 0, "rpe": 9},
        {"w": {"v": 51.0, "lb": 0}, "r": 7, "s": 1, "type": 0, "rpe": 8.5},
    ]


def test_build_jeditor_rows_keeps_repeated_exercise_occurrences_and_diagnostics():
    from training_sync.domain.training import SetEffort

    day = ParsedTrainingDay(date="2026-06-19", body_weight_kg=70, exercises=[
        ParsedExercise(name="Synthetic Lift", sets=[
            ParsedSetLine(weight_kg=10, reps=(5,), effort=SetEffort("rir", "exact", 2)),
        ]),
        ParsedExercise(name="Synthetic Spin", sets=[
            ParsedSetLine(set_type=1, duration_ms=600_000),
        ]),
        ParsedExercise(name="Synthetic Lift", sets=[
            ParsedSetLine(weight_kg=20, reps=(8,), effort=SetEffort("rir", "exact", 3)),
            ParsedSetLine(weight_kg=20, reps=(12,)),
            ParsedSetLine(weight_kg=20, reps=(13,)),
        ]),
    ])
    diagnostics = []
    rows = build_jeditor_rows(
        day, {"Synthetic Lift": 42, "Synthetic Spin": 99}, diagnostics
    )
    assert rows == [
        {"bw": 70, "lb": 0}, {"on": "2026-06-19"},
        {"eid": 42, "erows": [
            {"w": {"v": 10, "lb": 0}, "r": 5, "s": 1, "type": 0, "rpe": 8},
        ]},
        {"eid": 99, "erows": [
            {"w": 0, "r": 1, "s": 1, "type": 1, "t": 600_000},
        ]},
        {"eid": 42, "erows": [
            {"w": {"v": 20, "lb": 0}, "r": 8, "s": 1, "type": 0, "rpe": 7},
            {"w": {"v": 20, "lb": 0}, "r": 12, "s": 1, "type": 0},
            {"w": {"v": 20, "lb": 0}, "r": 13, "s": 1, "type": 0},
        ]},
    ]
    assert diagnostics == [
        "Synthetic Lift set 1: converted exact RIR 2 to RPE 8",
        "Synthetic Lift set 1: converted exact RIR 3 to RPE 7",
        "Synthetic Lift set 2: effort missing; no RPE projected",
        "Synthetic Lift set 3: effort missing; no RPE projected",
    ]


def test_build_jeditor_rows_rejects_mixed_repetitions_in_one_source_line():
    day = ParsedTrainingDay(
        date="2026-06-19", body_weight_kg=None,
        exercises=[ParsedExercise(name="Synthetic Lift", sets=[
            ParsedSetLine(weight_kg=10, reps=(12, 13)),
        ])],
    )
    with pytest.raises(ValueError) as exc:
        build_jeditor_rows(day, {"Synthetic Lift": 42})
    assert str(exc.value) == "different repetition counts must use one line per physical set; do not consolidate them"


def test_projection_preserves_bounds_warmups_missing_effort_and_mixed_reps_order():
    from training_sync.domain.training import SetEffort

    day = ParsedTrainingDay(
        date="2026-06-19", body_weight_kg=72.0,
        exercises=[ParsedExercise(name="Chin Up", sets=[
            ParsedSetLine(weight_kg=0, reps=(5, 5), uses_bodyweight=True,
                          effort=SetEffort("rir", "exact", 4)),
            ParsedSetLine(weight_kg=0, reps=(6,), uses_bodyweight=True,
                          effort=SetEffort("rir", "lower_bound", 4)),
            ParsedSetLine(weight_kg=0, reps=(7,), uses_bodyweight=True, role="warmup"),
            ParsedSetLine(weight_kg=0, reps=(8,), uses_bodyweight=True,
                          effort=SetEffort("rir", "exact", 10)),
            ParsedSetLine(weight_kg=0, reps=(9,), uses_bodyweight=True),
            ParsedSetLine(weight_kg=0, reps=(10,), uses_bodyweight=True,
                          effort=SetEffort("rir", "exact", 0)),
            ParsedSetLine(weight_kg=0, reps=(11,), uses_bodyweight=True,
                          effort=SetEffort("rir", "exact", 9)),
            ParsedSetLine(weight_kg=0, reps=(12,), uses_bodyweight=True,
                          effort=SetEffort("rpe", "exact", 8.5)),
        ])],
    )
    diagnostics = []
    rows = build_jeditor_rows(day, {"Chin Up": 10}, diagnostics)
    assert [item["r"] for item in rows[-1]["erows"] for _ in range(item["s"])] == [5, 5, 6, 7, 8, 9, 10, 11, 12]
    assert [item.get("rpe") for item in rows[-1]["erows"]] == [6, 6, None, None, None, None, 10, 1, 8.5]
    assert rows[0] == {"bw": 72.0, "lb": 0}
    assert all(item["w"].get("usebw") == 1 for item in rows[-1]["erows"])
    assert "lower-bound" in diagnostics[2]
    assert "warm-up" in diagnostics[3]
    assert "outside WxR" in diagnostics[4]


def test_build_jeditor_rows_expands_consolidated_set_with_set_effort():
    from training_sync.domain.training import SetEffort

    day = ParsedTrainingDay(
        date="2026-06-19",
        body_weight_kg=None,
        exercises=[ParsedExercise(
            name="Barbell Row",
            sets=[ParsedSetLine(weight_kg=51.0, reps=(8, 8), effort=SetEffort("rir", "exact", 2))],
        )],
    )
    rows = build_jeditor_rows(day, exercise_ids={"Barbell Row": 20})
    assert [item["rpe"] for item in rows[-1]["erows"]] == [8, 8]
    assert [item["s"] for item in rows[-1]["erows"]] == [1, 1]
