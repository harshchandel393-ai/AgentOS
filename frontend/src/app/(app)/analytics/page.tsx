"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { BarChart3, Coins, FlaskConical, Gauge } from "lucide-react";

import { useRequireOrg } from "@/lib/session-context";
import { analyticsApi, evaluationsApi } from "@/lib/resources";
import type {
  AgentUsageRow,
  AnalyticsSummary,
  EvaluationMetrics,
  ToolUsageRow,
  TrendPoint,
} from "@/lib/types";
import { Button, Card, EmptyState, Field, Input, PageHeader } from "@/components/ui";
import { QueryStates } from "@/components/query-states";

function percent(value: number | null): string {
  if (value === null) return "—";
  return `${Math.round(value * 100)}%`;
}

function formatTokens(value: number): string {
  return value.toLocaleString();
}

export default function AnalyticsPage() {
  const { activeOrgId, activeOrg } = useRequireOrg();

  const [fromDate, setFromDate] = useState("");
  const [toDate, setToDate] = useState("");
  const [range, setRange] = useState<{ from: string; to: string }>({
    from: "",
    to: "",
  });

  const summary = useQuery({
    queryKey: ["analytics", activeOrgId, range],
    queryFn: () =>
      analyticsApi.summary(activeOrgId, {
        from: range.from || undefined,
        to: range.to || undefined,
      }),
  });

  const metrics = useQuery({
    queryKey: ["evaluation-metrics", activeOrgId],
    queryFn: () => evaluationsApi.metrics(activeOrgId),
  });

  return (
    <>
      <PageHeader
        title="Analytics"
        description={`Execution, agent, tool and approval metrics for ${
          activeOrg?.name ?? "your organization"
        }.`}
        actions={
          <div className="flex items-end gap-2">
            <div className="w-40">
              <Field label="From" htmlFor="analytics-from">
                <Input
                  id="analytics-from"
                  type="date"
                  value={fromDate}
                  onChange={(e) => setFromDate(e.target.value)}
                />
              </Field>
            </div>
            <div className="w-40">
              <Field label="To" htmlFor="analytics-to">
                <Input
                  id="analytics-to"
                  type="date"
                  value={toDate}
                  onChange={(e) => setToDate(e.target.value)}
                />
              </Field>
            </div>
            <Button
              variant="secondary"
              onClick={() => setRange({ from: fromDate, to: toDate })}
            >
              Apply
            </Button>
            <Button
              variant="ghost"
              onClick={() => {
                setFromDate("");
                setToDate("");
                setRange({ from: "", to: "" });
              }}
            >
              Reset
            </Button>
          </div>
        }
      />

      <QueryStates
        isLoading={summary.isLoading}
        error={summary.error}
        isEmpty={false}
      >
        {summary.data && <AnalyticsSummaryView data={summary.data} />}
      </QueryStates>

      <div className="mt-6">
        <EvaluationCard
          isLoading={metrics.isLoading}
          error={metrics.error}
          data={metrics.data}
        />
      </div>
    </>
  );
}

