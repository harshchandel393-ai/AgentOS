"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { ArrowRight, Bot, Inbox, ListChecks, Wrench } from "lucide-react";

import { useRequireOrg } from "@/lib/session-context";
import {
  agentsApi,
  approvalsApi,
  executionsApi,
  tasksApi,
  toolsApi,
} from "@/lib/resources";
import { Card, PageHeader, StatusBadge } from "@/components/ui";
import { QueryStates } from "@/components/query-states";
import { formatRelative, truncateId } from "@/lib/utils";

export default function DashboardPage() {
  const { activeOrgId, activeOrg } = useRequireOrg();

  const agents = useQuery({ queryKey: ["agents", activeOrgId], queryFn: () => agentsApi.list(activeOrgId) });
  const tools = useQuery({ queryKey: ["tools", activeOrgId], queryFn: () => toolsApi.list(activeOrgId) });
  const executions = useQuery({
    queryKey: ["executions", activeOrgId, { limit: 5 }],
    queryFn: () => executionsApi.list(activeOrgId, { limit: 5 }),
  });
  const approvals = useQuery({
    queryKey: ["approvals", activeOrgId, "pending"],
    queryFn: () => approvalsApi.list(activeOrgId, "pending"),
  });
  const tasks = useQuery({
    queryKey: ["tasks", activeOrgId, { limit: 5 }],
    queryFn: () => tasksApi.list(activeOrgId, { limit: 5 }),
  });

  const stats = [
    {
      label: "Agents",
      value: agents.data?.length,
      icon: <Bot className="size-4" aria-hidden />,
      href: "/agents",
      loading: agents.isLoading,
      error: agents.isError,
    },
    {
      label: "Tools",
      value: tools.data?.length,
      icon: <Wrench className="size-4" aria-hidden />,
      href: "/tools",
      loading: tools.isLoading,
      error: tools.isError,
    },
    {
      label: "Recent executions",
      value: executions.data?.items.length,
      icon: <ListChecks className="size-4" aria-hidden />,
      href: "/executions",
      loading: executions.isLoading,
      error: executions.isError,
    },
    {
      label: "Pending approvals",
      value: approvals.data?.length,
      icon: <Inbox className="size-4" aria-hidden />,
      href: "/approvals",
      loading: approvals.isLoading,
      error: approvals.isError,
    },
  ];

  return (
    <>
      <PageHeader
        title="Dashboard"
        description={`Overview of ${activeOrg?.name ?? "your organization"}.`}
      />

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {stats.map((stat) => (
          <Link key={stat.label} href={stat.href} className="card flex flex-col gap-3 transition-colors hover:border-[var(--color-border-strong)]">
            <div className="flex items-center justify-between">
              <span className="text-sm text-[var(--color-muted)]">{stat.label}</span>
              <span className="text-[var(--color-subtle)]">{stat.icon}</span>
            </div>
            <span className="text-2xl font-semibold tabular-nums">
              {stat.loading ? "…" : stat.error ? "—" : (stat.value ?? 0)}
            </span>
          </Link>
        ))}
      </div>

      <div className="mt-6 grid gap-4 lg:grid-cols-2">
        <Card className="p-0">
          <div className="flex items-center justify-between border-b border-[var(--color-border)] px-5 py-3.5">
            <h2 className="text-sm font-semibold">Recent executions</h2>
            <Link href="/executions" className="flex items-center gap-1 text-xs text-[var(--color-primary)] hover:underline">
              View all <ArrowRight className="size-3" aria-hidden />
            </Link>
          </div>
          <div className="p-5">
            <QueryStates
              isLoading={executions.isLoading}
              error={executions.error}
              isEmpty={executions.data?.items.length === 0}
              empty={<p className="text-sm text-[var(--color-muted)]">No executions yet.</p>}
            >
              <ul className="flex flex-col gap-3">
                {executions.data?.items.map((execution) => (
                  <li key={execution.id} className="flex items-center justify-between gap-3 text-sm">
                    <div className="min-w-0">
                      <p className="truncate font-medium">{execution.action}</p>
                      <p className="truncate text-xs text-[var(--color-subtle)]">{execution.resource}</p>
                    </div>
                    <div className="flex shrink-0 items-center gap-3">
                      <span className="text-xs text-[var(--color-subtle)]">{formatRelative(execution.created_at)}</span>
                      <StatusBadge status={execution.status} />
                    </div>
                  </li>
                ))}
              </ul>
            </QueryStates>
          </div>
        </Card>

        <Card className="p-0">
          <div className="flex items-center justify-between border-b border-[var(--color-border)] px-5 py-3.5">
            <h2 className="text-sm font-semibold">Recent tasks</h2>
            <Link href="/tasks" className="flex items-center gap-1 text-xs text-[var(--color-primary)] hover:underline">
              View all <ArrowRight className="size-3" aria-hidden />
            </Link>
          </div>
          <div className="p-5">
            <QueryStates
              isLoading={tasks.isLoading}
              error={tasks.error}
              isEmpty={tasks.data?.items.length === 0}
              empty={<p className="text-sm text-[var(--color-muted)]">No tasks submitted yet.</p>}
            >
              <ul className="flex flex-col gap-3">
                {tasks.data?.items.map((task) => (
                  <li key={task.id} className="flex items-center justify-between gap-3 text-sm">
                    <div className="min-w-0">
                      <p className="truncate font-mono text-xs">{truncateId(task.id)}</p>
                      <p className="text-xs text-[var(--color-subtle)]">
                        {task.iteration_count} iter · {task.tool_call_count} tool calls
                      </p>
                    </div>
                    <div className="flex shrink-0 items-center gap-3">
                      <span className="text-xs text-[var(--color-subtle)]">{formatRelative(task.created_at)}</span>
                      <StatusBadge status={task.status} />
                    </div>
                  </li>
                ))}
              </ul>
            </QueryStates>
          </div>
        </Card>
      </div>
    </>
  );
}
