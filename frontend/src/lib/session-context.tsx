"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

import type { OrganizationSummary, User } from "./types";

interface SessionValue {
  user: User;
  organizations: OrganizationSummary[];
  activeOrgId: string | null;
  activeOrg: OrganizationSummary | null;
  setActiveOrgId: (id: string) => void;
}

const SessionContext = createContext<SessionValue | null>(null);

const STORAGE_KEY = "agentos.activeOrg";

export function SessionProvider({
  user,
  organizations,
  children,
}: {
  user: User;
  organizations: OrganizationSummary[];
  children: ReactNode;
}) {
  const [activeOrgId, setActiveOrgIdState] = useState<string | null>(
    organizations[0]?.id ?? null,
  );

  useEffect(() => {
    const stored = window.localStorage.getItem(STORAGE_KEY);
    if (stored && organizations.some((org) => org.id === stored)) {
      setActiveOrgIdState(stored);
    }
  }, [organizations]);

  const setActiveOrgId = useCallback((id: string) => {
    setActiveOrgIdState(id);
    window.localStorage.setItem(STORAGE_KEY, id);
  }, []);

  const value = useMemo<SessionValue>(() => {
    const activeOrg = organizations.find((org) => org.id === activeOrgId) ?? null;
    return { user, organizations, activeOrgId, activeOrg, setActiveOrgId };
  }, [user, organizations, activeOrgId, setActiveOrgId]);

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): SessionValue {
  const context = useContext(SessionContext);
  if (!context) {
    throw new Error("useSession must be used within a SessionProvider");
  }
  return context;
}

export function useRequireOrg(): SessionValue & { activeOrgId: string } {
  const session = useSession();
  if (!session.activeOrgId) {
    throw new Error("No active organization selected");
  }
  return session as SessionValue & { activeOrgId: string };
}