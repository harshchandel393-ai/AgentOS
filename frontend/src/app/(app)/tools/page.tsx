"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { Plus } from "lucide-react";

import { useRequireOrg } from "@/lib/session-context";
import { toolsApi } from "@/lib/resources";
import { messageFromError } from "@/lib/api-error";
import type { Tool, ToolRisk, ToolType } from "@/lib/types";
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

// The registered adapter implementations the backend accepts as ``adapter_key``.
const ADAPTER_KEYS: ToolType[] = [
  "web_search",
  "database",
  "email",
  "http",
  "calculator",
  "datetime",
  "text",
  "custom",
];

// Every registered adapter currently exposes a single operation.
const ACTIONS: string[] = ["execute"];

const RISK_LEVELS: ToolRisk[] = ["low", "medium", "high", "critical"];

export default function ToolsPage() {
  const { activeOrgId } = useRequireOrg();
  const router = useRouter();
  const queryClient = useQueryClient();
  const { notify } = useToast();
  const [showForm, setShowForm] = useState(false);

  const query = useQuery({ queryKey: ["tools", activeOrgId], queryFn: () => toolsApi.list(activeOrgId) });

  const columns: Column<Tool>[] = [
    { key: "name", header: "Name", render: (t) => <span className="font-medium">{t.name}</span> },
    { key: "adapter", header: "Adapter", render: (t) => <span className="text-[var(--color-muted)]">{t.adapter_key}</span> },
    { key: "action", header: "Action", render: (t) => <span className="font-mono text-xs text-[var(--color-subtle)]">{t.action}</span> },
    { key: "risk", header: "Risk", render: (t) => <StatusBadge status={t.risk} /> },
    { key: "status", header: "Status", render: (t) => <StatusBadge status={t.enabled ? "active" : "disabled"} /> },
  ];

  return (
    <>
      <PageHeader
        title="Tools"
        description="The trusted handlers agents may call, subject to permissions and policy."
        actions={
          <Button onClick={() => setShowForm((open) => !open)}>
            <Plus className="size-4" aria-hidden /> New tool
          </Button>
        }
      />

      {showForm && (
        <CreateToolForm
          orgId={activeOrgId}
          onDone={() => {
            setShowForm(false);
            queryClient.invalidateQueries({ queryKey: ["tools", activeOrgId] });
            notify("Tool registered.");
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
              title="No tools yet"
              description="Register a tool so agents can call it through the governed gateway."
              action={<Button onClick={() => setShowForm(true)}>Register your first tool</Button>}
            />
          }
        >
          <DataTable
            columns={columns}
            rows={query.data ?? []}
            rowKey={(t) => t.id}
            onRowClick={(t) => router.push(`/tools/${t.id}`)}
          />
        </QueryStates>
      </div>
    </>
  );
}

function parseJsonObject(source: string, label: string): Record<string, unknown> {
  let parsed: unknown;
  try {
    parsed = JSON.parse(source || "{}");
  } catch {
    throw new Error(`${label} must be valid JSON.`);
  }
  if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new Error(`${label} must be a JSON object.`);
  }
  return parsed as Record<string, unknown>;
}

function CreateToolForm({ orgId, onDone }: { orgId: string; onDone: () => void }) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [adapterKey, setAdapterKey] = useState<ToolType>("http");
  const [action, setAction] = useState(ACTIONS[0]);
  const [risk, setRisk] = useState<ToolRisk>("medium");
  const [enabled, setEnabled] = useState<"active" | "disabled">("active");
  const [inputSchema, setInputSchema] = useState("{}");
  const [config, setConfig] = useState("{}");
  const [error, setError] = useState<string | null>(null);

  const mutation = useMutation({
    mutationFn: () => {
      const parsedSchema = parseJsonObject(inputSchema, "Input schema");
      const parsedConfig = parseJsonObject(config, "Configuration");
      return toolsApi.create(orgId, {
        name,
        description: description || null,
        adapter_key: adapterKey,
        action,
        risk,
        input_schema: parsedSchema,
        enabled: enabled === "active",
        configuration: parsedConfig,
      });
    },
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
      <h2 className="text-sm font-semibold">Register tool</h2>
      <p className="text-xs text-[var(--color-subtle)]">
        Do not store secrets here. Configuration is non-secret and is never returned to agents.
      </p>
      {error && <Alert>{error}</Alert>}
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Name" htmlFor="tool-name">
          <Input id="tool-name" value={name} onChange={(e) => setName(e.target.value)} minLength={2} maxLength={150} required />
        </Field>
        <Field label="Adapter" htmlFor="tool-adapter" hint="A registered adapter implementation.">
          <Select id="tool-adapter" value={adapterKey} onChange={(e) => setAdapterKey(e.target.value as ToolType)}>
            {ADAPTER_KEYS.map((key) => (
              <option key={key} value={key}>
                {key}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Action" htmlFor="tool-action" hint="The operation this adapter exposes.">
          <Select id="tool-action" value={action} onChange={(e) => setAction(e.target.value)}>
            {ACTIONS.map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Risk" htmlFor="tool-risk" hint="High and critical risk tools require human approval.">
          <Select id="tool-risk" value={risk} onChange={(e) => setRisk(e.target.value as ToolRisk)}>
            {RISK_LEVELS.map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Enabled" htmlFor="tool-enabled">
          <Select id="tool-enabled" value={enabled} onChange={(e) => setEnabled(e.target.value as "active" | "disabled")}>
            <option value="active">active</option>
            <option value="disabled">disabled</option>
          </Select>
        </Field>
      </div>
      <Field label="Description" htmlFor="tool-description">
        <Textarea id="tool-description" value={description} onChange={(e) => setDescription(e.target.value)} maxLength={2000} />
      </Field>
      <Field label="Input schema (JSON)" htmlFor="tool-input-schema" hint="A safe JSON-Schema object describing the accepted arguments.">
        <Textarea id="tool-input-schema" value={inputSchema} onChange={(e) => setInputSchema(e.target.value)} className="font-mono text-xs" />
      </Field>
      <Field label="Configuration (JSON)" htmlFor="tool-config" hint="A JSON object of non-secret settings.">
        <Textarea id="tool-config" value={config} onChange={(e) => setConfig(e.target.value)} className="font-mono text-xs" />
      </Field>
      <div className="flex justify-end gap-2">
        <Button type="button" variant="ghost" onClick={onDone}>
          Cancel
        </Button>
        <Button type="submit" loading={mutation.isPending}>
          Register tool
        </Button>
      </div>
    </form>
  );
}
