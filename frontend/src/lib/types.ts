export type AgentType = "research" | "finance" | "email" | "custom";
export type AgentStatus = "active" | "disabled";

export type ToolType =
  | "web_search"
  | "database"
  | "email"
  | "http"
  | "calculator"
  | "datetime"
  | "text"
  | "custom";
export type ToolStatus = "active" | "disabled";
export type ToolRisk = "low" | "medium" | "high" | "critical";

export type PermissionEffect = "allow" | "require_approval" | "deny";
export type PolicyEffect = "require_approval" | "deny";
export type ConditionOperator = "eq" | "in" | "not_in" | "gt";

export type ExecutionStatus =
  | "pending"
  | "running"
  | "blocked"
  | "awaiting_approval"
  | "succeeded"
  | "failed";
export type PermissionDecision = "allow" | "require_approval" | "deny";

export type ApprovalStatus = "pending" | "approved" | "rejected" | "expired";

export type TaskStatus =
  | "pending"
  | "running"
  | "awaiting_approval"
  | "succeeded"
  | "failed"
  | "cancelled";
export type TaskToolCallStatus =
  | "requested"
  | "succeeded"
  | "failed"
  | "blocked"
  | "denied"
  | "awaiting_approval";

export type MembershipRole = "owner" | "admin" | "approver" | "developer" | "viewer";
export type AuditOutcome = "success" | "failure" | "denied" | "pending";
export type ConversationStatus = "active" | "archived";
export type ConversationMessageRole = "user" | "assistant" | "system" | "tool";

export interface User {
  id: string;
  full_name: string;
  email: string;
  is_active: boolean;
  is_verified: boolean;
}

export interface OrganizationSummary {
  id: string;
  name: string;
  slug: string;
  role: MembershipRole;
  is_active: boolean;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
}

export interface Agent {
  id: string;
  organization_id: string;
  name: string;
  description: string | null;
  agent_type: string;
  status: string;
  created_by: string;
}

export interface Tool {
  id: string;
  organization_id: string;
  name: string;
  description: string | null;
  adapter_key: string;
  tool_type: string;
  action: string;
  risk: ToolRisk;
  input_schema: Record<string, unknown>;
  configuration: Record<string, unknown>;
  status: string;
  enabled: boolean;
  created_by: string;
}

export interface PermissionGrant {
  id: string;
  organization_id: string;
  agent_id: string;
  tool_name: string;
  action: string;
  resource_pattern: string;
  effect: PermissionEffect;
  expires_at: string | null;
  revoked_at: string | null;
  created_by: string;
  created_at: string;
}

export interface PolicyCondition {
  field: string;
  operator: ConditionOperator;
  value: unknown;
}

export interface Policy {
  id: string;
  organization_id: string;
  name: string;
  description: string | null;
  effect: PolicyEffect;
  tool_pattern: string;
  resource_pattern: string;
  priority: number;
  conditions: PolicyCondition[];
  is_active: boolean;
  created_by: string;
}

export interface ToolExecution {
  id: string;
  organization_id: string;
  agent_id: string;
  tool_id: string;
  action: string;
  resource: string;
  permission_decision: PermissionDecision;
  permission_reason: string;
  status: ExecutionStatus;
  error_code: string | null;
  error_message: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
}

export interface Approval {
  id: string;
  organization_id: string;
  execution_id: string;
  requested_by: string;
  reviewed_by: string | null;
  status: ApprovalStatus;
  review_comment: string | null;
  expires_at: string;
  reviewed_at: string | null;
  created_at: string;
}

export interface Member {
  id: string;
  organization_id: string;
  user_id: string;
  email: string;
  full_name: string;
  role: MembershipRole;
  is_active: boolean;
  joined_at: string;
  created_at: string;
}

export interface AuditEvent {
  id: string;
  organization_id: string;
  actor_id: string | null;
  event_type: string;
  target_type: string;
  target_id: string | null;
  outcome: AuditOutcome;
  event_metadata: Record<string, unknown>;
  created_at: string;
}

export type AuthorizationDecision = "allow" | "require_approval" | "deny";

export interface AuthorizationResult {
  decision: AuthorizationDecision;
  reason: string;
  dry_run: boolean;
  rule_id: string | null;
  agent_id: string;
  tool_id: string;
  action: string;
  resource: string;
}

