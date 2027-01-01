"use client";

import type { ReactNode } from "react";

import { ApiError, messageFromError } from "@/lib/api-error";
import { Alert, Spinner } from "@/components/ui";

export function QueryStates({
  isLoading,
  error,
  isEmpty,
  empty,
  children,
}: {
  isLoading: boolean;
  error: unknown;
  isEmpty?: boolean;
  empty?: ReactNode;
  children: ReactNode;
}) {
  if (isLoading) return <Spinner />;

  if (error) {
    const message = (() => {
      if (error instanceof ApiError) {
        if (error.status === 401) return "Your session has expired. Please sign in again.";
        if (error.status === 403) return "You do not have permission to view this resource.";
        if (error.status === 429) return "Too many requests. Please wait a moment and retry.";
      }
      return messageFromError(error);
    })();
    return <Alert>{message}</Alert>;
  }

  if (isEmpty && empty) return <>{empty}</>;

  return <>{children}</>;
}
