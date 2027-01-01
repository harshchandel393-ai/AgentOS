"use client";

import { useRequireOrg } from "@/lib/session-context";
import { Badge, Card, PageHeader } from "@/components/ui";

export default function SettingsPage() {
  const { activeOrg, user, organizations } = useRequireOrg();

  return (
    <>
      <PageHeader title="Settings" description="Organization profile and platform configuration." />

      <div className="grid gap-4 lg:grid-cols-2">
        <Card className="flex flex-col gap-4">
          <h2 className="text-sm font-semibold">Organization</h2>
          <Detail label="Name" value={activeOrg?.name ?? "—"} />
          <Detail label="Slug" value={activeOrg?.slug ?? "—"} mono />
          <div className="flex items-center justify-between gap-3">
            <span className="text-xs uppercase tracking-wider text-[var(--color-subtle)]">Your role</span>
            <Badge tone={activeOrg?.role === "owner" ? "primary" : activeOrg?.role === "admin" ? "info" : "neutral"}>
              {activeOrg?.role ?? "—"}
            </Badge>
          </div>
          <Detail label="Organization ID" value={activeOrg?.id ?? "—"} mono />
        </Card>

        <Card className="flex flex-col gap-4">
          <h2 className="text-sm font-semibold">Account</h2>
          <Detail label="Name" value={user.full_name} />
          <Detail label="Email" value={user.email} />
          <div className="flex items-center justify-between gap-3">
            <span className="text-xs uppercase tracking-wider text-[var(--color-subtle)]">Verified</span>
            <Badge tone={user.is_verified ? "success" : "warning"}>{user.is_verified ? "verified" : "unverified"}</Badge>
          </div>
          <Detail label="Memberships" value={`${organizations.length} organization(s)`} />
        </Card>
      </div>

      <Card className="mt-4 flex flex-col gap-3">
        <h2 className="text-sm font-semibold">AI Provider Configuration</h2>
        <p className="text-sm text-[var(--color-muted)]">
          The AI provider and its credentials are configured on the backend and are never
          exposed to the browser. The agent runtime reads the provider key from the server
          environment at call time.
        </p>
        <div className="flex flex-col gap-2 text-sm">
          <ConfigRow label="Provider" value="Configured via backend AI_PROVIDER" />
          <ConfigRow label="Gemini API Key" value="Stored server-side only — never entered in the UI" />
          <ConfigRow label="Model" value="Configured via backend AI_MODEL" />
        </div>
      </Card>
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

function ConfigRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-center justify-between gap-3 border-b border-[var(--color-border)] py-2 last:border-0">
      <span className="text-[var(--color-muted)]">{label}</span>
      <span className="text-right text-[var(--color-subtle)]">{value}</span>
    </div>
  );
}