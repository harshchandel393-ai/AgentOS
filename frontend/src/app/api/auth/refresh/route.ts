import { NextResponse } from "next/server";

import {
  API_PREFIX,
  backendFetch,
  extractErrorMessage,
  readSetCookie,
} from "@/lib/backend";
import {
  REFRESH_COOKIE,
  REFRESH_COOKIE_MAX_AGE,
  SESSION_COOKIE,
  refreshCookieOptions,
  sessionCookieOptions,
} from "@/lib/auth-cookies";
import { getRefreshToken } from "@/lib/session";
import type { TokenResponse } from "@/lib/types";

export async function POST() {
  const refreshToken = await getRefreshToken();

  if (!refreshToken) {
    return NextResponse.json({ detail: "Not authenticated." }, { status: 401 });
  }

  const { status, body, headers } = await backendFetch(
    `${API_PREFIX}/auth/refresh`,
    { method: "POST", body: { refresh_token: refreshToken } },
  );

  if (status !== 200) {
    const response = NextResponse.json(
      { detail: extractErrorMessage(body) },
      { status },
    );
    response.cookies.set(SESSION_COOKIE, "", { path: "/", maxAge: 0 });
    response.cookies.set(REFRESH_COOKIE, "", { path: "/", maxAge: 0 });
    return response;
  }

  const token = (body as TokenResponse).access_token;
  const response = NextResponse.json({ ok: true });
  response.cookies.set(SESSION_COOKIE, token, sessionCookieOptions(60 * 60 * 24));

  const rotated = readSetCookie(headers, REFRESH_COOKIE);
  if (rotated) {
    response.cookies.set(
      REFRESH_COOKIE,
      rotated,
      refreshCookieOptions(REFRESH_COOKIE_MAX_AGE),
    );
  }

  return response;
}
