"use client";

import { Suspense, useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "next/navigation";
import { AlertCircle, CheckCircle2, Clock, Send } from "lucide-react";

import { useRequireOrg } from "@/lib/session-context";
import { agentsApi, conversationsApi, tasksApi } from "@/lib/resources";
import { ApiError, messageFromError } from "@/lib/api-error";
import type { ConversationMessage, Task, TaskStatus } from "@/lib/types";
import { Alert, Badge, Button, Card, Field, Select, Spinner, StatusBadge, Textarea } from "@/components/ui";
import { QueryStates } from "@/components/query-states";
import { cn } from "@/lib/utils";

const ACTIVE: TaskStatus[] = ["pending", "running", "awaiting_approval"];

function newKey() {
  return `chat-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

export default function ChatPage() {
  return (
    <Suspense fallback={<Spinner label="Loading chat…" />}>
      <ChatInner />
    </Suspense>
  );
}

function ChatInner() {
  const params = useSearchParams();
  const { activeOrgId } = useRequireOrg();
  const queryClient = useQueryClient();

  const agents = useQuery({ queryKey: ["agents", activeOrgId], queryFn: () => agentsApi.list(activeOrgId) });

  const [agentId, setAgentId] = useState<string>(params.get("agent") ?? "");
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [instruction, setInstruction] = useState("");
  const [activeTask, setActiveTask] = useState<Task | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!agentId && agents.data?.[0]) setAgentId(agents.data[0].id);
  }, [agents.data, agentId]);

  const conversations = useQuery({
    queryKey: ["conversations", activeOrgId, agentId],
    queryFn: () => conversationsApi.list(activeOrgId, { agent_id: agentId || undefined, limit: 50 }),
    enabled: Boolean(agentId),
  });

  const taskDetail = useQuery({
    queryKey: ["task", activeOrgId, activeTask?.id],
    queryFn: () => tasksApi.get(activeOrgId, activeTask!.id),
    enabled: Boolean(activeTask?.id),
    refetchInterval: (query) => {
      const data = query.state.data as Task | undefined;
      return data && ACTIVE.includes(data.status) ? 1500 : false;
    },
  });
  const task = taskDetail.data ?? activeTask;

  const messages = useQuery({
    queryKey: ["messages", activeOrgId, conversationId],
    queryFn: () => conversationsApi.messages(activeOrgId, conversationId as string, { limit: 100 }),
    enabled: Boolean(conversationId),
    refetchInterval: task && ACTIVE.includes(task.status) ? 1500 : false,
  });

  useEffect(() => {
    if (task && !ACTIVE.includes(task.status)) {
      queryClient.invalidateQueries({ queryKey: ["messages", activeOrgId, conversationId] });
    }
  }, [task, activeOrgId, conversationId, queryClient]);

  const createConversation = useMutation({
    mutationFn: () => conversationsApi.create(activeOrgId, { agent_id: agentId, title: null }),
    onSuccess: (conversation) => {
      setConversationId(conversation.data.id);
      setError(null);
      queryClient.invalidateQueries({ queryKey: ["conversations", activeOrgId, agentId] });
    },
    onError: (err) => setError(messageFromError(err)),
  });

  const submitTask = useMutation({
    mutationFn: (text: string) =>
      conversationsApi.submitTask(activeOrgId, conversationId as string, {
        instruction: text,
        idempotency_key: newKey(),
      }),
    onSuccess: (created) => {
      setActiveTask(created.data);
      setInstruction("");
      setError(null);
      queryClient.invalidateQueries({ queryKey: ["messages", activeOrgId, conversationId] });
    },
    onError: (err) => setError(messageFromError(err)),
  });

  const resume = useMutation({
    mutationFn: () => tasksApi.resume(activeOrgId, activeTask!.id),
    onSuccess: (updated) => {
      setActiveTask(updated.data);
      setError(null);
      queryClient.invalidateQueries({ queryKey: ["task", activeOrgId, activeTask?.id] });
    },
    onError: (err) => {
      if (err instanceof ApiError && err.status === 409) {
        setError("The approval is still pending. A reviewer must approve it before this task can resume.");
      } else setError(messageFromError(err));
    },
  });

  const cancel = useMutation({
    mutationFn: () => tasksApi.cancel(activeOrgId, activeTask!.id),
    onSuccess: (updated) => setActiveTask(updated.data),
    onError: (err) => setError(messageFromError(err)),
  });

  const selectedAgent = useMemo(() => agents.data?.find((a) => a.id === agentId), [agents.data, agentId]);
  const busy = Boolean(task && ACTIVE.includes(task.status));

  return (
    <div className="grid gap-4 lg:grid-cols-[16rem_1fr]">
      <Card className="flex h-fit flex-col gap-4">
        <Field label="Agent" htmlFor="chat-agent">
          <Select
            id="chat-agent"
            value={agentId}
            onChange={(e) => {
              setAgentId(e.target.value);
              setConversationId(null);
              setActiveTask(null);
            }}
          >
            <option value="" disabled>Select an agent</option>
            {agents.data?.map((a) => (
              <option key={a.id} value={a.id}>{a.name} ({a.status})</option>
            ))}
          </Select>
        </Field>

        {agentId && (
          <Button variant="secondary" onClick={() => createConversation.mutate()} loading={createConversation.isPending}>
            New conversation
          </Button>
        )}

        <div className="flex flex-col gap-1">
          <span className="text-xs font-medium uppercase tracking-wider text-[var(--color-subtle)]">Conversations</span>
          {conversations.isLoading ? (
            <Spinner label="Loading…" />
          ) : conversations.data?.items.length ? (
            <ul className="flex max-h-72 flex-col gap-1 overflow-y-auto">
              {conversations.data.items.map((c) => (
                <li key={c.id}>
                  <button
                    onClick={() => {
                      setConversationId(c.id);
                      setActiveTask(null);
                    }}
                    className={cn(
                      "w-full truncate rounded-[var(--radius-control)] px-2.5 py-2 text-left text-sm",
                      conversationId === c.id ? "bg-[var(--color-surface-3)]" : "text-[var(--color-muted)] hover:bg-[var(--color-surface-2)]",
                    )}
                  >
                    {c.title ?? `Conversation ${c.id.slice(0, 8)}`}
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-xs text-[var(--color-subtle)]">No conversations for this agent.</p>
          )}
        </div>
      </Card>

      <Card className="flex min-h-[32rem] flex-col">
        {!agentId ? (
          <p className="m-auto text-sm text-[var(--color-muted)]">Select an agent to begin.</p>
        ) : !conversationId ? (
          <p className="m-auto text-sm text-[var(--color-muted)]">
            Create or select a conversation to start chatting with {selectedAgent?.name}.
          </p>
        ) : (
          <>
            <div className="flex-1 overflow-y-auto pr-1">
              <QueryStates isLoading={messages.isLoading} error={messages.error}>
                <div className="flex flex-col gap-4">
                  {(messages.data?.items ?? []).slice().reverse().map((m) => (
                    <MessageBubble key={m.id} message={m} />
                  ))}
                  {task && <TaskBanner task={task} />}
                </div>
              </QueryStates>
            </div>

            {error && <div className="mt-3"><Alert>{error}</Alert></div>}

            {task?.status === "awaiting_approval" && (
              <div className="mt-3 flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-control)] border border-[color-mix(in_oklab,var(--color-warning)_40%,transparent)] bg-[color-mix(in_oklab,var(--color-warning)_10%,transparent)] px-3 py-2 text-sm text-[var(--color-warning)]">
                <span className="flex items-center gap-2"><Clock className="size-4" aria-hidden /> Awaiting human approval.</span>
                <div className="flex gap-2">
                  <Button size="sm" variant="secondary" onClick={() => resume.mutate()} loading={resume.isPending}>Check &amp; resume</Button>
                  <Button size="sm" variant="danger" onClick={() => cancel.mutate()} loading={cancel.isPending}>Cancel</Button>
                </div>
              </div>
            )}

            {(task?.status === "running" || task?.status === "pending") && (
              <div className="mt-3 flex justify-end">
                <Button size="sm" variant="ghost" onClick={() => cancel.mutate()} loading={cancel.isPending}>Cancel task</Button>
              </div>
            )}

            <form
              onSubmit={(event) => {
                event.preventDefault();
                if (instruction.trim()) submitTask.mutate(instruction.trim());
              }}
              className="mt-3 flex items-end gap-2 border-t border-[var(--color-border)] pt-3"
            >
              <Textarea
                value={instruction}
                onChange={(e) => setInstruction(e.target.value)}
                placeholder="Describe the task for the agent…"
                maxLength={8000}
                className="min-h-12"
                disabled={busy}
              />
              <Button type="submit" loading={submitTask.isPending} disabled={busy}>
                <Send className="size-4" aria-hidden /> Send
              </Button>
            </form>
          </>
        )}
      </Card>
    </div>
  );
}

function MessageBubble({ message }: { message: ConversationMessage }) {
  if (message.role === "system") {
    return <p className="text-center text-xs text-[var(--color-subtle)]">{message.content}</p>;
  }
  const isUser = message.role === "user";
  return (
    <div className={cn("flex", isUser ? "justify-end" : "justify-start")}>
      <div
        className={cn(
          "max-w-[80%] rounded-[var(--radius-card)] px-3.5 py-2.5 text-sm",
          isUser ? "bg-[var(--color-primary)] text-white" : "border border-[var(--color-border)] bg-[var(--color-surface-2)]",
        )}
      >
        <p className="mb-1 text-xs uppercase tracking-wider opacity-70">{message.role}</p>
        <p className="whitespace-pre-wrap break-words">{message.content}</p>
      </div>
    </div>
  );
}

function TaskBanner({ task }: { task: Task }) {
  return (
    <div className="mx-auto flex max-w-lg flex-col items-center gap-2 rounded-[var(--radius-card)] border border-[var(--color-border)] bg-[var(--color-surface-2)] px-4 py-3 text-center text-sm">
      <div className="flex items-center gap-2">
        <StatusBadge status={task.status} />
        <Badge tone="info">{task.iteration_count} iter</Badge>
        <Badge tone="info">{task.tool_call_count} tools</Badge>
      </div>
      {task.status === "succeeded" && task.final_response && (
        <p className="whitespace-pre-wrap text-[var(--color-muted)]">{task.final_response}</p>
      )}
      {task.status === "failed" && (
        <p className="flex items-center gap-1.5 text-[var(--color-danger)]">
          <AlertCircle className="size-4" aria-hidden /> {task.error_code ?? "task_failed"}{task.error_message ? ` — ${task.error_message}` : ""}
        </p>
      )}
      {task.status === "awaiting_approval" && (
        <p className="flex items-center gap-1.5 text-[var(--color-warning)]">
          <CheckCircle2 className="size-4" aria-hidden /> Waiting for a human decision on a tool call.
        </p>
      )}
    </div>
  );
}
