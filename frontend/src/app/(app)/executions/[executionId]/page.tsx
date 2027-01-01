"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";

import { useRequireOrg } from "@/lib/session-context";
import { executionsApi } from "@/lib/resources";
import { ApiError, messageFromError } from "@/lib/api-error";
import { Alert, Button, Card, PageHeader, StatusBadge } from "@/components/ui";
import { QueryStates } from "@/components/query-states";
import { useToast } from "@/components/toast";
import { formatDateTime } from "@/lib/utils";

export default function ExecutionDetailPage() {
  const { executionId } = useParams<{ executionId: string }>();
  const { activeOrgId } = useRequireOrg();
  const queryClient = useQueryClient();
  const { notify } = useToast();

  const query = useQuery({
    queryKey: ["execution", activeOrgId, executionId],
    queryFn: () => executionsApi.get(activeOrgId, executionId),
  });

  const cont = useMutation({
    mutationFn: () => executionsApi.continue(activeOrgId, executionId, { arguments: {} }),
    onSuccess: () => {
      notify("Execution continued.");
      queryClient.invalidateQueries({ queryKey: ["execution", activeOrgId, executionId] });
    },
    onError: (err) => {
      if (err instanceof ApiError && err.status === 403) {
        notify("The approval is missing, rejected or expired.", "error");
      } else notify(messageFromError(err), "error");
    },
  });

  const execution = query.data;

  return (
    <>
      <Link href="/executions" className="mb-4 inline-flex items-center gap-1.5 text-sm text-[var(--color-muted)] hover:text-[var(--color-foreground)]">
        <ArrowLeft className="size-4" aria-hidden /> Executions
      </Link>

      <QueryStates isLoading={query.isLoading} error={query.error}>
        {execution && (
          <>
            <PageHeader
              title={execution.action}
              description={execution.resource}
              actions={
                <div className="flex items-center gap-2">
                  <StatusBadge status={execution.status} />
                  {execution.status === "awaiting_approval" && (
                    <Button size="sm" variant="secondary" onClick={() => cont.mutate()} loading={cont.isPending}>
                      Continue
                    </Button>
                  )}
                </div>
              }
            />

            <div className="grid gap-4 lg:grid-cols-3">
              <Card className="flex flex-col gap-3 text-sm lg:col-span-2">
                <h2 className="text-sm font-semibold">Authorization</h2>
                <Detail label="Permission decision" value={execution.permission_decision} />
                <Detail label="Reason" value={execution.permission_reason} />
                {execution.error_code && (
                  <Alert>
                    <p className="font-medium">{execution.error_code}</p>
                    {execution.error_message && <p className="mt-1">{execution.error_message}</p>}
                  </Alert>
                )}
              </Card>

              <Card className="flex flex-col gap-3 text-sm">
                <h2 className="text-sm font-semibold">Timeline</h2>
                <Detail label="Execution ID" value={execution.id} mono />
                <Detail label="Agent" value={execution.agent_id} mono />
                <Detail label="Tool" value={execution.tool_id} mono />
                <Detail label="Created" value={formatDateTime(execution.created_at)} />
                <Detail label="Started" value={formatDateTime(execution.started_at)} />
                <Detail label="Completed" value={formatDateTime(execution.completed_at)} />
              </Card>
            </div>
          </>
        )}
      </QueryStates>
    </>
  );
}

function Detail({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="flex flex-col gap-0.5">
      <span className="text-xs uppercase tracking-wider text-[var(--color-subtle)]">{label}</span>
      <span className={mono ? "break-all font-mono text-xs" : "break-words"}>{value}</span>
    </div>
  );
}