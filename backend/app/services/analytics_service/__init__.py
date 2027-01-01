"""Organization-scoped analytics (Blueprint §9 ``GET /analytics``, §12.2).

Everything here is derived from stored rows in ``agent_tasks``,
``tool_executions`` and ``approval_requests``. Nothing is sampled, seeded or
invented: an organization with no data gets an empty summary, and an
organization whose agents never reported token usage gets
``tokens.available = false`` and ``cost = null`` rather than a misleading zero.

The module also owns the rebuildable ``agent_metrics`` daily rollup
(Blueprint §8.2). :func:`rebuild_agent_metrics` recomputes a day's absolute
counters and upserts them, so it is safe to run repeatedly — replaying a day
never double-counts.
"""

import uuid
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent import Agent
from app.models.agent_metric import AgentMetric
from app.models.agent_task import AgentTask
from app.models.approval_request import ApprovalRequest
from app.models.tool import Tool
from app.models.tool_execution import ToolExecution
from app.schemas.analytics import (
    AgentUsageRow,
    AnalyticsSummaryResponse,
    ApprovalOutcomes,
    CostEstimateResponse,
    TokenTotals,
    ToolUsageRow,
    TrendPoint,
)
from app.services.analytics_service.pricing import (
    DEFAULT_PRICE_TABLE,
    PriceTable,
    estimate_cost,
)

# Execution statuses that are terminal outcomes for a tool execution.
_SUCCEEDED = "succeeded"
_FAILED = "failed"
_BLOCKED = "blocked"


class AnalyticsRangeError(ValueError):
    """Raised when the requested date range is invalid."""


def _validate_range(
    from_: date | None,
    to: date | None,
) -> None:
    if from_ is not None and to is not None and from_ > to:
        raise AnalyticsRangeError("The 'from' date must not be after 'to'.")


def _range_conditions(column, from_: date | None, to: date | None):
    conditions = []

    if from_ is not None:
        conditions.append(
            column >= datetime.combine(from_, time.min, tzinfo=UTC)
        )

    if to is not None:
        # Inclusive end date: everything strictly before the next midnight.
        conditions.append(
            column
            < datetime.combine(to + timedelta(days=1), time.min, tzinfo=UTC)
        )

    return conditions


async def _count_by(
    db: AsyncSession,
    *,
    key_column,
    conditions,
    group_column,
) -> dict[str, int]:
    rows = await db.execute(
        select(key_column, func.count())
        .where(*conditions)
        .group_by(group_column)
    )

    return {
        (key if key is not None else "unknown"): int(count)
        for key, count in rows.all()
    }


async def _compute_agent_usage(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    conditions,
    denial_conditions,
) -> list[AgentUsageRow]:
    rows = (
        await db.execute(
            select(
                AgentTask.agent_id,
                func.count(AgentTask.id),
                func.count(AgentTask.id).filter(
                    AgentTask.status == _SUCCEEDED
                ),
                func.count(AgentTask.id).filter(AgentTask.status == _FAILED),
                func.coalesce(func.sum(AgentTask.input_tokens), 0),
                func.coalesce(func.sum(AgentTask.output_tokens), 0),
            )
            .where(*conditions)
            .group_by(AgentTask.agent_id)
        )
    ).all()

    denial_rows = (
        await db.execute(
            select(ToolExecution.agent_id, func.count())
            .where(*denial_conditions)
            .group_by(ToolExecution.agent_id)
        )
    ).all()

    denials_by_agent = {agent_id: int(count) for agent_id, count in denial_rows}

    agent_ids = [row[0] for row in rows]
    names: dict[uuid.UUID, str] = {}

    if agent_ids:
        name_rows = await db.execute(
            select(Agent.id, Agent.name).where(
                Agent.organization_id == organization_id,
                Agent.id.in_(agent_ids),
            )
        )
        names = {agent_id: name for agent_id, name in name_rows.all()}

    return [
        AgentUsageRow(
            agent_id=agent_id,
            agent_name=names.get(agent_id),
            runs=int(runs),
            succeeded=int(succeeded),
            failed=int(failed),
            denials=denials_by_agent.get(agent_id, 0),
            input_tokens=int(input_tokens),
            output_tokens=int(output_tokens),
        )
        for (
            agent_id,
            runs,
            succeeded,
            failed,
            input_tokens,
            output_tokens,
        ) in rows
    ]


