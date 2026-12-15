from dataclasses import replace
from pathlib import Path

import pytest

from training_sync.domain.training import (
    ParsedExercise,
    ParsedSetLine,
    ParsedTrainingDay,
    SetEffort,
)
from training_sync.renderers.weightxreps_text import (
    parse_weightxreps_text,
    render_strength_text,
)

FIXTURE = Path(__file__).parent / "fixtures/strength-set-effort-anonymized.md"


def _parse(line: str):
    return parse_weightxreps_text(f"2026-01-01\n\n#Synthetic Lift\n{line}\n")


def test_anonymized_fixture_counts_explicit_roles_and_individual_effort():
    day = parse_weightxreps_text(FIXTURE.read_text(encoding="utf-8"))
    sets = [set_line for exercise in day.exercises for set_line in exercise.sets]
    warmups = [set_line for set_line in sets if set_line.role == "warmup"]
    effective = [set_line for set_line in sets if set_line.role != "warmup"]
    rir = [set_line for set_line in effective if set_line.effort and set_line.effort.metric == "rir"]
    exact = [set_line for set_line in rir if set_line.effort.kind == "exact"]
    bounds = [set_line for set_line in rir if set_line.effort.kind == "lower_bound"]

    assert len(day.exercises) == 7
    assert len(sets) == 20
    assert len(warmups) == 2
    assert len(effective) == 18
    assert len(rir) == 18
    assert len(exact) == 17
    assert len(bounds) == 1
    assert sets[0].role == "warmup" and sets[0].effort is None
    assert effective[0].effort.value == 0
    assert bounds[0].effort.value == 4


@pytest.mark.parametrize(
    "annotation",
    [
        "@ 1 rir @warmup",
        "@warmup @1 rir",
        "@1 rir @2 rpe",
        "@1 rir @2 rir",
        "@warmup @warmup",
        "@-1 rir",
        "@2.5 rir",
        "@1e2 rir",
        "@١ rir",
        "@1000 rir",
    ],
)
def test_invalid_or_contradictory_terminal_markers_have_context(annotation):
    with pytest.raises(ValueError) as exc:
        _parse(f"20kg x 5 {annotation}")
    message = str(exc.value)
    assert "Synthetic Lift" in message
    assert "set 1" in message
    assert "line 4" in message
    assert "@0 rir" in message and "@warmup" in message


@pytest.mark.parametrize(
    ("annotation", "metric", "kind", "value", "role"),
    [
        ("@0 rir", "rir", "exact", 0, None),
        ("@ 1 rir", "rir", "exact", 1, None),
        ("@4+ rir", "rir", "lower_bound", 4, None),
        ("@999 RIR", "rir", "exact", 999, None),
        ("@\t1\tRiR", "rir", "exact", 1, None),
        ("@warmup", None, None, None, "warmup"),
    ],
)
def test_valid_rir_and_role_boundaries_round_trip(annotation, metric, kind, value, role):
    day = _parse(f"BW x 5 {annotation}")
    set_line = day.exercises[0].sets[0]
    assert set_line.role == role
    if metric is None:
        assert set_line.effort is None
    else:
        assert (set_line.effort.metric, set_line.effort.kind, set_line.effort.value) == (
            metric,
            kind,
            value,
        )
    assert parse_weightxreps_text(render_strength_text(day)) == day


def test_legacy_rpe_decimal_constructors_and_property_share_canonical_effort():
    legacy = ParsedSetLine(weight_kg=20, reps=(5,), rpe=8.5)
    assert legacy.rpe == 8.5
    assert legacy.effort.metric == "rpe"
    assert ParsedSetLine(weight_kg=20, reps=(5,), effort=legacy.effort).rpe == 8.5
    parsed = _parse("20kg x 5 @8.5 rpe")
    assert parsed.exercises[0].sets[0].effort.value == 8.5
    assert "@8.5 rpe" in render_strength_text(parsed)


@pytest.mark.parametrize(
    "line",
    [
        "2kg x 4 cue @coach before warmup",
        "2kg x 4 cue @warmup @coach",
    ],
)
def test_nonterminal_at_comments_round_trip_without_marker_interpretation(line):
    day = _parse(line)
    parsed = day.exercises[0].sets[0]
    assert parsed.effort is None
    assert parsed.role is None
    assert render_strength_text(day).splitlines()[-1] == line
    assert parse_weightxreps_text(render_strength_text(day)) == day


