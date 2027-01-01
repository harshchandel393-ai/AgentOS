"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { Plus } from "lucide-react";

import { useRequireOrg } from "@/lib/session-context";
import { agentsApi } from "@/lib/resources";
import { messageFromError } from "@/lib/api-error";
import type { Agent, AgentType } from "@/lib/types";
import {
  Alert,
  Button,
  EmptyState,
  Field,
  Input,
  PageHeader,
  Select,
  StatusBadge,
  Textarea,
} from "@/components/ui";
import { DataTable, type Column } from "@/components/data-table";
import { QueryStates } from "@/components/query-states";
import { useToast } from "@/components/toast";

const AGENT_TYPES: AgentType[] = ["research", "finance", "email", "custom"];

export default function AgentsPage() {
  const { activeOrgId } = useRequireOrg();
  const router = useRouter();
  const queryClient = useQueryClient();
  const { notify } = useToast();
  const [showForm, setShowForm] = useState(false);

  const query = useQuery({ queryKey: ["agents", activeOrgId], queryFn: () => agentsApi.list(activeOrgId) });

  const columns: Column<Agent>[] = [
    { key: "name", header: "Name", render: (a) => <span className="font-medium">{a.name}</span> },
    { key: "type", header: "Type", render: (a) => <span className="text-[var(--color-muted)]">{a.agent_type}</span> },
    { key: "status", header: "Status", render: (a) => <StatusBadge status={a.status} /> },
    {
      key: "description",
      header: "Description",
      render: (a) => <span className="line-clamp-1 text-[var(--color-muted)]">{a.description ?? "—"}</span>,
    },
  ];

  return (
    <>
      <PageHeader
        title="Agents"
        description="Register and configure the agents that operate in this organization."
        actions={
          <Button onClick={() => setShowForm((open) => !open)}>
            <Plus className="size-4" aria-hidden /> New agent
          </Button>
        }
      />

      {showForm && (
        <CreateAgentForm
          orgId={activeOrgId}
          onDone={() => {
            setShowForm(false);
            queryClient.invalidateQueries({ queryKey: ["agents", activeOrgId] });
            notify("Agent created.");
          }}
        />
      )}

      <div className="mt-6">
        <QueryStates
          isLoading={query.isLoading}
          error={query.error}
          isEmpty={query.data?.length === 0}
          empty={
            <EmptyState
              title="No agents yet"
              description="Create your first agent to start building governed workflows."
              action={<Button onClick={() => setShowForm(true)}>Create your first agent</Button>}
            />
          }
        >
          <DataTable
            columns={columns}
            rows={query.data ?? []}
            rowKey={(a) => a.id}
            onRowClick={(a) => router.push(`/agents/${a.id}`)}
          />
        </QueryStates>
      </div>
    </>
  );
}

function CreateAgentForm({ orgId, onDone }: { orgId: string; onDone: () => void }) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [agentType, setAgentType] = useState<AgentType>("research");
  const [error, setError] = useState<string | null>(null);

  const mutation = useMutation({
    mutationFn: () =>
      agentsApi.create(orgId, {
        name,
        description: description || null,
        agent_type: agentType,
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
      <h2 className="text-sm font-semibold">New agent</h2>
      {error && <Alert>{error}</Alert>}
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Name" htmlFor="agent-name">
          <Input id="agent-name" value={name} onChange={(e) => setName(e.target.value)} minLength={2} maxLength={150} required />
        </Field>
        <Field label="Type" htmlFor="agent-type">
          <Select id="agent-type" value={agentType} onChange={(e) => setAgentType(e.target.value as AgentType)}>
            {AGENT_TYPES.map((type) => (
              <option key={type} value={type}>
                {type}
              </option>
            ))}
          </Select>
        </Field>
      </div>
      <Field label="Description" htmlFor="agent-description">
        <Textarea id="agent-description" value={description} onChange={(e) => setDescription(e.target.value)} maxLength={2000} />
      </Field>
      <div className="flex justify-end gap-2">
        <Button type="button" variant="ghost" onClick={onDone}>
          Cancel
        </Button>
        <Button type="submit" loading={mutation.isPending}>
          Create agent
        </Button>
      </div>
    </form>
  );
}
