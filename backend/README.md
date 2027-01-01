# AgentOS Backend

AgentOS is an AI Agent Governance and Control Platform. This backend is a
FastAPI + async SQLAlchemy service that manages organizations, agents, tools,
permission grants, policies, approvals, governed tool executions, and an audit
log.

The core guarantee of the platform is: **an agent never executes a tool unless
it has been authenticated, authorized against a deterministic permission and
policy evaluation, and (where required) approved by a human reviewer** — with a
tamper-evident audit trail for every step.

---

## 1. Architecture Overview

```
app/
  main.py                FastAPI app assembly and router registration
  api/v1/
    health.py            Liveness/readiness probe
    endpoints/           HTTP layer (routers, request/response wiring)
  core/
    config.py            Pydantic settings (environment variables)
    database.py          Async engine, session factory, get_db dependency
    dependencies.py      Auth + organization membership dependencies
    pagination.py        Opaque cursor encode/decode + page trimming (see §11)
    rate_limit.py        In-memory request rate limiter + dependencies (see §10)
    scheduler.py         Background stale-execution recovery loop (see §6)
    security/            Password hashing and JWT encode/decode
  models/                SQLAlchemy ORM models (the persistence layer)
  schemas/               Pydantic v2 request/response models (the API contract)
  services/              Business logic (the domain layer)
    runtime_service/     The AI Agent Runtime: conversations, tasks, planning,
                         reasoning loop and approval-aware resumption (see §15)
    execution_service/   The Tool Execution Gateway (see §6)
    approval_service/    Approval request creation, listing and review
    audit_service/       Sanitized audit event writing and retrieval
    analytics_service/   Organization-scoped analytics + agent_metrics rollups (see §18)
    evaluation_service/  MVP evaluation task sets, runs and deterministic scoring (see §18)
    membership_service/  Organization membership management (see §4)
    permission_engine/   Deterministic ALLOW / REQUIRE_APPROVAL / DENY engine
    permission_service/  Permission grant / policy evaluation orchestration
    policy_engine/       Policy rule evaluation
    agent_service/       Agent CRUD
    tool_service.py      Tool CRUD
    auth/                Registration and login
  ai/                    Provider abstraction + Gemini adapter (see §15)
  tools/                 Built-in trusted tool handlers (see §16)
  workers/               Out-of-process handler worker interface (see §9)
migrations/              Alembic migration environment and revisions
tests/                   unit / api / integration test suites
```

### Layering rules

- **Endpoints** only translate HTTP into service calls and map domain
  exceptions to HTTP status codes. They do not contain business logic.
