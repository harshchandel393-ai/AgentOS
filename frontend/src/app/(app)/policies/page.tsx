"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";

import { useRequireOrg } from "@/lib/session-context";
import { agentsApi, authorizeApi, policiesApi, toolsApi } from "@/lib/resources";
import { messageFromError } from "@/lib/api-error";
import type { AuthorizationResult, Policy, PolicyEffect } from "@/lib/types";
import { Alert, Badge, Button, EmptyState, Field, Input, PageHeader, Select, StatusBadge, Textarea } from "@/components/ui";
import { DataTable, type Column } from "@/components/data-table";
import { QueryStates } from "@/components/query-states";
import { useToast } from "@/components/toast";
import { truncateId } from "@/lib/utils";

export default function PoliciesPage() {
  const { activeOrgId, activeOrg } = useRequireOrg();
  const queryClient = useQueryClient();
  const { notify } = useToast();
  const [showForm, setShowForm] = useState(false);

  const isAdmin = activeOrg?.role === "owner" || activeOrg?.role === "admin";

  const query = useQuery({ queryKey: ["policies", activeOrgId], queryFn: () => policiesApi.list(activeOrgId) });

  const toggle = useMutation({
    mutationFn: ({ id, isActive }: { id: string; isActive: boolean }) =>
      policiesApi.update(activeOrgId, id, { is_active: isActive }),
    onSuccess: () => {
      notify("Policy updated.");
      queryClient.invalidateQueries({ queryKey: ["policies", activeOrgId] });
    },
    onError: (err) => notify(messageFromError(err), "error"),
  });

  const columns: Column<Policy>[] = [
    { key: "name", header: "Name", render: (p) => <span className="font-medium">{p.name}</span> },
    { key: "effect", header: "Effect", render: (p) => <Badge tone={p.effect === "deny" ? "danger" : "warning"}>{p.effect.replace(/_/g, " ")}</Badge> },
    { key: "tool", header: "Tool pattern", render: (p) => <span className="font-mono text-xs text-[var(--color-muted)]">{p.tool_pattern}</span> },
    { key: "priority", header: "Priority", render: (p) => <span className="tabular-nums text-[var(--color-muted)]">{p.priority}</span> },
    { key: "active", header: "Active", render: (p) => <StatusBadge status={p.is_active ? "active" : "disabled"} /> },
    {
      key: "actions",
      header: "",
      render: (p) =>
        isAdmin ? (
          <Button
            variant="ghost"
            size="sm"
            onClick={(e) => {
              e.stopPropagation();
              toggle.mutate({ id: p.id, isActive: !p.is_active });
            }}
          >
            {p.is_active ? "Disable" : "Enable"}
          </Button>
        ) : null,
    },
  ];

  return (
    <>
      <PageHeader
        title="Policies"
        description="Organization policies can tighten a grant to require approval or deny it. They can never loosen a decision."
        actions={
          isAdmin && (
            <Button onClick={() => setShowForm((open) => !open)}>
              <Plus className="size-4" aria-hidden /> New policy
            </Button>
          )
        }
      />

      {showForm && (
        <CreatePolicyForm
          orgId={activeOrgId}
          onDone={() => {
            setShowForm(false);
            queryClient.invalidateQueries({ queryKey: ["policies", activeOrgId] });
            notify("Policy created.");
          }}
        />
      )}

      <div className="mt-6">
        <QueryStates
          isLoading={query.isLoading}
          error={query.error}
          isEmpty={query.data?.length === 0}
          empty={<EmptyState title="No policies" description="Add a policy to further restrict tool usage in this organization." />}
        >
          <DataTable columns={columns} rows={query.data ?? []} rowKey={(p) => p.id} />
        </QueryStates>
      </div>

      {isAdmin && (
        <div className="mt-6">
          <DryRunPanel orgId={activeOrgId} />
        </div>
      )}
    </>
  );
}