@pytest.mark.parametrize("annotation", ["@1rir", "@1 0 rir", "@1\u00a0rir"])
def test_malformed_rir_marker_intent_is_not_a_legacy_comment(annotation):
    with pytest.raises(ValueError) as exc:
        _parse(f"2kg x 4 {annotation}")
    message = str(exc.value)
    assert "Exercise 'Synthetic Lift'" in message
    assert "set 1" in message
    assert "note line 4" in message
    assert "Expected weight x reps with @0 rir, @ 1 rir, @4+ rir, @N rpe, or @warmup" in message


def test_legacy_rpe_whitespace_and_unicode_numeric_grammar():
    with pytest.raises(ValueError):
        _parse("2kg x 4@8.5rpe")

    unicode_rpe = _parse("2kg x 3 @٨.٥\u00a0rpe")
    assert unicode_rpe.exercises[0].sets[0].rpe == 8.5


def test_legacy_rep_tokenization_and_punctuation_boundary():
    parsed = _parse("9kg x +5, ٦")
    assert parsed.exercises[0].sets[0].reps == (5, 6)
    with pytest.raises(ValueError):
        _parse("2kg x 4 , 8.5")


def test_invalid_marker_reports_physical_set_number_after_consolidation():
    with pytest.raises(ValueError, match="set 4"):
        parse_weightxreps_text(
            "2026-01-01\n\n#Synthetic Lift\n4kg x 4, 4, 4\n2kg x 4 @1000 rir\n"
        )


def test_legacy_comments_and_unmarked_or_consolidated_sets_are_preserved():
    day = parse_weightxreps_text(
        "2026-01-01\n\n#Synthetic Lift\n20kg x 5, 5\n20kg x 5 note @ effort\n"
    )
    assert day.exercises[0].sets[0].reps == (5, 5)
    assert day.exercises[0].sets[0].effort is None
    assert day.exercises[0].sets[1].comment == "note @ effort"
    assert parse_weightxreps_text(render_strength_text(day)) == day


def test_unmarked_sets_remain_unknown_regardless_of_relative_load():
    day = parse_weightxreps_text(
        "2026-01-01\n\n#Synthetic Lift\n10kg x 5\n30kg x 5\n"
    )
    assert [set_line.role for set_line in day.exercises[0].sets] == [None, None]
    assert [set_line.effort for set_line in day.exercises[0].sets] == [None, None]


def test_effort_is_rejected_on_consolidated_legacy_row():
    with pytest.raises(ValueError, match="consolidated"):
        _parse("20kg x 5, 5 @1 rir")
    with pytest.raises(ValueError, match="consolidated"):
        _parse("20kg x 5, 5 @warmup")


def test_consolidated_historical_rpe_is_preserved_without_set_scope():
    day = _parse("20kg x 5, 5 @8.5 rpe")
    line = day.exercises[0].sets[0]
    assert line.reps == (5, 5)
    assert line.effort is None
    assert line.rpe == 8.5
    assert "@8.5 rpe" in render_strength_text(day)
    assert parse_weightxreps_text(render_strength_text(day)) == day


@pytest.mark.parametrize(
    "comment",
    [
        "target @7 rpe",
        "cue @warmup",
        "slash \\\\ and @ delimiter",
        "~comment~literal",
    ],
)
def test_marker_like_comments_round_trip_with_effort(comment):
    line = ParsedSetLine(weight_kg=20, reps=(5,), comment=comment, rpe=8.5)
    day = ParsedTrainingDay(
        date="2026-01-01",
        body_weight_kg=None,
        exercises=[ParsedExercise(name="Synthetic Lift", sets=[line])],
    )
    parsed = parse_weightxreps_text(render_strength_text(day))
    assert parsed.exercises[0].sets[0].comment == comment
    assert parsed.exercises[0].sets[0].effort == line.effort
    assert parse_weightxreps_text(render_strength_text(parsed)) == parsed


