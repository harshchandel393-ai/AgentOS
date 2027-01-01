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
import type { TokenResponse } from "@/lib/types";

export async function POST(request: Request) {
  let payload: { email?: string; password?: string };
  try {
    payload = await request.json();
  } catch {
    return NextResponse.json({ detail: "Invalid request body." }, { status: 400 });
  }

  const { status, body, headers } = await backendFetch(
    `${API_PREFIX}/auth/login`,
    { method: "POST", body: payload },
  );

  if (status !== 200) {
    const retryAfter = headers.get("retry-after");
    const response = NextResponse.json(
      { detail: extractErrorMessage(body) },
      { status },
    );
    if (retryAfter) response.headers.set("Retry-After", retryAfter);
    return response;
  }

  const token = (body as TokenResponse).access_token;
  const response = NextResponse.json({ ok: true });
  response.cookies.set(SESSION_COOKIE, token, sessionCookieOptions(60 * 60 * 24));

  const refreshToken = readSetCookie(headers, REFRESH_COOKIE);
  if (refreshToken) {
    response.cookies.set(
      REFRESH_COOKIE,
      refreshToken,
      refreshCookieOptions(REFRESH_COOKIE_MAX_AGE),
    );
  }

  return response;
}
