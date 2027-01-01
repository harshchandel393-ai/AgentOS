import { apiGet, apiList, apiRequest, type QueryValue } from "./client";
import type {
  Agent,
  AgentMetric,
  AnalyticsSummary,
  Approval,
  AuditEvent,
  AuthorizationResult,
  Conversation,
  ConversationMessage,
  EvaluationCase,
  EvaluationMetrics,
  EvaluationResult,
  EvaluationRun,
  EvaluationRunDetail,
  EvaluationTaskSet,
  Member,
  PermissionGrant,
  Policy,
  Task,
  TaskDetail,
  Tool,
  ToolExecution,
} from "./types";

const org = (id: string) => `/organizations/${id}`;

// ---- Agents ----
export const agentsApi = {
  list: (orgId: string) => apiGet<Agent[]>(`${org(orgId)}/agents`),
  get: (orgId: string, agentId: string) =>
    apiGet<Agent>(`${org(orgId)}/agents/${agentId}`),
  create: (orgId: string, body: unknown) =>
    apiRequest<Agent>(`${org(orgId)}/agents`, { method: "POST", body }),
  update: (orgId: string, agentId: string, body: unknown) =>
    apiRequest<Agent>(`${org(orgId)}/agents/${agentId}`, { method: "PATCH", body }),
};

// ---- Tools ----
export const toolsApi = {
  list: (orgId: string) => apiGet<Tool[]>(`${org(orgId)}/tools`),
  get: (orgId: string, toolId: string) => apiGet<Tool>(`${org(orgId)}/tools/${toolId}`),
  create: (orgId: string, body: unknown) =>
    apiRequest<Tool>(`${org(orgId)}/tools`, { method: "POST", body }),
  update: (orgId: string, toolId: string, body: unknown) =>
    apiRequest<Tool>(`${org(orgId)}/tools/${toolId}`, { method: "PATCH", body }),
};

// ---- Executions ----
export const executionsApi = {
  list: (orgId: string, params: Record<string, QueryValue> = {}) =>
    apiList<ToolExecution>(`${org(orgId)}/executions`, params),
  get: (orgId: string, id: string) => apiGet<ToolExecution>(`${org(orgId)}/executions/${id}`),
  create: (orgId: string, body: unknown) =>
    apiRequest<ToolExecution>(`${org(orgId)}/executions`, { method: "POST", body }),
  continue: (orgId: string, id: string, body: unknown) =>
    apiRequest<ToolExecution>(`${org(orgId)}/executions/${id}/continue`, {
      method: "POST",
      body,
    }),
  recoverStale: (orgId: string, olderThanSeconds = 900) =>
    apiRequest<{ recovered_count: number }>(
      `${org(orgId)}/executions/recover-stale?older_than_seconds=${olderThanSeconds}`,
      { method: "POST", body: {} },
    ),
};

// ---- Approvals ----
export const approvalsApi = {
  list: (orgId: string, status?: string) =>
    apiGet<Approval[]>(`${org(orgId)}/approvals`, { status }),
  get: (orgId: string, id: string) => apiGet<Approval>(`${org(orgId)}/approvals/${id}`),
  approve: (orgId: string, id: string, comment?: string) =>
    apiRequest<Approval>(`${org(orgId)}/approvals/${id}/approve`, {
      method: "POST",
      body: { comment: comment ?? null },
    }),
  reject: (orgId: string, id: string, comment?: string) =>
    apiRequest<Approval>(`${org(orgId)}/approvals/${id}/reject`, {
      method: "POST",
      body: { comment: comment ?? null },
    }),
};

// ---- Permissions ----
export const permissionsApi = {
  list: (orgId: string, agentId?: string) =>
    apiGet<PermissionGrant[]>(`${org(orgId)}/permissions`, { agent_id: agentId }),
  create: (orgId: string, body: unknown) =>
    apiRequest<PermissionGrant>(`${org(orgId)}/permissions`, { method: "POST", body }),
  revoke: (orgId: string, id: string) =>
    apiRequest<PermissionGrant>(`${org(orgId)}/permissions/${id}`, { method: "DELETE" }),
};

// ---- Policies ----
export const policiesApi = {
  list: (orgId: string, activeOnly = false) =>
    apiGet<Policy[]>(`${org(orgId)}/policies`, { active_only: activeOnly }),
  get: (orgId: string, id: string) => apiGet<Policy>(`${org(orgId)}/policies/${id}`),
  create: (orgId: string, body: unknown) =>
    apiRequest<Policy>(`${org(orgId)}/policies`, { method: "POST", body }),
  update: (orgId: string, id: string, body: unknown) =>
    apiRequest<Policy>(`${org(orgId)}/policies/${id}`, { method: "PATCH", body }),
};

// ---- Members ----
export const membersApi = {
  list: (orgId: string) => apiGet<Member[]>(`${org(orgId)}/members`),
  add: (orgId: string, body: unknown) =>
    apiRequest<Member>(`${org(orgId)}/members`, { method: "POST", body }),
  updateRole: (orgId: string, id: string, role: string) =>
    apiRequest<Member>(`${org(orgId)}/members/${id}`, { method: "PATCH", body: { role } }),
  remove: (orgId: string, id: string) =>
    apiRequest<Member>(`${org(orgId)}/members/${id}`, { method: "DELETE" }),
};

