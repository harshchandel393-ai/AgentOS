import { NextResponse } from "next/server";

import {
  API_PREFIX,
  backendFetch,
  extractErrorMessage,
} from "@/lib/backend";
import { SESSION_COOKIE, sessionCookieOptions } from "@/lib/auth-cookies";
import type { TokenResponse } from "@/lib/types";

export async function POST(request: Request) {
  let payload: { full_name?: string; email?: string; password?: string };
  try {
    payload = await request.json();
  } catch {
    return NextResponse.json({ detail: "Invalid request body." }, { status: 400 });
  }

  const register = await backendFetch(`${API_PREFIX}/auth/register`, {
    method: "POST",
    body: payload,
  });

  if (register.status !== 201) {
    const retryAfter = register.headers.get("retry-after");
    const response = NextResponse.json(
      { detail: extractErrorMessage(register.body) },
      { status: register.status },
    );
    if (retryAfter) response.headers.set("Retry-After", retryAfter);
    return response;
  }

  const login = await backendFetch(`${API_PREFIX}/auth/login`, {
    method: "POST",
    body: { email: payload.email, password: payload.password },
  });

  if (login.status !== 200) {
    return NextResponse.json({ ok: true, autoLogin: false });
  }

  const token = (login.body as TokenResponse).access_token;
  const response = NextResponse.json({ ok: true, autoLogin: true });
  response.cookies.set(SESSION_COOKIE, token, sessionCookieOptions(60 * 60 * 24));
  return response;
}