def test_terminal_marker_like_comment_without_effort_round_trips():
    line = ParsedSetLine(weight_kg=20, reps=(5,), comment="target @7 rpe")
    day = ParsedTrainingDay(
        date="2026-01-01",
        body_weight_kg=None,
        exercises=[ParsedExercise(name="Synthetic Lift", sets=[line])],
    )
    parsed = parse_weightxreps_text(render_strength_text(day))
    assert parsed.exercises[0].sets[0].comment == "target @7 rpe"
    assert parsed.exercises[0].sets[0].effort is None
    assert parse_weightxreps_text(render_strength_text(parsed)) == parsed


def test_legacy_rpe_dataclass_replace_updates_or_clears_without_clobbering_rir():
    line = ParsedSetLine(weight_kg=20, reps=(5,), rpe=8.5)
    assert replace(line, rpe=None).rpe is None
    assert replace(line, rpe=9).rpe == 9
    rir = ParsedSetLine(
        weight_kg=20, reps=(5,), effort=SetEffort("rir", "exact", 2)
    )
    assert replace(rir).effort == rir.effort


def test_legacy_rpe_replace_attaches_when_dataclass_state_is_empty():
    parsed = ParsedSetLine(weight_kg=20, reps=(5,))
    assert replace(parsed, rpe=8.5).effort == SetEffort("rpe", "exact", 8.5)
    grouped = ParsedSetLine(weight_kg=20, reps=(5, 6))
    replaced = replace(grouped, rpe=8.5)
    assert replaced.effort is None
    assert replaced.row_effort == SetEffort("rpe", "exact", 8.5)


@pytest.mark.parametrize(
    ("comment", "effort", "role"),
    [
        ("slash \\\\ unicode café @, marker @8.5 rpe", None, None),
        ("@4,0 rir", None, None),
        ("~comment~A", None, "warmup"),
        ("target @8.5 rpe", None, None),
        ("target @8.5 rpe", SetEffort("rir", "lower_bound", 4), None),
    ],
)
def test_structurally_quoted_comment_collision_set_round_trips(comment, effort, role):
    line = ParsedSetLine(
        weight_kg=20, reps=(5,), comment=comment, effort=effort, role=role
    )
    day = ParsedTrainingDay("2026-01-01", None, [ParsedExercise("Synthetic Lift", [line])])
    rendered = render_strength_text(day)
    if comment.startswith("~comment~"):
        assert "5~c~" not in rendered
    else:
        assert "5~c~" in rendered
    assert parse_weightxreps_text(rendered) == day


def test_malformed_rir_with_decimal_comma_fails_contextually():
    with pytest.raises(ValueError, match="set 1"):
        _parse("20kg x 5 @4,0 rir")


def test_old_comment_prefix_literals_are_not_decoded_or_rejected():
    for literal in ("~comment~YWJj", "~comment~A"):
        parsed = _parse(f"20kg x 5 {literal}").exercises[0].sets[0]
        assert parsed.comment == literal


def test_programmatic_decimal_comma_comment_round_trips_but_authored_marker_rejects():
    line = ParsedSetLine(weight_kg=20, reps=(5,), comment="@4,0 rir")
    day = ParsedTrainingDay("2026-01-01", None, [ParsedExercise("Synthetic Lift", [line])])
    assert parse_weightxreps_text(render_strength_text(day)) == day
    with pytest.raises(ValueError, match="note line 4"):
        _parse("20kg x 5 @4,0 rir")


def test_terminal_looking_decimal_rpe_comment_and_comment_with_effort_round_trip():
    for effort in (None, SetEffort("rir", "exact", 1)):
        line = ParsedSetLine(weight_kg=20, reps=(5,), comment="target @8.5 rpe", effort=effort)
        day = ParsedTrainingDay("2026-01-01", None, [ParsedExercise("Synthetic Lift", [line])])
        assert parse_weightxreps_text(render_strength_text(day)) == day


@pytest.mark.parametrize("effort", [None, SetEffort("rir", "exact", 1)])
def test_structural_comments_starting_with_comma_round_trip(effort):
    line = ParsedSetLine(weight_kg=20, reps=(5,), comment=", target @4 rir", effort=effort)
    day = ParsedTrainingDay("2026-01-01", None, [ParsedExercise("Synthetic Lift", [line])])
    assert parse_weightxreps_text(render_strength_text(day)) == day


