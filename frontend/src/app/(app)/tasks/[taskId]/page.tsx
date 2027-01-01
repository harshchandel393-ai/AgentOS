"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";

import { useRequireOrg } from "@/lib/session-context";
import { tasksApi } from "@/lib/resources";
import { ApiError, messageFromError } from "@/lib/api-error";
import type { TaskStatus } from "@/lib/types";
import { Alert, Badge, Button, Card, PageHeader, StatusBadge } from "@/components/ui";
import { QueryStates } from "@/components/query-states";
import { useToast } from "@/components/toast";
import { formatDateTime } from "@/lib/utils";

const ACTIVE: TaskStatus[] = ["pending", "running", "awaiting_approval"];

export default function TaskDetailPage() {
  const { taskId } = useParams<{ taskId: string }>();
  const { activeOrgId } = useRequireOrg();
  const queryClient = useQueryClient();
  const { notify } = useToast();

  const query = useQuery({
    queryKey: ["task", activeOrgId, taskId],
    queryFn: () => tasksApi.get(activeOrgId, taskId),
    refetchInterval: (q) => {
      const data = q.state.data as { status: TaskStatus } | undefined;
      return data && ACTIVE.includes(data.status) ? 2000 : false;
    },
  });

  const invalidate = () => queryClient.invalidateQueries({ queryKey: ["task", activeOrgId, taskId] });

  const cancel = useMutation({
    mutationFn: () => tasksApi.cancel(activeOrgId, taskId),
    onSuccess: () => {
      notify("Task cancelled.");
      invalidate();
    },
    onError: (err) => notify(messageFromError(err), "error"),
  });

  const resume = useMutation({
    mutationFn: () => tasksApi.resume(activeOrgId, taskId),
    onSuccess: () => {
      notify("Task resumed.");
      invalidate();
    },
    onError: (err) => {
      if (err instanceof ApiError && err.status === 409) {
        notify("The approval is still pending.", "error");
      } else notify(messageFromError(err), "error");
    },
  });

  const task = query.data;

  return (
    <>
      <Link href="/tasks" className="mb-4 inline-flex items-center gap-1.5 text-sm text-[var(--color-muted)] hover:text-[var(--color-foreground)]">
        <ArrowLeft className="size-4" aria-hidden /> Tasks
      </Link>

      <QueryStates isLoading={query.isLoading} error={query.error}>
        {task && (
          <>
            <PageHeader
              title={`Task ${task.id.slice(0, 8)}`}
              description={`Conversation ${task.conversation_id.slice(0, 8)}`}
              actions={
                <div className="flex items-center gap-2">
                  <StatusBadge status={task.status} />
                  {task.status === "awaiting_approval" && (
                    <Button size="sm" variant="secondary" onClick={() => resume.mutate()} loading={resume.isPending}>
                      Check &amp; resume
                    </Button>
                  )}
                  {ACTIVE.includes(task.status) && (
                    <Button size="sm" variant="danger" onClick={() => cancel.mutate()} loading={cancel.isPending}>
                      Cancel
                    </Button>
                  )}
                </div>
              }
            />

            <div className="grid gap-4 lg:grid-cols-3">
              <Card className="flex flex-col gap-4 lg:col-span-2">
                <h2 className="text-sm font-semibold">Result</h2>
                {task.status === "succeeded" && task.final_response && (
                  <p className="whitespace-pre-wrap text-sm">{task.final_response}</p>
                )}
                {task.status === "failed" && (
                  <Alert>
                    <p className="font-medium">{task.error_code ?? "task_failed"}</p>
                    {task.error_message && <p className="mt-1">{task.error_message}</p>}
                  </Alert>
                )}
                {ACTIVE.includes(task.status) && (
                  <p className="text-sm text-[var(--color-muted)]">The task is still in progress. This page updates automatically.</p>
                )}

                <h2 className="mt-2 text-sm font-semibold">Tool calls</h2>
                {task.tool_calls.length === 0 ? (
                  <p className="text-sm text-[var(--color-muted)]">No tool calls were made.</p>
                ) : (
                  <ul className="flex flex-col gap-2">
                    {task.tool_calls.map((call) => (
                      <li key={call.id} className="flex items-center justify-between gap-3 rounded-[var(--radius-control)] border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3 py-2 text-sm">
                        <span className="flex items-center gap-2">
                          <Badge tone="neutral">#{call.sequence}</Badge>
                          <span className="font-medium">{call.tool_name}</span>
                        </span>
                        <StatusBadge status={call.status} />
                      </li>
                    ))}
                  </ul>
                )}
              </Card>

              <Card className="flex flex-col gap-3 text-sm">
                <h2 className="text-sm font-semibold">Details</h2>
                <Detail label="Status" value={task.status} />
                <Detail label="Iterations" value={String(task.iteration_count)} />
                <Detail label="Tool calls" value={String(task.tool_call_count)} />
                <Detail label="Created" value={formatDateTime(task.created_at)} />
                <Detail label="Started" value={formatDateTime(task.started_at)} />
                <Detail label="Completed" value={formatDateTime(task.completed_at)} />
              </Card>
            </div>
          </>
        )}
      </QueryStates>
    </>
  );
}

function Detail({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-center justify-between gap-3">
      <span className="text-xs uppercase tracking-wider text-[var(--color-subtle)]">{label}</span>
      <span className="text-right">{value}</span>
    </div>
  );
}