async def _compute_tool_usage(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    conditions,
) -> list[ToolUsageRow]:
    rows = (
        await db.execute(
            select(
                ToolExecution.tool_id,
                func.count(),
                func.count().filter(ToolExecution.status == _SUCCEEDED),
                func.count().filter(ToolExecution.status == _FAILED),
                func.count().filter(ToolExecution.status == _BLOCKED),
            )
            .where(*conditions)
            .group_by(ToolExecution.tool_id)
        )
    ).all()

    tool_ids = [row[0] for row in rows]
    names: dict[uuid.UUID, str] = {}

    if tool_ids:
        name_rows = await db.execute(
            select(Tool.id, Tool.name).where(
                Tool.organization_id == organization_id,
                Tool.id.in_(tool_ids),
            )
        )
        names = {tool_id: name for tool_id, name in name_rows.all()}

    return [
        ToolUsageRow(
            tool_id=tool_id,
            tool_name=names.get(tool_id),
            calls=int(calls),
            succeeded=int(succeeded),
            failed=int(failed),
            denied=int(denied),
        )
        for tool_id, calls, succeeded, failed, denied in rows
    ]


async def _compute_cost(
    db: AsyncSession,
    *,
    conditions,
    price_table: PriceTable,
) -> CostEstimateResponse | None:
    """Sum the cost estimate across the models used in scope.

    Returns ``None`` when no model in scope has a recorded price, so the API
    never reports a fabricated cost. If some models are priced and others are
    not, only the priced portion is returned; the ``source``/``version`` fields
    identify the table used so the estimate is traceable.
    """

    rows = (
        await db.execute(
            select(
                AgentTask.model,
                func.coalesce(func.sum(AgentTask.input_tokens), 0),
                func.coalesce(func.sum(AgentTask.output_tokens), 0),
            )
            .where(*conditions)
            .group_by(AgentTask.model)
        )
    ).all()

    total = Decimal(0)
    priced = False

    for model, input_tokens, output_tokens in rows:
        estimate = estimate_cost(
            model=model,
            input_tokens=int(input_tokens),
            output_tokens=int(output_tokens),
            price_table=price_table,
        )

        if estimate is None:
            continue

        total += estimate.amount
        priced = True

    if not priced:
        return None

    return CostEstimateResponse(
        amount=total,
        currency=price_table.currency,
        source=price_table.source,
        version=price_table.version,
    )


async def _compute_trends(
    db: AsyncSession,
    *,
    conditions,
    denial_conditions,
) -> list[TrendPoint]:
    day_expr = func.date(AgentTask.created_at)

    rows = (
        await db.execute(
            select(
                day_expr.label("day"),
                func.count(AgentTask.id),
                func.count(AgentTask.id).filter(
                    AgentTask.status == _SUCCEEDED
                ),
                func.count(AgentTask.id).filter(AgentTask.status == _FAILED),
                func.coalesce(func.sum(AgentTask.input_tokens), 0),
                func.coalesce(func.sum(AgentTask.output_tokens), 0),
            )
            .where(*conditions)
            .group_by(day_expr)
            .order_by(day_expr)
        )
    ).all()

    denial_day = func.date(ToolExecution.created_at)

    denial_rows = (
        await db.execute(
            select(denial_day.label("day"), func.count())
            .where(*denial_conditions)
            .group_by(denial_day)
        )
    ).all()

    denials_by_day = {day: int(count) for day, count in denial_rows}

    return [
        TrendPoint(
            day=day,
            runs=int(runs),
            succeeded=int(succeeded),
            failed=int(failed),
            denials=denials_by_day.get(day, 0),
            input_tokens=int(input_tokens),
            output_tokens=int(output_tokens),
        )
        for day, runs, succeeded, failed, input_tokens, output_tokens in rows
    ]