- **Services** own all business rules and database transactions.
- **Models** define the schema; **schemas** define what leaves/enters the API.
- Responses are always produced through a `response_model`, so internal fields
  (for example a tool's raw `configuration`) are never serialized implicitly.

### Data model (high level)

| Table | Purpose |
| --- | --- |
| `users` | Platform identities (hashed passwords only). |
| `organizations` | Tenant boundary. Every domain row is organization-scoped. |
| `organization_memberships` | (organization, user) with `role` in owner/admin/approver/developer/viewer (see §3). |
| `agents` | Registered agents owned by an organization. |
| `tools` | Registered tools: adapter identity (`tool_type`, surfaced as `adapter_key`), `action`, `risk`, `input_schema`, enabled flag (`status`, surfaced as `enabled`), plus non-secret `configuration`. |
| `permission_grants` | (agent, tool, action, resource) → `effect` allow/require_approval/deny. |
| `policies` | Organization policy rules that can further restrict grants. |
| `tool_executions` | One row per execution attempt, including status and decision. |
| `approval_requests` | One row per execution requiring human approval (unique per execution). |
| `conversations` | Organization-scoped conversation bound to one agent (see §15). |
| `conversation_messages` | Persisted **user-facing** messages only (user/assistant/system/tool). |
| `agent_tasks` | One row per submitted instruction and its reasoning-loop state (see §15). |
| `agent_task_tool_calls` | Safe tool-call metadata per task (no arguments or raw output). |
| `audit_events` | Append-only, sanitized audit log. |
| `agent_metrics` | Daily per-agent rollup (`runs`/`failures`/`denials`, token totals, nullable cost + pricing provenance) — see §18. |
| `evaluation_task_sets` / `evaluation_cases` | Named evaluation task sets and their ordered cases — see §18. |
| `evaluation_runs` / `evaluation_results` | One row per evaluation run and per-case scored result (automated vs. human) — see §18. |

---

## 2. Authentication Flow

1. **Register** — `POST /api/v1/auth/register` creates a `users` row with an
   Argon2 password hash (`pwdlib[argon2]`). Plaintext passwords are never
   stored or logged.
2. **Login** — `POST /api/v1/auth/login` verifies the password and returns a
   signed JWT (`ACCESS_TOKEN_EXPIRE_MINUTES`, default 30).
3. **Authenticated requests** — the client sends `Authorization: Bearer <jwt>`.
   `get_current_user` (in `app/core/dependencies.py`) decodes and validates the
   JWT, loads the `User`, and rejects missing/invalid tokens or inactive users
   with `401`.
4. **Tenant scoping** — routes are nested under `/organizations/{organization_id}`.
   `get_current_organization_membership` requires an **active membership** for
   the caller in that organization; non-members receive `404` (the organization
   is not revealed to exist).
5. **Administrative routes** — `get_current_organization_admin` additionally
   requires `role in {owner, admin}`, otherwise `403`. Used by audit-log access
   and stale-execution recovery.

Token verification failure never distinguishes between "expired", "malformed",
and "unknown user" — all return the same `401` to avoid information leaks.

---

## 3. Organization & Permission Model

- **Tenant isolation**: every execution, approval, audit event, agent, tool,
  grant and policy query is filtered by `organization_id`. There is no endpoint
  that can read or mutate another organization's rows.
- **Roles** (Blueprint §6.2): a single authoritative matrix in
  `app/core/rbac.py` maps the five roles to six capabilities. Endpoints and
  services never test roles directly — they ask for a `Capability` through
  `require_capability(...)`, and every check **fails closed** (an unknown role
  grants nothing).

  | Role | View | Run agents | Edit registry | Edit grants/policies | Decide approvals | Manage members |
  | --- | --- | --- | --- | --- | --- | --- |
  | `owner` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
  | `admin` | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
  | `approver` | ✓ | | | | ✓ | |
  | `developer` | ✓ | ✓ | ✓ | | | |
  | `viewer` | ✓ | | | | | |

  - `viewer`: read-only; no mutations and no execution.
  - `developer`: builds and runs agents/tools, but cannot edit grants/policies,
    decide approvals or manage members.
  - `approver`: approval decisions only.
  - `owner`/`admin`: organization management. `admin` may manage members, but
    only strictly below its own privilege level (see §4).
- **Ownership**: an agent/tool created in organization A can never be referenced
  from organization B; resource loading validates organization ownership before
  anything else.
- **Self-review prevention**: a reviewer may not review an approval they
  themselves requested.

### Permission grants

A `permission_grants` row binds `(agent_id, tool_name, action, resource_pattern)`
to an `effect` of `allow`, `require_approval`, or `deny`.

### Deterministic effect resolution

`app/services/permission_engine` resolves the effective decision using a fixed
precedence (`allow=0`, `require_approval=1`, `deny=2`). **Policies can only make
the decision stricter, never more permissive.** If any matching rule (grant or
policy) produces a stricter effect, that stricter effect wins. Absence of any
matching grant results in `deny` (default-closed).

---

## 4. Organization Membership Management

Implemented in `app/services/membership_service/` and exposed by
`app/api/v1/endpoints/memberships.py`.

### Authorization model

| Action | Required capability | Roles | Additional rules |
| --- | --- | --- | --- |
| List members | `view` | any active member | Any active member. |
| Add a member | `manage_members` | `owner`/`admin` | An actor may only add members with a role strictly below its own privilege level; only an `owner` may add another `admin`. |
| Change a role | `manage_members` | `owner`/`admin` | An actor may only assign roles strictly below its own privilege level. |
| Remove a member | `manage_members` | `owner`/`admin` | An actor may only remove memberships strictly below its own privilege level. |

### Invitation flow

The platform has **no outbound email infrastructure**, so "invite" means
*adding an already-registered user to the organization by email*. The service
looks the target up by email (`func.lower(User.email)`); an unknown address
returns `404`. A membership can therefore **never** be created for an arbitrary
or unverified address, and duplicate memberships are rejected with `409`.

### Escalation and owner protection

- **No self-service escalation** — an `admin` cannot grant `admin` or `owner`;
  only an existing `owner` can. This blocks the classic privilege-escalation
  path where an admin promotes themselves or an accomplice.
- **Owner is protected** — an `owner` membership can never be demoted or
  removed through the API, so an organization can never be left ownerless.
- **No self-modification** — an actor can never change or remove their own
  membership (prevents accidental self-lockout and privilege confusion).
- **Organization isolation** — every lookup is scoped by
  `(organization_id, membership_id)`; a membership id from another
  organization returns `404`. Cross-tenant enumeration is therefore impossible.

### Auditing

Every successful change writes a sanitized audit event:

| Event type | Trigger | Metadata keys |
| --- | --- | --- |
| `membership.created` | Member added (`201`). | `role`, `member_user_id` |
| `membership.role_changed` | Role changed. | `role`, `previous_role`, `member_user_id` |
| `membership.removed` | Member removed. | `role`, `member_user_id` |

Audit events are written in the **same transaction** as the change, so a
membership mutation and its audit record commit or roll back together.

---

## 5. Policy Evaluation

`app/services/policy_engine` evaluates organization policies after grants.
Evaluation is deterministic and side-effect free:

1. Load the active grants for (agent, tool, action) and the resource.
2. Compute the grant effect.
3. Apply each matching policy rule; a policy may upgrade `allow` →
   `require_approval` or `require_approval` → `deny`, but never relax a `deny`.
4. The maximum (strictest) effect is the final decision.

The result is one of:

- `allow` — execute immediately.
- `require_approval` — create an approval request and suspend execution.
- `deny` — block the execution and record a denied audit event.

---

## 6. Execution Lifecycle (Tool Execution Gateway)

Implemented in `app/services/execution_service/gateway.py`. The lifecycle:

1. **Creation & validation** — `POST .../executions` validates the request body
   (Pydantic, `extra="forbid"`), resolves the agent and tool **within the
   caller's organization** and requires both to be active.
2. **Authorization** — the caller must be an active organization member;
   operations are organization-scoped (IDOR-safe).
3. **Idempotency** — the client supplies an `idempotency_key`. A SHA-256
   **fingerprint** is computed over the *normalized, validated* arguments. The
   unique constraint `uq_tool_execution_org_idempotency` on
   `(organization_id, idempotency_key)` guarantees a single row per key. A repeat
   with the same key and same fingerprint returns the original execution; a
   repeat with a *different* fingerprint is a `409` conflict.
4. **Permission & policy evaluation** — the deterministic engine returns
   `allow` / `require_approval` / `deny`.
5. **Routing**:
   - `deny` → execution stored as `blocked`, audited, HTTP `403`.
   - `require_approval` → an `approval_requests` row is created (unique per
     execution); execution stored as `awaiting_approval`; HTTP `202`.
   - `allow` → execution is **atomically claimed**.
6. **Atomic claiming** — the transition to `running` is a conditional
   `UPDATE ... WHERE status = <expected>`. `rowcount` is checked, so two
   concurrent workers can never both claim the same execution. Transaction and
   lock ordering is fixed (membership → approval → execution) to avoid deadlocks.
7. **Trusted handler resolution** — the tool type is mapped to a handler via an
   in-code registry (`TOOL_HANDLER_MAP` + `register_handler`). Handlers are
   **never** imported from database configuration, and no dynamic/`eval`
   execution path exists.
8. **Async execution** — the handler runs with a wall-clock limit
   (`HANDLER_TIMEOUT_SECONDS`). The handler executes **without holding a
   database transaction or lock** open; the connection is released while awaiting
   the handler.
9. **Result validation** — handler output passes through `validate_handler_output`,
   which returns only safe metadata (result type and field count). Raw handler
   output is not persisted or echoed.
10. **State transitions** — `running` → `succeeded` / `failed`, or `blocked`.
    Every terminal transition sets `completed_at`.
11. **Audit consistency** — one sanitized audit event is written per meaningful
    transition (created, denied, approval requested, started, succeeded, failed).
12. **Error handling & recovery** — handler timeout or exception marks the
    execution `failed` with a bounded error code (never a raw traceback). A
    **stale-execution recovery** sweep (`recover_stale_executions`) fails
    executions stuck in `running` past a timeout using a conditional UPDATE, so a
    live worker that already finished is never clobbered.

### Approval lifecycle

- **Creation** — at step 5 when the decision is `require_approval`.
- **Review** — `POST .../approvals/{id}/approve|reject`. Approving moves the
  execution back into a claimable state; rejecting marks it `blocked`/`failed`
  with `approval_rejected`. Review is subject to **separation of duties**
  (see below).
- **Continuation** — `POST .../executions/{id}/continue` re-validates and claims
  the approved execution. If the approval is missing, rejected, or expired the
  request is refused (`403` for blocked/forbidden continuation).
- **Expiry** — approvals past their expiry are marked `expired`; the associated
  execution is blocked and `completed_at` is set.
- **Revocation** — `POST .../approvals/{id}/revoke` marks a `pending` or
  `approved` request `revoked`; a rejected or expired approval cannot be
  continued, and a `consumed` approval cannot be revoked.

#### Separation of duties (Blueprint §6.2)

Approval decisions are segregated and enforced **server-side**, never trusted
from frontend controls. `review_approval_request` fails closed and requires,
in order:

1. **Active membership** — the reviewer must have an *active*
   `organization_memberships` row in the approval's organization. Inactive,
   suspended or removed memberships are rejected (`403`), and a non-member is
   `404`.
2. **Capability** — the reviewer's role must hold the `decide_approvals`
   capability (`owner`, `admin` or `approver`; see §3). Other roles are `403`.
3. **No self-decision on the execution** — the reviewer must not be the user who
   requested the execution (`tool_executions.requested_by`).
4. **No self-decision on the tool call** — the reviewer must not be the user who
   initiated the underlying tool call (`agent_tasks.created_by` for the approval's
   `tool_call_id`).

Rules 3 and 4 apply **regardless of role**, so an `owner` or `admin` cannot
bypass the self-approval restriction through their higher privilege level.
Every lookup is organization-scoped, so an approval can never be decided across
a tenant boundary (`404`). Role and membership changes cannot bypass these
checks because membership escalation is itself blocked (§4). The existing
argument-hash binding, tool-call binding, expiry, revocation and single-use
consumption guarantees are preserved unchanged.

### Automatic stale-execution recovery

A background scheduler (`app/core/scheduler.py`) automatically runs the
stale-execution sweep so recovery no longer depends on an operator calling the
manual `POST .../recover-stale` endpoint.

- **Lifecycle** — started and stopped from the FastAPI lifespan
  (`app/main.py`) when `STALE_RECOVERY_ENABLED` is true; shutdown cancels and
  awaits the loop (graceful). A failed sweep is logged and never tears down the
  scheduler.
- **Configuration** — `STALE_RECOVERY_INTERVAL_SECONDS` (how often to sweep),
  `STALE_RECOVERY_TIMEOUT_SECONDS` (how old a `running` row must be), and
  `STALE_RECOVERY_BATCH` (max rows per sweep).
- **Safe conditional updates** — the sweep performs
  `UPDATE ... WHERE status = 'running' AND started_at < cutoff`; `rowcount`
  determines what changed. An execution that already reached a terminal status
  (`succeeded`/`failed`/`blocked`) is **never** overwritten.
- **Audited** — each recovered execution gets a sanitized audit event.
- **No duplicate schedulers in-process** — `get_scheduler()` returns a
  process-wide singleton and `start()` is idempotent, so one process can never
  host two sweep loops.
- **Multi-process / multi-host safety** — before each sweep the scheduler takes
  a Postgres **advisory lock** (`pg_try_advisory_lock`, key
  `RECOVERY_ADVISORY_LOCK_KEY`). Only one instance performs a given sweep; the
  others skip that cycle. This makes it safe for several workers that share one
  database. It relies on Postgres, not on process-local state; on a
  non-Postgres backend the advisory lock is unavailable and cross-process
  serialization must be supplied by the deployment (see §14 limitations).

---

## 7. API Endpoints

All routes are prefixed with `/api/v1`. All organization routes are nested under
`/organizations/{organization_id}` and require an active membership.

### Health

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| GET | `/health` | none | Liveness probe. |

### Authentication

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| POST | `/auth/register` | none | Create a user. Rate limited (per client IP). |
| POST | `/auth/login` | none | Exchange credentials for a JWT. Rate limited (per client IP). |
| GET | `/auth/me` | user | Current user profile. |

### Members (`/organizations/{org_id}/members`)

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| GET | `` | view | List organization members (no password fields). |
| POST | `` | owner/admin | Add an **existing** user by email with role `admin`/`approver`/`developer`/`viewer`. |
| PATCH | `/{membership_id}` | owner/admin | Change a member's role (strictly below the actor's privilege level). |
| DELETE | `/{membership_id}` | owner/admin | Remove a member (strictly below the actor's privilege level). |

See §4 for the authorization model (escalation controls, owner protection and
audit events).

### Agents (`/organizations/{org_id}/agents`)

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| POST | `` | developer+ | Register an agent. |
| GET | `` | view | List agents. |
| GET | `/{agent_id}` | view | Get an agent. |
| PATCH | `/{agent_id}` | developer+ | Update an agent. |

### Tools (`/organizations/{org_id}/tools`)

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| POST | `` | developer+ | Register a tool. |
| GET | `` | view | List tools. |
| GET | `/{tool_id}` | view | Get a tool. |
| PATCH | `/{tool_id}` | developer+ | Update a tool. |

**Tool schema.** A tool is described by five governance fields (Blueprint §8.2):

| Field | Meaning | Notes |
| --- | --- | --- |
| `adapter_key` | Registered adapter implementation that executes the tool. | Stored as `tool_type`; `tool_type` is accepted as an alias on create/update. Must be a known adapter key, else `422`. |
| `action` | Specific operation the tool exposes. | Must be supported by the adapter for the effective `adapter_key`, else `422`. Defaults to `execute`. |
| `risk` | Risk classification driving authorization/approval. | One of `low`/`medium`/`high`/`critical` (CHECK `ck_tool_valid_risk`). `high`/`critical` escalate an otherwise-`allow` decision to `require_approval`; a `deny` is never relaxed. |
| `input_schema` | JSON-Schema (safe, data-only subset) of accepted arguments. | Validated server-side; enforced against the tool call arguments in the gateway **before** any adapter runs. Defaults to `{}`. |
| `enabled` | Whether the tool may be used. | Stored as `status` (`active`/`disabled`); `enabled` is accepted as an alias. A disabled tool is rejected before adapter invocation. |

Unknown request fields are rejected (`extra="forbid"`). `enabled` and `status` must not disagree. Tool responses also expose the legacy `tool_type`/`status`/`configuration` names, so existing clients keep working.

### Permission grants (`/organizations/{org_id}/permissions`)

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| POST | `` | owner/admin | Create a grant. |
| GET | `` | view | List grants. |
| DELETE | `/{grant_id}` | owner/admin | Revoke a grant. |

### Policies (`/organizations/{org_id}/policies`)

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| POST | `` | owner/admin | Create a policy. |
| GET | `` | view | List policies. |
| GET | `/{policy_id}` | view | Get a policy. |
| PATCH | `/{policy_id}` | owner/admin | Update a policy. |

### Tool executions (`/organizations/{org_id}/executions`)

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| POST | `` | developer+ | Request an execution (idempotent). May return `200`, `202` (awaiting approval) or `403` (denied). Rate limited per user. |
| GET | `` | view | List executions. Filters: `status`, `agent_id`, `tool_id`, `created_after`, `created_before`; `limit` (1–200), `offset` (0–100000), `cursor`. Stable ordering by `created_at DESC, id DESC`. |
| POST | `/recover-stale` | owner/admin | Manual sweep: fail executions stuck in `running` past `older_than_seconds` (60–86400, default 900). Idempotent. Also runs automatically (see §6). |
| GET | `/{execution_id}` | view | Get execution details. |
| POST | `/{execution_id}/continue` | developer+ | Continue an approved execution. |

### Approvals (`/organizations/{org_id}/approvals`)

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| GET | `` | view | List approvals. Optional `status` filter (`pending`/`approved`/`rejected`/`expired`/`revoked`/`consumed`). |
| GET | `/{approval_id}` | view | Get approval details. |
| POST | `/{approval_id}/approve` | owner/admin/approver | Approve. Rate limited per user. Separation of duties enforced server-side (see §6). |
| POST | `/{approval_id}/reject` | owner/admin/approver | Reject. Rate limited per user. Separation of duties enforced server-side (see §6). |
| POST | `/{approval_id}/revoke` | owner/admin/approver | Revoke a pending/approved request. Rate limited per user. |

### Analytics (`/organizations/{org_id}/analytics`) — see §18

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| GET | `` | view | Organization analytics summary for an optional inclusive `from`/`to` date range and optional `agent_id`. Inverted range → `422`. Empty data → empty summary (never sample numbers). |
| GET | `/agent-metrics` | view | Stored `agent_metrics` daily rollups for the org (`from`/`to`/`agent_id`). Empty until a rollup is built. |
| POST | `/agent-metrics/rebuild` | owner/admin | Recompute one day's rollup (`?day=YYYY-MM-DD`). Idempotent (absolute counters). |

### Evaluations (`/organizations/{org_id}/evaluations`) — see §18

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| POST | `/task-sets` | developer+ | Create a named evaluation task set. Duplicate name → `409`. |
| GET | `/task-sets` | view | List task sets (newest first) with `case_count`. `limit`/`offset`/`cursor`. |
| GET | `/task-sets/{task_set_id}` | view | Get one task set. |
| POST | `/task-sets/{task_set_id}/cases` | developer+ | Append a case (deterministic criteria). Max 50 cases per set. |
| GET | `/task-sets/{task_set_id}/cases` | view | List a task set's cases in sequence order. |
| POST | `/task-sets/{task_set_id}/runs` | developer+ | Execute the task set against an agent (`{agent_id}`); persists scored results. |
| GET | `/runs` | view | List evaluation runs (filters: `task_set_id`, `agent_id`; `limit`/`offset`/`cursor`). |
| GET | `/runs/{run_id}` | view | Get a run with its per-case results. |
| POST | `/results/{result_id}/review` | developer+ | Record a **human** review (`{passed, notes?}`). Stored separately from the automated score. |
| GET | `/metrics` | view | Aggregate metrics over persisted runs (`task_set_id`, `agent_id`). |

### Audit log (`/organizations/{org_id}/audit-events`)

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| GET | `` | owner/admin | List sanitized audit events. Filters: `event_type`, `target_type`, `target_id`; `limit` (1–200), `offset`, `cursor`. |

### Conversations (`/organizations/{org_id}/conversations`)

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| POST | `` | developer+ | Create a conversation for an **active** organization agent. |
| GET | `` | view | List conversations. Filters: `agent_id`; `limit` (1–200), `offset`, `cursor`. Stable ordering by `created_at DESC, id DESC`. |
| GET | `/{conversation_id}` | view | Get a conversation. |
| GET | `/{conversation_id}/messages` | view | Retrieve persisted, user-facing history. `limit` (1–200), `offset`, `cursor`. |
| POST | `/{conversation_id}/tasks` | developer+ | Submit an instruction to the conversation's agent. Returns `201`, or `202` when the task paused for approval. Rate limited per user (execution scope). |

### Agent tasks (`/organizations/{org_id}/tasks`)

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| GET | `` | view | List tasks. Filters: `conversation_id`, `status`; `limit` (1–200), `offset`, `cursor`. |
| GET | `/{task_id}` | view | Get a task's status, result and bounded tool-call metadata. |
| POST | `/{task_id}/cancel` | developer+ | Cancel a `pending`/`running`/`awaiting_approval` task. `409` for terminal tasks. Rate limited per user. |
| POST | `/{task_id}/resume` | developer+ | Resume a task paused for approval. `200` on completion, `202` if still paused, `409` if not resumable. Rate limited per user. |

See §15 for the runtime contract and §17 for the frontend integration guide.

### HTTP status conventions

- `200` success · `202` accepted (awaiting approval) · `401` unauthenticated ·
  `403` denied/forbidden · `404` not found (also used to hide cross-tenant
  resources) · `409` conflict (idempotency mismatch, state conflict) ·
  `422` validation error (including an invalid pagination cursor) ·
  `429` rate limit exceeded (with a `Retry-After` header).

---

## 8. Trusted Handler Registration

Tool handlers are trusted, in-process Python coroutines registered in code — not
loaded from the database, not from user input.

```python
from pydantic import BaseModel, ConfigDict
from app.services.execution_service import handlers, resolver

class SearchArguments(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str
    limit: int = 5

async def search_handler(arguments: SearchArguments) -> dict:
    return {"status": "ok"}

handlers.register_handler("search.handler", search_handler, SearchArguments)
resolver.TOOL_HANDLER_MAP["search"] = "search.handler"
```

- The registry validates that a handler is an async callable and that its
  argument model forbids unknown fields.
- `TOOL_HANDLER_MAP` maps a tool **type** to a handler name. Unknown tool types
  fail closed (`ToolHandlerNotFoundError`) — they are never executed.
- `app/tools/__init__.py` registers the five built-in tool handlers at import
  (`register_builtin_handlers()`, idempotent) and populates `TOOL_HANDLER_MAP`
  for the `calculator`, `datetime`, `text`, `web_search` and `http` tool types
  (see §16). The runtime therefore emits tool calls that the gateway can route
  without any per-deployment wiring.
- Handlers run under a wall-clock timeout and **without** an open database
  transaction.

> **Security note:** in-process Python handlers are **not sandboxed**. They run
> with the full privileges of the backend process. Isolation must be provided by
> the deployment (separate process/container, OS-level restrictions, resource
> limits). Do not treat the handler registry as a security boundary for
> untrusted code. See §9 for the out-of-process worker interface.

---

## 9. Worker Isolation (Out-of-Process Handler Execution)

**Assessment.** Trusted in-process handlers run with the full privileges of the
backend process and are **not** a security sandbox. The repository therefore
ships a clean, pluggable worker interface (`app/workers/`) that can dispatch a
handler to a separate process, together with honest documentation of what that
does and does not buy you.

### Dispatcher interface

- `HandlerDispatcher` protocol with `dispatch(handler_name, arguments)`.
- `InProcessDispatcher` — the default; runs the handler coroutine in-process.
- `SubprocessDispatcher` — serializes the task to JSON, runs
  `python -m app.workers.bootstrap` as a child process, and reads one result
  line back over stdout.
- `get_dispatcher()` selects the backend from `WORKER_MODE`
  (`in_process` | `subprocess`); the dispatcher is cached per process.

### Properties

- **Explicit task serialization** — the task is a versioned JSON envelope
  (`app/workers/protocol.py`), size-bounded by `WORKER_MAX_TASK_BYTES` /
  `WORKER_MAX_RESULT_BYTES`.
- **No arbitrary code execution** — the task carries a *handler name*, resolved
  against the in-code registry. The child imports only the module named by
  `WORKER_HANDLERS_MODULE` (trusted, deployment-controlled) and can never
  import or `eval` anything supplied in a task payload.
- **Permission checks before dispatch** — the execution gateway performs the
  full authorization / permission / policy evaluation *before* dispatch; the
  worker never makes an authorization decision.
- **Timeouts** — `WORKER_TIMEOUT_SECONDS` bounds each task; on expiry the child
  is terminated and a `TimeoutError` is raised.
- **Cancellation** — cancelling the awaiting coroutine terminates the child.
- **Safe result transport** — the result travels as one sentinel-framed JSON
  line (`__AGENTOS_WORKER_RESULT__`); only validated, safe metadata is
  persisted.
- **Durable execution state** — execution status lives in the database and is
  updated with the same conditional transitions as before; the worker holds no
  authoritative state.
- **Resource limits (best effort)** — on POSIX, `WORKER_MEMORY_LIMIT_MB` and
  `WORKER_CPU_TIME_LIMIT_SECONDS` are applied via `setrlimit` in the child. On
  platforms without `setrlimit` (for example Windows) they are ignored.

### What this is NOT

A child process is **not** a security sandbox. It shares the host kernel, the
filesystem, the environment and (by default) the network. It bounds blast radius
and resource use; it does **not** contain a malicious handler.

Running genuinely untrusted code requires infrastructure that is **not** present
in this repository, for example:

- a container/VM/job runner with a seccomp/AppArmor policy and no host mounts;
- a dedicated low-privilege OS user with dropped capabilities;
- network egress controls;
- a syscall-filtered sandbox (for example gVisor/Firecracker);
- a separate worker deployment with its own credentials.

The dispatcher interface is the seam to plug such a runner in without changing
the gateway.

---

## 10. Rate Limiting

`app/core/rate_limit.py` implements a **fixed-window, in-memory, per-process**
limiter and exposes FastAPI dependencies. Sensitive endpoints opt in:

| Endpoint | Scope | Identity | Config |
| --- | --- | --- | --- |
| `POST /auth/register`, `POST /auth/login` | `auth` | client IP | `RATE_LIMIT_AUTH_MAX_REQUESTS` / `RATE_LIMIT_AUTH_WINDOW_SECONDS` |
| `POST .../executions` | `execution` | user id | `RATE_LIMIT_EXECUTION_MAX_REQUESTS` / `RATE_LIMIT_EXECUTION_WINDOW_SECONDS` |
| `POST .../approvals/{id}/approve` / `reject` | `approval` | user id | `RATE_LIMIT_APPROVAL_MAX_REQUESTS` / `RATE_LIMIT_APPROVAL_WINDOW_SECONDS` |

- Global switch: `RATE_LIMIT_ENABLED`. A non-positive limit or window disables
  that scope.
- Exceeding a limit returns `429` with a `Retry-After` header.
- Unauthenticated endpoints are keyed by client IP; authenticated endpoints by
  user id, so one noisy user cannot exhaust another user's budget.

> **Documented limitation — this is NOT distributed.** The limiter stores
> counters in process memory. With more than one backend process (multiple
> uvicorn workers, multiple pods/hosts, or a load-balancer fan-out) each process
> enforces the limit **independently**, so the effective limit is
> `limit × number_of_processes`, and IP-based limits are skewed by proxies unless
> `X-Forwarded-For` is handled at the edge. For a correct, coordinated limit in a
> distributed deployment, replace `InMemoryRateLimiter` with a shared backend
> (for example Redis `INCR`+`EXPIRE`, or a gateway / service mesh) behind the
> same `client_rate_limit` / `user_rate_limit` dependency interface. **This
> repository does not ship a distributed rate limiter and does not claim one.**

---

## 11. Cursor-Based Pagination

Execution and audit listings support opaque cursor pagination on top of the
existing `limit`/`offset` (which remain for backward compatibility).

- **Ordering** — `created_at DESC, id DESC`. Because `id` is unique this is a
  **total order**, so pagination is stable even when many rows share a
  timestamp.
- **Cursor** — a base64url-encoded JSON `{created_at, id}` of the last row on
  the page (`app/core/pagination.py`). It is opaque and deterministic.
- **Usage** — pass `?cursor=<value>`; when more rows exist the next cursor is
  returned in the `X-Next-Cursor` response header. When a `cursor` is supplied,
  `offset` is ignored.
- **No duplicates / skips** — the next page uses a strict keyset predicate
  (`created_at < c OR (created_at = c AND id < i)`), so rows are visited exactly
  once across a full walk.
- **Validation** — cursors are length-bounded (`MAX_CURSOR_LENGTH = 512`) and
  structurally validated; a malformed cursor returns `422`. Cursors are
  timezone-aware.
- **Organization-scoped** — cursor pages are applied on top of the organization
  filter, so a cursor cannot be used to read another tenant's rows.
- **Backward compatible** — the response body remains a plain JSON list; `limit`
  and `offset` continue to work unchanged.

---

## 12. Local Setup & Testing

### Prerequisites

- Python 3.13+
- PostgreSQL (a development database and a **separate** test database)
- [`uv`](https://docs.astral.sh/uv/) package manager

### Setup

```powershell
cd backend
uv sync
Copy-Item .env.example .env   # then edit .env with your local values
uv run alembic upgrade head
uv run uvicorn app.main:app --reload
```

Interactive API docs are then available at `http://127.0.0.1:8000/docs`.

### Databases

- `agentos_db` — development/application database.
- `agentos_test_db` — dedicated test database.

The test suite **refuses to run** unless the configured database name is exactly
`agentos_test_db` (enforced in `tests/conftest.py`). Tests never touch
`agentos_db`. Create the test database once:

```powershell
createdb agentos_test_db
$env:AGENTOS_DATABASE_URL = "postgresql+psycopg://user:password@localhost:5432/agentos_test_db"
uv run alembic upgrade head
```

### Running tests and quality checks

```powershell
uv run pytest -q            # unit + api + integration suites
uv run ruff check .         # lint
uv run alembic heads        # expect a single head
uv run alembic current
uv run alembic check        # expect "No new upgrade operations detected."
```

Test suites live in `tests/unit` (pure logic), `tests/api` (HTTP contract and
authorization), and `tests/integration` (database-backed lifecycle, concurrency,
idempotency, approval and recovery behaviour).

---

## 13. Environment Variables

Configuration is provided via environment variables or a `.env` file (see
`app/core/config.py`). **Never commit real secrets.**

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `APP_NAME` | no | `AgentOS` | Display name. |
| `APP_VERSION` | no | `0.1.0` | Version string. |
| `ENVIRONMENT` | no | `development` | Deployment environment label. |
| `DATABASE_URL` | **yes** | — | Async SQLAlchemy URL, e.g. `postgresql+psycopg://USER:PASSWORD@HOST:5432/DBNAME`. |
| `JWT_SECRET_KEY` | **yes** | — | Secret used to sign JWTs. Use a long random value; rotate per environment. |
| `JWT_ALGORITHM` | no | `HS256` | JWT signing algorithm. |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | no | `30` | Access token lifetime in minutes. |
| `HANDLER_TIMEOUT_SECONDS` | no | `30.0` | Wall-clock limit for a trusted tool handler before the execution is marked failed. |
| `RATE_LIMIT_ENABLED` | no | `true` | Master switch for request rate limiting. |
| `RATE_LIMIT_AUTH_MAX_REQUESTS` | no | `10` | Auth requests allowed per window (per client IP). |
| `RATE_LIMIT_AUTH_WINDOW_SECONDS` | no | `60` | Auth rate-limit window. |
| `RATE_LIMIT_EXECUTION_MAX_REQUESTS` | no | `60` | Execution requests allowed per window (per user). |
| `RATE_LIMIT_EXECUTION_WINDOW_SECONDS` | no | `60` | Execution rate-limit window. |
| `RATE_LIMIT_APPROVAL_MAX_REQUESTS` | no | `60` | Approval actions allowed per window (per user). |
| `RATE_LIMIT_APPROVAL_WINDOW_SECONDS` | no | `60` | Approval rate-limit window. |
| `STALE_RECOVERY_ENABLED` | no | `true` | Enable the background stale-execution recovery scheduler. |
| `STALE_RECOVERY_INTERVAL_SECONDS` | no | `300` | How often the recovery sweep runs. |
| `STALE_RECOVERY_TIMEOUT_SECONDS` | no | `900` | Age at which a `running` execution is considered stale. |
| `STALE_RECOVERY_BATCH` | no | `100` | Max executions recovered per sweep. |
| `WORKER_MODE` | no | `in_process` | Handler execution backend: `in_process` or `subprocess`. |
| `WORKER_HANDLERS_MODULE` | no | `` (empty) | Module imported inside the worker process to register trusted handlers. |
| `WORKER_TIMEOUT_SECONDS` | no | `30.0` | Per-task wall-clock timeout enforced by the worker dispatcher. |
| `WORKER_MEMORY_LIMIT_MB` | no | `0` | POSIX `setrlimit` memory cap for the worker (`0` disables). Ignored on Windows. |
| `WORKER_CPU_TIME_LIMIT_SECONDS` | no | `0` | POSIX `setrlimit` CPU-time cap for the worker (`0` disables). Ignored on Windows. |
| `WORKER_MAX_TASK_BYTES` | no | `262144` | Max serialized task payload size. |
| `WORKER_MAX_RESULT_BYTES` | no | `262144` | Max serialized result payload size. |
| `AI_PROVIDER` | no | `gemini` | AI provider backend. Only `gemini` ships (see §15). |
| `GEMINI_API_KEY` | runtime | `` (empty) | Gemini API key. **Secret**; required only to run the live runtime, never for tests. Never logged or returned. |
| `AI_MODEL` | no | `gemini-2.0-flash` | Model identifier passed to the provider. |
| `AI_TIMEOUT_SECONDS` | no | `30.0` | Per-request provider timeout. |
| `AI_MAX_RETRIES` | no | `2` | Retries for transient provider errors (5xx / 429 / network). |
| `AI_RETRY_BACKOFF_SECONDS` | no | `0.5` | Base for exponential retry backoff. |
| `AI_MAX_OUTPUT_TOKENS` | no | `2048` | Max tokens requested from the provider. |
| `AGENT_MAX_ITERATIONS` | no | `8` | Max reasoning iterations per task (see §15). |
| `AGENT_MAX_TOOL_CALLS` | no | `12` | Max tool calls per task. |
| `AGENT_MAX_TASK_DURATION_SECONDS` | no | `120` | Wall-clock budget per task. |
| `AGENT_MAX_MODEL_RESPONSE_BYTES` | no | `32768` | Max accepted model response size. |
| `AGENT_MAX_CONTEXT_MESSAGES` | no | `40` | Max conversation messages added to context. |
| `AGENT_MAX_CONTEXT_BYTES` | no | `65536` | Max bytes of conversation context. |
| `WEB_SEARCH_ENABLED` | no | `false` | Enables the built-in web-search tool (see §16). |
| `WEB_SEARCH_ENDPOINT` | no | `` (empty) | HTTPS search endpoint. Must be HTTPS when enabled. |
| `WEB_SEARCH_API_KEY` | no | `` (empty) | Optional search API key. **Secret**. |
| `WEB_SEARCH_TIMEOUT_SECONDS` | no | `10.0` | Wall-clock timeout for the web-search tool. |
| `WEB_SEARCH_MAX_RESULTS` | no | `5` | Max results requested by the web-search tool. |
| `HTTP_TOOL_TIMEOUT_SECONDS` | no | `10.0` | Wall-clock timeout for the safe HTTP tool. |
| `HTTP_TOOL_MAX_RESPONSE_BYTES` | no | `16384` | Max response body retained by the HTTP tool. |
| `HTTP_TOOL_MAX_REDIRECTS` | no | `3` | Max re-validated redirects followed by the HTTP tool. |
| `HTTP_TOOL_ALLOWED_SCHEMES` | no | `https` | Comma-separated scheme allowlist for the HTTP tool. |
| `HTTP_TOOL_ALLOW_PRIVATE_NETWORKS` | no | `false` | **Keep `false`.** If `true`, SSRF private-IP blocking is disabled. |

`.env.example` (committed) contains placeholder values only:

```env
APP_NAME=AgentOS
APP_VERSION=0.1.0
ENVIRONMENT=development
DATABASE_URL=postgresql+psycopg://USER:PASSWORD@localhost:5432/agentos_db
JWT_SECRET_KEY=replace-with-a-long-random-secret
JWT_ALGORITHM=HS256
ACCESS_TOKEN_EXPIRE_MINUTES=30
HANDLER_TIMEOUT_SECONDS=30

RATE_LIMIT_ENABLED=true
RATE_LIMIT_AUTH_MAX_REQUESTS=10
RATE_LIMIT_AUTH_WINDOW_SECONDS=60
RATE_LIMIT_EXECUTION_MAX_REQUESTS=60
RATE_LIMIT_EXECUTION_WINDOW_SECONDS=60
RATE_LIMIT_APPROVAL_MAX_REQUESTS=60
RATE_LIMIT_APPROVAL_WINDOW_SECONDS=60

STALE_RECOVERY_ENABLED=true
STALE_RECOVERY_INTERVAL_SECONDS=300
STALE_RECOVERY_TIMEOUT_SECONDS=900
STALE_RECOVERY_BATCH=100

WORKER_MODE=in_process
WORKER_HANDLERS_MODULE=
WORKER_TIMEOUT_SECONDS=30
WORKER_MEMORY_LIMIT_MB=0
WORKER_CPU_TIME_LIMIT_SECONDS=0
WORKER_MAX_TASK_BYTES=262144
WORKER_MAX_RESULT_BYTES=262144

# AI Agent Runtime (see §15). GEMINI_API_KEY is a secret; leave blank in the
# committed example and set it only in your local .env.
AI_PROVIDER=gemini
GEMINI_API_KEY=
AI_MODEL=gemini-2.0-flash
AI_TIMEOUT_SECONDS=30
AI_MAX_RETRIES=2
AI_RETRY_BACKOFF_SECONDS=0.5
AI_MAX_OUTPUT_TOKENS=2048

AGENT_MAX_ITERATIONS=8
AGENT_MAX_TOOL_CALLS=12
AGENT_MAX_TASK_DURATION_SECONDS=120
AGENT_MAX_MODEL_RESPONSE_BYTES=32768
AGENT_MAX_CONTEXT_MESSAGES=40
AGENT_MAX_CONTEXT_BYTES=65536

# Built-in tools (see §16).
WEB_SEARCH_ENABLED=false
WEB_SEARCH_ENDPOINT=
WEB_SEARCH_API_KEY=
WEB_SEARCH_TIMEOUT_SECONDS=10
WEB_SEARCH_MAX_RESULTS=5
HTTP_TOOL_TIMEOUT_SECONDS=10
HTTP_TOOL_MAX_RESPONSE_BYTES=16384
HTTP_TOOL_MAX_REDIRECTS=3
HTTP_TOOL_ALLOWED_SCHEMES=https
HTTP_TOOL_ALLOW_PRIVATE_NETWORKS=false
```

---

## 14. Security Properties

- **Tenant isolation**: every query is organization-scoped; cross-tenant access
  returns `404`.
- **IDOR protection**: resources are resolved by `(organization_id, id)` pairs.
- **Role enforcement**: administrative routes require owner/admin, and
  membership changes enforce escalation controls (see §4).
- **Separation of duties**: approval decisions require an active member with the
  `decide_approvals` capability, and the reviewer must not be the execution
  requester or the tool-call initiator — enforced server-side and independent of
  role, so an owner/admin cannot self-approve (see §6).
- **Privilege-escalation prevention**: only an `owner` may grant `admin`/`owner`;
  owners cannot be demoted or removed; actors cannot modify their own
  membership.
- **Input validation**: Pydantic v2 with `extra="forbid"` and length bounds; JSON
  arguments are size-limited (`MAX_ARGUMENT_BYTES = 65536`); pagination cursors
  are length-bounded and structurally validated.
- **SQL injection**: only parameterized SQLAlchemy expressions are used.
- **Safe serialization**: responses go through explicit schemas; raw tool
  `configuration`, arguments, credentials, password hashes and internal
  exception traces are never returned to clients.
- **Secret redaction**: audit metadata is allowlisted and sanitized at write
  time.
- **Handler registration security**: handlers are registered in code; nothing is
  imported or evaluated from database or user input. The out-of-process worker
  resolves a handler *name* against the registry — no arbitrary code execution.
- **No arbitrary code execution**: there is no dynamic import/`eval` path.
- **Timeout & cancellation**: handler execution is bounded; stale `running` rows
  are recoverable automatically; worker tasks can be timed out and cancelled.
- **Transaction boundaries**: external handlers run **without** an open database
  transaction or lock.
- **Auditability**: membership and role changes, approvals and executions are
  audited in the same transaction as the change.
- **No chain-of-thought exposure**: the runtime persists and returns only
  user-facing messages, plans, bounded tool-call metadata and execution status;
  raw model reasoning, raw tool arguments and raw handler output never cross the
  API boundary (see §15).
- **No LLM privilege bypass**: the model may only *propose* a tool call; the
  permission/policy engine and the execution gateway remain the sole authority
  (see §15).
- **SSRF protection**: the built-in HTTP tool blocks private/link-local/
  loopback/reserved addresses, validates every redirect, restricts schemes and
  strips sensitive response headers (see §16).

### Known limitations (see the referenced sections)

- **Rate limiting is single-process** (§10). Not a distributed limiter; requires
  a shared backend for multi-process/multi-host correctness.
- **Worker isolation is process-level, not a sandbox** (§9). Untrusted code
  needs external infrastructure (container/VM/jail).
- **Stale-recovery cross-process serialization relies on Postgres advisory
  locks** (§6). A non-Postgres backend would need an equivalent distributed lock.
- **Live AI runtime requires provider credentials** (§15). The adapter is real,
  but end-to-end provider verification needs a valid `GEMINI_API_KEY`; the test
  suite mocks the provider and is therefore **not** a live provider test.
- **HTTP-tool DNS rebinding** (§16). The destination address is validated
  immediately before the request, but the HTTP client performs its own DNS
  lookup; a hostile DNS server could rebind between validation and connect.
  Full protection requires address pinning, which is not implemented.
- **Runtime executor is in-process** (§15). `submit_task` runs the reasoning
  loop inline; a request that pauses for approval returns `202` immediately, but
  long tool loops occupy a request. A future deployment can move execution onto
  the worker dispatcher (§9).

---

## 15. AI Agent Runtime

The runtime (`app/services/runtime_service/`) turns a user instruction into a
bounded, governed reasoning loop. It is an **orchestration layer on top of the
existing backend** — it reuses authentication, organization membership, the
agent and tool registries, the permission and policy engines, the approval
service, the execution gateway, the audit service and the worker interface. It
introduces **no** parallel execution system and **no** new permission logic.

```
POST .../conversations/{id}/tasks   →  runtime_service.submit_task
    ├── load conversation + agent (org-scoped, must be active)
    ├── persist task row + user message + `task.created` audit event
    └── execute_agent_task  (the reasoning loop)
            ├── build system instruction + bounded transcript
            ├── provider.generate(response_schema=AgentPlan)      ← AI
            ├── validate_plan → tool_call | final
            ├── tool_call: validate args, then
            │       execution_service.execute_tool_request
            │           ├── permission + policy evaluation (ALLOW/DENY/REQUIRE_APPROVAL)
            │           ├── atomic claim → trusted handler (timeout, no open txn)
            │           └── audit event
            ├── observation fed back → loop (bounded)
            └── final → task.succeeded + assistant message + audit event
```

### Provider integration (§15.1)

- **Abstraction** — `app/ai/provider.py` defines the `AIProvider` protocol
  (`generate(...)`) and the immutable `AIResponse` / `TokenUsage` dataclasses.
  The runtime depends only on the protocol, so providers are interchangeable.
- **Adapter** — `app/ai/gemini.py` implements `GeminiProvider` against the
  Gemini REST API. The API key is sent **only** in the `x-goog-api-key` header;
  it never appears in a URL, log line, error message or response body.
- **Selection** — `app/ai/registry.py` resolves the provider: `get_provider()`
  builds the configured adapter, while `set_provider()` / `reset_provider()`
  install and clear a process-wide override used by tests.
- **Configuration** — `AI_PROVIDER`, `AI_MODEL`, `AI_TIMEOUT_SECONDS`,
  `AI_MAX_RETRIES`, `AI_RETRY_BACKOFF_SECONDS`, `AI_MAX_OUTPUT_TOKENS` and the
  secret `GEMINI_API_KEY` (see §13). No secret is ever hardcoded.
- **Timeouts & retries** — each request is bounded by `AI_TIMEOUT_SECONDS`.
  Transient failures (HTTP 429/5xx and network errors) are retried up to
  `AI_MAX_RETRIES` with exponential backoff (`base × 2**attempt`); a timeout
  raises `AIProviderTimeoutError`. Non-transient 4xx responses are not retried.
- **Structured output** — when a `response_schema` is supplied the adapter
  requests `application/json` and validates the payload against the schema,
  raising `AIProviderInvalidResponseError` on a malformed or non-conforming body.
- **Error taxonomy** — `AIProviderError` (base), plus
  `AIProviderConfigurationError`, `AIProviderTimeoutError`,
  `AIProviderUnavailableError` and `AIProviderInvalidResponseError`. These map
  to bounded task error codes (see §15.4) and are never surfaced verbatim.
- **Credentials are never stored with an agent.** An agent row carries no key;
  the provider reads the key from the environment at call time.

> **Live verification requires credentials.** The adapter is real, but
> `GEMINI_API_KEY` is not provisioned in CI. The automated suite mocks only the
> provider (`FakeProvider`); everything else — gateway, permissions, approvals,
> audit — is the real production code. Therefore the runtime is **not claimed to
> be live-tested** against Gemini.

### Reasoning loop (§15.2)

1. The caller submits an instruction to an organization-scoped conversation
   (§15.5); the runtime loads and authorizes the conversation's agent.
2. It persists an `agent_tasks` row and the user message, and writes a
   `task.created` audit event.
3. Each iteration builds a system instruction from the agent and a **bounded**
   transcript (`AGENT_MAX_CONTEXT_MESSAGES` / `AGENT_MAX_CONTEXT_BYTES`).
4. The provider returns a structured `AgentPlan` —
   `{"type":"tool_call","tool":…,"arguments":{…}}` or
   `{"type":"final","response":…}` (an optional `reasoning` field is accepted
   but **discarded**, never stored).
5. `validate_plan` re-validates the plan (unknown fields, control characters and
   oversized arguments are rejected).
6. For a tool call, the runtime validates the arguments against the tool's
   schema, then submits the execution **through the existing execution gateway**.
7. The gateway evaluates permissions/policy and returns `allow` (executed),
   `deny` (blocked) or `require_approval` (paused — see §15.3).
8. Only **safe** handler output (bounded observation text) is fed back to the
   model; raw handler output is never exposed.
9. The loop continues until the model returns a `final` plan or a limit is hit.
10. The final response is persisted as an assistant message and the task is
    finalized (`task.succeeded`) with a sanitized audit event.

### Runtime limits (§15.3)

| Limit | Setting | Default | On breach |
| --- | --- | --- | --- |
| Max reasoning iterations | `AGENT_MAX_ITERATIONS` | 8 | task `failed` (`max_iterations_exceeded`) |
| Max tool calls per task | `AGENT_MAX_TOOL_CALLS` | 12 | task `failed` (`max_tool_calls_exceeded`) |
| Max task duration | `AGENT_MAX_TASK_DURATION_SECONDS` | 120 | task `failed` (`task_timeout`) |
| Max model response size | `AGENT_MAX_MODEL_RESPONSE_BYTES` | 32768 | task `failed` (`model_response_too_large`) |
| Max conversation context | `AGENT_MAX_CONTEXT_MESSAGES` / `AGENT_MAX_CONTEXT_BYTES` | 40 / 65536 | older messages dropped |

Repeated identical tool calls are detected (`tool_loop_detected`), which — with
the iteration cap — makes infinite tool loops impossible. `RuntimeLimits` is
validated on construction, so an out-of-range value fails fast.

### Task and tool-call states (§15.4)

- **Task status**: `pending`, `running`, `awaiting_approval`, `succeeded`,
  `failed`, `cancelled`. `pending`/`running`/`awaiting_approval` are
  cancellable.
- **Tool-call status**: `requested`, `succeeded`, `failed`, `blocked`,
  `denied`, `awaiting_approval`.
- **Bounded terminal error codes**: `task_timeout`,
  `max_iterations_exceeded`, `max_tool_calls_exceeded`, `tool_loop_detected`,
  `provider_timeout`, `provider_unavailable`, `provider_not_configured`,
  `provider_error`, `invalid_model_output`, `model_response_too_large`,
  `invalid_plan`, `approval_rejected`, `approval_expired`. Clients switch on the
  code, never on free-text.

### Conversations and task management (§15.5)

- **Create / list / get** conversations, all organization-scoped and bound to an
  **active** agent. A conversation for another tenant's agent is a `404`; a
  conversation for a disabled agent is a `409`.
- **Submit a task** to a conversation; the response carries the persisted task
  state. `201` normally, `202` when the task paused awaiting approval.
- **Retrieve history** — only safe, user-facing messages (`user`, `assistant`,
  `system`, `tool`) are stored and returned. No chain-of-thought is persisted.
- **Retrieve task status/result** — status, `final_response`, a bounded `plan`
  (`[{step, tool, status}]`) and tool-call **metadata** only (no arguments, no
  raw output).
- **Cancel** a running task — a conditional `UPDATE ... WHERE status IN (...)`
  guarantees a terminal task is never clobbered (`409`).
- **Resume** an interrupted (approval-paused) task — see §15.6.
- **Idempotency** — an optional `idempotency_key` on submission returns the
  original task and never re-runs it.

### Approval-aware reasoning (§15.6)

1. A tool call evaluates to `require_approval`. The runtime records an
   `agent_task_tool_calls` row and the linked execution in `awaiting_approval`,
   sets the task to `awaiting_approval`, writes `task.awaiting_approval`, and
   returns `202` **without executing the tool**.
2. A reviewer approves or rejects through the existing approval endpoints
   (owner/admin/approver, self-review blocked — §6).
3. `POST .../tasks/{id}/resume` continues the task:
   - still-pending approval → `409` (`TaskNotResumableError`);
   - approved → `continue_approved_execution` **re-evaluates permissions** and
     runs the handler; the loop resumes with the observation;
   - rejected → task `failed` (`approval_rejected`);
   - expired → task `failed` (`approval_expired`).
4. Nothing executes before a valid approval, and a tightened policy on
   continuation downgrades the call to `denied` rather than executing it.

### Auditing (§15.7)

The runtime writes sanitized events: `conversation.created`,
`task.created`, `task.started`, `task.awaiting_approval`, `task.resumed`,
`task.succeeded`, `task.failed`, `task.cancelled`, alongside the gateway's
`tool_execution.*` and `approval.*` events. Metadata is restricted to the audit
allowlist (§14) — reasoning, prompts, arguments and results are **never**
recorded.

---

## 16. Built-in Tools

`app/tools/` registers five trusted handlers at import
(`register_builtin_handlers()`), each with a strict `extra="forbid"` input
schema, a validated output schema, and bounded execution. Every one is invoked
only through the execution gateway, so permissions, policies, approvals and
audit events apply uniformly.

| Tool type | Purpose | Input (strict) | Notes |
| --- | --- | --- | --- |
| `calculator` | Safe arithmetic | `expression` | AST-whitelisted evaluation; rejects names, calls, imports, strings, huge exponents, division by zero. No `eval` of arbitrary input. |
| `datetime` | Date/time utility | `operation` (`now`/`parse`/`add`/`diff`) + operands | Timezone-aware; bounded output. |
| `text` | Structured text processing | `operation` (`word_count`/`normalize_whitespace`/`transform_case`/`truncate`/`extract_emails`/`extract_urls`/`split_lines`/`unique_lines`) + `text` | Deterministic, size-bounded. |
| `web_search` | Web search | `query`, `count` | **Disabled by default** (`WEB_SEARCH_ENABLED=false`); requires an **HTTPS** `WEB_SEARCH_ENDPOINT`. |
| `http` | Safe HTTP/API request | `url`, `method`, `headers`, `query`, `json_body`, `body` | SSRF-hardened (below). |

### HTTP tool SSRF protections

- **Scheme allowlist** — only schemes in `HTTP_TOOL_ALLOWED_SCHEMES` (`https`
  by default); credentials embedded in the URL are rejected.
- **Private-IP blocking** — the host is resolved and every address is checked;
  loopback, private, link-local, reserved, multicast, unspecified and
  IPv4-mapped-IPv6 addresses are refused unless
  `HTTP_TOOL_ALLOW_PRIVATE_NETWORKS=true` (keep it `false`).
- **Redirect validation** — redirects are followed manually and re-validated
  (scheme + address) up to `HTTP_TOOL_MAX_REDIRECTS`; a redirect to a private
  address is refused.
- **Bounded I/O** — a wall-clock timeout (`HTTP_TOOL_TIMEOUT_SECONDS`), a capped
  response body (`HTTP_TOOL_MAX_RESPONSE_BYTES`, marked `truncated`), and
  forbidden request headers (`host`, `content-length`, `transfer-encoding`,
  `connection`).
- **Header hygiene** — sensitive response headers (`set-cookie`, etc.) are
  stripped before the result is returned.
- **Known limitation** — DNS rebinding (see §14).

---

## 17. Frontend Integration Guide

This section is the complete runtime API contract for a frontend; no frontend
changes were required in this phase. Every route is under `/api/v1`, nested in
`/organizations/{organization_id}`, and requires `Authorization: Bearer <jwt>`
plus an active membership.

### Endpoints

| Method | Path | Purpose | Success |
| --- | --- | --- | --- |
| POST | `.../conversations` | Create a conversation `{agent_id, title?}`. | `201` |
| GET | `.../conversations` | List conversations (`agent_id`, `limit`, `offset`, `cursor`). | `200` |
| GET | `.../conversations/{conversation_id}` | Get a conversation. | `200` |
| GET | `.../conversations/{conversation_id}/messages` | Retrieve history (`limit`, `offset`, `cursor`). | `200` |
| POST | `.../conversations/{conversation_id}/tasks` | Submit `{instruction, idempotency_key?}`. | `201` / `202` |
| GET | `.../tasks` | List tasks (`conversation_id`, `status`, …). | `200` |
| GET | `.../tasks/{task_id}` | Task status + result + tool-call metadata. | `200` |
| POST | `.../tasks/{task_id}/cancel` | Cancel a running task. | `200` |
| POST | `.../tasks/{task_id}/resume` | Resume an approval-paused task. | `200` / `202` |

Pagination returns the next cursor in the `X-Next-Cursor` response header
(§11). `limit` is `1–200`; `offset` is `0–100000`.

### Key response shapes

```jsonc
// ConversationResponse
{ "id": "…", "organization_id": "…", "agent_id": "…", "created_by": "…",
  "title": "Support", "status": "active", "created_at": "…", "updated_at": "…" }

// ConversationMessageResponse (roles: user | assistant | system | tool)
{ "id": "…", "conversation_id": "…", "role": "assistant",
  "content": "…", "created_at": "…" }

// TaskResponse
{ "id": "…", "organization_id": "…", "conversation_id": "…", "agent_id": "…",
  "status": "succeeded", "final_response": "…", "plan": [ … ],
  "iteration_count": 1, "tool_call_count": 0,
  "error_code": null, "error_message": null,
  "created_at": "…", "started_at": "…", "completed_at": "…" }

// TaskDetailResponse adds bounded tool-call metadata (no arguments, no output)
{ …TaskResponse, "tool_calls": [
  { "id": "…", "tool_name": "calculator", "sequence": 1,
    "status": "succeeded", "execution_id": "…",
    "created_at": "…", "completed_at": "…" } ] }
```

### Driving the UI

1. **Create a conversation** for an active agent, then show its message list.
2. **Submit a task** with a client-generated `idempotency_key` so a retried
   submit never creates a duplicate task.
3. **Branch on the submit status code**:
   - `201` — terminal; read `status` (`succeeded`/`failed`); render
     `final_response` (or `error_code`).
   - `202` — `status == "awaiting_approval"`; show an "awaiting approval" state
     with the pending approval (reviewers use the approvals API in §7).
4. **Poll `GET .../tasks/{task_id}`** for live progress; tool-call `status`
   values describe each step. `409` from `resume` means the approval is still
   pending.
5. **Approve/reject**, then call `POST .../tasks/{task_id}/resume`; the response
   is the updated task (`200` finished, `202` still paused).
6. **Cancel** a running task with `POST .../tasks/{task_id}/cancel`.

### Contract guarantees for the client

- All resources are organization-scoped; cross-tenant ids return `404`.
- Responses never contain chain-of-thought, raw tool arguments, raw handler
  output, credentials or internal exceptions.
- Submissions are rate limited per user (`429` with `Retry-After`).
- Errors are mapped: `401` unauthenticated · `403` denied · `404` not found ·
  `409` conflict/not-resumable · `422` validation.

---

## 18. Analytics & Evaluation

Implemented in `app/services/analytics_service/` and
`app/services/evaluation_service/`, exposed by
`app/api/v1/endpoints/analytics.py` and `.../evaluations.py`. Every figure is
derived from **stored rows** — the platform never fabricates usage, token counts,
prices or scores.

### 18.1 Analytics

`GET .../analytics` (capability `view`) returns one organization-scoped summary,
optionally narrowed by an inclusive `from`/`to` date range and an `agent_id`:

| Section | Contents |
| --- | --- |
| `runs_by_status` | `total`, `succeeded`, `failed`, `denied`, plus `success_rate` / `failure_rate` (nullable when `total == 0`). |
| `decisions_by_effect` | Counts of `allow` / `require_approval` / `deny` permission decisions. |
| `agents` | Per-agent execution counts (and failures/denials). |
| `tools` | Per-tool execution counts. |
| `approvals` | Outcome counts: `pending`/`approved`/`rejected`/`expired`/`revoked`/`consumed`. |
| `trend` | One point per day (`succeeded`/`failed`/`denied`). |
| `tokens` | `input`, `output` and an `available` flag. |
| `cost` | `amount`, `currency`, `source`, `version` — **or `null`**. |

- **Missing data is honest.** If no execution in scope recorded provider usage,
  `tokens.available` is `false` (distinct from "zero tokens"). `cost` is `null`
  unless *every* model in scope has a matching entry in the price table, so an
  estimate is never a silent guess.
- **Pricing is explicit.** `analytics_service/pricing.py` holds an immutable
  `PriceTable` of `(model → per-1K input/output price)` entries with a source and
  version. `DEFAULT_PRICE_TABLE` is intentionally **empty** — AgentOS ships no
  invented vendor prices. Supply real prices (with their source and effective
  version) to enable cost estimates; the currency is carried through to the
  response.
- **Idempotent rollups.** `agent_metrics` stores *absolute* per-day counters and
  is written with `INSERT … ON CONFLICT DO UPDATE`, so rebuilding a day
  (`POST .../analytics/agent-metrics/rebuild`, owner/admin) never double-counts.

Token accounting originates in the runtime: the provider `TokenUsage` captured
during reasoning is persisted on `agent_tasks.input_tokens` / `output_tokens` /
`model`. These columns are nullable, so historical tasks report "unknown" rather
than a fabricated zero.

### 18.2 Evaluation (MVP)

The Blueprint treats evaluation as advanced, so this MVP is deliberately small
and deterministic. It is **distinct** from human review at every layer:

- **Task sets** — a named, org-scoped collection of cases (`POST/GET …/evaluations/task-sets`).
- **Cases** — an instruction plus deterministic criteria: `expected_output`
  (normalized, case-insensitive comparison) and/or `expected_tool_name`
  (`must_call` / `must_succeed`) and/or `expect_denial` (a denial must be observed).
- **Runs** — `POST …/task-sets/{id}/runs` executes each case against one agent
  through the normal runtime and records the **actual** agent output.
- **Scoring** — `scoring.score_case` is pure and deterministic: `passed` (`1.0000`),
  `failed` (`0.0000`) or **`undetermined`** (`null`) when a case has no criteria.
  An errored or uncredited case is never scored as a pass.
- **Persistence** — `evaluation_results` stores `actual_output`, the
  `automated_passed` / `automated_score` / `automated_reason` fields, and the
  separate `human_passed` / `human_notes` / `reviewed_by` fields. A human review
  (`POST …/results/{id}/review`) never overwrites the automated verdict.
- **Metrics** — `GET …/evaluations/metrics` aggregates over persisted runs
  (`runs`, `completed_runs`, `passed`, `failed`, `undetermined`, `pass_rate`,
  `human_reviewed`, `human_passed`).

A model is only ever described as **evaluated** when an `evaluation_runs` row
exists. An empty organization returns an empty metrics document, never a
placeholder score. Automated scoring and human review are reported as separate
counts so the two are never conflated.

### 18.3 Authorization

Reading analytics/evaluations requires `view`. Authoring task sets and cases
requires `edit_registry`. Running an evaluation and recording a human review
requires `run_agents`. Rebuilding metrics requires owner/admin. Every route is
nested under `/organizations/{organization_id}` and requires an active
membership, so non-members receive `404` and cross-organization data is never
returned. Row-level security (`tenant_isolation`) applies to all five new tables
(`agent_metrics`, `evaluation_task_sets`, `evaluation_cases`, `evaluation_runs`,
`evaluation_results`) exactly as it does elsewhere.

---

## 19. Containerization & CI

The backend ships a multi-stage, non-root production image at
[`backend/Dockerfile`](Dockerfile) and is orchestrated by the root
[`compose.yaml`](../compose.yaml). See the root [`README.md`](../README.md) for
the full quick start, environment reference and troubleshooting.

### 19.1 Image design

| Stage | Base | Purpose |
| --- | --- | --- |
| `uv` | `ghcr.io/astral-sh/uv:0.14.0` | Provides the pinned `uv` binary. |
| `builder` | `python:3.13-slim` | `uv sync --frozen --no-dev` against `uv.lock`, then copies the app. |
| `runtime` | `python:3.13-slim` | Ships only `/app` (virtualenv + source) and runs as UID 1001. |

- Dependencies are installed from the committed `uv.lock` with `--frozen`, so
  the image resolves exactly the locked set.
- The `dev` dependency-group (pytest, ruff) is excluded with `--no-dev`, so no
  test tooling reaches production.
- The runtime contains **no `.env`, no database and no secret**; configuration is
  injected at run time.
- The container runs as the unprivileged `agentos` user (UID 1001, no login
  shell) and exposes port `8000`.
- `HEALTHCHECK` probes `GET /api/v1/health` using the bundled interpreter (no
  `curl` needed).

### 19.2 Start command and migrations

```
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

Migrations are **not** part of the entrypoint. They run through the dedicated,
opt-in `migrate` compose service (`alembic upgrade head`, `profiles: ["tools"]`)
so a schema change can never be triggered accidentally by starting a container
against an existing production database:

```bash
docker compose run --rm migrate
```

`migrations/env.py` uses `AGENTOS_DATABASE_URL` when present, otherwise
`settings.DATABASE_URL` — always confirm the target database before migrating.

### 19.3 CI

`.github/workflows/ci.yml` provisions an isolated PostgreSQL 16 service,
installs locked dependencies with `uv`, runs `ruff check app tests migrations`,
applies migrations to an ephemeral database named **`agentos_test_db`**, and runs
`pytest`. It never references `agentos_db` or any production credential, and uses
only a throw-away, test-scoped `JWT_SECRET_KEY`. There is no deploy or publish
job.