// ---- Audit ----
export const auditApi = {
  list: (orgId: string, params: Record<string, QueryValue> = {}) =>
    apiList<AuditEvent>(`${org(orgId)}/audit-events`, params),
};

// ---- Security Center ----
export const securityApi = {
  events: (orgId: string, params: Record<string, QueryValue> = {}) =>
    apiList<AuditEvent>(`${org(orgId)}/security/events`, params),
};

// ---- Authorization (dry-run) ----
export const authorizeApi = {
  evaluate: (orgId: string, body: unknown) =>
    apiRequest<AuthorizationResult>(`${org(orgId)}/authorize`, {
      method: "POST",
      body,
    }),
};

// ---- Conversations ----
export const conversationsApi = {
  list: (orgId: string, params: Record<string, QueryValue> = {}) =>
    apiList<Conversation>(`${org(orgId)}/conversations`, params),
  get: (orgId: string, id: string) =>
    apiGet<Conversation>(`${org(orgId)}/conversations/${id}`),
  create: (orgId: string, body: unknown) =>
    apiRequest<Conversation>(`${org(orgId)}/conversations`, { method: "POST", body }),
  messages: (orgId: string, id: string, params: Record<string, QueryValue> = {}) =>
    apiList<ConversationMessage>(`${org(orgId)}/conversations/${id}/messages`, params),
  submitTask: (orgId: string, conversationId: string, body: unknown) =>
    apiRequest<Task>(`${org(orgId)}/conversations/${conversationId}/tasks`, {
      method: "POST",
      body,
    }),
};

// ---- Tasks ----
export const tasksApi = {
  list: (orgId: string, params: Record<string, QueryValue> = {}) =>
    apiList<Task>(`${org(orgId)}/tasks`, params),
  get: (orgId: string, id: string) => apiGet<TaskDetail>(`${org(orgId)}/tasks/${id}`),
  cancel: (orgId: string, id: string) =>
    apiRequest<Task>(`${org(orgId)}/tasks/${id}/cancel`, { method: "POST", body: {} }),
  resume: (orgId: string, id: string) =>
    apiRequest<Task>(`${org(orgId)}/tasks/${id}/resume`, { method: "POST", body: {} }),
};

// ---- Analytics ----
export const analyticsApi = {
  summary: (orgId: string, params: Record<string, QueryValue> = {}) =>
    apiGet<AnalyticsSummary>(`${org(orgId)}/analytics`, params),
  agentMetrics: (orgId: string, params: Record<string, QueryValue> = {}) =>
    apiGet<AgentMetric[]>(`${org(orgId)}/analytics/agent-metrics`, params),
  rebuildAgentMetrics: (orgId: string, day: string) =>
    apiRequest<AgentMetric[]>(
      `${org(orgId)}/analytics/agent-metrics/rebuild?day=${day}`,
      { method: "POST", body: {} },
    ),
};

// ---- Evaluations ----
export const evaluationsApi = {
  listTaskSets: (orgId: string, params: Record<string, QueryValue> = {}) =>
    apiList<EvaluationTaskSet>(`${org(orgId)}/evaluations/task-sets`, params),
  getTaskSet: (orgId: string, id: string) =>
    apiGet<EvaluationTaskSet>(`${org(orgId)}/evaluations/task-sets/${id}`),
  createTaskSet: (orgId: string, body: unknown) =>
    apiRequest<EvaluationTaskSet>(`${org(orgId)}/evaluations/task-sets`, {
      method: "POST",
      body,
    }),
  listCases: (orgId: string, taskSetId: string) =>
    apiGet<EvaluationCase[]>(
      `${org(orgId)}/evaluations/task-sets/${taskSetId}/cases`,
    ),
  createCase: (orgId: string, taskSetId: string, body: unknown) =>
    apiRequest<EvaluationCase>(
      `${org(orgId)}/evaluations/task-sets/${taskSetId}/cases`,
      { method: "POST", body },
    ),
  run: (orgId: string, taskSetId: string, agentId: string) =>
    apiRequest<EvaluationRun>(
      `${org(orgId)}/evaluations/task-sets/${taskSetId}/runs`,
      { method: "POST", body: { agent_id: agentId } },
    ),
  listRuns: (orgId: string, params: Record<string, QueryValue> = {}) =>
    apiList<EvaluationRun>(`${org(orgId)}/evaluations/runs`, params),
  getRun: (orgId: string, id: string) =>
    apiGet<EvaluationRunDetail>(`${org(orgId)}/evaluations/runs/${id}`),
  reviewResult: (orgId: string, resultId: string, body: unknown) =>
    apiRequest<EvaluationResult>(
      `${org(orgId)}/evaluations/results/${resultId}/review`,
      { method: "POST", body },
    ),
  metrics: (orgId: string, params: Record<string, QueryValue> = {}) =>
    apiGet<EvaluationMetrics>(`${org(orgId)}/evaluations/metrics`, params),
};
