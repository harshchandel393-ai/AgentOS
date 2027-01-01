"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, X } from "lucide-react";

import { useRequireOrg } from "@/lib/session-context";
import { approvalsApi } from "@/lib/resources";
import { messageFromError } from "@/lib/api-error";
import type { Approval, ApprovalStatus, MembershipRole } from "@/lib/types";
import { Alert, Button, Card, EmptyState, Field, PageHeader, Select, StatusBadge, Textarea } from "@/components/ui";
import { QueryStates } from "@/components/query-states";
import { useToast } from "@/components/toast";
import { formatDateTime } from "@/lib/utils";

const STATUSES: (ApprovalStatus | "")[] = ["pending", "approved", "rejected", "expired", ""];

// Roles whose capability matrix grants the "decide_approvals" capability.
const REVIEW_ROLES: MembershipRole[] = ["owner", "admin", "approver"];

export default function ApprovalsPage() {
  const { activeOrgId, activeOrg, user } = useRequireOrg();
  const queryClient = useQueryClient();
  const { notify } = useToast();
  const [status, setStatus] = useState<ApprovalStatus | "">("pending");
  const canReview = REVIEW_ROLES.includes(activeOrg?.role ?? "viewer");

  const query = useQuery({
    queryKey: ["approvals", activeOrgId, status],
    queryFn: () => approvalsApi.list(activeOrgId, status || undefined),
    refetchInterval: 5000,
  });

  const review = useMutation({
    mutationFn: ({ id, decision, comment }: { id: string; decision: "approve" | "reject"; comment: string }) =>
      decision === "approve" ? approvalsApi.approve(activeOrgId, id, comment || undefined) : approvalsApi.reject(activeOrgId, id, comment || undefined),
    onSuccess: (_data, variables) => {
      notify(variables.decision === "approve" ? "Approval granted." : "Approval rejected.");
      queryClient.invalidateQueries({ queryKey: ["approvals", activeOrgId] });
    },
    onError: (err) => notify(messageFromError(err), "error"),
  });

  return (
    <>
      <PageHeader
        title="Approvals"
        description="Human decisions on tool calls the policy engine flagged for review."
        actions={
          <div className="w-44">
            <Field label="Filter by status" htmlFor="approval-status">
              <Select id="approval-status" value={status} onChange={(e) => setStatus(e.target.value as ApprovalStatus | "")}>
                {STATUSES.map((s) => (<option key={s || "all"} value={s}>{s || "All statuses"}</option>))}
              </Select>
            </Field>
          </div>
        }
      />
      {!canReview && (<div className="mb-4"><Alert tone="info">Only organization owners, admins and approvers can review approvals. You can view pending items here.</Alert></div>)}
      <QueryStates isLoading={query.isLoading} error={query.error} isEmpty={query.data?.length === 0} empty={<EmptyState title="No approvals" description="Nothing is waiting for review right now." />}>
        <div className="flex flex-col gap-3">
          {query.data?.map((approval) => (
            <ApprovalRow key={approval.id} approval={approval} canReview={canReview} isOwnRequest={approval.requested_by === user.id} onReview={(decision, comment) => review.mutate({ id: approval.id, decision, comment })} pending={review.isPending && review.variables?.id === approval.id} />
          ))}
        </div>
      </QueryStates>
    </>
  );
}

function ApprovalRow({ approval, canReview, isOwnRequest, onReview, pending }: { approval: Approval; canReview: boolean; isOwnRequest: boolean; onReview: (decision: "approve" | "reject", comment: string) => void; pending: boolean }) {
  const [comment, setComment] = useState("");
  // Separation of duties: a reviewer can never decide on their own request,
  // regardless of role. The backend enforces this too; here we simply avoid
  // offering an action that would be rejected.
  const actionable = canReview && !isOwnRequest && approval.status === "pending";
  return (
    <Card className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-col gap-0.5">
          <span className="font-mono text-xs text-[var(--color-muted)]">Execution {approval.execution_id.slice(0, 8)}</span>
          <span className="text-xs text-[var(--color-subtle)]">Requested {formatDateTime(approval.created_at)} · Expires {formatDateTime(approval.expires_at)}</span>
        </div>
        <StatusBadge status={approval.status} />
      </div>
      {approval.review_comment && (<p className="text-sm text-[var(--color-muted)]">Review note: {approval.review_comment}</p>)}
      {canReview && isOwnRequest && approval.status === "pending" && (
        <div className="border-t border-[var(--color-border)] pt-3">
          <Alert tone="info">You cannot review your own request. Another owner, admin or approver must decide it.</Alert>
        </div>
      )}
      {actionable && (
        <div className="flex flex-col gap-2 border-t border-[var(--color-border)] pt-3 sm:flex-row sm:items-end">
          <div className="flex-1"><Textarea value={comment} onChange={(e) => setComment(e.target.value)} placeholder="Optional review comment…" maxLength={2000} className="min-h-10" /></div>
          <div className="flex gap-2">
            <Button variant="primary" size="sm" onClick={() => onReview("approve", comment)} loading={pending}><Check className="size-4" aria-hidden /> Approve</Button>
            <Button variant="danger" size="sm" onClick={() => onReview("reject", comment)} loading={pending}><X className="size-4" aria-hidden /> Reject</Button>
          </div>
        </div>
      )}
    </Card>
  );
}