function AnalyticsSummaryView({ data }: { data: AnalyticsSummary }) {
  const totalTracked =
    data.total_executions + data.pending + data.running + data.awaiting_approval;

  const distribution = [
    { label: "Succeeded", value: data.succeeded, tone: "var(--color-success)" },
    { label: "Failed", value: data.failed, tone: "var(--color-danger)" },
    { label: "Denied", value: data.denied, tone: "var(--color-warning)" },
    { label: "Pending", value: data.pending, tone: "var(--color-subtle)" },
    { label: "Running", value: data.running, tone: "var(--color-accent)" },
    {
      label: "Awaiting approval",
      value: data.awaiting_approval,
      tone: "var(--color-primary)",
    },
  ];

  const hasExecutions = totalTracked > 0;

  return (
    <>
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
        <StatCard label="Total executions" value={data.total_executions} />
        <StatCard label="Succeeded" value={data.succeeded} />
        <StatCard label="Failed" value={data.failed} />
        <StatCard label="Denied" value={data.denied} />
        <StatCard label="Success rate" value={percent(data.success_rate)} />
      </div>

      {!hasExecutions ? (
        <div className="mt-6">
          <EmptyState
            title="No executions in this range"
            description="No governed tool executions were recorded for the selected period. Numbers appear once agents run."
          />
        </div>
      ) : (
        <>
          <Card className="mt-6">
            <h2 className="text-sm font-semibold">Execution outcome distribution</h2>
            <p className="mt-1 text-xs text-[var(--color-muted)]">
              Based on {totalTracked} tool execution
              {totalTracked === 1 ? "" : "s"} in scope.
            </p>
            <div className="mt-4 space-y-3">
              {distribution.map((row) => (
                <DistributionBar
                  key={row.label}
                  label={row.label}
                  value={row.value}
                  total={totalTracked}
                  tone={row.tone}
                />
              ))}
            </div>
          </Card>

          <Card className="mt-4">
            <h2 className="text-sm font-semibold">Execution trends</h2>
            <p className="mt-1 text-xs text-[var(--color-muted)]">
              Agent task runs per day, with success, failure and denial counts.
            </p>
            {data.trends.length === 0 ? (
              <p className="mt-4 text-sm text-[var(--color-muted)]">
                No dated runs in this range.
              </p>
            ) : (
              <TrendChart trends={data.trends} />
            )}
          </Card>

          <div className="mt-4 grid gap-4 lg:grid-cols-2">
            <AgentUsageTable agents={data.agents} />
            <ToolUsageTable tools={data.tools} />
          </div>
        </>
      )}

      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <TokenCostCard data={data} />
        <ApprovalCard data={data} />
      </div>
    </>
  );
}

function StatCard({ label, value }: { label: string; value: number | string }) {
  return (
    <Card className="flex flex-col gap-2">
      <span className="flex items-center gap-1.5 text-sm text-[var(--color-muted)]">
        <Gauge className="size-3.5" aria-hidden /> {label}
      </span>
      <span className="text-2xl font-semibold tabular-nums">{value}</span>
    </Card>
  );
}

function DistributionBar({
  label,
  value,
  total,
  tone,
}: {
  label: string;
  value: number;
  total: number;
  tone: string;
}) {
  const pct = total > 0 ? Math.round((value / total) * 100) : 0;

  return (
    <div>
      <div className="flex items-center justify-between text-xs">
        <span className="text-[var(--color-muted)]">{label}</span>
        <span className="tabular-nums text-[var(--color-muted)]">
          {value} ({pct}%)
        </span>
      </div>
      <div className="mt-1 h-2 w-full overflow-hidden rounded-full bg-[var(--color-surface-3)]">
        <div
          className="h-full rounded-full"
          style={{ width: `${pct}%`, backgroundColor: tone }}
        />
      </div>
    </div>
  );
}

function TrendChart({ trends }: { trends: TrendPoint[] }) {
  const max = Math.max(...trends.map((point) => point.runs), 1);

  return (
    <div className="mt-4 flex items-end gap-1.5 overflow-x-auto pb-2">
      {trends.map((point) => {
        const height = Math.max((point.runs / max) * 100, 2);
        const succeededShare =
          point.runs > 0 ? (point.succeeded / point.runs) * 100 : 0;
        const failedShare =
          point.runs > 0 ? (point.failed / point.runs) * 100 : 0;

        return (
          <div
            key={point.day}
            className="flex min-w-8 flex-1 flex-col items-center gap-1"
            title={`${point.day}: ${point.runs} runs, ${point.succeeded} succeeded, ${point.failed} failed, ${point.denials} denied`}
          >
            <div
              className="flex w-full flex-col justify-end overflow-hidden rounded-sm bg-[var(--color-surface-3)]"
              style={{ height: `${height}%`, minHeight: "6px" }}
            >
              <div
                className="w-full bg-[var(--color-success)]"
                style={{ height: `${succeededShare}%` }}
              />
              <div
                className="w-full bg-[var(--color-danger)]"
                style={{ height: `${failedShare}%` }}
              />
            </div>
            <span className="whitespace-nowrap text-[10px] text-[var(--color-subtle)]">
              {point.day.slice(5)}
            </span>
          </div>
        );
      })}
    </div>
  );
}

