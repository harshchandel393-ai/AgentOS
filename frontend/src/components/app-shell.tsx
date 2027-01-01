"use client";

import { useState, type ReactNode } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import {
  BarChart3,
  Bot,
  Building2,
  CheckCircle2,
  Cpu,
  Gauge,
  Inbox,
  LayoutDashboard,
  LogOut,
  MessagesSquare,
  Menu,
  ScrollText,
  ShieldAlert,
  ShieldCheck,
  Users,
  Wrench,
  X,
} from "lucide-react";

import { useSession } from "@/lib/session-context";
import { cn } from "@/lib/utils";

interface NavItem {
  href: string;
  label: string;
  icon: ReactNode;
  adminOnly?: boolean;
}

const NAV: NavItem[] = [
  { href: "/dashboard", label: "Dashboard", icon: <LayoutDashboard className="size-4" aria-hidden /> },
  { href: "/agents", label: "Agents", icon: <Bot className="size-4" aria-hidden /> },
  { href: "/tools", label: "Tools", icon: <Wrench className="size-4" aria-hidden /> },
  { href: "/chat", label: "AI Chat", icon: <MessagesSquare className="size-4" aria-hidden /> },
  { href: "/conversations", label: "Conversations", icon: <MessagesSquare className="size-4" aria-hidden /> },
  { href: "/tasks", label: "Tasks", icon: <Cpu className="size-4" aria-hidden /> },
  { href: "/executions", label: "Executions", icon: <Gauge className="size-4" aria-hidden /> },
  { href: "/analytics", label: "Analytics", icon: <BarChart3 className="size-4" aria-hidden /> },
  { href: "/approvals", label: "Approvals", icon: <Inbox className="size-4" aria-hidden /> },
  { href: "/security", label: "Security", icon: <ShieldAlert className="size-4" aria-hidden />, adminOnly: true },
  { href: "/permissions", label: "Permissions", icon: <ShieldCheck className="size-4" aria-hidden /> },
  { href: "/policies", label: "Policies", icon: <ScrollText className="size-4" aria-hidden /> },
  { href: "/members", label: "Members", icon: <Users className="size-4" aria-hidden /> },
  { href: "/audit", label: "Audit Log", icon: <ScrollText className="size-4" aria-hidden />, adminOnly: true },
  { href: "/settings", label: "Settings", icon: <Building2 className="size-4" aria-hidden /> },
];

