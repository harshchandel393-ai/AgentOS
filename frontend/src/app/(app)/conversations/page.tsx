"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { MessageSquare } from "lucide-react";

import { useRequireOrg } from "@/lib/session-context";
import { conversationsApi } from "@/lib/resources";
import { Badge, Card, EmptyState, PageHeader, Spinner } from "@/components/ui";
import { QueryStates } from "@/components/query-states";
import { cn, formatDateTime } from "@/lib/utils";

export default function ConversationsPage() {
  const { activeOrgId } = useRequireOrg();
  const [selected, setSelected] = useState<string | null>(null);

  const conversations = useQuery({
    queryKey: ["conversations", activeOrgId],
    queryFn: () => conversationsApi.list(activeOrgId, { limit: 100 }),
  });

  const messages = useQuery({
    queryKey: ["messages", activeOrgId, selected],
    queryFn: () => conversationsApi.messages(activeOrgId, selected as string, { limit: 200 }),
    enabled: Boolean(selected),
  });

  return (
    <>
      <PageHeader title="Conversations" description="Persisted, user-facing history for every conversation in this organization." />

      <div className="grid gap-4 lg:grid-cols-[20rem_1fr]">
        <Card className="flex max-h-[36rem] flex-col gap-2 overflow-y-auto p-3">
          <QueryStates
            isLoading={conversations.isLoading}
            error={conversations.error}
            isEmpty={conversations.data?.items.length === 0}
            empty={
              <EmptyState
                title="No conversations"
                description="Start one from the AI Chat page."
              />
            }
          >
            {conversations.data?.items.map((conversation) => (
              <button
                key={conversation.id}
                onClick={() => setSelected(conversation.id)}
                className={cn(
                  "flex flex-col gap-1 rounded-[var(--radius-control)] px-3 py-2.5 text-left text-sm",
                  selected === conversation.id ? "bg-[var(--color-surface-3)]" : "hover:bg-[var(--color-surface-2)]",
                )}
              >
                <span className="truncate font-medium">{conversation.title ?? `Conversation ${conversation.id.slice(0, 8)}`}</span>
                <span className="flex items-center gap-2 text-xs text-[var(--color-subtle)]">
                  {conversation.status}
                  <span>·</span>
                  {formatDateTime(conversation.created_at)}
                </span>
              </button>
            ))}
          </QueryStates>
        </Card>

        <Card className="min-h-[36rem]">
          {!selected ? (
            <div className="flex h-full flex-col items-center justify-center gap-2 text-center text-sm text-[var(--color-muted)]">
              <MessageSquare className="size-6 text-[var(--color-subtle)]" aria-hidden />
              Select a conversation to view its history.
            </div>
          ) : messages.isLoading ? (
            <Spinner />
          ) : (
            <QueryStates isLoading={false} error={messages.error}>
              <div className="flex flex-col gap-3">
                {messages.data?.items.slice().reverse().map((message) => (
                  <div key={message.id} className="flex flex-col gap-1 rounded-[var(--radius-control)] border border-[var(--color-border)] bg-[var(--color-surface-2)] px-3.5 py-2.5 text-sm">
                    <div className="flex items-center gap-2">
                      <Badge tone={message.role === "assistant" ? "primary" : message.role === "user" ? "info" : "neutral"}>
                        {message.role}
                      </Badge>
                      <span className="text-xs text-[var(--color-subtle)]">{formatDateTime(message.created_at)}</span>
                    </div>
                    <p className="whitespace-pre-wrap break-words">{message.content}</p>
                  </div>
                ))}
              </div>
            </QueryStates>
          )}
        </Card>
      </div>
    </>
  );
}
