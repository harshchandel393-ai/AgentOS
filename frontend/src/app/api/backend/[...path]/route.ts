import { NextResponse } from "next/server";

import { API_PREFIX, backendFetch } from "@/lib/backend";
import { getSessionToken } from "@/lib/session";

export const dynamic = "force-dynamic";

const ALLOWED_METHODS = new Set(["GET", "POST", "PATCH", "DELETE"]);

async function forward(
  request: Request,
  context: { params: Promise<{ path: string[] }> },
) {
  const { path } = await context.params;

  if (!ALLOWED_METHODS.has(request.method)) {
    return NextResponse.json({ detail: "Method not allowed." }, { status: 405 });
  }

  // CSRF defense-in-depth. The session cookie is httpOnly + SameSite=Strict, so
  // a cross-site request cannot carry it. We additionally reject any
  // state-changing request whose Origin does not match the request host.
  if (request.method !== "GET") {
    const origin = request.headers.get("origin");
    if (origin) {
      let originHost: string | null = null;
      try {
        originHost = new URL(origin).host;
      } catch {
        originHost = null;
      }
      const requestHost = request.headers.get("host");
      if (!originHost || !requestHost || originHost !== requestHost) {
        return NextResponse.json(
          { detail: "Cross-site request blocked." },
          { status: 403 },
        );
      }
    }
  }

  const token = await getSessionToken();
  if (!token) {
    return NextResponse.json({ detail: "Not authenticated." }, { status: 401 });
  }

  const url = new URL(request.url);
  const targetPath = `${API_PREFIX}/${path.join("/")}${url.search}`;

  let body: unknown;
  if (request.method !== "GET" && request.method !== "DELETE") {
    const text = await request.text();
    if (text) {
      try {
        body = JSON.parse(text);
      } catch {
        return NextResponse.json({ detail: "Invalid JSON body." }, { status: 400 });
      }
    }
  }

  const { status, body: responseBody, headers } = await backendFetch(targetPath, {
    method: request.method,
    token,
    body,
  });

  const response = NextResponse.json(responseBody ?? null, { status });
  const nextCursor = headers.get("x-next-cursor");
  if (nextCursor) response.headers.set("X-Next-Cursor", nextCursor);
  const retryAfter = headers.get("retry-after");
  if (retryAfter) response.headers.set("Retry-After", retryAfter);
  return response;
}

export const GET = forward;
export const POST = forward;
export const PATCH = forward;
export const DELETE = forward;