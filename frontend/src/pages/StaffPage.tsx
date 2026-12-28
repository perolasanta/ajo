import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Navigate } from "react-router-dom";
import {
  ApiError,
  createRoleChangeProposal,
  createStaff,
  deactivateStaff,
  decideRoleChangeProposal,
  getRoleChangeProposals,
  getNotificationSummary,
  getStaff,
  reactivateStaff,
  request,
  resetStaffPassword,
  updateStaffFullName,
} from "../api/client";
import type { RoleChangeProposal, StaffRecord, StaffRole } from "../api/schema";
import { Badge } from "../ui/Badge";
import { Button } from "../ui/Button";
import { EmptyState, ErrorState, Skeleton } from "../ui/Feedback";
import { PageHeader } from "../ui/PageHeader";
import { Input } from "../ui/Input";
import { Select } from "../ui/Select";

const pageSize = 25;
const proposalStatuses = [
  "pending",
  "approved",
  "rejected",
  "cancelled",
  "expired",
  "all",
] as const;
const roles: StaffRole[] = ["officer", "committee", "treasurer", "admin", "auditor"];
type ProposalStatus = (typeof proposalStatuses)[number];
type Session = { user_id: string; roles: string[] };

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}

function formatDate(value: string): string {
  return new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(
    new Date(value),
  );
}

