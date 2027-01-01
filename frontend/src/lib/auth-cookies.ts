import "server-only";

export const SESSION_COOKIE = "agentos_session";
export const REFRESH_COOKIE = "agentos_refresh";

// Refresh tokens live 14 days server-side; keep the BFF cookie in step.
export const REFRESH_COOKIE_MAX_AGE = 60 * 60 * 24 * 14;

export interface SessionCookieOptions {
  httpOnly: boolean;
  sameSite: "lax" | "strict";
  secure: boolean;
  path: string;
  maxAge: number;
}

export function sessionCookieOptions(maxAge: number): SessionCookieOptions {
  return {
    httpOnly: true,
    sameSite: "lax",
    secure: process.env.NODE_ENV === "production",
    path: "/",
    maxAge,
  };
}

export function refreshCookieOptions(maxAge: number): SessionCookieOptions {
  return {
    httpOnly: true,
    sameSite: "strict",
    secure: process.env.NODE_ENV === "production",
    path: "/",
    maxAge,
  };
}
