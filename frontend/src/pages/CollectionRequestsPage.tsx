import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import {
  ApiError,
  createCollectionRequest,
  getCollectionRequest,
  getCollectionRequests,
  getMemberLoans,
  getMembers,
  request,
  setPaystackSubaccount,
  type CollectionRequest,
} from "../api/client";
import {
  buildCollectionPayload,
  canCreateCollectionRequests,
  canReadCollectionRequests,
  collectionPurposes,
  collectionStatusLabel,
  subaccountLast4,
  validateCollectionDraft,
  type CollectionDraft,
  type CollectionPurpose,
} from "../collectionRequests.mjs";
import { completeAttempt, createAttemptKeyState, getAttemptKey } from "../memberActionForm.mjs";
import { formatKoboAsNaira } from "../paymentForm.mjs";
import { Badge } from "../ui/Badge";
import { Button } from "../ui/Button";
import { Card } from "../ui/Card";
import { Field } from "../ui/Field";
import { EmptyState, ErrorState, ListSkeleton } from "../ui/Feedback";
import { Money } from "../ui/Format";
import { Input } from "../ui/Input";
import { PageHeader } from "../ui/PageHeader";
import { Select } from "../ui/Select";
import { ResponsiveTable, type ResponsiveColumn } from "../ui/Table";

type Session = { user_id: string; roles: string[] };

function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    return error.requestId ? `${error.message} Request ID: ${error.requestId}` : error.message;
  }
  if (error instanceof Error) return error.message;
  return "Please try again.";
}

const expiryFormatter = new Intl.DateTimeFormat("en-GB", {
  day: "numeric",
  month: "short",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
  timeZone: "Africa/Lagos",
});

export function formatExpiry(value: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return `${expiryFormatter.format(date)} WAT`;
}

function purposeLabel(purpose: string): string {
  return collectionPurposes.find((item) => item.value === purpose)?.label ?? purpose;
}

export function CollectionPayDetails({ request: item }: { request: CollectionRequest }) {
  const [copied, setCopied] = useState(false);
  const copyAccountNumber = async () => {
    if (!item.account_number) return;
    try {
      await navigator.clipboard.writeText(item.account_number);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };
  return (
    <div className="rounded-card border border-border bg-bg p-4">
      <h3 className="font-serif text-lg font-semibold">Pay by bank transfer</h3>
      <p className="mt-1 text-sm text-muted">
        {item.member_name} · Member no. {item.member_no} · {purposeLabel(item.purpose)}
      </p>
      <dl className="mt-4 grid gap-3 text-sm sm:grid-cols-2">
        <div>
          <dt className="text-muted">Bank</dt>
          <dd className="font-medium">{item.bank_name ?? "—"}</dd>
        </div>
        <div>
          <dt className="text-muted">Account number</dt>
          <dd className="flex flex-wrap items-center gap-2">
            <span className="font-mono text-base font-semibold tabular-nums">
              {item.account_number ?? "—"}
            </span>
            {item.account_number && (
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => void copyAccountNumber()}
              >
                {copied ? "Copied" : "Copy account number"}
              </Button>
            )}
          </dd>
        </div>
        {item.account_name && (
          <div>
            <dt className="text-muted">Account name</dt>
            <dd className="font-medium">{item.account_name}</dd>
          </div>
        )}
        <div>
          <dt className="text-muted">Amount</dt>
          <dd className="font-medium">
            <Money kobo={item.expected_amount_kobo} />
          </dd>
        </div>
        <div>
          <dt className="text-muted">Request expires</dt>
          <dd className="font-medium">{formatExpiry(item.expires_at)}</dd>
        </div>
        {item.provider_account_expires_at &&
          item.provider_account_expires_at !== item.expires_at && (
            <div>
              <dt className="text-muted">Transfer account expires</dt>
              <dd className="font-medium">{formatExpiry(item.provider_account_expires_at)}</dd>
            </div>
          )}
      </dl>
      {item.checkout_url && (
        <p className="mt-3 text-sm">
          <a className="text-primary underline" href={item.checkout_url}>
            Open payment link
          </a>
        </p>
      )}
      <p className="mt-3 text-sm text-muted">
        The payment appears in Payments as pending after the transfer arrives. A different officer
        or treasurer confirms it.
      </p>
    </div>
  );
}

