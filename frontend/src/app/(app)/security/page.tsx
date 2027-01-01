"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { useRequireOrg } from "@/lib/session-context";
import { securityApi } from "@/lib/resources";
import type { AuditEvent } from "@/lib/types";
import { Badge, EmptyState, Field, Input, PageHeader } from "@/components/ui";
import { DataTable, Pagination, type Column } from "@/components/data-table";
import { QueryStates } from "@/components/query-states";
import { formatDateTime, truncateId } from "@/lib/utils";

function outcomeTone(outcome: string): "success" | "danger" | "warning" | "neutral" {
  if (outcome === "success") return "success";
  if (outcome === "denied" || outcome === "failure") return "danger";
  if (outcome === "pending") return "warning";
  return "neutral";
}

export default function SecurityPage() {
  const { activeOrgId, activeOrg } = useRequireOrg();
  const [eventType, setEventType] = useState("");
  const [cursorStack, setCursorStack] = useState<(string | null)[]>([null]);
  const cursor = cursorStack[cursorStack.length - 1];

  const isAdmin = activeOrg?.role === "owner" || activeOrg?.role === "admin";

  const query = useQuery({
    queryKey: ["security", activeOrgId, eventType, cursor],
    queryFn: () =>
      securityApi.events(activeOrgId, {
        event_type: eventType || undefined,
        cursor: cursor ?? undefined,
        limit: 25,
      }),
    enabled: isAdmin,
  });

  const columns: Column<AuditEvent>[] = [
    { key: "event", header: "Event", render: (e) => <span className="font-mono text-xs">{e.event_type}</span> },
    { key: "outcome", header: "Outcome", render: (e) => <Badge tone={outcomeTone(e.outcome)}>{e.outcome}</Badge> },
    { key: "target", header: "Target", render: (e) => <span className="text-[var(--color-muted)]">{e.target_type}{e.target_id ? ` · ${truncateId(e.target_id)}` : ""}</span> },
    { key: "actor", header: "Actor", render: (e) => <span className="font-mono text-xs text-[var(--color-subtle)]">{e.actor_id ? truncateId(e.actor_id) : "system"}</span> },
    { key: "created", header: "When", render: (e) => <span className="text-[var(--color-muted)]">{formatDateTime(e.created_at)}</span> },
  ];

  return (
    <>
      <PageHeader
        title="Security Center"
        description="Denials, approval decisions and privilege changes for this organization. Admin access only."
        actions={
          <div className="w-52">
            <Field label="Filter by event type" htmlFor="security-type">
              <Input
                id="security-type"
                value={eventType}
                onChange={(e) => {
                  setEventType(e.target.value);
                  setCursorStack([null]);
                }}
                placeholder="e.g. approval."
                maxLength={100}
              />
            </Field>
          </div>
        }
      />

      {!isAdmin ? (
        <EmptyState title="Restricted" description="The Security Center is available to organization owners and admins only." />
      ) : (
        <QueryStates
          isLoading={query.isLoading}
          error={query.error}
          isEmpty={query.data?.items.length === 0}
          empty={<EmptyState title="No security events" description="Denials, approval decisions and privilege changes will appear here." />}
        >
          <DataTable columns={columns} rows={query.data?.items ?? []} rowKey={(e) => e.id} />
          <Pagination
            hasNext={Boolean(query.data?.nextCursor)}
            canPrev={cursorStack.length > 1}
            onNext={() => query.data?.nextCursor && setCursorStack((s) => [...s, query.data!.nextCursor])}
            onPrev={() => setCursorStack((s) => s.slice(0, -1))}
          />
        </QueryStates>
      )}
    </>
  );
}
