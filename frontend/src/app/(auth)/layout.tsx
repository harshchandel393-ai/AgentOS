import { redirect } from "next/navigation";

import { getSession } from "@/lib/session";

export default async function AuthLayout({ children }: { children: React.ReactNode }) {
  const session = await getSession();
  if (session) redirect("/dashboard");

  return (
    <div className="grid min-h-dvh lg:grid-cols-2">
      <main className="flex items-center justify-center px-6 py-12">{children}</main>
      <aside className="relative hidden overflow-hidden border-l border-[var(--color-border)] bg-[var(--color-surface)] lg:flex lg:flex-col lg:justify-center lg:px-14">
        <div className="pointer-events-none absolute inset-0 opacity-40" style={{ backgroundImage: "radial-gradient(600px circle at 70% 20%, color-mix(in oklab, var(--color-primary) 22%, transparent), transparent)" }} />
        <div className="relative max-w-md">
          <p className="text-xs font-medium uppercase tracking-widest text-[var(--color-primary)]">AI Agent Governance</p>
          <h2 className="mt-3 text-2xl font-semibold leading-snug tracking-tight">
            Every agent action is authorized, approved and audited.
          </h2>
          <p className="mt-4 text-sm leading-relaxed text-[var(--color-muted)]">
            Agents propose tool calls. A deterministic engine decides whether each
            call is allowed, requires human approval, or is denied — and the
            gateway executes it only when permitted.
          </p>
          <ul className="mt-6 flex flex-col gap-2.5 text-sm text-[var(--color-muted)]">
            <li>Deterministic permission and policy evaluation</li>
            <li>Approval-aware reasoning with resumable tasks</li>
            <li>Tamper-evident, sanitized audit trail</li>
          </ul>
        </div>
      </aside>
    </div>
  );
}