export default function StaffPage() {
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const actionNeeded = searchParams.get("action") === "needed";
  const userSelectedActionTab = useRef(false);
  const [staffPage, setStaffPage] = useState(1);
  const [proposalPage, setProposalPage] = useState(1);
  const [status, setStatus] = useState<ProposalStatus>("pending");
  const [targetUserId, setTargetUserId] = useState("");
  const [role, setRole] = useState<StaffRole>("officer");
  const [action, setAction] = useState<"add" | "remove">("add");
  const [reason, setReason] = useState("");
  const session = useQuery({
    queryKey: ["session"],
    queryFn: () => request<Session>("/auth/me"),
    retry: false,
  });
  const isAdmin = session.data?.roles.includes("admin") ?? false;
  const staff = useQuery({
    queryKey: ["staff", staffPage],
    queryFn: () => getStaff({ page: staffPage, pageSize }),
    enabled: isAdmin,
    retry: false,
  });
  const summary = useQuery({ queryKey: ["notification-summary"], queryFn: getNotificationSummary });
  const actionCount = summary.data?.role_changes?.awaiting_approval ?? 0;
  useEffect(() => {
    const proposal = searchParams.get("proposal");
    if (proposal && status !== "all") setStatus("all");
  }, [searchParams, status]);
  useEffect(() => {
    if (
      !userSelectedActionTab.current &&
      isAdmin &&
      actionCount > 0 &&
      !searchParams.has("action") &&
      !searchParams.has("proposal")
    ) {
      const next = new URLSearchParams(searchParams);
      next.set("action", "needed");
      setSearchParams(next, { replace: true });
    }
  }, [isAdmin, actionCount, searchParams, setSearchParams]);
  const proposals = useQuery({
    queryKey: ["role-change-proposals", status, proposalPage, actionNeeded],
    queryFn: () =>
      getRoleChangeProposals({
        status,
        page: proposalPage,
        pageSize,
        action: actionNeeded ? "needed" : undefined,
      }),
    enabled: isAdmin,
    retry: false,
  });
  const createProposal = useMutation({
    mutationFn: () =>
      createRoleChangeProposal({
        target_user_id: targetUserId,
        role,
        action,
        reason: reason.trim(),
      }),
    onSuccess: () => {
      setReason("");
      void queryClient.invalidateQueries({ queryKey: ["role-change-proposals"] });
    },
  });
  const proposalAction = useMutation({
    mutationFn: ({
      proposalId,
      decision,
    }: {
      proposalId: string;
      decision: "approve" | "reject" | "cancel";
    }) => decideRoleChangeProposal(proposalId, decision),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["role-change-proposals"] });
      void queryClient.invalidateQueries({ queryKey: ["staff"] });
      void queryClient.invalidateQueries({ queryKey: ["session"] });
    },
  });
  const staffNameUpdate = useMutation({
    mutationFn: ({ userId, fullName }: { userId: string; fullName: string | null }) =>
      updateStaffFullName(userId, fullName),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["staff"] });
    },
  });

  if (session.isPending) return <Skeleton className="h-60" />;
  if (session.isError || !session.data) return <Navigate to="/login" replace />;
  if (!isAdmin) return <Navigate to="/dashboard" replace />;

  const staffTotalPages = Math.max(1, Math.ceil((staff.data?.total ?? 0) / pageSize));
  const proposalTotalPages = Math.max(1, Math.ceil((proposals.data?.total ?? 0) / pageSize));

  return (
    <>
      <PageHeader title="Staff management" breadcrumb="Staff and role-change proposals" />
      {summary.isError && (
        <div className="mb-6">
          <ErrorState
            title="Action counts could not be loaded"
            detail={errorMessage(summary.error, "Please try again.")}
            retry={() => void summary.refetch()}
          />
        </div>
      )}
      <AddStaffBox
        onCreated={() => {
          void queryClient.invalidateQueries({ queryKey: ["staff"] });
          void queryClient.invalidateQueries({ queryKey: ["role-change-proposals"] });
        }}
      />
      <section className="mb-8 rounded-card border border-border bg-surface p-4 sm:p-5">
        <h2 className="font-serif text-xl font-semibold">Propose a role change</h2>
        <p className="mt-1 text-sm text-muted">
          Each proposal changes one role. A different active admin must approve it.
        </p>
        <form
          className="mt-4 grid gap-4 sm:grid-cols-2 xl:grid-cols-4"
          onSubmit={(event) => {
            event.preventDefault();
            createProposal.mutate();
          }}
        >
          <label className="text-sm font-medium">
            Staff member
            <Select
              className="mt-1 min-h-11 w-full"
              required
              value={targetUserId}
              onChange={(event) => setTargetUserId(event.target.value)}
              disabled={staff.isPending || staff.isError || !staff.data?.items.length}
            >
              <option value="" disabled>
                Select a staff member
              </option>
              {staff.data?.items.map((person) => (
                <option key={person.user_id} value={person.user_id}>
                  {person.full_name ? `${person.full_name} (${person.email})` : person.email} (
                  {person.roles.join(", ") || "no role"})
                </option>
              ))}
            </Select>
          </label>
          <label className="text-sm font-medium">
            Role
            <Select
              className="mt-1 min-h-11 w-full"
              value={role}
              onChange={(event) => setRole(event.target.value as StaffRole)}
            >
              {roles.map((value) => (
                <option key={value} value={value}>
                  {value}
                </option>
              ))}
            </Select>
          </label>
          <label className="text-sm font-medium">
            Action
            <Select
              className="mt-1 min-h-11 w-full"
              value={action}
              onChange={(event) => setAction(event.target.value as "add" | "remove")}
            >
              <option value="add">Add role</option>
              <option value="remove">Remove role</option>
            </Select>
          </label>
          <label className="text-sm font-medium sm:col-span-2 xl:col-span-1">
            Reason
            <textarea
              className="mt-1 min-h-11 w-full rounded-control border border-border bg-surface px-3 py-2 text-sm"
              required
              minLength={1}
              maxLength={500}
              value={reason}
              onChange={(event) => setReason(event.target.value)}
            />
          </label>
          {staff.isError && (
            <p className="text-sm text-danger sm:col-span-2 xl:col-span-4" role="alert">
              {errorMessage(staff.error, "Staff could not be loaded.")}
            </p>
          )}
          {createProposal.isError && (
            <p className="text-sm text-danger sm:col-span-2 xl:col-span-4" role="alert">
              {errorMessage(
                createProposal.error,
                "The role-change proposal could not be submitted.",
              )}
            </p>
          )}
          {createProposal.isSuccess && (
            <p className="text-sm text-success sm:col-span-2 xl:col-span-4" role="status">
              Proposal submitted. It remains pending until a different admin reviews it.
            </p>
          )}
          <div className="flex flex-wrap items-center gap-2 sm:col-span-2 xl:col-span-4">
            <Button
              type="submit"
              loading={createProposal.isPending}
              disabled={!targetUserId || staff.isPending || staff.isError}
            >
              Submit proposal
            </Button>
            <span className="text-xs text-muted">
              If only one active admin exists, the server will reject the proposal.
            </span>
          </div>
        </form>
      </section>

      <section className="mb-8">
        <div className="mb-3 flex flex-wrap items-end justify-between gap-3">
          <div>
            <h2 className="font-serif text-xl font-semibold">Staff</h2>
            <p className="mt-1 text-sm text-muted">
              Directory access is restricted to cooperative admins.
            </p>
          </div>
          {staff.data && staff.data.total > 0 && (
            <div className="flex items-center gap-2 text-sm">
              <Button
                variant="secondary"
                size="sm"
                disabled={staffPage <= 1}
                onClick={() => setStaffPage((value) => value - 1)}
              >
                Previous
              </Button>
              <span>
                Page {staffPage} of {staffTotalPages}
              </span>
              <Button
                variant="secondary"
                size="sm"
                disabled={staffPage >= staffTotalPages}
                onClick={() => setStaffPage((value) => value + 1)}
              >
                Next
              </Button>
            </div>
          )}
        </div>
        {staff.isPending && <Skeleton className="h-40" />}
        {staff.isError && (
          <ErrorState
            title="Staff could not be loaded"
            detail={errorMessage(staff.error, "Please try again.")}
            retry={() => void staff.refetch()}
          />
        )}
        {staffNameUpdate.isError && (
          <p className="mb-3 text-sm text-danger" role="alert">
            {errorMessage(staffNameUpdate.error, "Staff name could not be saved.")}
          </p>
        )}
        {staff.data && staff.data.items.length === 0 && (
          <EmptyState
            title="No staff records"
            detail="Staff accounts will appear here when provisioned."
          />
        )}
        {staff.data && staff.data.items.length > 0 && (
          <div className="overflow-hidden rounded-card border border-border bg-surface">
            <div
              className="hidden overflow-x-auto md:block"
              tabIndex={0}
              role="region"
              aria-label="Staff directory table"
            >
              <table className="w-full min-w-[620px] text-left text-sm">
                <thead className="border-b border-border bg-[#FAF9F6] text-[11px] uppercase tracking-[0.12em] text-muted">
                  <tr>
                    <th scope="col" className="px-4 py-3">
                      Staff member
                    </th>
                    <th scope="col" className="px-4 py-3">
                      Roles
                    </th>
                    <th scope="col" className="px-4 py-3">
                      Status
                    </th>
                    <th scope="col" className="px-4 py-3">
                      Created
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {staff.data.items.map((person) => (
                    <tr key={person.user_id} className="border-b border-border last:border-0">
                      <td className="px-4 py-3">
                        <StaffNameCell
                          person={person}
                          saving={staffNameUpdate.isPending}
                          onSave={(userId, fullName) =>
                            staffNameUpdate.mutateAsync({ userId, fullName })
                          }
                        />
                      </td>
                      <td className="px-4 py-3">{person.roles.join(", ") || "No role"}</td>
                      <td className="px-4 py-3">
                        <Badge>{person.status}</Badge>
                      </td>
                      <td className="px-4 py-3 whitespace-nowrap">
                        {formatDate(person.created_at)}
                        <StaffResetPassword person={person} currentUserId={session.data.user_id} />
                        <StaffDeactivate
                          person={person}
                          currentUserId={session.data.user_id}
                          onChanged={() => void staff.refetch()}
                        />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="space-y-3 p-3 md:hidden">
              {staff.data.items.map((person) => (
                <article key={person.user_id} className="rounded-card border border-border p-4">
                  <div className="break-all text-sm font-medium">
                    <StaffNameCell
                      person={person}
                      saving={staffNameUpdate.isPending}
                      onSave={(userId, fullName) =>
                        staffNameUpdate.mutateAsync({ userId, fullName })
                      }
                    />
                  </div>
                  <p className="mt-2 text-sm text-muted">{person.roles.join(", ") || "No role"}</p>
                  <div className="mt-3 flex items-center justify-between gap-3 text-xs text-muted">
                    <Badge>{person.status}</Badge>
                    <span>{formatDate(person.created_at)}</span>
                  </div>
                  <StaffResetPassword person={person} currentUserId={session.data.user_id} />
                  <StaffDeactivate
                    person={person}
                    currentUserId={session.data.user_id}
                    onChanged={() => void staff.refetch()}
                  />
                </article>
              ))}
            </div>
          </div>
        )}
      </section>

      <section>
        <div className="mb-3 flex flex-wrap items-end justify-between gap-3">
          <div>
            <h2 className="font-serif text-xl font-semibold">Role-change proposals</h2>
            <p className="mt-1 text-sm text-muted">
              Actions are revalidated by the server against current roles and proposal state.
            </p>
          </div>
          <div className="flex gap-2" role="group" aria-label="Role proposal list view">
            <Button
              aria-pressed={actionNeeded}
              variant={actionNeeded ? "primary" : "secondary"}
              onClick={() => {
                userSelectedActionTab.current = true;
                const next = new URLSearchParams(searchParams);
                next.set("action", "needed");
                setSearchParams(next);
              }}
            >
              Needs my action{actionCount ? ` (${actionCount})` : ""}
            </Button>
            <Button
              aria-pressed={!actionNeeded}
              variant={!actionNeeded ? "primary" : "secondary"}
              onClick={() => {
                userSelectedActionTab.current = true;
                const next = new URLSearchParams(searchParams);
                next.delete("action");
                setSearchParams(next);
              }}
            >
              All
            </Button>
          </div>
          <label className="text-sm font-medium">
            Status
            <Select
              className="mt-1 min-h-11 min-w-40"
              value={status}
              onChange={(event) => {
                setStatus(event.target.value as ProposalStatus);
                setProposalPage(1);
              }}
            >
              {proposalStatuses.map((value) => (
                <option key={value} value={value}>
                  {value === "all" ? "All statuses" : value}
                </option>
              ))}
            </Select>
          </label>
        </div>
        {proposalAction.isError && (
          <p
            className="mb-3 rounded-control border border-danger/30 p-3 text-sm text-danger"
            role="alert"
          >
            {errorMessage(
              proposalAction.error,
              "The requested action could not be completed. Refresh and review the current proposal state.",
            )}
          </p>
        )}
        {proposals.isPending && <Skeleton className="h-40" />}
        {proposals.isError && (
          <ErrorState
            title="Proposals could not be loaded"
            detail={errorMessage(proposals.error, "Please try again.")}
            retry={() => void proposals.refetch()}
          />
        )}
        {proposals.data && proposals.data.items.length === 0 && (
          <EmptyState
            title={status === "pending" ? "No pending proposals" : "No proposals found"}
            detail="Proposals matching this status will appear here."
          />
        )}
        {proposals.data && proposals.data.items.length > 0 && (
          <>
            <div className="space-y-3">
              {proposals.data.items.map((proposal) => (
                <ProposalCard
                  key={proposal.proposal_id}
                  proposal={proposal}
                  highlighted={
                    actionNeeded || searchParams.get("proposal") === proposal.proposal_id
                  }
                  currentUserId={session.data.user_id}
                  actionPending={proposalAction.isPending}
                  onAction={(decision) =>
                    proposalAction.mutate({ proposalId: proposal.proposal_id, decision })
                  }
                />
              ))}
            </div>
            <div className="mt-4 flex flex-wrap items-center justify-between gap-3 text-sm">
              <span>{proposals.data.total} proposals</span>
              <div className="flex items-center gap-2">
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={proposalPage <= 1}
                  onClick={() => setProposalPage((value) => value - 1)}
                >
                  Previous
                </Button>
                <span>
                  Page {proposalPage} of {proposalTotalPages}
                </span>
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={proposalPage >= proposalTotalPages}
                  onClick={() => setProposalPage((value) => value + 1)}
                >
                  Next
                </Button>
              </div>
            </div>
          </>
        )}
      </section>
    </>
  );
}

function ProposalCard({
  proposal,
  highlighted = false,
  currentUserId,
  actionPending,
  onAction,
}: {
  proposal: RoleChangeProposal;
  highlighted?: boolean;
  currentUserId: string;
  actionPending: boolean;
  onAction: (decision: "approve" | "reject" | "cancel") => void;
}) {
  const pending = proposal.status === "pending";
  const isProposer = proposal.proposer_user_id === currentUserId;
  const isTarget = proposal.target_user_id === currentUserId;
  const canApprove = pending && !isProposer && !(proposal.action === "add" && isTarget);
  return (
    <article
      className={`rounded-card border border-border bg-surface p-4 sm:p-5 ${highlighted ? "ring-2 ring-warning" : ""}`}
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="break-words font-medium">
            {proposal.action === "add" ? "Add" : "Remove"} {proposal.role} ·{" "}
            {proposal.target_email ?? "Unknown user"}
          </h3>
          <p className="mt-1 break-all text-xs text-muted">
            Proposed by {proposal.proposer_display_name}
          </p>
        </div>
        <Badge status={proposal.status}>{proposal.status}</Badge>
      </div>
      <p className="mt-3 whitespace-pre-wrap break-words text-sm">{proposal.reason}</p>
      <dl className="mt-4 grid gap-3 text-xs text-muted sm:grid-cols-2 lg:grid-cols-4">
        <div>
          <dt>Submitted</dt>
          <dd className="mt-1">{formatDate(proposal.created_at)}</dd>
        </div>
        <div>
          <dt>Expires</dt>
          <dd className="mt-1">{formatDate(proposal.expires_at)}</dd>
        </div>
        <div>
          <dt>Decision</dt>
          <dd className="mt-1">
            {proposal.decided_at ? formatDate(proposal.decided_at) : "Awaiting review"}
          </dd>
        </div>
        <div>
          <dt>Approved/rejected by</dt>
          <dd className="mt-1 break-all">
            {proposal.decided_by_display_name ?? "Awaiting review"}
          </dd>
        </div>
      </dl>
      {pending && (
        <div className="mt-4 flex flex-wrap gap-2 border-t border-border pt-3">
          <Button
            size="sm"
            disabled={!canApprove || actionPending}
            onClick={() => onAction("approve")}
          >
            Approve
          </Button>
          <Button
            size="sm"
            variant="secondary"
            disabled={actionPending}
            onClick={() => onAction("reject")}
          >
            Reject
          </Button>
          {isProposer && (
            <Button
              size="sm"
              variant="secondary"
              disabled={actionPending}
              onClick={() => onAction("cancel")}
            >
              Cancel proposal
            </Button>
          )}
          {!canApprove && (
            <span className="self-center text-xs font-medium text-warning">
              {isProposer
                ? "The proposer cannot approve."
                : "The target cannot approve an added role."}
            </span>
          )}
        </div>
      )}
    </article>
  );
}

function StaffNameCell({
  person,
  saving,
  onSave,
}: {
  person: StaffRecord;
  saving: boolean;
  onSave: (userId: string, fullName: string | null) => Promise<unknown>;
}) {
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState(person.full_name ?? "");
  useEffect(() => setValue(person.full_name ?? ""), [person.full_name]);
  if (!editing) {
    return (
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="break-all font-medium">
          {person.full_name?.trim() || "Unnamed user"} ({person.email})
        </span>
        <Button type="button" size="sm" variant="secondary" onClick={() => setEditing(true)}>
          Edit name
        </Button>
      </div>
    );
  }
  return (
    <form
      className="flex flex-wrap items-center gap-2"
      onSubmit={(event) => {
        event.preventDefault();
        void onSave(person.user_id, value.trim() || null)
          .then(() => setEditing(false))
          .catch(() => undefined);
      }}
    >
      <label className="sr-only" htmlFor={`staff-full-name-${person.user_id}`}>
        Full name for {person.email}
      </label>
      <input
        id={`staff-full-name-${person.user_id}`}
        className="min-h-10 rounded-control border border-border bg-surface px-3 py-2"
        maxLength={200}
        value={value}
        onChange={(event) => setValue(event.target.value)}
      />
      <Button type="submit" size="sm" loading={saving} disabled={saving}>
        Save
      </Button>
      <Button
        type="button"
        size="sm"
        variant="secondary"
        disabled={saving}
        onClick={() => {
          setValue(person.full_name ?? "");
          setEditing(false);
        }}
      >
        Cancel
      </Button>
    </form>
  );
}

export function TemporaryPasswordBox({ password }: { password: string }) {
  const [copied, setCopied] = useState(false);
  const [copyError, setCopyError] = useState("");
  return (
    <div className="mt-4 rounded-control border border-warning/40 bg-warning-soft p-3">
      <p className="break-all font-mono text-sm font-semibold">{password}</p>
      <p className="mt-1 text-sm">
        Share this with the person in private. It is shown only once. They must change it at first
        login.
      </p>
      <div className="mt-2 flex items-center gap-2">
        <Button
          type="button"
          size="sm"
          variant="secondary"
          onClick={() => {
            void navigator.clipboard
              .writeText(password)
              .then(() => setCopied(true))
              .catch(() => setCopyError("Copy failed. Please copy it manually."));
          }}
        >
          {copied ? "Copied" : "Copy"}
        </Button>
        {copyError && (
          <span className="text-sm text-danger" role="alert">
            {copyError}
          </span>
        )}
      </div>
    </div>
  );
}

export function AddStaffBox({
  initialTemporaryPassword,
  initialRoleProposal,
  onCreated,
}: {
  initialTemporaryPassword?: string;
  initialRoleProposal?: {
    status: "created" | "not_requested" | "not_possible";
    reason: string | null;
  };
  onCreated?: () => void;
}) {
  const [temporaryPassword, setTemporaryPassword] = useState(initialTemporaryPassword);
  const [roleProposal, setRoleProposal] = useState(initialRoleProposal);
  const create = useMutation({
    mutationFn: (body: { full_name: string; email: string; requested_role?: string }) =>
      createStaff(body),
    onSuccess: (result) => {
      setTemporaryPassword(result.temporary_password);
      setRoleProposal({ status: result.role_proposal, reason: result.role_proposal_reason });
      onCreated?.();
    },
  });
  return (
    <section className="mb-8 rounded-card border border-border bg-surface p-4 sm:p-5">
      <h2 className="font-serif text-xl font-semibold">Add staff</h2>
      <p className="mt-1 text-sm text-muted">
        The new account starts with no role. Choosing a role below only sends a role-change proposal
        for a different admin to approve.
      </p>
      <form
        className="mt-4 grid gap-4 sm:grid-cols-2"
        onSubmit={(event) => {
          event.preventDefault();
          const fields = new FormData(event.currentTarget);
          const requestedRole = String(fields.get("requested_role") ?? "");
          create.mutate({
            full_name: String(fields.get("full_name") ?? "").trim(),
            email: String(fields.get("email") ?? "").trim(),
            ...(requestedRole ? { requested_role: requestedRole } : {}),
          });
        }}
      >
        <label className="text-sm font-medium">
          Full name
          <Input required name="full_name" maxLength={200} autoComplete="name" />
        </label>
        <label className="text-sm font-medium">
          Email
          <Input required name="email" type="email" maxLength={320} autoComplete="email" />
        </label>
        <label className="text-sm font-medium sm:col-span-2">
          Role
          <Select className="mt-1 min-h-11 w-full" name="requested_role" defaultValue="">
            <option value="">No role yet</option>
            {roles.map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </Select>
          <span className="mt-1 block text-sm font-normal text-muted">
            A different admin must approve this role before the person gets access to its pages.
            They can log in and set their password in the meantime.
          </span>
        </label>
        {create.isError && (
          <p className="text-sm text-danger sm:col-span-2" role="alert">
            {errorMessage(create.error, "The staff account could not be created.")}
          </p>
        )}
        <div className="sm:col-span-2">
          <Button type="submit" loading={create.isPending}>
            Add staff
          </Button>
        </div>
      </form>
      {temporaryPassword && <TemporaryPasswordBox password={temporaryPassword} />}
      {roleProposal?.status === "created" && (
        <p className="mt-3 text-sm text-success" role="status">
          Role proposal sent for approval. It appears in the role-change proposals below.
        </p>
      )}
      {roleProposal?.status === "not_possible" && (
        <p className="mt-3 text-sm text-warning" role="status">
          The account was created with no role. The role proposal was not possible:{" "}
          {roleProposal.reason ?? "a different admin is needed to approve it."} Propose the role
          later from this page.
        </p>
      )}
      {roleProposal?.status === "not_requested" && (
        <p className="mt-3 text-sm text-muted" role="status">
          No role was requested. Propose a role later from this page when you are ready.
        </p>
      )}
    </section>
  );
}

export function StaffResetPassword({
  person,
  currentUserId,
  initialConfirming = false,
  initialTemporaryPassword,
}: {
  person: StaffRecord;
  currentUserId: string;
  initialConfirming?: boolean;
  initialTemporaryPassword?: string;
}) {
  const [confirming, setConfirming] = useState(initialConfirming);
  const [temporaryPassword, setTemporaryPassword] = useState(initialTemporaryPassword);
  const reset = useMutation({
    mutationFn: () => resetStaffPassword(person.user_id),
    onSuccess: (result) => {
      setTemporaryPassword(result.temporary_password);
      setConfirming(false);
    },
  });
  if (
    person.user_id === currentUserId ||
    person.roles.includes("admin") ||
    person.status !== "active"
  )
    return null;
  const displayName = person.full_name?.trim()
    ? `${person.full_name.trim()} (${person.email})`
    : person.email;
  return (
    <div className="mt-2">
      {!confirming && !temporaryPassword && (
        <Button type="button" size="sm" variant="secondary" onClick={() => setConfirming(true)}>
          Reset password
        </Button>
      )}
      {confirming && (
        <div className="rounded-control border border-warning/40 bg-warning-soft p-3">
          <p className="text-sm font-medium">Reset password for {displayName}?</p>
          <p className="mt-1 text-sm text-muted">
            Their current password and sessions will stop working.
          </p>
          {reset.isError && (
            <p className="mt-2 text-sm text-danger" role="alert">
              {errorMessage(reset.error, "The password could not be reset.")}
            </p>
          )}
          <div className="mt-2 flex flex-wrap gap-2">
            <Button
              type="button"
              size="sm"
              loading={reset.isPending}
              onClick={() => reset.mutate()}
            >
              Confirm reset
            </Button>
            <Button
              type="button"
              size="sm"
              variant="secondary"
              onClick={() => setConfirming(false)}
            >
              Cancel
            </Button>
          </div>
        </div>
      )}
      {temporaryPassword && <TemporaryPasswordBox password={temporaryPassword} />}
    </div>
  );
}

export function StaffDeactivate({
  person,
  currentUserId,
  initialConfirming = false,
  initialError,
  onChanged,
}: {
  person: StaffRecord;
  currentUserId: string;
  initialConfirming?: boolean;
  initialError?: string;
  onChanged?: () => void;
}) {
  const [confirming, setConfirming] = useState(initialConfirming);
  const deactivate = useMutation({
    mutationFn: () => deactivateStaff(person.user_id),
    onSuccess: () => {
      setConfirming(false);
      onChanged?.();
    },
  });
  const reactivate = useMutation({
    mutationFn: () => reactivateStaff(person.user_id),
    onSuccess: () => onChanged?.(),
  });
  // Never for yourself or the disabled System account.
  if (person.user_id === currentUserId || person.email.toLowerCase() === "system@ajo.invalid")
    return null;
  const displayName = person.full_name?.trim()
    ? `${person.full_name.trim()} (${person.email})`
    : person.email;
  if (person.status !== "active") {
    return (
      <div className="mt-2">
        <Button
          type="button"
          size="sm"
          variant="secondary"
          loading={reactivate.isPending}
          onClick={() => reactivate.mutate()}
        >
          Reactivate
        </Button>
        {(initialError || reactivate.isError) && (
          <p className="mt-2 text-sm text-danger" role="alert">
            {initialError ??
              errorMessage(reactivate.error, "The account could not be reactivated.")}
          </p>
        )}
      </div>
    );
  }
  if (person.roles.includes("admin")) {
    return (
      <p className="mt-2 text-sm text-muted">
        Remove the admin role through a role-change proposal before deactivating this account.
      </p>
    );
  }
  return (
    <div className="mt-2">
      {!confirming && (
        <Button type="button" size="sm" variant="secondary" onClick={() => setConfirming(true)}>
          Deactivate
        </Button>
      )}
      {confirming && (
        <div className="rounded-control border border-warning/40 bg-warning-soft p-3">
          <p className="text-sm font-medium">Deactivate {displayName}?</p>
          <p className="mt-1 text-sm text-muted">
            They will be signed out and can no longer log in. Past records keep their name.
          </p>
          {(initialError || deactivate.isError) && (
            <p className="mt-2 text-sm text-danger" role="alert">
              {initialError ??
                errorMessage(deactivate.error, "The account could not be deactivated.")}
            </p>
          )}
          <div className="mt-2 flex flex-wrap gap-2">
            <Button
              type="button"
              size="sm"
              loading={deactivate.isPending}
              onClick={() => deactivate.mutate()}
            >
              Confirm deactivate
            </Button>
            <Button
              type="button"
              size="sm"
              variant="secondary"
              onClick={() => setConfirming(false)}
            >
              Cancel
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
