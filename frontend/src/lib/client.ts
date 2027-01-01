import { ApiError } from "./api-error";

export interface ApiResult<T> {
  status: number;
  data: T;
  nextCursor: string | null;
}

export type QueryValue = string | number | boolean | null | undefined;

export function buildQuery(params: Record<string, QueryValue>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === null || value === undefined || value === "") continue;
    search.set(key, String(value));
  }
  const qs = search.toString();
  return qs ? `?${qs}` : "";
}

// FastAPI validation errors use a list of ``{loc, msg, type}`` objects; render
// those as a readable sentence instead of "[object Object]".
function detailToMessage(detail: unknown): string | null {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const messages = detail
      .map((item) => {
        if (item && typeof item === "object" && "msg" in item) {
          const msg = (item as { msg?: unknown }).msg;
          return typeof msg === "string" ? msg.replace(/^Value error, /, "") : null;
        }
        return null;
      })
      .filter((message): message is string => Boolean(message));
    return messages.length ? messages.join(" ") : null;
  }
  return null;
}

export async function apiRequest<T>(
  path: string,
  init: { method?: string; body?: unknown } = {},
): Promise<ApiResult<T>> {
  let response: Response;
  try {
    response = await fetch(`/api/backend${path}`, {
      method: init.method ?? "GET",
      headers: init.body !== undefined ? { "Content-Type": "application/json" } : undefined,
      body: init.body !== undefined ? JSON.stringify(init.body) : undefined,
      credentials: "same-origin",
    });
  } catch {
    throw new ApiError(503, "Unable to reach the server. Check your connection.");
  }

  const text = await response.text();
  let data: unknown = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = text;
    }
  }

  if (!response.ok) {
    const record =
      data && typeof data === "object"
        ? (data as Record<string, unknown>)
        : null;
    const envelope =
      record && typeof record.error === "object" && record.error !== null
        ? (record.error as { code?: unknown; message?: unknown; details?: unknown })
        : null;

    const baseMessage =
      envelope && typeof envelope.message === "string"
        ? envelope.message
        : record
          ? detailToMessage(record.detail) ?? "The request could not be completed."
          : "The request could not be completed.";

    // Surface the per-field validation details so the user sees *why* a
    // request was rejected rather than a generic "request is invalid".
    const detailMessage = envelope ? detailToMessage(envelope.details) : null;
    const message =
      detailMessage && !baseMessage.includes(detailMessage)
        ? `${baseMessage} ${detailMessage}`
        : baseMessage;

    const code =
      envelope && typeof envelope.code === "string"
        ? envelope.code
        : `http_${response.status}`;

    const retryAfterHeader = response.headers.get("retry-after");
    throw new ApiError(response.status, message, {
      code,
      retryAfter: retryAfterHeader ? Number(retryAfterHeader) : null,
      details: data,
    });
  }

  return {
    status: response.status,
    data: data as T,
    nextCursor: response.headers.get("x-next-cursor"),
  };
}

export async function apiGet<T>(
  path: string,
  params: Record<string, QueryValue> = {},
): Promise<T> {
  const result = await apiRequest<T>(`${path}${buildQuery(params)}`);
  return result.data;
}

export async function apiList<T>(
  path: string,
  params: Record<string, QueryValue> = {},
): Promise<{ items: T[]; nextCursor: string | null }> {
  const result = await apiRequest<T[]>(`${path}${buildQuery(params)}`);
  return { items: result.data, nextCursor: result.nextCursor };
}