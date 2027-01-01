"use client";

import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import Link from "next/link";
import { ArrowLeft } from "lucide-react";

import { useRequireOrg } from "@/lib/session-context";
import { toolsApi } from "@/lib/resources";
import { messageFromError } from "@/lib/api-error";
import type { ToolRisk, ToolStatus, ToolType } from "@/lib/types";
import { Alert, Button, Card, Field, PageHeader, Select, StatusBadge, Textarea } from "@/components/ui";
import { QueryStates } from "@/components/query-states";
import { useToast } from "@/components/toast";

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

const ACTIONS: string[] = ["execute"];

const RISK_LEVELS: ToolRisk[] = ["low", "medium", "high", "critical"];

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

export default function ToolDetailPage() {
  const { toolId } = useParams<{ toolId: string }>();
  const { activeOrgId } = useRequireOrg();
  const queryClient = useQueryClient();
  const { notify } = useToast();

  const query = useQuery({
    queryKey: ["tool", activeOrgId, toolId],
    queryFn: () => toolsApi.get(activeOrgId, toolId),
  });

  const [adapterKey, setAdapterKey] = useState<ToolType>("http");
  const [action, setAction] = useState(ACTIONS[0]);
  const [risk, setRisk] = useState<ToolRisk>("medium");
  const [status, setStatus] = useState<ToolStatus>("active");
  const [inputSchema, setInputSchema] = useState("{}");
  const [config, setConfig] = useState("{}");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (query.data) {
      setAdapterKey(query.data.adapter_key as ToolType);
      setAction(query.data.action);
      setRisk(query.data.risk);
      setStatus(query.data.status as ToolStatus);
      setInputSchema(JSON.stringify(query.data.input_schema, null, 2));
      setConfig(JSON.stringify(query.data.configuration, null, 2));
    }
  }, [query.data]);

  const mutation = useMutation({
    mutationFn: () => {
      const parsedSchema = parseJsonObject(inputSchema, "Input schema");
      const parsedConfig = parseJsonObject(config, "Configuration");
      return toolsApi.update(activeOrgId, toolId, {
        adapter_key: adapterKey,
        action,
        risk,
        input_schema: parsedSchema,
        enabled: status === "active",
        configuration: parsedConfig,
      });
    },
    onSuccess: () => {
      notify("Tool updated.");
      queryClient.invalidateQueries({ queryKey: ["tool", activeOrgId, toolId] });
      queryClient.invalidateQueries({ queryKey: ["tools", activeOrgId] });
    },
    onError: (err) => setError(messageFromError(err)),
  });

  return (
    <>
      <Link href="/tools" className="mb-4 inline-flex items-center gap-1.5 text-sm text-[var(--color-muted)] hover:text-[var(--color-foreground)]">
        <ArrowLeft className="size-4" aria-hidden /> Tools
      </Link>

      <QueryStates isLoading={query.isLoading} error={query.error}>
        {query.data && (
          <>
            <PageHeader
              title={query.data.name}
              description={`${query.data.adapter_key} tool`}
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
                <h2 className="text-sm font-semibold">Definition</h2>
                {error && <Alert>{error}</Alert>}
                <div className="grid gap-4 sm:grid-cols-2">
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
                  <Field label="Enabled" htmlFor="tool-status">
                    <Select id="tool-status" value={status} onChange={(e) => setStatus(e.target.value as ToolStatus)}>
                      <option value="active">active</option>
                      <option value="disabled">disabled</option>
                    </Select>
                  </Field>
                </div>
                <Field label="Input schema (JSON)" htmlFor="tool-input-schema" hint="A safe JSON-Schema object describing the accepted arguments.">
                  <Textarea id="tool-input-schema" value={inputSchema} onChange={(e) => setInputSchema(e.target.value)} className="min-h-40 font-mono text-xs" />
                </Field>
                <Field label="Configuration (JSON)" htmlFor="tool-config-edit">
                  <Textarea id="tool-config-edit" value={config} onChange={(e) => setConfig(e.target.value)} className="min-h-48 font-mono text-xs" />
                </Field>
                <div className="flex justify-end">
                  <Button type="submit" loading={mutation.isPending}>
                    Save changes
                  </Button>
                </div>
              </Card>
              <Card className="flex flex-col gap-3 text-sm">
                <h2 className="text-sm font-semibold">Metadata</h2>
                <Detail label="Tool ID" value={query.data.id} />
                <Detail label="Adapter" value={query.data.adapter_key} />
                <Detail label="Action" value={query.data.action} />
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs uppercase tracking-wider text-[var(--color-subtle)]">Risk</span>
                  <StatusBadge status={query.data.risk} />
                </div>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs uppercase tracking-wider text-[var(--color-subtle)]">Enabled</span>
                  <StatusBadge status={query.data.enabled ? "active" : "disabled"} />
                </div>
                <Detail label="Created by" value={query.data.created_by} />
                <p className="mt-2 text-xs text-[var(--color-subtle)]">
                  Handlers are registered in backend code only. A tool&apos;s configuration never selects executable code.
                </p>
              </Card>
            </form>
          </>
        )}
      </QueryStates>
    </>
  );
}

function Detail({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex flex-col gap-0.5">
      <span className="text-xs uppercase tracking-wider text-[var(--color-subtle)]">{label}</span>
      <span className="break-all font-mono text-xs">{value}</span>
    </div>
  );
}
