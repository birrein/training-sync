import pytest

from training_sync.weightxreps.client import VerificationMismatch, WeightxRepsClient


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self.payload = payload
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self.payload


class InvalidJsonResponse(FakeResponse):
    def json(self):
        raise ValueError("invalid JSON")


class FakeSession:
    def __init__(self, payload=None):
        self.calls = []
        self.responses = [
            response if isinstance(response, FakeResponse) else FakeResponse(response)
            for response in (
                payload
                if isinstance(payload, list)
                else [payload or {"data": {"saveJEditor": True}}]
            )
        ]

    def post(self, url, json, headers):
        self.calls.append((url, json, headers))
        return self.responses.pop(0)


def test_graphql_posts_with_bearer_token():
    session = FakeSession()
    client = WeightxRepsClient(access_token="token-123", session=session)

    result = client.graphql("mutation X { x }", {"rows": []})

    assert result == {"saveJEditor": True}
    assert session.calls[0][0] == "https://weightxreps.net/api/graphql"
    assert session.calls[0][2]["Authorization"] == "Bearer token-123"


def test_current_username_reads_authenticated_weightxreps_user():
    session = FakeSession(
        {"data": {"getSession": {"user": {"uname": "birrein"}}}}
    )
    client = WeightxRepsClient(access_token="token-123", session=session)

    assert client.current_username() == "birrein"
    assert session.calls[0][1]["variables"] == {}


def test_journal_url_points_directly_to_the_user_date_log():
    session = FakeSession(
        {"data": {"getSession": {"user": {"uname": "birrein"}}}}
    )
    client = WeightxRepsClient(access_token="token-123", session=session)

    assert client.journal_url("2026-08-05") == (
        "https://weightxreps.net/journal/birrein/2026-08-05"
    )


def test_graphql_refreshes_token_once_after_unauthorized_response():
    session = FakeSession(
        [
            FakeResponse({"errors": ["expired"]}, status_code=401),
            FakeResponse({"data": {"saveJEditor": True}}),
        ]
    )
    refresh_calls = []

    def refresh_token():
        refresh_calls.append("refresh")
        return "fresh-token"

    client = WeightxRepsClient(
        access_token="expired-token",
        session=session,
        token_refresher=refresh_token,
    )

    result = client.graphql("mutation X { x }", {"rows": []})

    assert result == {"saveJEditor": True}
    assert refresh_calls == ["refresh"]
    assert session.calls[0][2]["Authorization"] == "Bearer expired-token"
    assert session.calls[1][2]["Authorization"] == "Bearer fresh-token"


def test_graphql_surfaces_errors_from_failed_http_response():
    session = FakeSession(
        FakeResponse(
            {"errors": [{"message": 'Cannot query field "id" on type "ExerciseStat".'}]},
            status_code=400,
        )
    )
    client = WeightxRepsClient(access_token="token-123", session=session)

    with pytest.raises(RuntimeError) as exc:
        client.graphql("query Broken { broken }")

    assert 'Cannot query field "id" on type "ExerciseStat".' in str(exc.value)
    assert "HTTP 400" not in str(exc.value)


def test_graphql_keeps_http_error_when_failed_response_is_not_json():
    session = FakeSession(InvalidJsonResponse(None, status_code=502))
    client = WeightxRepsClient(access_token="token-123", session=session)

    with pytest.raises(RuntimeError, match="HTTP 502"):
        client.graphql("query Broken { broken }")


def test_save_jeditor_sends_rows_variable():
    session = FakeSession()
    client = WeightxRepsClient(access_token="token-123", session=session)

    client.save_jeditor([{"on": "2026-06-19", "did": []}])

    payload = session.calls[0][1]
    assert "saveJEditor" in payload["query"]
    assert payload["variables"] == {
        "rows": [{"on": "2026-06-19", "did": []}],
        "defaultDate": "2026-06-19",
    }


def test_jeditor_day_reads_existing_editor_data():
    session = FakeSession(
        {
            "data": {
                "jeditor": {
                    "baseBW": 71.4,
                    "did": [{"__typename": "JEditorDayTag", "on": "2026-06-19"}],
                    "exercises": [],
                }
            }
        }
    )
    client = WeightxRepsClient(access_token="token-123", session=session)

    data = client.jeditor_day("2026-06-19")

    assert data["baseBW"] == 71.4
    assert "jeditor" in session.calls[0][1]["query"]
    assert "type" in session.calls[0][1]["query"]
    assert session.calls[0][1]["variables"] == {"ymd": "2026-06-19", "range": 0}


