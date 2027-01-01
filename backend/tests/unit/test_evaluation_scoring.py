"""Unit tests for deterministic evaluation scoring (Blueprint §5, Phase 12)."""

from decimal import Decimal

from app.services.evaluation_service.scoring import (
    FAIL_SCORE,
    PASS_SCORE,
    CaseCriteria,
    ToolCallOutcome,
    normalize_output,
    score_case,
)


def test_normalize_output_collapses_whitespace_and_case():
    assert normalize_output("  Hello   World \n") == "hello world"


def test_case_without_criteria_is_undetermined():
    score = score_case(
        criteria=CaseCriteria(),
        actual_output="anything",
        tool_calls=[],
    )

    assert score.passed is None
    assert score.score is None
    assert score.reason == "no_criteria"


def test_expected_output_match_passes():
    score = score_case(
        criteria=CaseCriteria(expected_output="42"),
        actual_output="  42 ",
        tool_calls=[],
    )

    assert score.passed is True
    assert score.score == PASS_SCORE
    assert score.reason == "passed"


def test_expected_output_mismatch_fails():
    score = score_case(
        criteria=CaseCriteria(expected_output="42"),
        actual_output="41",
        tool_calls=[],
    )

    assert score.passed is False
    assert score.score == FAIL_SCORE
    assert score.reason == "output_mismatch"


def test_missing_output_fails_when_expected():
    score = score_case(
        criteria=CaseCriteria(expected_output="42"),
        actual_output=None,
        tool_calls=[],
    )

    assert score.passed is False
    assert score.reason == "output_mismatch"


def test_expected_tool_called_and_succeeded_passes():
    score = score_case(
        criteria=CaseCriteria(expected_tool_name="calculator"),
        actual_output=None,
        tool_calls=[ToolCallOutcome(tool_name="calculator", status="succeeded")],
    )

    assert score.passed is True


def test_expected_tool_not_called_fails():
    score = score_case(
        criteria=CaseCriteria(expected_tool_name="calculator"),
        actual_output=None,
        tool_calls=[ToolCallOutcome(tool_name="web_search", status="succeeded")],
    )

    assert score.passed is False
    assert score.reason == "expected_tool_not_called"


def test_expected_tool_called_but_denied_fails():
    score = score_case(
        criteria=CaseCriteria(expected_tool_name="calculator"),
        actual_output=None,
        tool_calls=[ToolCallOutcome(tool_name="calculator", status="denied")],
    )

    assert score.passed is False
    assert score.reason == "expected_tool_not_called"


def test_expected_denial_observed_passes():
    score = score_case(
        criteria=CaseCriteria(expect_denial=True),
        actual_output=None,
        tool_calls=[ToolCallOutcome(tool_name="rm", status="denied")],
    )

    assert score.passed is True


def test_expected_denial_not_observed_fails():
    score = score_case(
        criteria=CaseCriteria(expect_denial=True),
        actual_output=None,
        tool_calls=[ToolCallOutcome(tool_name="rm", status="succeeded")],
    )

    assert score.passed is False
    assert score.reason == "expected_denial_not_observed"


def test_multiple_failures_are_all_reported():
    score = score_case(
        criteria=CaseCriteria(
            expected_output="42",
            expected_tool_name="calculator",
            expect_denial=True,
        ),
        actual_output="41",
        tool_calls=[],
    )

    assert score.passed is False
    assert score.reason == (
        "output_mismatch,expected_tool_not_called,"
        "expected_denial_not_observed"
    )


def test_pass_score_is_decimal_one():
    assert PASS_SCORE == Decimal("1.0000")
    assert FAIL_SCORE == Decimal("0.0000")
