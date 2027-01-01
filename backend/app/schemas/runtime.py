"""Runtime API schemas: conversations, messages, agent tasks and tool calls.

Only safe, user-facing data crosses this boundary. Internal chain-of-thought,
raw tool arguments, raw handler output and internal exceptions are never
represented here.
"""

import re
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

ConversationStatus = Literal["active", "archived"]

ConversationMessageRole = Literal["user", "assistant", "system", "tool"]

TaskStatus = Literal[
    "pending",
    "running",
    "awaiting_approval",
    "succeeded",
    "failed",
    "cancelled",
]

TaskToolCallStatus = Literal[
    "requested",
    "succeeded",
    "failed",
    "blocked",
    "denied",
    "awaiting_approval",
]

MAX_TITLE_LENGTH = 200
MAX_INSTRUCTION_LENGTH = 8_000

_IDEMPOTENCY_KEY_PATTERN = re.compile(r"[A-Za-z0-9._:-]+")


class ConversationCreate(BaseModel):
    """Create an organization-scoped conversation bound to one agent."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    agent_id: UUID
    title: str | None = Field(default=None, max_length=MAX_TITLE_LENGTH)

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str | None) -> str | None:
        if value is not None and not value:
            raise ValueError("Title must not be blank")
        return value


class ConversationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    agent_id: UUID
    created_by: UUID
    title: str | None
    status: ConversationStatus
    created_at: datetime
    updated_at: datetime


class ConversationMessageResponse(BaseModel):
    """A single persisted, user-facing conversation message."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    conversation_id: UUID
    role: ConversationMessageRole
    content: str
    created_at: datetime


class TaskCreate(BaseModel):
    """Submit an instruction to the conversation's agent."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    instruction: str = Field(min_length=1, max_length=MAX_INSTRUCTION_LENGTH)
    idempotency_key: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
    )

    @field_validator("instruction")
    @classmethod
    def validate_instruction(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Instruction must not be blank")
        if any(ord(char) < 32 and char not in "\n\t" for char in value):
            raise ValueError(
                "Instruction contains unsupported control characters"
            )
        return value

    @field_validator("idempotency_key")
    @classmethod
    def validate_idempotency_key(cls, value: str | None) -> str | None:
        if value is not None:
            if not value.strip():
                raise ValueError("Idempotency key must not be blank")
            if not _IDEMPOTENCY_KEY_PATTERN.fullmatch(value):
                raise ValueError(
                    "Idempotency key contains unsupported characters"
                )
        return value


class TaskToolCallResponse(BaseModel):
    """Safe tool-call metadata for a task.

    Tool arguments and raw handler output are deliberately absent.
    """

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    tool_name: str
    sequence: int
    status: TaskToolCallStatus
    execution_id: UUID | None
    created_at: datetime
    completed_at: datetime | None


class TaskResponse(BaseModel):
    """Safe, client-facing view of an agent task."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    organization_id: UUID
    conversation_id: UUID
    agent_id: UUID
    status: TaskStatus
    final_response: str | None
    plan: list[Any] | None
    iteration_count: int
    tool_call_count: int
    error_code: str | None
    error_message: str | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None


class TaskDetailResponse(TaskResponse):
    """A task together with its bounded tool-call metadata."""

    tool_calls: list[TaskToolCallResponse] = Field(default_factory=list)
