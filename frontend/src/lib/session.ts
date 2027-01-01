import "server-only";

import { cookies } from "next/headers";

import { backendFetch, API_PREFIX } from "./backend";
import { REFRESH_COOKIE, SESSION_COOKIE } from "./auth-cookies";
import type { OrganizationSummary, User } from "./types";

export async function getSessionToken(): Promise<string | null> {
  const store = await cookies();
  return store.get(SESSION_COOKIE)?.value ?? null;
}

export async function getRefreshToken(): Promise<string | null> {
  const store = await cookies();
  return store.get(REFRESH_COOKIE)?.value ?? null;
}

export interface SessionData {
  token: string;
  user: User;
  organizations: OrganizationSummary[];
}

export async function getSession(): Promise<SessionData | null> {
  const token = await getSessionToken();
  if (!token) return null;

  const meResponse = await backendFetch(`${API_PREFIX}/auth/me`, { token });
  if (meResponse.status !== 200) return null;

  const orgsResponse = await backendFetch(`${API_PREFIX}/auth/organizations`, {
    token,
  });
  const organizations =
    orgsResponse.status === 200
      ? (orgsResponse.body as OrganizationSummary[])
      : [];

  return {
    token,
    user: meResponse.body as User,
    organizations,
  };
}
