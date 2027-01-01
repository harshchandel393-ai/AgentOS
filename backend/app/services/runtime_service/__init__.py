"""The agent runtime: provider-driven reasoning over governed tool execution.

The runtime is the orchestration layer that sits *on top of* the existing
AgentOS backend. It reuses — and never bypasses — authentication, organization
membership, the agent and tool registries, the permission and policy
evaluators, the approval service, the execution gateway, the audit service and
the worker dispatcher.
"""

from app.services.runtime_service.context import (
    build_transcript,
    truncate_to_bytes,
)
from app.services.runtime_service.conversations import (
    ConversationConflictError,
    ConversationError,
    ConversationNotFoundError,
    create_conversation,
    get_conversation,
    list_conversations,
    list_messages,
)
from app.services.runtime_service.limits import RuntimeLimits
from app.services.runtime_service.planner import (
    AgentPlan,
    PlannedFinal,
    PlannedToolCall,
    PlanValidationError,
    plan_schema_hint,
    validate_plan,
)
from app.services.runtime_service.runtime import (
    execute_agent_task,
    finalize_task,
    render_observation,
)
from app.services.runtime_service.tasks import (
    CANCELLABLE_STATUSES,
    TaskConflictError,
    TaskError,
    TaskNotFoundError,
    TaskNotResumableError,
    cancel_task,
    get_task,
    list_task_tool_calls,
    list_tasks,
    resume_task,
    submit_task,
)

__all__ = [
    "CANCELLABLE_STATUSES",
    "AgentPlan",
    "ConversationConflictError",
    "ConversationError",
    "ConversationNotFoundError",
    "PlanValidationError",
    "PlannedFinal",
    "PlannedToolCall",
    "RuntimeLimits",
    "TaskConflictError",
    "TaskError",
    "TaskNotFoundError",
    "TaskNotResumableError",
    "build_transcript",
    "cancel_task",
    "create_conversation",
    "execute_agent_task",
    "finalize_task",
    "get_conversation",
    "get_task",
    "list_conversations",
    "list_messages",
    "list_task_tool_calls",
    "list_tasks",
    "plan_schema_hint",
    "render_observation",
    "resume_task",
    "submit_task",
    "truncate_to_bytes",
    "validate_plan",
]
