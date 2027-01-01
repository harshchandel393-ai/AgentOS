"""Analytics API schemas (Blueprint §9 ``GET /analytics``, §12.2).

Every number here is computed from stored rows. The Blueprint's minimum
contract — ``{"runs_by_status": {}, "decisions_by_effect": {}, "tokens":
{"input": 0, "output": 0}}`` — is preserved verbatim; the remaining fields add
the organization, agent, tool, approval, trend and cost breakdowns the
Analytics page needs. Cost is ``null`` whenever any input to the estimate is
unknown.
"""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class TokenTotals(BaseModel):
    """Input/output token totals with an explicit availability flag.

    ``available`` is ``false`` when no task in scope reported token usage, so a
    page can render "no token data recorded" instead of implying the agents
    consumed zero tokens.
    """

    input: int = 0
    output: int = 0
    available: bool = False


class CostEstimateResponse(BaseModel):
    """An estimated cost together with the price-table provenance."""

    model_config = ConfigDict(from_attributes=True)

    amount: Decimal
    currency: str
    source: str
    version: str


class AgentUsageRow(BaseModel):
    """Per-agent run, failure, denial and token counts."""

    agent_id: UUID
    agent_name: str | None = None
    runs: int = 0
    succeeded: int = 0
    failed: int = 0
    denials: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


class ToolUsageRow(BaseModel):
    """Per-tool execution counts and a breakdown by outcome."""

    tool_id: UUID
    tool_name: str | None = None
    calls: int = 0
    succeeded: int = 0
    failed: int = 0
    denied: int = 0


class ApprovalOutcomes(BaseModel):
    """Approval request counts by terminal/pending state."""

    total: int = 0
    pending: int = 0
    approved: int = 0
    rejected: int = 0
    expired: int = 0
    revoked: int = 0
    consumed: int = 0


class TrendPoint(BaseModel):
    """One day of execution/run activity."""

    day: date
    runs: int = 0
    succeeded: int = 0
    failed: int = 0
    denials: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


class AgentMetricResponse(BaseModel):
    """One persisted ``agent_metrics`` daily rollup row.

    ``estimated_cost`` is ``null`` when the model's price was unknown at
    rollup time; ``price_source``/``price_version``/``currency`` record the
    price table used whenever a cost *is* present.
    """

    model_config = ConfigDict(from_attributes=True)

    organization_id: UUID
    agent_id: UUID
    day: date
    runs: int = 0
    failures: int = 0
    denials: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_cost: Decimal | None = None
    price_source: str | None = None
    price_version: str | None = None
    currency: str | None = None
    updated_at: datetime


class AnalyticsSummaryResponse(BaseModel):
    """The full organization analytics summary."""

    from_date: date | None = None
    to_date: date | None = None

    total_executions: int = 0
    succeeded: int = 0
    failed: int = 0
    denied: int = 0
    pending: int = 0
    running: int = 0
    awaiting_approval: int = 0
    success_rate: float | None = None
    failure_rate: float | None = None

    runs_by_status: dict[str, int] = {}
    decisions_by_effect: dict[str, int] = {}

    tokens: TokenTotals = TokenTotals()
    cost: CostEstimateResponse | None = None

    agents: list[AgentUsageRow] = []
    tools: list[ToolUsageRow] = []
    approvals: ApprovalOutcomes = ApprovalOutcomes()
    trends: list[TrendPoint] = []