def test_day_has_content_uses_jeditor_data():
    session = FakeSession(
        {
            "data": {
                "jeditor": {
                    "baseBW": None,
                    "did": [{"__typename": "JEditorDayTag", "on": "2026-06-19"}],
                    "exercises": [],
                }
            }
        }
    )
    client = WeightxRepsClient(access_token="token-123", session=session)

    assert client.day_has_content("2026-06-19") is True


def test_exercise_ids_reads_existing_editor_exercises():
    session = FakeSession(
        {
            "data": {
                "jeditor": {
                    "baseBW": None,
                    "did": [],
                    "exercises": [
                        {"e": {"id": "157728", "name": "Barbell Back Squat"}},
                        {"e": {"id": "158078", "name": "Hanging Knee Raise"}},
                    ],
                }
            }
        }
    )
    client = WeightxRepsClient(access_token="token-123", session=session)

    assert client.exercise_ids("2026-06-20") == {
        "Barbell Back Squat": 157728,
        "Hanging Knee Raise": 158078,
    }


def test_exercise_catalog_reads_remote_exercise_names():
    session = FakeSession(
        {
            "data": {
                "getExercises": [
                    {"e": {"id": "157721", "name": "Barbell Hip Thrust"}},
                    {"e": {"id": "158078", "name": "Hanging Knee Raise"}},
                ]
            }
        }
    )
    client = WeightxRepsClient(access_token="token-123", session=session)

    catalog = client.exercise_catalog(user_id=12345)

    assert catalog == {
        "Barbell Hip Thrust": 157721,
        "Hanging Knee Raise": 158078,
    }
    payload = session.calls[0][1]
    assert "query ExerciseCatalog($uid: ID!)" in payload["query"]
    assert "getExercises(uid: $uid)" in payload["query"]
    assert "e {" in payload["query"]
    assert payload["variables"] == {"uid": 12345}


def _expected_rows():
    return [
        {"bw": 71.4, "lb": 0},
        {"on": "2026-06-20"},
        {
            "eid": 157728,
            "erows": [
                {
                    "w": {"v": 47, "lb": 0, "usebw": 1},
                    "r": 8,
                    "s": 1,
                    "type": 0,
                    "c": "Strength note",
                }
            ],
        },
        {"eid": 157737, "erows": [{"type": 1, "t": 1_800_000}]},
        {
            "eid": 157740,
            "erows": [
                {
                    "type": 2,
                    "t": 2_700_000,
                    "d": {"val": 279_500_000, "unit": "km"},
                    "c": "Zwift Ride",
                }
            ],
        },
    ]


def _observed_blocks():
    return [
        {"__typename": "JEditorBWTag", "bw": 71.4},
        {
            "__typename": "JEditorEBlock",
            "e": 157728,
            "sets": [
                {
                    "v": 47,
                    "r": 8,
                    "s": 1,
                    "lb": 0,
                    "usebw": 1,
                    "type": 0,
                    "t": None,
                    "d": None,
                    "dunit": None,
                    "c": "Strength note",
                }
            ],
        },
        {
            "__typename": "JEditorEBlock",
            "e": 157737,
            "sets": [{"type": 1, "t": 1_800_000, "d": None, "dunit": None, "c": None}],
        },
        {
            "__typename": "JEditorEBlock",
            "e": 157740,
            "sets": [
                {
                    "type": 2,
                    "t": 2_700_000,
                    "d": 279_500_000,
                    "dunit": "km",
                    "c": "Zwift Ride",
                }
            ],
        },
    ]


def _verification_client(blocks):
    return WeightxRepsClient(
        access_token="token-123",
        session=FakeSession(
            {
                "data": {
                    "jeditor": {
                        "baseBW": None,
                        "did": blocks,
                        "exercises": [],
                    }
                }
            }
        ),
    )