export interface Conversation {
  id: string;
  organization_id: string;
  agent_id: string;
  created_by: string;
  title: string | null;
  status: ConversationStatus;
  created_at: string;
  updated_at: string;
}

export interface ConversationMessage {
  id: string;
  conversation_id: string;
  role: ConversationMessageRole;
  content: string;
  created_at: string;
}

export interface TaskToolCall {
  id: string;
  tool_name: string;
  sequence: number;
  status: TaskToolCallStatus;
  execution_id: string | null;
  created_at: string;
  completed_at: string | null;
}

export interface Task {
  id: string;
  organization_id: string;
  conversation_id: string;
  agent_id: string;
  status: TaskStatus;
  final_response: string | null;
  plan: unknown[] | null;
  iteration_count: number;
  tool_call_count: number;
  error_code: string | null;
  error_message: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
}

export interface TaskDetail extends Task {
  tool_calls: TaskToolCall[];
}

// ---- Analytics ----

export interface TokenTotals {
  input: number;
  output: number;
  available: boolean;
}

export interface CostEstimate {
  amount: string;
  currency: string;
  source: string;
  version: string;
}

export interface AgentUsageRow {
  agent_id: string;
  agent_name: string | null;
  runs: number;
  succeeded: number;
  failed: number;
  denials: number;
  input_tokens: number;
  output_tokens: number;
}

export interface ToolUsageRow {
  tool_id: string;
  tool_name: string | null;
  calls: number;
  succeeded: number;
  failed: number;
  denied: number;
}

export interface ApprovalOutcomes {
  total: number;
  pending: number;
  approved: number;
  rejected: number;
  expired: number;
  revoked: number;
  consumed: number;
}

export interface TrendPoint {
  day: string;
  runs: number;
  succeeded: number;
  failed: number;
  denials: number;
  input_tokens: number;
  output_tokens: number;
}

export interface AnalyticsSummary {
  from_date: string | null;
  to_date: string | null;
  total_executions: number;
  succeeded: number;
  failed: number;
  denied: number;
  pending: number;
  running: number;
  awaiting_approval: number;
  success_rate: number | null;
  failure_rate: number | null;
  runs_by_status: Record<string, number>;
  decisions_by_effect: Record<string, number>;
  tokens: TokenTotals;
  cost: CostEstimate | null;
  agents: AgentUsageRow[];
  tools: ToolUsageRow[];
  approvals: ApprovalOutcomes;
  trends: TrendPoint[];
}

export interface AgentMetric {
  organization_id: string;
  agent_id: string;
  day: string;
  runs: number;
  failures: number;
  denials: number;
  input_tokens: number;
  output_tokens: number;
  estimated_cost: string | null;
  price_source: string | null;
  price_version: string | null;
  currency: string | null;
  updated_at: string;
}

// ---- Evaluation ----

export type EvaluationRunStatus = "pending" | "running" | "succeeded" | "failed";

export interface EvaluationTaskSet {
  id: string;
  organization_id: string;
  name: string;
  description: string | null;
  created_by: string;
  created_at: string;
  updated_at: string;
  case_count: number;
}

export interface EvaluationCase {
  id: string;
  task_set_id: string;
  name: string;
  instruction: string;
  expected_output: string | null;
  expected_tool_name: string | null;
  expect_denial: boolean;
  sequence: number;
  created_at: string;
}

export interface EvaluationRun {
  id: string;
  organization_id: string;
  task_set_id: string;
  agent_id: string;
  created_by: string;
  status: EvaluationRunStatus;
  total_cases: number;
  passed_cases: number;
  failed_cases: number;
  error_message: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
}

export interface EvaluationResult {
  id: string;
  run_id: string;
  case_id: string | null;
  case_name: string;
  actual_output: string | null;
  automated_passed: boolean | null;
  automated_score: string | null;
  automated_reason: string | null;
  denied_count: number;
  tool_error_count: number;
  human_passed: boolean | null;
  human_notes: string | null;
  reviewed_by: string | null;
  reviewed_at: string | null;
  created_at: string;
}

export interface EvaluationRunDetail extends EvaluationRun {
  results: EvaluationResult[];
}

export interface EvaluationMetrics {
  runs: number;
  completed_runs: number;
  total_results: number;
  passed: number;
  failed: number;
  undetermined: number;
  pass_rate: number | null;
  human_reviewed: number;
  human_passed: number;
}
