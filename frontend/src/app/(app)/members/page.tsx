"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";

import { useRequireOrg } from "@/lib/session-context";
import { membersApi } from "@/lib/resources";
import { messageFromError } from "@/lib/api-error";
import type { Member, MembershipRole } from "@/lib/types";
import { Alert, Badge, Button, Card, EmptyState, Field, Input, PageHeader, Select } from "@/components/ui";
import { QueryStates } from "@/components/query-states";
import { useToast } from "@/components/toast";
import { formatDateTime } from "@/lib/utils";

// Roles an owner may assign. "owner" is never assigned through the API: an
// organization is created with its first owner and that membership is
// protected from demotion.
const INVITABLE_ROLES: MembershipRole[] = ["admin", "approver", "developer", "viewer"];

// Roles an admin (non-owner) may assign: everything strictly below admin.
const ADMIN_ASSIGNABLE_ROLES: MembershipRole[] = ["approver", "developer", "viewer"];

export default function MembersPage() {
  const { activeOrgId, activeOrg, user } = useRequireOrg();
  const queryClient = useQueryClient();
  const { notify } = useToast();
  const [showForm, setShowForm] = useState(false);

  const isAdmin = activeOrg?.role === "owner" || activeOrg?.role === "admin";

  const query = useQuery({ queryKey: ["members", activeOrgId], queryFn: () => membersApi.list(activeOrgId) });

  const invalidate = () => queryClient.invalidateQueries({ queryKey: ["members", activeOrgId] });

  const updateRole = useMutation({
    mutationFn: ({ id, role }: { id: string; role: MembershipRole }) => membersApi.updateRole(activeOrgId, id, role),
    onSuccess: () => {
      notify("Role updated.");
      invalidate();
    },
    onError: (err) => notify(messageFromError(err), "error"),
  });

  const remove = useMutation({
    mutationFn: (id: string) => membersApi.remove(activeOrgId, id),
    onSuccess: () => {
      notify("Member removed.");
      invalidate();
    },
    onError: (err) => notify(messageFromError(err), "error"),
  });

  return (
    <>
      <PageHeader
        title="Members"
        description="Manage who can access this organization and their roles."
        actions={isAdmin && (
          <Button onClick={() => setShowForm((open) => !open)}>
            <Plus className="size-4" aria-hidden /> Add member
          </Button>
        )}
      />

      {showForm && (
        <AddMemberForm
          orgId={activeOrgId}
          isOwner={activeOrg?.role === "owner"}
          onDone={() => {
            setShowForm(false);
            invalidate();
            notify("Member added.");
          }}
        />
      )}

      <div className="mt-6">
        <QueryStates
          isLoading={query.isLoading}
          error={query.error}
          isEmpty={query.data?.length === 0}
          empty={<EmptyState title="No members" description="Add an existing user to this organization by email." />}
        >
          <div className="flex flex-col gap-3">
            {query.data?.map((member) => (
              <MemberRow
                key={member.id}
                member={member}
                isAdmin={isAdmin}
                isOwner={activeOrg?.role === "owner"}
                isSelf={member.user_id === user.id}
                onRoleChange={(role) => updateRole.mutate({ id: member.id, role })}
                onRemove={() => remove.mutate(member.id)}
              />
            ))}
          </div>
        </QueryStates>
      </div>
    </>
  );
}

function MemberRow({
  member,
  isAdmin,
  isOwner,
  isSelf,
  onRoleChange,
  onRemove,
}: {
  member: Member;
  isAdmin: boolean;
  isOwner: boolean;
  isSelf: boolean;
  onRoleChange: (role: MembershipRole) => void;
  onRemove: () => void;
}) {
  const ownerProtected = member.role === "owner";
  const canManage = isAdmin && !isSelf && !ownerProtected;
  const assignableRoles = isOwner ? INVITABLE_ROLES : ADMIN_ASSIGNABLE_ROLES;

  return (
    <Card className="flex flex-wrap items-center justify-between gap-3">
      <div className="flex min-w-0 flex-col gap-0.5">
        <span className="flex items-center gap-2 truncate font-medium">
          {member.full_name}
          {isSelf && <Badge tone="neutral">you</Badge>}
        </span>
        <span className="truncate text-sm text-[var(--color-muted)]">{member.email}</span>
        <span className="text-xs text-[var(--color-subtle)]">Joined {formatDateTime(member.joined_at)}</span>
      </div>

      <div className="flex items-center gap-2">
        {canManage ? (
          <Select value={member.role} onChange={(e) => onRoleChange(e.target.value as MembershipRole)} className="w-32">
            {assignableRoles.map((role) => (
              <option key={role} value={role}>{role}</option>
            ))}
            {!assignableRoles.includes(member.role) && <option value={member.role}>{member.role}</option>}
          </Select>
        ) : (
          <Badge tone={member.role === "owner" ? "primary" : member.role === "admin" ? "info" : "neutral"}>
            {member.role}
          </Badge>
        )}

        {canManage && (
          <Button variant="ghost" size="sm" onClick={onRemove}>
            <Trash2 className="size-4" aria-hidden />
          </Button>
        )}
      </div>
    </Card>
  );
}

function AddMemberForm({ orgId, isOwner, onDone }: { orgId: string; isOwner: boolean; onDone: () => void }) {
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<MembershipRole>("viewer");
  const [error, setError] = useState<string | null>(null);

  const mutation = useMutation({
    mutationFn: () => membersApi.add(orgId, { email, role }),
    onSuccess: onDone,
    onError: (err) => setError(messageFromError(err)),
  });

  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        setError(null);
        mutation.mutate();
      }}
      className="card flex flex-col gap-4"
    >
      <h2 className="text-sm font-semibold">Add member</h2>
      <p className="text-xs text-[var(--color-subtle)]">
        The user must already have a registered account. Only an owner may add an admin.
      </p>
      {error && <Alert>{error}</Alert>}
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Email" htmlFor="member-email">
          <Input id="member-email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} required />
        </Field>
        <Field label="Role" htmlFor="member-role">
          <Select id="member-role" value={role} onChange={(e) => setRole(e.target.value as MembershipRole)}>
            <option value="viewer">viewer</option>
            <option value="developer">developer</option>
            <option value="approver">approver</option>
            {isOwner && <option value="admin">admin</option>}
          </Select>
        </Field>
      </div>
      <div className="flex justify-end gap-2">
        <Button type="button" variant="ghost" onClick={onDone}>Cancel</Button>
        <Button type="submit" loading={mutation.isPending}>Add member</Button>
      </div>
    </form>
  );
}