def test_jeditor_query_requests_structured_set_fields():
    session = FakeSession(
        {
            "data": {
                "jeditor": {
                    "baseBW": None,
                    "did": [
                        {"__typename": "JEditorDayTag", "on": "2026-06-20"},
                        *_observed_blocks(),
                    ],
                    "exercises": [],
                }
            }
        }
    )
    client = WeightxRepsClient(access_token="token-123", session=session)

    client.verify_day("2026-06-20", _expected_rows())

    query = session.calls[0][1]["query"]
    for field in ("type", "t", "d", "dunit", "c"):
        assert field in query


def test_verify_day_accepts_exact_strength_duration_and_distance_blocks():
    client = _verification_client(_observed_blocks())

    assert client.verify_day("2026-06-20", _expected_rows()) is None


def test_verify_day_compares_physical_sets_across_equivalent_consolidation():
    expected_rows = [
        {"on": "2026-06-20"},
        {"eid": 10, "erows": [{"w": {"v": 20, "lb": 0}, "r": 5, "s": 2, "type": 0, "rpe": 8.5}]},
    ]
    observed = [{
        "__typename": "JEditorEBlock", "e": 10,
        "sets": [
            {"v": 20, "r": 5, "s": 1, "rpe": 8.5, "type": 0},
            {"v": 20, "r": 5, "s": 1, "rpe": 8.5, "type": 0},
        ],
    }]
    assert _verification_client(observed).verify_day("2026-06-20", expected_rows) is None


def test_verify_day_detects_per_set_effort_readback_mismatch():
    expected_rows = [
        {"on": "2026-06-20"},
        {"eid": 10, "erows": [
            {"w": {"v": 20, "lb": 0}, "r": 5, "s": 1, "type": 0, "rpe": 8},
            {"w": {"v": 20, "lb": 0}, "r": 5, "s": 1, "type": 0, "rpe": 7},
        ]},
    ]
    observed = [{
        "__typename": "JEditorEBlock", "e": 10,
        "sets": [
            {"v": 20, "r": 5, "s": 1, "rpe": 8, "type": 0},
            {"v": 20, "r": 5, "s": 1, "rpe": 0, "type": 0},
        ],
    }]
    with pytest.raises(VerificationMismatch):
        _verification_client(observed).verify_day("2026-06-20", expected_rows)


def test_verify_day_accepts_strength_defaults_omitted_by_api():
    expected_rows = [
        {"on": "2026-06-20"},
        {
            "eid": 157728,
            "erows": [
                {
                    "w": {"v": 47, "lb": 0},
                    "r": 8,
                    "s": 1,
                    "type": 0,
                }
            ],
        },
    ]
    observed_blocks = [
        {
            "__typename": "JEditorEBlock",
            "e": 157728,
            "sets": [
                {
                    "v": 47,
                    "r": 8,
                    "s": 1,
                    "lb": None,
                    "usebw": None,
                    "type": 0,
                    "c": "",
                }
            ],
        }
    ]
    client = _verification_client(observed_blocks)

    assert client.verify_day("2026-06-20", expected_rows) is None


@pytest.mark.parametrize(
    ("mutate", "expected_value", "observed_value"),
    [
        (lambda blocks: blocks[0].update(bw=72.0), 71.4, 72.0),
        (lambda blocks: blocks.pop(2), 157737, 157740),
        (lambda blocks: blocks[3]["sets"][0].pop("dunit"), "km", None),
        (lambda blocks: blocks[3]["sets"][0].update(type=1), 2, 1),
        (lambda blocks: blocks[2]["sets"][0].update(t=1_700_000), 1_800_000, 1_700_000),
        (lambda blocks: blocks[3]["sets"][0].update(d=123), 279_500_000, 123),
        (lambda blocks: blocks[3]["sets"][0].update(dunit="mi"), "km", "mi"),
        (lambda blocks: blocks[1]["sets"][0].update(v=48), 47, 48),
        (lambda blocks: blocks[1]["sets"][0].update(r=9), 8, 9),
        (lambda blocks: blocks[1]["sets"][0].update(s=2), 1, 2),
        (lambda blocks: blocks[1]["sets"][0].update(lb=1), 0, 1),
        (lambda blocks: blocks[1]["sets"][0].update(usebw=0), 1, 0),
        (lambda blocks: blocks[3]["sets"][0].update(c="Changed"), "Zwift Ride", "Changed"),
    ],
    ids=[
        "wrong-bodyweight",
        "missing-exercise",
        "missing-field",
        "wrong-type",
        "wrong-time",
        "wrong-distance",
        "wrong-unit",
        "wrong-strength-weight",
        "wrong-strength-reps",
        "wrong-strength-sets",
        "wrong-strength-unit",
        "wrong-strength-bodyweight-flag",
        "wrong-comment",
    ],
)
def test_verify_day_raises_structured_mismatch_for_relevant_differences(
    mutate,
    expected_value,
    observed_value,
):
    blocks = _observed_blocks()
    mutate(blocks)
    client = _verification_client(blocks)

    with pytest.raises(VerificationMismatch) as exc:
        client.verify_day("2026-06-20", _expected_rows())

    assert expected_value in _nested_values(exc.value.expected)
    assert observed_value in _nested_values(exc.value.observed)


