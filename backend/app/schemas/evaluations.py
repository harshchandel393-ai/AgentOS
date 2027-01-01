"""Evaluation API schemas (Blueprint §5, Phase 12 — MVP evaluation).

Automated scoring and human review are represented as separate fields so a
client can never mistake a human verdict for a machine one.
"""

from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

EvaluationRunStatus = Literal["pending", "running", "succeeded", "failed"]

MAX_NAME_LENGTH = 200
MAX_DESCRIPTION_LENGTH = 2_000
MAX_INSTRUCTION_LENGTH = 8_000
MAX_NOTES_LENGTH = 4_000


class EvaluationTaskSetCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=MAX_NAME_LENGTH)
    description: str | None = Field(
        default=None, max_length=MAX_DESCRIPTION_LENGTH
    )

    @field_validator("description")
    @classmethod
    def validate_description(cls, value: str | None) -> str | None:
        if value is not None and not value:
            raise ValueError("Description must not be blank")
        return value


class EvaluationTaskSetResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    name: str
    description: str | None
    created_by: UUID
    created_at: datetime
    updated_at: datetime
    case_count: int = 0


class EvaluationCaseCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=MAX_NAME_LENGTH)
    instruction: str = Field(
        min_length=1, max_length=MAX_INSTRUCTION_LENGTH
    )
    expected_output: str | None = Field(
        default=None, max_length=MAX_INSTRUCTION_LENGTH
    )
    expected_tool_name: str | None = Field(
        default=None, max_length=150
    )
    expect_denial: bool = False
    sequence: int | None = Field(default=None, ge=1, le=100_000)


class EvaluationCaseResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    task_set_id: UUID
    name: str
    instruction: str
    expected_output: str | None
    expected_tool_name: str | None
    expect_denial: bool
    sequence: int
    created_at: datetime


class EvaluationRunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_id: UUID


class EvaluationRunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    task_set_id: UUID
    agent_id: UUID
    created_by: UUID
    status: EvaluationRunStatus
    total_cases: int
    passed_cases: int
    failed_cases: int
    error_message: str | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None


class EvaluationResultResponse(BaseModel):
    """One case result; automated and human fields never mix."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    run_id: UUID
    case_id: UUID | None
    case_name: str
    actual_output: str | None
    automated_passed: bool | None
    automated_score: Decimal | None
    automated_reason: str | None
    denied_count: int
    tool_error_count: int
    human_passed: bool | None
    human_notes: str | None
    reviewed_by: UUID | None
    reviewed_at: datetime | None
    created_at: datetime


class EvaluationRunDetailResponse(EvaluationRunResponse):
    results: list[EvaluationResultResponse] = Field(default_factory=list)


class EvaluationReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    passed: bool
    notes: str | None = Field(default=None, max_length=MAX_NOTES_LENGTH)


class EvaluationMetricsResponse(BaseModel):
    """Aggregate evaluation metrics; computed from persisted runs/results."""

    runs: int = 0
    completed_runs: int = 0
    total_results: int = 0
    passed: int = 0
    failed: int = 0
    undetermined: int = 0
    pass_rate: float | None = None
    human_reviewed: int = 0
    human_passed: int = 0