export function AppShell({ children }: { children: ReactNode }) {
  const { user, organizations, activeOrg, activeOrgId, setActiveOrgId } = useSession();
  const pathname = usePathname();
  const router = useRouter();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [accountOpen, setAccountOpen] = useState(false);

  const isAdmin = activeOrg?.role === "owner" || activeOrg?.role === "admin";
  const items = NAV.filter((item) => !item.adminOnly || isAdmin);

  async function logout() {
    await fetch("/api/auth/logout", { method: "POST" });
    router.push("/login");
  }

  const nav = (
    <nav className="flex flex-1 flex-col gap-0.5 p-3" aria-label="Primary">
      {items.map((item) => {
        const active = pathname === item.href || pathname.startsWith(`${item.href}/`);
        return (
          <Link
            key={item.href}
            href={item.href}
            onClick={() => setMobileOpen(false)}
            aria-current={active ? "page" : undefined}
            className={cn(
              "flex items-center gap-2.5 rounded-[var(--radius-control)] px-3 py-2 text-sm transition-colors",
              active
                ? "bg-[var(--color-surface-3)] text-[var(--color-foreground)]"
                : "text-[var(--color-muted)] hover:bg-[var(--color-surface-2)] hover:text-[var(--color-foreground)]",
            )}
          >
            {item.icon}
            {item.label}
          </Link>
        );
      })}
    </nav>
  );

  return (
    <div className="flex min-h-dvh">
      <aside className="hidden w-64 shrink-0 flex-col border-r border-[var(--color-border)] bg-[var(--color-surface)] lg:flex">
        <div className="flex h-14 items-center gap-2.5 border-b border-[var(--color-border)] px-5">
          <span className="flex size-7 items-center justify-center rounded-md bg-[var(--color-primary)] text-white">
            <ShieldCheck className="size-4" aria-hidden />
          </span>
          <span className="text-sm font-semibold tracking-tight">AgentOS</span>
        </div>

        <OrgSwitcher
          organizations={organizations}
          activeOrgId={activeOrgId}
          onChange={setActiveOrgId}
        />
        {nav}
      </aside>

      {mobileOpen && (
        <div className="fixed inset-0 z-40 lg:hidden">
          <div className="absolute inset-0 bg-black/60" onClick={() => setMobileOpen(false)} />
          <aside className="absolute left-0 top-0 flex h-full w-72 flex-col border-r border-[var(--color-border)] bg-[var(--color-surface)]">
            <div className="flex h-14 items-center justify-between border-b border-[var(--color-border)] px-5">
              <span className="text-sm font-semibold tracking-tight">AgentOS</span>
              <button onClick={() => setMobileOpen(false)} aria-label="Close navigation">
                <X className="size-5" aria-hidden />
              </button>
            </div>
            <OrgSwitcher
              organizations={organizations}
              activeOrgId={activeOrgId}
              onChange={setActiveOrgId}
            />
            {nav}
          </aside>
        </div>
      )}

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 items-center justify-between border-b border-[var(--color-border)] bg-[var(--color-bg)] px-4 lg:px-6">
          <button
            className="lg:hidden"
            onClick={() => setMobileOpen(true)}
            aria-label="Open navigation"
          >
            <Menu className="size-5" aria-hidden />
          </button>

          <div className="relative ml-auto">
            <button
              onClick={() => setAccountOpen((open) => !open)}
              className="flex items-center gap-2 rounded-[var(--radius-control)] px-2 py-1.5 text-sm hover:bg-[var(--color-surface-2)]"
              aria-haspopup="menu"
              aria-expanded={accountOpen}
            >
              <span className="flex size-7 items-center justify-center rounded-full bg-[var(--color-surface-3)] text-xs font-medium">
                {user.full_name.slice(0, 1).toUpperCase()}
              </span>
              <span className="hidden max-w-40 truncate text-[var(--color-muted)] sm:block">{user.full_name}</span>
            </button>

            {accountOpen && (
              <div role="menu" className="absolute right-0 mt-2 w-56 rounded-[var(--radius-control)] border border-[var(--color-border)] bg-[var(--color-surface)] p-1.5 shadow-xl">
                <div className="px-2.5 py-2">
                  <p className="truncate text-sm font-medium">{user.full_name}</p>
                  <p className="truncate text-xs text-[var(--color-subtle)]">{user.email}</p>
                </div>
                <div className="my-1 h-px bg-[var(--color-border)]" />
                <button
                  role="menuitem"
                  onClick={logout}
                  className="flex w-full items-center gap-2 rounded-[var(--radius-control)] px-2.5 py-2 text-left text-sm text-[var(--color-muted)] hover:bg-[var(--color-surface-2)] hover:text-[var(--color-foreground)]"
                >
                  <LogOut className="size-4" aria-hidden /> Sign out
                </button>
              </div>
            )}
          </div>
        </header>

        <main className="flex-1 px-4 py-6 lg:px-8 lg:py-8">
          <div className="mx-auto w-full max-w-6xl">{children}</div>
        </main>
      </div>
    </div>
  );
}

function OrgSwitcher({
  organizations,
  activeOrgId,
  onChange,
}: {
  organizations: { id: string; name: string; role: string }[];
  activeOrgId: string | null;
  onChange: (id: string) => void;
}) {
  if (organizations.length === 0) {
    return (
      <div className="mx-3 mt-3 rounded-[var(--radius-control)] border border-[var(--color-border)] px-3 py-2.5 text-xs text-[var(--color-subtle)]">
        No organizations yet.
      </div>
    );
  }

  return (
    <div className="p-3">
      <label htmlFor="org-switcher" className="mb-1.5 block text-xs font-medium uppercase tracking-wider text-[var(--color-subtle)]">
        Organization
      </label>
      <div className="relative">
        <Building2 className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-[var(--color-subtle)]" aria-hidden />
        <select
          id="org-switcher"
          value={activeOrgId ?? ""}
          onChange={(event) => onChange(event.target.value)}
          className="w-full appearance-none rounded-[var(--radius-control)] border border-[var(--color-border)] bg-[var(--color-bg)] py-2 pl-8 pr-3 text-sm"
        >
          {organizations.map((org) => (
            <option key={org.id} value={org.id}>
              {org.name}
            </option>
          ))}
        </select>
      </div>
      {activeOrgId && (
        <p className="mt-1.5 flex items-center gap-1.5 text-xs text-[var(--color-subtle)]">
          <CheckCircle2 className="size-3" aria-hidden />
          Role: {organizations.find((o) => o.id === activeOrgId)?.role}
        </p>
      )}
    </div>
  );
}