def test_verify_day_rejects_duplicate_exercise_blocks_and_preserves_sequence():
    blocks = _observed_blocks()
    blocks.insert(2, blocks[1].copy())
    client = _verification_client(blocks)

    with pytest.raises(VerificationMismatch) as exc:
        client.verify_day("2026-06-20", _expected_rows())

    assert [block["eid"] for block in exc.value.expected if "eid" in block] == [157728, 157737, 157740]
    assert [block["eid"] for block in exc.value.observed if "eid" in block] == [157728, 157728, 157737, 157740]


def test_verify_day_error_payload_contains_normalized_expected_and_observed_distance():
    blocks = _observed_blocks()
    blocks[3]["sets"][0]["dunit"] = "mi"
    client = _verification_client(blocks)

    with pytest.raises(VerificationMismatch) as exc:
        client.verify_day("2026-06-20", _expected_rows())

    assert exc.value.expected[3]["sets"][0]["d"] == 279_500_000
    assert exc.value.expected[3]["sets"][0]["dunit"] == "km"
    assert exc.value.observed[3]["sets"][0]["dunit"] == "mi"
    assert "expected=" in str(exc.value)
    assert "observed=" in str(exc.value)


def test_verify_day_treats_missing_day_as_empty_observed_payload():
    client = WeightxRepsClient(
        access_token="token-123",
        session=FakeSession({"data": {"jeditor": None}}),
    )

    with pytest.raises(VerificationMismatch) as exc:
        client.verify_day("2026-06-20", _expected_rows())

    assert exc.value.observed == []


def test_remote_day_snapshot_preserves_representable_bodyweight_and_type_zero_strength():
    day = {
        "baseBW": None,
        "exercises": [{"e": {"id": 157728, "name": "Barbell Row"}}],
        "did": [
            {"__typename": "JEditorDayTag", "on": "2026-06-20"},
            {"__typename": "JEditorBWTag", "bw": 71.4},
            {
                "__typename": "JEditorEBlock",
                "e": 157728,
                "sets": [
                    {
                        "v": 47,
                        "r": 8,
                        "s": 3,
                        "lb": 0,
                        "usebw": 0,
                        "type": 0,
                        "t": None,
                        "d": None,
                        "dunit": None,
                        "c": None,
                    }
                ],
            },
        ],
    }
    client = WeightxRepsClient(
        access_token="token-123",
        session=FakeSession({"data": {"jeditor": day}}),
    )

    snapshot = client.remote_day_snapshot("2026-06-20")

    assert snapshot.has_content is True
    assert snapshot.preserved.body_weight_kg == 71.4
    assert snapshot.preserved.exercises[0].name == "Barbell Row"
    assert snapshot.preserved.exercises[0].sets[0].weight_kg == 47
    assert snapshot.preserved.exercises[0].sets[0].reps == (8, 8, 8)


def test_remote_day_snapshot_preserves_representable_cardio_activities():
    day = {
        "baseBW": None,
        "exercises": [{"e": {"id": 30, "name": "Walking"}}],
        "did": [{
            "__typename": "JEditorEBlock",
            "e": 30,
            "sets": [{
                "v": 0, "r": 1, "s": 1, "rpe": 0, "lb": 0,
                "usebw": 0, "type": 2, "t": 600_000,
                "d": 12_500_000, "dunit": "km", "c": "Older walk context",
            }],
        }],
    }
    client = WeightxRepsClient(
        access_token="token-123",
        session=FakeSession({"data": {"jeditor": day}}),
    )

    snapshot = client.remote_day_snapshot("2026-06-20")

    exercise = snapshot.preserved.exercises[0]
    assert exercise.name == "Walking"
    assert exercise.sets[0].set_type == 2
    assert exercise.sets[0].duration_ms == 600_000
    assert exercise.sets[0].distance == 1.25
    assert exercise.sets[0].distance_unit == "km"
    assert exercise.sets[0].comment == "Older walk context"
    assert snapshot.comparison_evidence is not None