function CreatePolicyForm({ orgId, onDone }: { orgId: string; onDone: () => void }) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [effect, setEffect] = useState<PolicyEffect>("require_approval");
  const [toolPattern, setToolPattern] = useState("*");
  const [resourcePattern, setResourcePattern] = useState("*");
  const [priority, setPriority] = useState(100);
  const [error, setError] = useState<string | null>(null);

  const mutation = useMutation({
    mutationFn: () =>
      policiesApi.create(orgId, {
        name,
        description: description || null,
        effect,
        tool_pattern: toolPattern,
        resource_pattern: resourcePattern,
        priority,
        conditions: [],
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
      <h2 className="text-sm font-semibold">New policy</h2>
      {error && <Alert>{error}</Alert>}
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Name" htmlFor="policy-name">
          <Input id="policy-name" value={name} onChange={(e) => setName(e.target.value)} minLength={2} maxLength={150} required />
        </Field>
        <Field label="Effect" htmlFor="policy-effect">
          <Select id="policy-effect" value={effect} onChange={(e) => setEffect(e.target.value as PolicyEffect)}>
            <option value="require_approval">require approval</option>
            <option value="deny">deny</option>
          </Select>
        </Field>
        <Field label="Tool pattern" htmlFor="policy-tool" hint="Glob pattern, e.g. http*">
          <Input id="policy-tool" value={toolPattern} onChange={(e) => setToolPattern(e.target.value)} maxLength={150} required />
        </Field>
        <Field label="Resource pattern" htmlFor="policy-resource">
          <Input id="policy-resource" value={resourcePattern} onChange={(e) => setResourcePattern(e.target.value)} maxLength={500} required />
        </Field>
        <Field label="Priority" htmlFor="policy-priority" hint="Lower numbers take precedence.">
          <Input id="policy-priority" type="number" min={0} value={priority} onChange={(e) => setPriority(Number(e.target.value))} />
        </Field>
      </div>
      <Field label="Description" htmlFor="policy-description">
        <Textarea id="policy-description" value={description} onChange={(e) => setDescription(e.target.value)} maxLength={2000} />
      </Field>
      <div className="flex justify-end gap-2">
        <Button type="button" variant="ghost" onClick={onDone}>Cancel</Button>
        <Button type="submit" loading={mutation.isPending}>Create policy</Button>
      </div>
    </form>
  );
}

function decisionTone(decision: string): "success" | "danger" | "warning" {
  if (decision === "allow") return "success";
  if (decision === "deny") return "danger";
  return "warning";
}

function DryRunPanel({ orgId }: { orgId: string }) {
  const [agentId, setAgentId] = useState("");
  const [toolId, setToolId] = useState("");
  const [action, setAction] = useState("search");
  const [resource, setResource] = useState("*");
  const [result, setResult] = useState<AuthorizationResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const agents = useQuery({ queryKey: ["agents", orgId], queryFn: () => agentsApi.list(orgId) });
  const tools = useQuery({ queryKey: ["tools", orgId], queryFn: () => toolsApi.list(orgId) });

  const mutation = useMutation({
    mutationFn: () =>
      authorizeApi
        .evaluate(orgId, {
          agent_id: agentId,
          tool_id: toolId,
          action,
          resource,
          arguments: {},
        })
        .then((r) => r.data),
    onSuccess: (data) => {
      setResult(data);
      setError(null);
    },
    onError: (err) => {
      setError(messageFromError(err));
      setResult(null);
    },
  });

  const ready = Boolean(agentId && toolId && action && resource);

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        mutation.mutate();
      }}
      className="card flex flex-col gap-4"
    >
      <div>
        <h2 className="text-sm font-semibold">Authorization simulator</h2>
        <p className="mt-1 text-xs text-[var(--color-subtle)]">
          Evaluate a hypothetical request against the current grants and policies. Nothing is executed or recorded.
        </p>
      </div>

      {error && <Alert>{error}</Alert>}

      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Agent" htmlFor="dryrun-agent">
          <Select id="dryrun-agent" value={agentId} onChange={(e) => setAgentId(e.target.value)} required>
            <option value="">Select an agent…</option>
            {(agents.data ?? []).map((a) => (
              <option key={a.id} value={a.id}>{a.name}</option>
            ))}
          </Select>
        </Field>
        <Field label="Tool" htmlFor="dryrun-tool">
          <Select id="dryrun-tool" value={toolId} onChange={(e) => setToolId(e.target.value)} required>
            <option value="">Select a tool…</option>
            {(tools.data ?? []).map((t) => (
              <option key={t.id} value={t.id}>{t.name}</option>
            ))}
          </Select>
        </Field>
        <Field label="Action" htmlFor="dryrun-action">
          <Input id="dryrun-action" value={action} onChange={(e) => setAction(e.target.value)} maxLength={100} required />
        </Field>
        <Field label="Resource" htmlFor="dryrun-resource">
          <Input id="dryrun-resource" value={resource} onChange={(e) => setResource(e.target.value)} maxLength={500} required />
        </Field>
      </div>

      <div className="flex items-center justify-end gap-2">
        <Button type="submit" loading={mutation.isPending} disabled={!ready}>Simulate</Button>
      </div>

      {result && (
        <div className="flex flex-wrap items-center gap-3 rounded-[var(--radius-control)] border border-[var(--color-border)] p-3 text-sm">
          <Badge tone={decisionTone(result.decision)}>{result.decision.replace(/_/g, " ")}</Badge>
          <span className="text-[var(--color-muted)]">{result.reason}</span>
          {result.rule_id && (
            <span className="font-mono text-xs text-[var(--color-subtle)]">rule {truncateId(result.rule_id)}</span>
          )}
          <span className="text-xs text-[var(--color-subtle)]">dry run — no execution created</span>
        </div>
      )}
    </form>
  );
}