function AgentUsageTable({ agents }: { agents: AgentUsageRow[] }) {
  return (
    <Card className="p-0">
      <div className="border-b border-[var(--color-border)] px-5 py-3.5">
        <h2 className="text-sm font-semibold">Agent usage</h2>
      </div>
      {agents.length === 0 ? (
        <p className="px-5 py-6 text-sm text-[var(--color-muted)]">
          No agent runs in this range.
        </p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-xs uppercase tracking-wider text-[var(--color-subtle)]">
                <th className="px-5 py-2 font-medium">Agent</th>
                <th className="px-3 py-2 text-right font-medium">Runs</th>
                <th className="px-3 py-2 text-right font-medium">Succeeded</th>
                <th className="px-3 py-2 text-right font-medium">Failed</th>
                <th className="px-5 py-2 text-right font-medium">Denials</th>
              </tr>
            </thead>
            <tbody>
              {agents.map((agent) => (
                <tr
                  key={agent.agent_id}
                  className="border-t border-[var(--color-border)]"
                >
                  <td className="px-5 py-2.5">
                    {agent.agent_name ?? agent.agent_id.slice(0, 8)}
                  </td>
                  <td className="px-3 py-2.5 text-right tabular-nums">
                    {agent.runs}
                  </td>
                  <td className="px-3 py-2.5 text-right tabular-nums">
                    {agent.succeeded}
                  </td>
                  <td className="px-3 py-2.5 text-right tabular-nums">
                    {agent.failed}
                  </td>
                  <td className="px-5 py-2.5 text-right tabular-nums">
                    {agent.denials}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

function ToolUsageTable({ tools }: { tools: ToolUsageRow[] }) {
  return (
    <Card className="p-0">
      <div className="border-b border-[var(--color-border)] px-5 py-3.5">
        <h2 className="text-sm font-semibold">Tool usage</h2>
      </div>
      {tools.length === 0 ? (
        <p className="px-5 py-6 text-sm text-[var(--color-muted)]">
          No tool calls in this range.
        </p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-xs uppercase tracking-wider text-[var(--color-subtle)]">
                <th className="px-5 py-2 font-medium">Tool</th>
                <th className="px-3 py-2 text-right font-medium">Calls</th>
                <th className="px-3 py-2 text-right font-medium">Succeeded</th>
                <th className="px-3 py-2 text-right font-medium">Failed</th>
                <th className="px-5 py-2 text-right font-medium">Denied</th>
              </tr>
            </thead>
            <tbody>
              {tools.map((tool) => (
                <tr
                  key={tool.tool_id}
                  className="border-t border-[var(--color-border)]"
                >
                  <td className="px-5 py-2.5">
                    {tool.tool_name ?? tool.tool_id.slice(0, 8)}
                  </td>
                  <td className="px-3 py-2.5 text-right tabular-nums">
                    {tool.calls}
                  </td>
                  <td className="px-3 py-2.5 text-right tabular-nums">
                    {tool.succeeded}
                  </td>
                  <td className="px-3 py-2.5 text-right tabular-nums">
                    {tool.failed}
                  </td>
                  <td className="px-5 py-2.5 text-right tabular-nums">
                    {tool.denied}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}

function TokenCostCard({ data }: { data: AnalyticsSummary }) {
  return (
    <Card>
      <h2 className="flex items-center gap-2 text-sm font-semibold">
        <Coins className="size-4" aria-hidden /> Token usage & cost
      </h2>

      {data.tokens.available ? (
        <dl className="mt-4 grid grid-cols-2 gap-4 text-sm">
          <div>
            <dt className="text-[var(--color-muted)]">Input tokens</dt>
            <dd className="text-xl font-semibold tabular-nums">
              {formatTokens(data.tokens.input)}
            </dd>
          </div>
          <div>
            <dt className="text-[var(--color-muted)]">Output tokens</dt>
            <dd className="text-xl font-semibold tabular-nums">
              {formatTokens(data.tokens.output)}
            </dd>
          </div>
        </dl>
      ) : (
        <p className="mt-3 text-sm text-[var(--color-muted)]">
          No token usage was recorded for this range. Token accounting depends
          on the provider reporting usage.
        </p>
      )}

      <div className="mt-4 border-t border-[var(--color-border)] pt-4">
        {data.cost ? (
          <div>
            <p className="text-[var(--color-muted)]">Estimated cost</p>
            <p className="text-xl font-semibold tabular-nums">
              {data.cost.amount} {data.cost.currency}
            </p>
            <p className="mt-1 text-xs text-[var(--color-subtle)]">
              Price table: {data.cost.source} · {data.cost.version}
            </p>
          </div>
        ) : (
          <p className="text-sm text-[var(--color-muted)]">
            No cost estimate is available. Cost requires both token usage and a
            price for every model used; AgentOS never invents a price.
          </p>
        )}
      </div>
    </Card>
  );
}

function ApprovalCard({ data }: { data: AnalyticsSummary }) {
  const rows = [
    { label: "Total", value: data.approvals.total },
    { label: "Pending", value: data.approvals.pending },
    { label: "Approved", value: data.approvals.approved },
    { label: "Rejected", value: data.approvals.rejected },
    { label: "Expired", value: data.approvals.expired },
    { label: "Revoked", value: data.approvals.revoked },
    { label: "Consumed", value: data.approvals.consumed },
  ];

  return (
    <Card>
      <h2 className="text-sm font-semibold">Approvals</h2>
      <dl className="mt-4 grid grid-cols-2 gap-3 text-sm sm:grid-cols-3">
        {rows.map((row) => (
          <div key={row.label}>
            <dt className="text-[var(--color-muted)]">{row.label}</dt>
            <dd className="text-lg font-semibold tabular-nums">{row.value}</dd>
          </div>
        ))}
      </dl>
    </Card>
  );
}

function EvaluationCard({
  isLoading,
  error,
  data,
}: {
  isLoading: boolean;
  error: unknown;
  data: EvaluationMetrics | undefined;
}) {
  return (
    <Card>
      <h2 className="flex items-center gap-2 text-sm font-semibold">
        <FlaskConical className="size-4" aria-hidden /> Evaluation results
      </h2>

      <div className="mt-3">
        <QueryStates isLoading={isLoading} error={error} isEmpty={false}>
          {data && data.runs === 0 ? (
            <p className="text-sm text-[var(--color-muted)]">
              No evaluation runs yet. Create a task set and run it against an
              agent to record real scores; results are never simulated.
            </p>
          ) : data ? (
            <div className="grid gap-4 sm:grid-cols-3 lg:grid-cols-6">
              <Metric label="Runs" value={data.runs} />
              <Metric label="Completed" value={data.completed_runs} />
              <Metric label="Passed" value={data.passed} />
              <Metric label="Failed" value={data.failed} />
              <Metric label="Undetermined" value={data.undetermined} />
              <Metric label="Pass rate" value={percent(data.pass_rate)} />
            </div>
          ) : null}
        </QueryStates>
      </div>

      {data && data.runs > 0 && (
        <p className="mt-3 border-t border-[var(--color-border)] pt-3 text-xs text-[var(--color-subtle)]">
          <BarChart3 className="mr-1 inline size-3" aria-hidden />
          Automated scoring only. Human reviews recorded: {data.human_reviewed} (
          {data.human_passed} passed).
        </p>
      )}
    </Card>
  );
}

function Metric({ label, value }: { label: string; value: number | string }) {
  return (
    <div>
      <p className="text-[var(--color-muted)]">{label}</p>
      <p className="text-lg font-semibold tabular-nums">{value}</p>
    </div>
  );
}