type FormFields = Omit<CollectionDraft, "roles">;

const emptyDraft: FormFields = { memberId: "", purpose: "savings", loanId: "", amountNaira: "" };

export function CollectionCreateForm({
  roles,
  initialDraft,
  initialError = "",
  onCreated,
}: {
  roles: string[];
  initialDraft?: FormFields;
  initialError?: string;
  onCreated?: (created: CollectionRequest) => void;
}) {
  const canCreate = canCreateCollectionRequests(roles);
  const queryClient = useQueryClient();
  const attemptKeys = useRef(createAttemptKeyState());
  const actionLock = useRef(false);
  const [draft, setDraft] = useState<FormFields>(initialDraft ?? emptyDraft);
  const [memberSearch, setMemberSearch] = useState("");
  const [memberName, setMemberName] = useState("");
  const [formError, setFormError] = useState(initialError);
  const [busy, setBusy] = useState(false);

  const members = useQuery({
    queryKey: ["collection-members", memberSearch],
    queryFn: () => getMembers(memberSearch.trim() || undefined),
    enabled: canCreate,
    retry: false,
  });
  const loans = useQuery({
    queryKey: ["collection-member-loans", draft.memberId],
    queryFn: () => getMemberLoans(draft.memberId, { page: 1, pageSize: 100 }),
    enabled: canCreate && Boolean(draft.memberId) && draft.purpose === "loan_repayment",
    retry: false,
  });
  const loanItems = loans.data?.items.filter((item) => Boolean(item.loan_id)) ?? [];

  if (!canCreate) return null;

  const updateDraft = <Key extends keyof FormFields>(key: Key, value: FormFields[Key]) => {
    setDraft((current) => ({ ...current, [key]: value }));
    completeAttempt(attemptKeys.current, "collection-create");
    setFormError("");
  };

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (busy || actionLock.current) return;
    const validationDraft: CollectionDraft = { ...draft, roles };
    const message = validateCollectionDraft(validationDraft);
    if (message) {
      setFormError(message);
      return;
    }
    actionLock.current = true;
    setBusy(true);
    setFormError("");
    try {
      const created = await createCollectionRequest(
        buildCollectionPayload(validationDraft),
        getAttemptKey(attemptKeys.current, "collection-create"),
      );
      completeAttempt(attemptKeys.current, "collection-create");
      setDraft(emptyDraft);
      setMemberSearch("");
      setMemberName("");
      onCreated?.(created);
      void queryClient.invalidateQueries({ queryKey: ["collection-requests"] });
    } catch (error) {
      // Keep the typed values and the attempt key so a retry is idempotent
      // and cannot double-create the collection request.
      setFormError(errorMessage(error));
    } finally {
      actionLock.current = false;
      setBusy(false);
    }
  };

  return (
    <Card className="mb-6 max-w-3xl">
      <h2 className="font-serif text-xl font-semibold">New collection request</h2>
      <p className="mt-1 text-sm text-muted">
        Create a temporary transfer account for a member payment. It expires after 24 hours.
      </p>
      {formError && (
        <p
          className="mt-4 rounded-control border border-danger/30 bg-danger/5 p-3 text-sm text-danger"
          role="alert"
        >
          {formError}
        </p>
      )}
      <form className="mt-4 space-y-4" onSubmit={(event) => void submit(event)}>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Find a member" helper="Search by member name or number.">
            <Input
              type="search"
              value={memberSearch}
              onChange={(event) => setMemberSearch(event.target.value)}
              placeholder="Search members"
            />
          </Field>
          <Field label="Member" helper={members.isPending ? "Loading members…" : undefined}>
            <Select
              value={draft.memberId}
              disabled={members.isPending || members.isError}
              onChange={(event) => {
                const id = event.target.value;
                const member = members.data?.find((item) => item.id === id);
                updateDraft("memberId", id);
                updateDraft("loanId", "");
                setMemberName(member?.full_name ?? "");
              }}
            >
              <option value="">Choose a member</option>
              {draft.memberId && !members.data?.some((item) => item.id === draft.memberId) && (
                <option value={draft.memberId}>{memberName || "Selected member"}</option>
              )}
              {(members.data ?? []).map((member) => (
                <option key={member.id} value={member.id}>
                  {member.full_name} · {member.member_no}
                </option>
              ))}
            </Select>
          </Field>
        </div>
        {members.isError && (
          <ErrorState
            title="Members could not be loaded"
            detail={errorMessage(members.error)}
            retry={() => void members.refetch()}
          />
        )}
        {!members.isPending && !members.isError && members.data?.length === 0 && (
          <p className="text-sm text-muted" role="status">
            No members found.
          </p>
        )}
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Purpose">
            <Select
              value={draft.purpose}
              onChange={(event) => {
                updateDraft("purpose", event.target.value as CollectionPurpose);
                updateDraft("loanId", "");
              }}
            >
              {collectionPurposes.map((purpose) => (
                <option key={purpose.value} value={purpose.value}>
                  {purpose.label}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Amount (₦)" helper="Use up to two decimal places, for example 1,000.50.">
            <Input
              type="text"
              inputMode="decimal"
              value={draft.amountNaira}
              onChange={(event) => updateDraft("amountNaira", event.target.value)}
              placeholder="1,000.50"
              required
            />
          </Field>
        </div>
        {draft.purpose === "loan_repayment" && (
          <Field
            label="Loan"
            helper={
              !draft.memberId
                ? "Choose a member first."
                : loans.isPending
                  ? "Loading this member's loans…"
                  : undefined
            }
          >
            <Select
              value={draft.loanId}
              disabled={
                !draft.memberId || loans.isPending || loans.isError || loanItems.length === 0
              }
              onChange={(event) => updateDraft("loanId", event.target.value)}
            >
              <option value="">Choose a loan</option>
              {loanItems.map((loan) => (
                <option key={loan.loan_id} value={loan.loan_id ?? ""}>
                  Loan {loan.loan_id?.slice(0, 8)} · {loan.loan_status ?? "loan"}
                  {loan.outstanding_balance_kobo != null
                    ? ` · balance ${formatKoboAsNaira(loan.outstanding_balance_kobo)}`
                    : ""}
                </option>
              ))}
            </Select>
          </Field>
        )}
        {draft.purpose === "loan_repayment" && loans.data && loanItems.length === 0 && (
          <p className="text-sm text-muted" role="status">
            This member has no recorded loans to repay.
          </p>
        )}
        {draft.purpose === "loan_repayment" && loans.isError && (
          <ErrorState
            title="This member's loans could not be loaded"
            detail={errorMessage(loans.error)}
            retry={() => void loans.refetch()}
          />
        )}
        <Button type="submit" loading={busy} disabled={busy}>
          Create collection request
        </Button>
      </form>
    </Card>
  );
}

export function PaystackSubaccountBox({ roles }: { roles: string[] }) {
  const [code, setCode] = useState("");
  const [savedLast4, setSavedLast4] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  if (!roles.includes("admin")) return null;

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (busy) return;
    const trimmed = code.trim();
    if (!trimmed) {
      setError("Enter the Paystack sub-account code.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const result = await setPaystackSubaccount(trimmed);
      setSavedLast4(subaccountLast4(result.subaccount_code));
      setCode("");
    } catch (caught) {
      setError(errorMessage(caught));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card className="mb-6 max-w-3xl">
      <h2 className="font-serif text-xl font-semibold">Paystack sub-account</h2>
      <p className="mt-1 text-sm text-muted">
        Record this cooperative's Paystack sub-account code. Collection payments settle to that
        sub-account. Only the last 4 characters are shown after saving.
      </p>
      {savedLast4 && (
        <p className="mt-4 rounded-control bg-success-soft p-3 text-sm text-success" role="status">
          Sub-account code set ····{savedLast4}
        </p>
      )}
      {error && (
        <p
          className="mt-4 rounded-control border border-danger/30 bg-danger/5 p-3 text-sm text-danger"
          role="alert"
        >
          {error}
        </p>
      )}
      <form
        className="mt-4 flex flex-wrap items-end gap-3"
        onSubmit={(event) => void submit(event)}
      >
        <div className="min-w-64 flex-1">
          <Field label="Sub-account code">
            <Input
              value={code}
              onChange={(event) => setCode(event.target.value)}
              autoComplete="off"
              maxLength={160}
              placeholder="ACCT_…"
            />
          </Field>
        </div>
        <Button type="submit" loading={busy} disabled={busy}>
          Save sub-account code
        </Button>
      </form>
    </Card>
  );
}

const columns: ResponsiveColumn<CollectionRequest>[] = [
  {
    key: "member",
    header: "Member",
    role: "title",
    render: (item) => (
      <div className="min-w-0">
        <Link
          className="font-medium text-primary hover:underline"
          to={`/members/${item.member_id}`}
        >
          {item.member_name}
        </Link>
        <p className="text-xs text-muted">Member no. {item.member_no}</p>
      </div>
    ),
  },
  {
    key: "status",
    header: "Status",
    role: "badge",
    render: (item) => <Badge status={item.status}>{collectionStatusLabel(item.status)}</Badge>,
  },
  {
    key: "amount",
    header: "Amount",
    role: "meta",
    numeric: true,
    render: (item) => <Money kobo={item.expected_amount_kobo} />,
  },
  {
    key: "purpose",
    header: "Purpose",
    role: "meta",
    render: (item) => purposeLabel(item.purpose),
  },
  {
    key: "expires",
    header: "Expires",
    role: "meta",
    render: (item) => formatExpiry(item.expires_at),
  },
  {
    key: "detail",
    header: "Detail",
    role: "meta",
    render: (item) => (
      <Link className="text-primary underline" to={`/collection-requests/${item.id}`}>
        View
      </Link>
    ),
  },
];

function CollectionDetail({ requestId }: { requestId: string }) {
  const detail = useQuery({
    queryKey: ["collection-request", requestId],
    queryFn: () => getCollectionRequest(requestId),
    retry: false,
  });
  return (
    <>
      <p className="mb-4 text-sm">
        <Link className="text-primary underline" to="/collection-requests">
          Back to collection requests
        </Link>
      </p>
      {detail.isPending && (
        <ListSkeleton rows={3} className="h-[88px] w-full" label="Loading collection request" />
      )}
      {detail.isError && (
        <ErrorState
          title="Collection request could not be loaded"
          detail={errorMessage(detail.error)}
          retry={() => void detail.refetch()}
        />
      )}
      {detail.data && (
        <Card className="max-w-3xl">
          <div className="flex flex-wrap items-center gap-3">
            <h2 className="font-serif text-xl font-semibold">
              {detail.data.member_name} · Member no. {detail.data.member_no}
            </h2>
            <Badge status={detail.data.status}>{collectionStatusLabel(detail.data.status)}</Badge>
          </div>
          <dl className="mt-4 grid gap-3 text-sm sm:grid-cols-2">
            <div>
              <dt className="text-muted">Purpose</dt>
              <dd className="font-medium">{purposeLabel(detail.data.purpose)}</dd>
            </div>
            <div>
              <dt className="text-muted">Amount</dt>
              <dd className="font-medium">
                <Money kobo={detail.data.expected_amount_kobo} />
              </dd>
            </div>
            <div>
              <dt className="text-muted">Created by</dt>
              <dd className="font-medium">{detail.data.created_by_name}</dd>
            </div>
            <div>
              <dt className="text-muted">Expires</dt>
              <dd className="font-medium">{formatExpiry(detail.data.expires_at)}</dd>
            </div>
            {detail.data.paid_amount_kobo != null && (
              <div>
                <dt className="text-muted">Paid so far</dt>
                <dd className="font-medium">
                  <Money kobo={detail.data.paid_amount_kobo} />
                </dd>
              </div>
            )}
            {detail.data.failure_reason && (
              <div>
                <dt className="text-muted">Failure reason</dt>
                <dd className="font-medium">{detail.data.failure_reason}</dd>
              </div>
            )}
          </dl>
          <div className="mt-5">
            <CollectionPayDetails request={detail.data} />
          </div>
          {detail.data.payment_id && (
            <p className="mt-4 text-sm">
              Linked payment:{" "}
              <Link className="text-primary underline" to={`/payments/${detail.data.payment_id}`}>
                view in Payments
              </Link>{" "}
              (pending until a different officer or treasurer confirms it)
            </p>
          )}
        </Card>
      )}
    </>
  );
}

export default function CollectionRequestsPage() {
  const { requestId } = useParams();
  const [created, setCreated] = useState<CollectionRequest | null>(null);
  const session = useQuery({
    queryKey: ["session"],
    queryFn: () => request<Session>("/auth/me"),
    retry: false,
  });
  const roles = session.data?.roles ?? [];
  const canRead = canReadCollectionRequests(roles);
  const list = useQuery({
    queryKey: ["collection-requests"],
    queryFn: getCollectionRequests,
    enabled: Boolean(session.data) && canRead && !requestId,
    retry: false,
  });

  return (
    <>
      <PageHeader
        title="Collection requests"
        breadcrumb="Paystack transfer collections for member payments"
      />
      <p className="mb-5 max-w-2xl text-sm text-muted">
        Create a temporary transfer account for a member, then confirm the arriving payment in
        Payments. Admins and auditors can read this list only.
      </p>
      {session.isPending && (
        <ListSkeleton rows={3} className="h-[88px] w-full" label="Loading collection requests" />
      )}
      {session.isError && (
        <ErrorState
          title="Session could not be verified"
          detail="Refresh and try again."
          retry={() => void session.refetch()}
        />
      )}
      {!session.isPending && !session.isError && !canRead && (
        <EmptyState
          title="No access to collection requests"
          detail="Collection requests are available to officers, treasurers, admins and auditors."
        />
      )}
      {!session.isPending && !session.isError && canRead && requestId && (
        <CollectionDetail requestId={requestId} />
      )}
      {!session.isPending && !session.isError && canRead && !requestId && (
        <>
          <CollectionCreateForm roles={roles} onCreated={setCreated} />
          {created && (
            <div className="mb-6 max-w-3xl" role="status">
              <CollectionPayDetails request={created} />
            </div>
          )}
          <PaystackSubaccountBox roles={roles} />
          {list.isPending && (
            <ListSkeleton
              rows={3}
              className="h-[88px] w-full"
              label="Loading collection requests"
            />
          )}
          {list.isError && (
            <ErrorState
              title="Collection requests could not be loaded"
              detail={errorMessage(list.error)}
              retry={() => void list.refetch()}
            />
          )}
          {list.data &&
            (list.data.length === 0 ? (
              <EmptyState
                title="No collection requests yet"
                detail="Collection requests will appear here after an officer or treasurer creates one."
              />
            ) : (
              <ResponsiveTable data={list.data} columns={columns} getRowKey={(item) => item.id} />
            ))}
        </>
      )}
    </>
  );
}
