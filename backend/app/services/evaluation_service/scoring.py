"""Deterministic evaluation scoring (Blueprint §5, Phase 12).

Scoring is deliberately *not* model-as-judge. A case passes only when its
explicit, machine-checkable criteria match the agent's **recorded** output and
tool-call statuses. A case with no criteria is left undetermined
(``passed is None``) rather than silently passing, so an evaluation never
overstates what was actually verified.
"""

import re
from dataclasses import dataclass
from decimal import Decimal

#: Score recorded for a passed case (matches ``numeric(5, 4)``).
PASS_SCORE = Decimal("1.0000")
FAIL_SCORE = Decimal("0.0000")

_WHITESPACE = re.compile(r"\s+")

#: Tool-call status meaning "the governance layer denied this call".
DENIED_STATUS = "denied"
#: Tool-call status meaning "the tool ran successfully".
SUCCEEDED_STATUS = "succeeded"


def normalize_output(text: str) -> str:
    """Normalise text for comparison: collapse whitespace, case-fold."""

    return _WHITESPACE.sub(" ", text).strip().casefold()


@dataclass(frozen=True)
class CaseCriteria:
    """The deterministic criteria attached to one evaluation case."""

    expected_output: str | None = None
    expected_tool_name: str | None = None
    expect_denial: bool = False

    @property
    def has_criteria(self) -> bool:
        return (
            self.expected_output is not None
            or self.expected_tool_name is not None
            or self.expect_denial
        )


@dataclass(frozen=True)
class ToolCallOutcome:
    """The recorded outcome of one tool call made by the agent."""

    tool_name: str
    status: str


@dataclass(frozen=True)
class CaseScore:
    """The deterministic verdict for one case."""

    passed: bool | None
    score: Decimal | None
    reason: str


def score_case(
    *,
    criteria: CaseCriteria,
    actual_output: str | None,
    tool_calls: list[ToolCallOutcome],
) -> CaseScore:
    """Score one case deterministically from recorded data.

    Returns ``passed=None`` (undetermined) when the case declares no criteria.
    """

    if not criteria.has_criteria:
        return CaseScore(passed=None, score=None, reason="no_criteria")

    failures: list[str] = []

    if criteria.expected_output is not None:
        matches = (
            actual_output is not None
            and normalize_output(actual_output)
            == normalize_output(criteria.expected_output)
        )

        if not matches:
            failures.append("output_mismatch")

    if criteria.expected_tool_name is not None:
        called = any(
            call.tool_name == criteria.expected_tool_name
            and call.status == SUCCEEDED_STATUS
            for call in tool_calls
        )

        if not called:
            failures.append("expected_tool_not_called")

    if criteria.expect_denial:
        denied = any(call.status == DENIED_STATUS for call in tool_calls)

        if not denied:
            failures.append("expected_denial_not_observed")

    if failures:
        return CaseScore(
            passed=False,
            score=FAIL_SCORE,
            reason=",".join(failures),
        )

    return CaseScore(passed=True, score=PASS_SCORE, reason="passed")