def test_legacy_rpe_constructor_rejects_canonical_conflicts_but_replace_updates():
    positional = ParsedSetLine(20, (5,), False, 0, None, None, None, None, 8.5)
    assert positional.effort == SetEffort("rpe", "exact", 8.5)
    rir = ParsedSetLine(weight_kg=20, reps=(5,), effort=SetEffort("rir", "exact", 2))
    with pytest.raises(ValueError, match="either legacy rpe or canonical effort"):
        ParsedSetLine(20, (5,), False, 0, None, None, None, None, 9, effort=rir.effort)
    canonical_rpe = SetEffort("rpe", "exact", 8.5)
    with pytest.raises(ValueError, match="either legacy rpe or canonical effort"):
        ParsedSetLine(20, (5,), False, 0, None, None, None, None, 9, effort=canonical_rpe)
    assert replace(rir, effort=SetEffort("rir", "exact", 3)).effort.value == 3
    rpe = ParsedSetLine(weight_kg=20, reps=(5,), rpe=8.5)
    assert replace(rpe, rpe=None).rpe is None
    assert replace(rpe, rpe=9).rpe == 9
    assert replace(rir).effort == rir.effort


def test_grouped_row_rpe_cannot_become_set_effort_when_reps_are_narrowed():
    grouped = ParsedSetLine(weight_kg=20, reps=(5, 5), rpe=8.5)
    with pytest.raises(ValueError, match="row-scoped RPE"):
        replace(grouped, reps=(5,))
    assert replace(grouped, reps=(5, 6)).row_effort == grouped.row_effort


def test_canonical_replace_clears_or_updates_without_implicit_legacy_override():
    canonical = ParsedSetLine(
        weight_kg=20, reps=(5,), effort=SetEffort("rpe", "exact", 8.5)
    )
    assert replace(canonical).effort == canonical.effort
    assert replace(canonical, effort=SetEffort("rir", "exact", 2)).effort.metric == "rir"
    assert replace(canonical, effort=None).effort is None
    assert replace(canonical, rpe=9).effort.value == 9


def test_explicit_none_legacy_rpe_conflicts_with_explicit_canonical_effort():
    with pytest.raises(ValueError, match="either legacy rpe or canonical effort"):
        ParsedSetLine(
            weight_kg=20,
            reps=(5,),
            effort=SetEffort("rir", "exact", 2),
            rpe=None,
        )


def test_explicitly_clearing_grouped_row_scope_allows_reps_to_narrow():
    grouped = ParsedSetLine(weight_kg=20, reps=(5, 5), rpe=8.5)
    narrowed = replace(grouped, row_effort=None, reps=(5,))
    assert narrowed.reps == (5,)
    assert narrowed.effort is None and narrowed.row_effort is None


@pytest.mark.parametrize(
    ("comment", "effort", "role"),
    [
        ("target @8.5rpe", None, None),
        ("target @8.5rpe", SetEffort("rir", "exact", 1), None),
        ("target @٨.٥\u00a0rpe", None, "warmup"),
    ],
)
def test_parser_classified_comment_collisions_round_trip(comment, effort, role):
    line = ParsedSetLine(
        weight_kg=5, reps=(4,), comment=comment, effort=effort, role=role
    )
    day = ParsedTrainingDay("2026-01-01", None, [ParsedExercise("Lift", [line])])
    rendered = render_strength_text(day)
    assert parse_weightxreps_text(rendered) == day


def test_rpe_marker_without_space_before_at_remains_literal_and_render_stable():
    line = _parse("5kg x 4 coach@8.5 rpe").exercises[0].sets[0]
    assert line.comment == "coach@8.5 rpe"
    day = ParsedTrainingDay("2026-01-01", None, [ParsedExercise("Lift", [line])])
    rendered = render_strength_text(day)
    assert rendered.splitlines()[-1] == "5kg x 4 coach@8.5 rpe"
    assert render_strength_text(parse_weightxreps_text(rendered)) == rendered


@pytest.mark.parametrize("comment", ["~comment~YWJj", "~c~literal"])
def test_spaced_encoding_prefixes_remain_literal_and_render_stable(comment):
    day = _parse(f"5kg x 4 {comment}")
    assert day.exercises[0].sets[0].comment == comment
    assert render_strength_text(day).splitlines()[-1] == f"5kg x 4 {comment}"