def test_remote_day_snapshot_rejects_grouped_cardio_before_replacement():
    day = {
        "baseBW": None,
        "exercises": [{"e": {"id": 30, "name": "Walking"}}],
        "did": [{
            "__typename": "JEditorEBlock",
            "e": 30,
            "sets": [{
                "v": 0, "r": 1, "s": 2, "rpe": 0, "lb": 0,
                "usebw": 0, "type": 1, "t": 600_000,
                "d": None, "dunit": None, "c": None,
            }],
        }],
    }
    client = WeightxRepsClient(
        access_token="token-123",
        session=FakeSession({"data": {"jeditor": day}}),
    )

    with pytest.raises(RuntimeError, match="grouped sets.*safely preserved"):
        client.remote_day_snapshot("2026-06-20")


def test_remote_day_snapshot_accepts_strength_defaults_omitted_by_api():
    day = {
        "baseBW": None,
        "exercises": [{"e": {"id": 157728, "name": "Barbell Row"}}],
        "did": [
            {"__typename": "JEditorDayTag", "on": "2026-06-20"},
            {
                "__typename": "JEditorEBlock",
                "e": 157728,
                "sets": [
                    {
                        "v": 47,
                        "r": 8,
                        "s": 3,
                        "lb": None,
                        "usebw": None,
                        "type": 0,
                        "t": 0,
                        "d": 0,
                        "dunit": None,
                        "c": "",
                    }
                ],
            },
        ],
    }
    client = WeightxRepsClient(
        access_token="token-123",
        session=FakeSession({"data": {"jeditor": day}}),
    )

    snapshot = client.remote_day_snapshot("2026-06-20")

    assert snapshot.preserved.exercises[0].sets[0].weight_kg == 47
    assert snapshot.preserved.exercises[0].sets[0].uses_bodyweight is False


@pytest.mark.parametrize(
    "set_row",
    [
        {"v": 47, "r": 8, "s": 3, "lb": 1, "usebw": 0, "type": 0},
        {"v": 47, "r": 8, "s": 3, "lb": 0, "usebw": 0, "type": 0, "c": "note"},
        {"v": 47, "r": 8, "s": 0, "lb": 0, "usebw": 0, "type": 0},
        {"v": 47, "r": 8, "s": 3, "lb": 0, "usebw": 0, "type": 9},
        {"v": 47, "r": 8, "s": 3, "lb": 0, "usebw": 0, "type": 0, "t": 1},
        {"v": 12.5, "r": 8, "s": 3, "lb": 0, "usebw": 1, "type": 0},
        {"v": 47.1234567, "r": 8, "s": 3, "lb": 0, "usebw": 0, "type": 0},
    ],
    ids=[
        "pounds",
        "strength-comment",
        "invalid-set-count",
        "unknown-type",
        "mixed-strength-metadata",
        "weighted-bodyweight",
        "high-precision-weight",
    ],
)
def test_remote_day_snapshot_rejects_unrepresentable_strength_before_replacement(set_row):
    day = {
        "baseBW": None,
        "exercises": [{"e": {"id": 157728, "name": "Barbell Row"}}],
        "did": [
            {"__typename": "JEditorDayTag", "on": "2026-06-20"},
            {"__typename": "JEditorEBlock", "e": 157728, "sets": [set_row]},
        ],
    }
    client = WeightxRepsClient(
        access_token="token-123",
        session=FakeSession({"data": {"jeditor": day}}),
    )

    with pytest.raises(RuntimeError, match="unrepresentable"):
        client.remote_day_snapshot("2026-06-20")


def _nested_values(value):
    if isinstance(value, dict):
        return [item for child in value.values() for item in _nested_values(child)]
    if isinstance(value, list):
        return [item for child in value for item in _nested_values(child)]
    return [value]
