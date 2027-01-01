"use client";

import { useQuery, type UseQueryResult } from "@tanstack/react-query";

import { useRequireOrg } from "@/lib/session-context";

export function useOrgQuery<T>(
  key: string,
  fetcher: (orgId: string) => Promise<T>,
): UseQueryResult<T> {
  const { activeOrgId } = useRequireOrg();
  return useQuery({ queryKey: [key, activeOrgId], queryFn: () => fetcher(activeOrgId) });
}