async def compute_analytics_summary(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    from_: date | None = None,
    to: date | None = None,
    agent_id: uuid.UUID | None = None,
    price_table: PriceTable = DEFAULT_PRICE_TABLE,
) -> AnalyticsSummaryResponse:
    """Return the organization-scoped analytics summary.

    Only the rows belonging to ``organization_id`` are ever read. ``from_`` and
    ``to`` are inclusive dates; an inverted range raises
    :class:`AnalyticsRangeError`.
    """

    _validate_range(from_, to)

    execution_conditions = [
        ToolExecution.organization_id == organization_id,
        *_range_conditions(ToolExecution.created_at, from_, to),
    ]

    if agent_id is not None:
        execution_conditions.append(ToolExecution.agent_id == agent_id)

    run_conditions = [
        AgentTask.organization_id == organization_id,
        *_range_conditions(AgentTask.created_at, from_, to),
    ]

    if agent_id is not None:
        run_conditions.append(AgentTask.agent_id == agent_id)

    status_counts = await _count_by(
        db,
        key_column=ToolExecution.status,
        group_column=ToolExecution.status,
        conditions=execution_conditions,
    )

    decisions = await _count_by(
        db,
        key_column=ToolExecution.permission_decision,
        group_column=ToolExecution.permission_decision,
        conditions=execution_conditions,
    )

    runs_by_status = await _count_by(
        db,
        key_column=AgentTask.status,
        group_column=AgentTask.status,
        conditions=run_conditions,
    )

    total_executions = sum(status_counts.values())
    succeeded = status_counts.get(_SUCCEEDED, 0)
    failed = status_counts.get(_FAILED, 0)
    denied = status_counts.get(_BLOCKED, 0)

    success_rate = (
        succeeded / total_executions if total_executions else None
    )
    failure_rate = failed / total_executions if total_executions else None

    (
        token_input,
        token_output,
        tasks_with_usage,
    ) = (
        await db.execute(
            select(
                func.coalesce(func.sum(AgentTask.input_tokens), 0),
                func.coalesce(func.sum(AgentTask.output_tokens), 0),
                func.count(AgentTask.id).filter(
                    or_(
                        AgentTask.input_tokens.is_not(None),
                        AgentTask.output_tokens.is_not(None),
                    )
                ),
            ).where(*run_conditions)
        )
    ).one()

    approval_conditions = [
        ApprovalRequest.organization_id == organization_id,
        *_range_conditions(ApprovalRequest.created_at, from_, to),
    ]

    approvals = await _count_by(
        db,
        key_column=ApprovalRequest.status,
        group_column=ApprovalRequest.status,
        conditions=approval_conditions,
    )

    agent_usage = await _compute_agent_usage(
        db,
        organization_id=organization_id,
        conditions=run_conditions,
        denial_conditions=[
            *execution_conditions,
            ToolExecution.permission_decision == "deny",
        ],
    )

    tool_usage = await _compute_tool_usage(
        db,
        organization_id=organization_id,
        conditions=execution_conditions,
    )

    trends = await _compute_trends(
        db,
        conditions=run_conditions,
        denial_conditions=[
            *execution_conditions,
            ToolExecution.permission_decision == "deny",
        ],
    )

    cost = await _compute_cost(
        db,
        conditions=run_conditions,
        price_table=price_table,
    )

    return AnalyticsSummaryResponse(
        from_date=from_,
        to_date=to,
        total_executions=total_executions,
        succeeded=succeeded,
        failed=failed,
        denied=denied,
        pending=status_counts.get("pending", 0),
        running=status_counts.get("running", 0),
        awaiting_approval=status_counts.get("awaiting_approval", 0),
        success_rate=success_rate,
        failure_rate=failure_rate,
        runs_by_status=runs_by_status,
        decisions_by_effect=decisions,
        tokens=TokenTotals(
            input=int(token_input),
            output=int(token_output),
            available=int(tasks_with_usage) > 0,
        ),
        cost=cost,
        agents=agent_usage,
        tools=tool_usage,
        approvals=ApprovalOutcomes(
            total=sum(approvals.values()),
            pending=approvals.get("pending", 0),
            approved=approvals.get("approved", 0),
            rejected=approvals.get("rejected", 0),
            expired=approvals.get("expired", 0),
            revoked=approvals.get("revoked", 0),
            consumed=approvals.get("consumed", 0),
        ),
        trends=trends,
    )


