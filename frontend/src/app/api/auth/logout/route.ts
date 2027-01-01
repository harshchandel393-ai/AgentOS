import { NextResponse } from "next/server";

import { API_PREFIX, backendFetch } from "@/lib/backend";
import { REFRESH_COOKIE, SESSION_COOKIE } from "@/lib/auth-cookies";
import { getRefreshToken } from "@/lib/session";

export async function POST() {
  const refreshToken = await getRefreshToken();

  if (refreshToken) {
    try {
      await backendFetch(`${API_PREFIX}/auth/logout`, {
        method: "POST",
        body: { refresh_token: refreshToken },
      });
    } catch {
      // Logout must always succeed client-side, even if the API is unreachable.
    }
  }

  const response = NextResponse.json({ ok: true });
  response.cookies.set(SESSION_COOKIE, "", { path: "/", maxAge: 0 });
  response.cookies.set(REFRESH_COOKIE, "", { path: "/", maxAge: 0 });
  return response;
}
