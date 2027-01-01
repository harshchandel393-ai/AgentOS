"use client";

import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams, useRouter } from "next/navigation";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";

import { useRequireOrg } from "@/lib/session-context";
import { agentsApi } from "@/lib/resources";
import { messageFromError } from "@/lib/api-error";
import type { AgentStatus } from "@/lib/types";
import { Alert, Button, Card, Field, Input, PageHeader, Select, StatusBadge, Textarea } from "@/components/ui";
import { QueryStates } from "@/components/query-states";
import { useToast } from "@/components/toast";

export default function AgentDetailPage() {
  const { agentId } = useParams<{ agentId: string }>();
  const { activeOrgId } = useRequireOrg();
  const router = useRouter();
  const queryClient = useQueryClient();
  const { notify } = useToast();

  const query = useQuery({
    queryKey: ["agent", activeOrgId, agentId],
    queryFn: () => agentsApi.get(activeOrgId, agentId),
  });

  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [status, setStatus] = useState<AgentStatus>("active");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (query.data) {
      setName(query.data.name);
      setDescription(query.data.description ?? "");
      setStatus(query.data.status as AgentStatus);
    }
  }, [query.data]);

  const mutation = useMutation({
    mutationFn: () =>
      agentsApi.update(activeOrgId, agentId, {
        name,
        description: description || null,
        status,
      }),
    onSuccess: () => {
      notify("Agent updated.");
      queryClient.invalidateQueries({ queryKey: ["agent", activeOrgId, agentId] });
      queryClient.invalidateQueries({ queryKey: ["agents", activeOrgId] });
    },
    onError: (err) => setError(messageFromError(err)),
  });

  return (
    <>
      <Link href="/agents" className="mb-4 inline-flex items-center gap-1.5 text-sm text-[var(--color-muted)] hover:text-[var(--color-foreground)]">
        <ArrowLeft className="size-4" aria-hidden /> Agents
      </Link>

      <QueryStates isLoading={query.isLoading} error={query.error}>
        {query.data && (
          <>
            <PageHeader
              title={query.data.name}
              description={`${query.data.agent_type} agent`}
              actions={<StatusBadge status={query.data.status} />}
            />

            <form
              onSubmit={(event) => {
                event.preventDefault();
                setError(null);
                mutation.mutate();
              }}
              className="grid gap-4 lg:grid-cols-3"
            >
              <Card className="flex flex-col gap-4 lg:col-span-2">
                <h2 className="text-sm font-semibold">Configuration</h2>
                {error && <Alert>{error}</Alert>}
                <Field label="Name" htmlFor="edit-name">
                  <Input id="edit-name" value={name} onChange={(e) => setName(e.target.value)} minLength={2} maxLength={150} required />
                </Field>
                <Field label="Description" htmlFor="edit-description">
                  <Textarea id="edit-description" value={description} onChange={(e) => setDescription(e.target.value)} maxLength={2000} />
                </Field>
                <Field label="Status" htmlFor="edit-status" hint="Disabled agents cannot start new conversations.">
                  <Select id="edit-status" value={status} onChange={(e) => setStatus(e.target.value as AgentStatus)}>
                    <option value="active">active</option>
                    <option value="disabled">disabled</option>
                  </Select>
                </Field>
                <div className="flex justify-end">
                  <Button type="submit" loading={mutation.isPending}>
                    Save changes
                  </Button>
                </div>
              </Card>

              <Card className="flex flex-col gap-3 text-sm">
                <h2 className="text-sm font-semibold">Metadata</h2>
                <Detail label="Agent ID" value={query.data.id} mono />
                <Detail label="Type" value={query.data.agent_type} />
                <Detail label="Created by" value={query.data.created_by} mono />
                <Button variant="secondary" onClick={() => router.push(`/chat?agent=${query.data.id}`)} className="mt-2">
                  Start a conversation
                </Button>
              </Card>
            </form>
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
      <span className={mono ? "break-all font-mono text-xs" : "text-sm"}>{value}</span>
    </div>
  );
}
