"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { RefreshCw } from "lucide-react";

import { useRequireOrg } from "@/lib/session-context";
import { executionsApi } from "@/lib/resources";
import { messageFromError } from "@/lib/api-error";
import type { ExecutionStatus, ToolExecution } from "@/lib/types";
import { Button, EmptyState, Field, PageHeader, Select, Spinner, StatusBadge } from "@/components/ui";
import { DataTable, Pagination, type Column } from "@/components/data-table";
import { QueryStates } from "@/components/query-states";
import { useToast } from "@/components/toast";
import { formatRelative } from "@/lib/utils";

const STATUSES: (ExecutionStatus | "")[] = ["", "pending", "running", "blocked", "awaiting_approval", "succeeded", "failed"];

export default function ExecutionsPage() {
  const { activeOrgId, activeOrg } = useRequireOrg();
  const router = useRouter();
  const queryClient = useQueryClient();
  const { notify } = useToast();
  const [status, setStatus] = useState<ExecutionStatus | "">("");
  const [cursorStack, setCursorStack] = useState<(string | null)[]>([null]);
  const cursor = cursorStack[cursorStack.length - 1];

  const isAdmin = activeOrg?.role === "owner" || activeOrg?.role === "admin";

  const query = useQuery({
    queryKey: ["executions", activeOrgId, status, cursor],
    queryFn: () => executionsApi.list(activeOrgId, { status: status || undefined, cursor: cursor ?? undefined, limit: 25 }),
  });

  const recover = useMutation({
    mutationFn: () => executionsApi.recoverStale(activeOrgId, 900),
    onSuccess: (result) => {
      notify(`${result.data.recovered_count} stale execution(s) recovered.`);
      queryClient.invalidateQueries({ queryKey: ["executions", activeOrgId] });
    },
    onError: (err) => notify(messageFromError(err), "error"),
  });

  const columns: Column<ToolExecution>[] = [
    { key: "action", header: "Action", render: (e) => <span className="font-medium">{e.action}</span> },
    { key: "resource", header: "Resource", render: (e) => <span className="line-clamp-1 text-[var(--color-muted)]">{e.resource}</span> },
    { key: "decision", header: "Decision", render: (e) => <span className="text-[var(--color-muted)]">{e.permission_decision}</span> },
    { key: "status", header: "Status", render: (e) => <StatusBadge status={e.status} /> },
    { key: "created", header: "Created", render: (e) => <span className="text-[var(--color-muted)]">{formatRelative(e.created_at)}</span> },
  ];

  return (
    <>
      <PageHeader
        title="Executions"
        description="Every governed tool execution and its permission decision."
        actions={
          <div className="flex items-end gap-2">
            <div className="w-44">
              <Field label="Filter by status" htmlFor="exec-status">
                <Select
                  id="exec-status"
                  value={status}
                  onChange={(e) => {
                    setStatus(e.target.value as ExecutionStatus | "");
                    setCursorStack([null]);
                  }}
                >
                  {STATUSES.map((s) => (
                    <option key={s || "all"} value={s}>{s || "All statuses"}</option>
                  ))}
                </Select>
              </Field>
            </div>
            {isAdmin && (
              <Button variant="secondary" onClick={() => recover.mutate()} loading={recover.isPending}>
                <RefreshCw className="size-4" aria-hidden /> Recover stale
              </Button>
            )}
          </div>
        }
      />

      <QueryStates
        isLoading={query.isLoading}
        error={query.error}
        isEmpty={query.data?.items.length === 0}
        empty={<EmptyState title="No executions" description="Agents have not executed any tools yet." />}
      >
        <DataTable
          columns={columns}
          rows={query.data?.items ?? []}
          rowKey={(e) => e.id}
          onRowClick={(e) => router.push(`/executions/${e.id}`)}
        />
        <Pagination
          hasNext={Boolean(query.data?.nextCursor)}
          canPrev={cursorStack.length > 1}
          onNext={() => query.data?.nextCursor && setCursorStack((s) => [...s, query.data!.nextCursor])}
          onPrev={() => setCursorStack((s) => s.slice(0, -1))}
        />
        {query.isFetching && !query.isLoading && <div className="mt-3"><Spinner label="Refreshing…" /></div>}
      </QueryStates>

      <p className="mt-4 text-xs text-[var(--color-subtle)]">Showing up to 25 per page. Cursor pagination keeps ordering stable.</p>
    </>
  );
}
