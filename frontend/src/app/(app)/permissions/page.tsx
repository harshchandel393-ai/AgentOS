"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";

import { useRequireOrg } from "@/lib/session-context";
import { agentsApi, permissionsApi } from "@/lib/resources";
import { messageFromError } from "@/lib/api-error";
import type { PermissionEffect, PermissionGrant } from "@/lib/types";
import { Alert, Badge, Button, EmptyState, Field, Input, PageHeader, Select } from "@/components/ui";
import { DataTable, type Column } from "@/components/data-table";
import { QueryStates } from "@/components/query-states";
import { useToast } from "@/components/toast";
import { formatDateTime } from "@/lib/utils";

const EFFECTS: PermissionEffect[] = ["allow", "require_approval", "deny"];

export default function PermissionsPage() {
  const { activeOrgId, activeOrg } = useRequireOrg();
  const queryClient = useQueryClient();
  const { notify } = useToast();
  const [showForm, setShowForm] = useState(false);

  const isAdmin = activeOrg?.role === "owner" || activeOrg?.role === "admin";

  const grants = useQuery({ queryKey: ["permissions", activeOrgId], queryFn: () => permissionsApi.list(activeOrgId) });
  const agents = useQuery({ queryKey: ["agents", activeOrgId], queryFn: () => agentsApi.list(activeOrgId) });

  const revoke = useMutation({
    mutationFn: (id: string) => permissionsApi.revoke(activeOrgId, id),
    onSuccess: () => {
      notify("Grant revoked.");
      queryClient.invalidateQueries({ queryKey: ["permissions", activeOrgId] });
    },
    onError: (err) => notify(messageFromError(err), "error"),
  });

  const columns: Column<PermissionGrant>[] = [
    { key: "tool", header: "Tool", render: (g) => <span className="font-medium">{g.tool_name}</span> },
    { key: "action", header: "Action", render: (g) => <span className="text-[var(--color-muted)]">{g.action}</span> },
    { key: "resource", header: "Resource", render: (g) => <span className="font-mono text-xs text-[var(--color-muted)]">{g.resource_pattern}</span> },
    {
      key: "effect",
      header: "Effect",
      render: (g) => (
        <Badge tone={g.effect === "allow" ? "success" : g.effect === "deny" ? "danger" : "warning"}>
          {g.effect.replace(/_/g, " ")}
        </Badge>
      ),
    },
    { key: "expires", header: "Expires", render: (g) => <span className="text-[var(--color-muted)]">{g.expires_at ? formatDateTime(g.expires_at) : "Never"}</span> },
    {
      key: "actions",
      header: "",
      render: (g) =>
        isAdmin && !g.revoked_at ? (
          <Button
            variant="ghost"
            size="sm"
            onClick={(e) => {
              e.stopPropagation();
              revoke.mutate(g.id);
            }}
          >
            <Trash2 className="size-4" aria-hidden /> Revoke
          </Button>
        ) : g.revoked_at ? (
          <span className="text-xs text-[var(--color-subtle)]">revoked</span>
        ) : null,
    },
  ];

  return (
    <>
      <PageHeader
        title="Permissions"
        description="Grants bind an agent, tool, action and resource to an effect. Policies can only tighten these."
        actions={
          isAdmin && (
            <Button onClick={() => setShowForm((open) => !open)}>
              <Plus className="size-4" aria-hidden /> New grant
            </Button>
          )
        }
      />

      {showForm && (
        <CreateGrantForm
          orgId={activeOrgId}
          agents={agents.data ?? []}
          onDone={() => {
            setShowForm(false);
            queryClient.invalidateQueries({ queryKey: ["permissions", activeOrgId] });
            notify("Grant created.");
          }}
        />
      )}

      <div className="mt-6">
        <QueryStates
          isLoading={grants.isLoading}
          error={grants.error}
          isEmpty={grants.data?.length === 0}
          empty={<EmptyState title="No permission grants" description="Without a grant, every tool call is denied by default." />}
        >
          <DataTable columns={columns} rows={grants.data ?? []} rowKey={(g) => g.id} />
        </QueryStates>
      </div>
    </>
  );
}

function CreateGrantForm({
  orgId,
  agents,
  onDone,
}: {
  orgId: string;
  agents: { id: string; name: string }[];
  onDone: () => void;
}) {
  const [agentId, setAgentId] = useState(agents[0]?.id ?? "");
  const [toolName, setToolName] = useState("");
  const [action, setAction] = useState("");
  const [resource, setResource] = useState("");
  const [effect, setEffect] = useState<PermissionEffect>("allow");
  const [error, setError] = useState<string | null>(null);

  const mutation = useMutation({
    mutationFn: () =>
      permissionsApi.create(orgId, {
        agent_id: agentId,
        tool_name: toolName,
        action,
        resource_pattern: resource,
        effect,
      }),
    onSuccess: onDone,
    onError: (err) => setError(messageFromError(err)),
  });

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        setError(null);
        mutation.mutate();
      }}
      className="card flex flex-col gap-4"
    >
      <h2 className="text-sm font-semibold">New permission grant</h2>
      {error && <Alert>{error}</Alert>}
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Agent" htmlFor="grant-agent">
          <Select id="grant-agent" value={agentId} onChange={(e) => setAgentId(e.target.value)} required>
            <option value="" disabled>Select agent</option>
            {agents.map((a) => (
              <option key={a.id} value={a.id}>{a.name}</option>
            ))}
          </Select>
        </Field>
        <Field label="Effect" htmlFor="grant-effect">
          <Select id="grant-effect" value={effect} onChange={(e) => setEffect(e.target.value as PermissionEffect)}>
            {EFFECTS.map((value) => (
              <option key={value} value={value}>{value.replace(/_/g, " ")}</option>
            ))}
          </Select>
        </Field>
        <Field label="Tool name" htmlFor="grant-tool" hint="Matches the registered tool name.">
          <Input id="grant-tool" value={toolName} onChange={(e) => setToolName(e.target.value)} maxLength={150} required />
        </Field>
        <Field label="Action" htmlFor="grant-action">
          <Input id="grant-action" value={action} onChange={(e) => setAction(e.target.value)} maxLength={100} required />
        </Field>
        <Field label="Resource pattern" htmlFor="grant-resource" hint="e.g. https://api.example.com/*">
          <Input id="grant-resource" value={resource} onChange={(e) => setResource(e.target.value)} maxLength={500} required />
        </Field>
      </div>
      <div className="flex justify-end gap-2">
        <Button type="button" variant="ghost" onClick={onDone}>Cancel</Button>
        <Button type="submit" loading={mutation.isPending}>Create grant</Button>
      </div>
    </form>
  );
}