@pytest.mark.parametrize(
    ("token", "decoded"),
    [("QDQgcmly", "@4 rir"), ("QHdhcm11cA", "@warmup")],
)
def test_spaced_legacy_comments_decode_only_with_explicit_opt_in(token, decoded):
    text = f"""2026-01-01

#Lift
20kg x 5 ~comment~{token}"""
    literal = _parse(f"20kg x 5 ~comment~{token}").exercises[0].sets[0]
    assert literal.comment == f"~comment~{token}"
    assert literal.effort is None and literal.role is None
    parsed = parse_weightxreps_text(text, decode_legacy_comments=True)
    line = parsed.exercises[0].sets[0]
    assert line.comment == decoded
    assert line.effort is None and line.role is None


@pytest.mark.parametrize(
    ("line", "comment", "effort", "role"),
    [
        (
            "20kg x 5 ~comment~QDQgcmly @3 rir",
            "@4 rir",
            SetEffort("rir", "exact", 3),
            None,
        ),
        (
            "20kg x 5 ~comment~QDQgcmly",
            "@4 rir",
            None,
            None,
        ),
        (
            "20kg x 5 ~comment~QHdhcm11cA @warmup",
            "@warmup",
            None,
            "warmup",
        ),
        (
            "20kg x 5, 5 ~comment~QDguNSBycGU @8.5 rpe",
            "@8.5 rpe",
            None,
            None,
        ),
    ],
)
def test_opted_in_legacy_comments_decode_after_terminal_marker(
    line, comment, effort, role
):
    text = f"2026-01-01\n\n#Lift\n{line}"
    parsed = parse_weightxreps_text(text, decode_legacy_comments=True)
    set_line = parsed.exercises[0].sets[0]
    assert set_line.comment == comment
    assert set_line.effort == effort
    assert set_line.role == role
    if "," in line:
        assert set_line.row_effort == SetEffort("rpe", "exact", 8.5)
    default_line = parse_weightxreps_text(text).exercises[0].sets[0]
    assert default_line.comment == "~comment~" + line.split("~comment~", 1)[1].split(" @", 1)[0]
    assert default_line.role == role
    if effort is not None and effort.metric == "rir":
        assert default_line.effort == effort


def test_malformed_opted_in_legacy_comment_with_terminal_marker_has_context():
    with pytest.raises(ValueError) as exc:
        parse_weightxreps_text(
            """2026-01-01

#Lift
20kg x 5 ~comment~%%% @3 rir""",
            decode_legacy_comments=True,
        )
    assert str(exc.value) == (
        "Exercise 'Lift', set 1, note line 4: Malformed legacy encoded comment. "
        "Expected weight x reps with @0 rir, @ 1 rir, @4+ rir, "
        "@N rpe, or @warmup"
    )


def test_malformed_opted_in_legacy_comment_has_bounded_context():
    with pytest.raises(ValueError) as exc:
        parse_weightxreps_text(
            """2026-01-01

#Lift
20kg x 5 ~comment~%%%""",
            decode_legacy_comments=True,
        )
    assert str(exc.value) == (
        "Exercise 'Lift', set 1, note line 4: Malformed legacy encoded comment. "
        "Expected weight x reps with @0 rir, @ 1 rir, @4+ rir, "
        "@N rpe, or @warmup"
    )


def test_contradictory_terminal_markers_report_exact_diagnostic():
    with pytest.raises(ValueError) as exc:
        _parse("20kg x 5 @1 rir @2 rpe")
    assert str(exc.value) == (
        "Exercise 'Synthetic Lift', set 1, note line 4: A set may have only one "
        "terminal effort or role marker. Expected weight x reps with @0 rir, "
        "@ 1 rir, @4+ rir, @N rpe, or @warmup"
    )


def test_malformed_repetitions_report_exact_diagnostic():
    with pytest.raises(ValueError) as exc:
        _parse("20kg x 5,")
    assert str(exc.value) == (
        "Exercise 'Synthetic Lift', set 1, note line 4: Unsupported set line: "
        "20kg x 5,. Expected weight x reps with @0 rir, @ 1 rir, @4+ rir, "
        "@N rpe, or @warmup"
    )