async def rebuild_agent_metrics(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    day: date,
    price_table: PriceTable = DEFAULT_PRICE_TABLE,
) -> list[AgentMetric]:
    """Recompute and upsert one day's ``agent_metrics`` rollup.

    Counters are absolute values for the day, so the upsert is idempotent:
    rebuilding a day (or retrying after a failure) never double-counts. A day
    with no activity writes nothing.

    ``estimated_cost`` is left ``NULL`` when any model used that day has no
    recorded price, so an estimate is never partial-and-silent.
    """

    day_start = datetime.combine(day, time.min, tzinfo=UTC)
    day_end = day_start + timedelta(days=1)

    run_rows = (
        await db.execute(
            select(
                AgentTask.agent_id,
                func.count(AgentTask.id),
                func.count(AgentTask.id).filter(AgentTask.status == _FAILED),
                func.coalesce(func.sum(AgentTask.input_tokens), 0),
                func.coalesce(func.sum(AgentTask.output_tokens), 0),
            )
            .where(
                AgentTask.organization_id == organization_id,
                AgentTask.created_at >= day_start,
                AgentTask.created_at < day_end,
            )
            .group_by(AgentTask.agent_id)
        )
    ).all()

    denial_rows = (
        await db.execute(
            select(ToolExecution.agent_id, func.count())
            .where(
                ToolExecution.organization_id == organization_id,
                ToolExecution.permission_decision == "deny",
                ToolExecution.created_at >= day_start,
                ToolExecution.created_at < day_end,
            )
            .group_by(ToolExecution.agent_id)
        )
    ).all()

    denials_by_agent = {agent_id: int(count) for agent_id, count in denial_rows}

    model_rows = (
        await db.execute(
            select(
                AgentTask.agent_id,
                AgentTask.model,
                func.coalesce(func.sum(AgentTask.input_tokens), 0),
                func.coalesce(func.sum(AgentTask.output_tokens), 0),
            )
            .where(
                AgentTask.organization_id == organization_id,
                AgentTask.created_at >= day_start,
                AgentTask.created_at < day_end,
            )
            .group_by(AgentTask.agent_id, AgentTask.model)
        )
    ).all()

    models_by_agent: dict[uuid.UUID, list[tuple[str | None, int, int]]] = {}
    for agent_id, model, input_tokens, output_tokens in model_rows:
        models_by_agent.setdefault(agent_id, []).append(
            (model, int(input_tokens), int(output_tokens))
        )

    values: list[dict[str, object]] = []

    for agent_id, runs, failures, input_tokens, output_tokens in run_rows:
        estimates = [
            estimate_cost(
                model=model,
                input_tokens=model_input,
                output_tokens=model_output,
                price_table=price_table,
            )
            for model, model_input, model_output in models_by_agent.get(
                agent_id, []
            )
        ]

        priced = [estimate for estimate in estimates if estimate is not None]
        all_priced = bool(estimates) and len(priced) == len(estimates)

        values.append(
            {
                "organization_id": organization_id,
                "agent_id": agent_id,
                "day": day,
                "runs": int(runs),
                "failures": int(failures),
                "denials": denials_by_agent.get(agent_id, 0),
                "input_tokens": int(input_tokens),
                "output_tokens": int(output_tokens),
                "estimated_cost": (
                    sum(
                        (estimate.amount for estimate in priced),
                        Decimal(0),
                    )
                    if all_priced
                    else None
                ),
                "price_source": (
                    price_table.source if all_priced else None
                ),
                "price_version": (
                    price_table.version if all_priced else None
                ),
                "currency": price_table.currency if all_priced else None,
            }
        )

    if not values:
        return []

    statement = pg_insert(AgentMetric).values(values)
    statement = statement.on_conflict_do_update(
        index_elements=[
            AgentMetric.organization_id,
            AgentMetric.agent_id,
            AgentMetric.day,
        ],
        set_={
            "runs": statement.excluded.runs,
            "failures": statement.excluded.failures,
            "denials": statement.excluded.denials,
            "input_tokens": statement.excluded.input_tokens,
            "output_tokens": statement.excluded.output_tokens,
            "estimated_cost": statement.excluded.estimated_cost,
            "price_source": statement.excluded.price_source,
            "price_version": statement.excluded.price_version,
            "currency": statement.excluded.currency,
            "updated_at": func.now(),
        },
    )

    await db.execute(statement)
    await db.commit()

    return await list_agent_metrics(
        db,
        organization_id=organization_id,
        from_=day,
        to=day,
    )


async def list_agent_metrics(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    from_: date | None = None,
    to: date | None = None,
    agent_id: uuid.UUID | None = None,
) -> list[AgentMetric]:
    """Return the organization's stored daily rollups in day order."""

    query = select(AgentMetric).where(
        AgentMetric.organization_id == organization_id
    )

    if from_ is not None:
        query = query.where(AgentMetric.day >= from_)

    if to is not None:
        query = query.where(AgentMetric.day <= to)

    if agent_id is not None:
        query = query.where(AgentMetric.agent_id == agent_id)

    query = query.order_by(AgentMetric.day, AgentMetric.agent_id)

    return list((await db.scalars(query)).all())
