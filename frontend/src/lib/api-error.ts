export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly retryAfter: number | null;
  readonly details: unknown;

  constructor(
    status: number,
    message: string,
    options: { code?: string; retryAfter?: number | null; details?: unknown } = {},
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = options.code ?? "unknown_error";
    this.retryAfter = options.retryAfter ?? null;
    this.details = options.details ?? null;
  }

  get isUnauthorized() {
    return this.status === 401;
  }
}

export function messageFromError(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof Error) return error.message;
  return "Something went wrong. Please try again.";
}
