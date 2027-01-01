"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useRouter } from "next/navigation";

import { useRequireOrg } from "@/lib/session-context";
import { tasksApi } from "@/lib/resources";
import type { Task, TaskStatus } from "@/lib/types";
import { EmptyState, Field, PageHeader, Select, StatusBadge } from "@/components/ui";
import { DataTable, type Column } from "@/components/data-table";
import { QueryStates } from "@/components/query-states";
import { formatRelative } from "@/lib/utils";

const STATUSES: (TaskStatus | "")[] = ["", "pending", "running", "awaiting_approval", "succeeded", "failed", "cancelled"];

export default function TasksPage() {
  const { activeOrgId } = useRequireOrg();
  const router = useRouter();
  const [status, setStatus] = useState<TaskStatus | "">("");

  const query = useQuery({
    queryKey: ["tasks", activeOrgId, status],
    queryFn: () => tasksApi.list(activeOrgId, { status: status || undefined, limit: 100 }),
    refetchInterval: 4000,
  });

  const columns: Column<Task>[] = [
    { key: "id", header: "Task", render: (t) => <span className="font-mono text-xs">{t.id.slice(0, 8)}</span> },
    { key: "status", header: "Status", render: (t) => <StatusBadge status={t.status} /> },
    { key: "iter", header: "Iterations", render: (t) => <span className="tabular-nums text-[var(--color-muted)]">{t.iteration_count}</span> },
    { key: "tools", header: "Tool calls", render: (t) => <span className="tabular-nums text-[var(--color-muted)]">{t.tool_call_count}</span> },
    { key: "created", header: "Created", render: (t) => <span className="text-[var(--color-muted)]">{formatRelative(t.created_at)}</span> },
  ];

  return (
    <>
      <PageHeader
        title="Tasks"
        description="Instructions submitted to agents, with live status updates."
        actions={
          <div className="w-44">
            <Field label="Filter by status" htmlFor="task-status">
              <Select id="task-status" value={status} onChange={(e) => setStatus(e.target.value as TaskStatus | "")}>
                {STATUSES.map((s) => (
                  <option key={s || "all"} value={s}>
                    {s || "All statuses"}
                  </option>
                ))}
              </Select>
            </Field>
          </div>
        }
      />

      <QueryStates
        isLoading={query.isLoading}
        error={query.error}
        isEmpty={query.data?.items.length === 0}
        empty={<EmptyState title="No tasks" description="Submit a task from the AI Chat page to see it here." />}
      >
        <DataTable
          columns={columns}
          rows={query.data?.items ?? []}
          rowKey={(t) => t.id}
          onRowClick={(t) => router.push(`/tasks/${t.id}`)}
        />
      </QueryStates>
    </>
  );
}
