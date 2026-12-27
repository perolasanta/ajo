import createClient from "openapi-fetch";
import type {
  LoanApplicationDetail,
  LoanApplicationPage,
  LoanProduct,
  DisbursementPage,
  DisbursementRecord,
  ReadyDisbursementLoanPage,
  MemberDetail,
  MemberListItem,
  MemberStatementPage,
  MemberLoanPage,
  MemberActivityPage,
  WithdrawalQueuePage,
  PaymentsListPage,
  PaymentRecordBody,
  PaymentRecordResponse,
  PaymentDetail,
  PaymentDecisionBody,
  PaymentDecisionResponse,
  CashReceipt,
  CashOnHandSummary,
  CashDepositBody,
  CashDepositResponse,
  NotificationSummary,
  DashboardSummary,
  PayrollDryRunResponse,
  PayrollImportResponse,
  PayrollPostResponse,
  PayrollRunDetail,
  PayrollRunPage,
  PayrollResolutionResponse,
  PayrollSignOffResponse,
  RoleChangeProposalPage,
  StaffPage,
  DividendRunResponse,
  DividendRunListResponse,
  PrepareDividendRunRequest,
  paths,
} from "./schema";
import type { AuditEventPage, AuditVerification } from "./audit";

const API_BASE = "/api/v1";
const STATE_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    message: string,
    public readonly requestId?: string,
    public readonly code?: string,
  ) {
    super(message);
  }
}

function readableErrorMessage(value: unknown): string | undefined {
  if (typeof value === "string") return value;
  if (!Array.isArray(value)) return undefined;

  const messages = value.flatMap((issue: unknown) => {
    if (typeof issue !== "object" || issue === null || !("msg" in issue)) return [];
    const message = Reflect.get(issue, "msg");
    if (typeof message !== "string") return [];
    const location = Reflect.get(issue, "loc");
    const field = Array.isArray(location)
      ? location
          .slice(1)
          .filter((part): part is string => typeof part === "string")
          .join(".")
          .replaceAll("_", " ")
      : "";
    return [field ? `${field}: ${message}` : message];
  });
  return messages.length > 0 ? messages.join("; ") : undefined;
}

function csrfToken(): string | undefined {
  return document.cookie
    .split("; ")
    .find((cookie) => cookie.startsWith("ajo_csrf="))
    ?.split("=")[1];
}

export const api = createClient<paths>({ baseUrl: API_BASE, credentials: "include" });

api.use({
  onRequest({ request }) {
    if (STATE_METHODS.has(request.method)) {
      const token = csrfToken();
      if (token) request.headers.set("X-CSRF-Token", decodeURIComponent(token));
    }
    return request;
  },
  onResponse({ response }) {
    if (response.status === 401) window.dispatchEvent(new Event("ajo:unauthenticated"));
    return response;
  },
});

export async function ensureCsrf(): Promise<void> {
  const response = await fetch(`${API_BASE}/auth/csrf`, { credentials: "include" });
  if (!response.ok) throw new ApiError(response.status, "Unable to start your session.");
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const method = (init?.method ?? "GET").toUpperCase();
  const headers = new Headers(init?.headers);
  if (STATE_METHODS.has(method)) {
    const token = csrfToken();
    if (token) headers.set("X-CSRF-Token", decodeURIComponent(token));
  }
  const response = await fetch(`${API_BASE}${path}`, { ...init, credentials: "include", headers });
  if (response.status === 401) window.dispatchEvent(new Event("ajo:unauthenticated"));
  if (!response.ok) {
    const errorBody = (await response
      .clone()
      .json()
      .catch(() => null)) as { error?: unknown; detail?: unknown; message?: unknown } | null;
    throw new ApiError(
      response.status,
      response.status === 403
        ? "You do not have permission to view this information."
        : (readableErrorMessage(errorBody?.message) ??
            readableErrorMessage(errorBody?.detail) ??
            readableErrorMessage(errorBody?.error) ??
            "Request failed. Please try again."),
      response.headers.get("X-Request-ID") ?? undefined,
      readableErrorMessage(errorBody?.error),
    );
  }
  return response.json() as Promise<T>;
}

export function getNotificationSummary(): Promise<NotificationSummary> {
  return request<NotificationSummary>("/notifications/summary");
}

async function unwrap<T>(result: { data?: T; response: Response }): Promise<T> {
  if (!result.response.ok || result.data === undefined) {
    throw new ApiError(
      result.response.status,
      result.response.status === 403
        ? "You do not have permission to view this information."
        : "Request failed. Please try again.",
      result.response.headers.get("X-Request-ID") ?? undefined,
    );
  }
  return result.data;
}

export async function getMembers(
  search?: string,
  hasPendingRequest = false,
): Promise<MemberListItem[]> {
  const query = new URLSearchParams();
  if (search) query.set("search", search);
  if (hasPendingRequest) query.set("has_pending_request", "true");
  return request<MemberListItem[]>(`/members?${query.toString()}`);
}

export function getWithdrawalRequests(
  params: { status?: string; mine?: "all" | "needed"; page?: number; pageSize?: number } = {},
): Promise<WithdrawalQueuePage> {
  const query = new URLSearchParams();
  if (params.status) query.set("status", params.status);
  if (params.mine) query.set("mine", params.mine);
  query.set("page", String(params.page ?? 1));
  query.set("page_size", String(params.pageSize ?? 25));
  return request<WithdrawalQueuePage>(`/withdrawal-requests?${query.toString()}`);
}

export type SharePurchaseItem = {
  id: string;
  member_id: string;
  member_name: string;
  shares_count: number;
  unit_price_naira: number;
  amount_kobo: number;
  status: string;
  requested_by: string;
  requester_name: string;
  decided_by?: string | null;
  decision_note?: string | null;
  created_at: string;
  decided_at?: string | null;
  cancelled_at?: string | null;
  journal_entry_id?: string | null;
};

export type SharePurchasePage = {
  items: SharePurchaseItem[];
  page: number;
  page_size: number;
  total: number;
  current_unit_price_naira: number;
};

export type ShareRegisterItem = {
  member_id: string;
  member_name: string;
  shares_held: number;
  value_kobo: number;
  last_purchase_date: string | null;
};

export type ShareRegisterPage = {
  items: ShareRegisterItem[];
  page: number;
  page_size: number;
  total: number;
  total_shares: number;
  members_holding_shares: number;
  total_value_kobo: number;
  current_unit_price_naira: number;
};

export function getSharePurchases(
  params: { status?: string; mine?: "all" | "needed" } = {},
): Promise<SharePurchasePage> {
  const query = new URLSearchParams();
  if (params.status) query.set("status", params.status);
  if (params.mine) query.set("mine", params.mine);
  return request<SharePurchasePage>(`/share-purchases?${query.toString()}`);
}

export function getShareRegister(
  params: { search?: string; page?: number; pageSize?: number } = {},
): Promise<ShareRegisterPage> {
  const query = new URLSearchParams();
  if (params.search) query.set("search", params.search);
  query.set("page", String(params.page ?? 1));
  query.set("page_size", String(params.pageSize ?? 25));
  return request<ShareRegisterPage>(`/share-register?${query.toString()}`);
}

export function requestSharePurchase(body: {
  member_id: string;
  shares_count: number;
}): Promise<{ share_purchase_request_id: string }> {
  return request<{ share_purchase_request_id: string }>("/share-purchases", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function getDividendRuns(
  params: { page?: number; pageSize?: number } = {},
): Promise<DividendRunListResponse> {
  const query = new URLSearchParams();
  query.set("page", String(params.page ?? 1));
  query.set("page_size", String(params.pageSize ?? 25));
  return request<DividendRunListResponse>(`/dividends/runs?${query.toString()}`);
}

export function getDividendRun(runId: string): Promise<DividendRunResponse> {
  return request<DividendRunResponse>(`/dividends/runs/${encodeURIComponent(runId)}`);
}

export function prepareDividendRun(body: PrepareDividendRunRequest): Promise<DividendRunResponse> {
  return request<DividendRunResponse>("/dividends/runs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function approveDividendRun(runId: string): Promise<DividendRunResponse> {
  return request<DividendRunResponse>(`/dividends/runs/${encodeURIComponent(runId)}/approve`, {
    method: "POST",
  });
}

export function rejectDividendRun(runId: string, reason: string): Promise<DividendRunResponse> {
  return request<DividendRunResponse>(`/dividends/runs/${encodeURIComponent(runId)}/reject`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ reason }),
  });
}

export function cancelDividendRun(runId: string): Promise<DividendRunResponse> {
  return request<DividendRunResponse>(`/dividends/runs/${encodeURIComponent(runId)}/cancel`, {
    method: "POST",
  });
}

export function getPayments(
  params: {
    status?: string;
    channel?: string;
    purpose?: string;
    member?: string;
    mine?: boolean;
    action?: "needed";
    page?: number;
    pageSize?: number;
  } = {},
): Promise<PaymentsListPage> {
  const query = new URLSearchParams();
  if (params.status) query.set("status", params.status);
  if (params.channel) query.set("channel", params.channel);
  if (params.purpose) query.set("purpose", params.purpose);
  if (params.member) query.set("member", params.member);
  if (params.mine) query.set("mine", "true");
  if (params.action) query.set("action", params.action);
  query.set("page", String(params.page ?? 1));
  query.set("page_size", String(params.pageSize ?? 25));
  return request<PaymentsListPage>(`/payments?${query.toString()}`);
}

export function recordPayment(
  body: PaymentRecordBody,
  idempotencyKey: string,
): Promise<PaymentRecordResponse> {
  return request<PaymentRecordResponse>("/payments", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "Idempotency-Key": idempotencyKey,
    },
    body: JSON.stringify(body),
  });
}

export function getPayment(paymentId: string): Promise<PaymentDetail> {
  return request<PaymentDetail>(`/payments/${paymentId}`);
}

export function confirmPayment(
  paymentId: string,
  body: PaymentDecisionBody,
  idempotencyKey: string,
): Promise<PaymentDecisionResponse> {
  return request<PaymentDecisionResponse>(`/payments/${paymentId}/confirm`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "Idempotency-Key": idempotencyKey,
    },
    body: JSON.stringify(body),
  });
}

export function rejectPayment(
  paymentId: string,
  body: PaymentDecisionBody,
  idempotencyKey: string,
): Promise<PaymentDecisionResponse> {
  return request<PaymentDecisionResponse>(`/payments/${paymentId}/reject`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "Idempotency-Key": idempotencyKey,
    },
    body: JSON.stringify(body),
  });
}

export function getCashAwaitingDeposit(): Promise<CashReceipt[]> {
  return request<CashReceipt[]>("/payments/cash-awaiting-deposit");
}

export function getCashOnHandSummary(): Promise<CashOnHandSummary> {
  return request<CashOnHandSummary>("/payments/cash-on-hand");
}

export function recordCashDeposit(
  body: CashDepositBody,
  idempotencyKey: string,
): Promise<CashDepositResponse> {
  return request<CashDepositResponse>("/payments/cash-deposits", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "Idempotency-Key": idempotencyKey,
    },
    body: JSON.stringify(body),
  });
}

// Collection requests (Paystack unit 3). Hand-written typed calls in the
// existing client style: the generated schema (gen:api) needs a running
// backend to regenerate, and these routes return plain dicts.
export type CollectionRequestStatus = "open" | "paid" | "part_paid" | "expired" | "failed";
export type CollectionRequest = {
  id: string;
  member_id: string;
  member_name: string;
  member_no: string;
  purpose: "savings" | "shares" | "dues" | "loan_repayment";
  loan_id: string | null;
  expected_amount_kobo: number;
  provider: string;
  reference: string | null;
  channel: string;
  status: CollectionRequestStatus;
  expires_at: string | null;
  account_number: string | null;
  account_name: string | null;
  bank_name: string | null;
  checkout_url: string | null;
  member_on_telegram: boolean;
  payment_id: string | null;
  paid_amount_kobo: number | null;
  failure_reason: string | null;
  created_by: string | null;
  created_by_name: string;
  created_at: string | null;
};
export type CollectionRequestBody = {
  member_id: string;
  purpose: CollectionRequest["purpose"];
  loan_id: string | null;
  amount_kobo: number;
};

export function getCollectionRequests(): Promise<CollectionRequest[]> {
  return request<CollectionRequest[]>("/payments/collection-requests");
}

export function getCollectionRequest(requestId: string): Promise<CollectionRequest> {
  return request<CollectionRequest>(
    `/payments/collection-requests/${encodeURIComponent(requestId)}`,
  );
}

export function createCollectionRequest(
  body: CollectionRequestBody,
  idempotencyKey: string,
): Promise<CollectionRequest> {
  return request<CollectionRequest>("/payments/collection-requests", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "Idempotency-Key": idempotencyKey,
    },
    body: JSON.stringify(body),
  });
}

export function setPaystackSubaccount(
  subaccountCode: string,
): Promise<{ provider: string; subaccount_code: string; status: string }> {
  return request("/payments/paystack/subaccount", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ subaccount_code: subaccountCode }),
  });
}

export async function getMember(memberId: string): Promise<MemberDetail> {
  return unwrap(
    await api.GET("/members/{member_id}", { params: { path: { member_id: memberId } } }),
  );
}

export function getMemberStatement(
  memberId: string,
  params: { page?: number; pageSize?: number } = {},
): Promise<MemberStatementPage> {
  const query = new URLSearchParams({
    page: String(params.page ?? 1),
    page_size: String(params.pageSize ?? 25),
  });
  return request<MemberStatementPage>(`/members/${memberId}/statement?${query.toString()}`);
}

export function getMemberLoans(
  memberId: string,
  params: { page?: number; pageSize?: number } = {},
): Promise<MemberLoanPage> {
  const query = new URLSearchParams({
    page: String(params.page ?? 1),
    page_size: String(params.pageSize ?? 25),
  });
  return request<MemberLoanPage>(`/members/${memberId}/loans?${query.toString()}`);
}

export function getMemberActivity(
  memberId: string,
  params: { page?: number; pageSize?: number } = {},
): Promise<MemberActivityPage> {
  const query = new URLSearchParams({
    page: String(params.page ?? 1),
    page_size: String(params.pageSize ?? 25),
  });
  return request<MemberActivityPage>(`/members/${memberId}/activity?${query.toString()}`);
}

export async function getLoanApplications(
  params: {
    status?: string;
    search?: string;
    page?: number;
    pageSize?: number;
    action?: "needed";
  } = {},
): Promise<LoanApplicationPage> {
  const query = new URLSearchParams();
  if (params.status && params.status !== "all") query.set("status", params.status);
  if (params.search) query.set("search", params.search);
  if (params.action) query.set("action", params.action);
  query.set("page", String(params.page ?? 1));
  query.set("page_size", String(params.pageSize ?? 10));
  return request<LoanApplicationPage>(`/loan-applications?${query.toString()}`);
}

export function getLoanApplication(applicationId: string): Promise<LoanApplicationDetail> {
  return request<LoanApplicationDetail>(`/loan-applications/${applicationId}`);
}

export function getLoanProducts(): Promise<LoanProduct[]> {
  return request<LoanProduct[]>("/loan-products");
}

export type SettingsPolicyVersion = {
  id: string;
  version: number;
  status: string;
  effective_from: string;
  effective_to: string | null;
  salary_basis: string;
  deduction_cap_bps: number;
  max_active_loans: number;
  guarantors_required: number;
  min_savings_kobo: number;
  loan_to_savings_multiple_x100: number;
  interest_method: string;
  payroll_allocation_order: string[];
  confirmation_expiry_minutes: number;
  otp_validity_seconds: number;
  cash_banking_days: number;
  dividend_frequency: string;
  settings: Record<string, unknown>;
  proposed_by?: string;
  approved_by?: string | null;
  proposed_by_name?: string;
  proposed_by_email?: string | null;
  approved_by_name?: string;
  approved_by_email?: string | null;
  created_at?: string;
  replaces_version?: number | null;
  replaced_by_version?: number | null;
  replaced_by_effective_from?: string | null;
};

export type SettingsLoanProduct = LoanProduct & {
  version: number;
  status: string;
  supersedes_id: string | null;
  approved_at: string | null;
  created_at?: string;
  effective_from?: string | null;
  replaces_version?: number | null;
  replaced_by_version?: number | null;
  replaced_by_effective_from?: string | null;
  proposed_by?: string;
  proposed_by_name?: string;
  proposed_by_email?: string | null;
  approved_by?: string | null;
  approved_by_name?: string;
  approved_by_email?: string | null;
};

export function getPolicyVersions(): Promise<SettingsPolicyVersion[]> {
  return request<SettingsPolicyVersion[]>("/policies/versions");
}
export function getEffectivePolicy(onDate?: string): Promise<SettingsPolicyVersion> {
  const qs = onDate ? `?on_date=${encodeURIComponent(onDate)}` : "";
  return request<SettingsPolicyVersion>(`/policies/effective${qs}`);
}

export function getDividendPeriods(onDate: string): Promise<{ dividend_frequency: string }> {
  return request<{ dividend_frequency: string }>(
    `/dividends/periods?on_date=${encodeURIComponent(onDate)}`,
  );
}

export function getSettingsLoanProducts(): Promise<SettingsLoanProduct[]> {
  return request<SettingsLoanProduct[]>("/settings/loan-products");
}

export function submitPolicyProposal(
  body: Record<string, unknown>,
): Promise<{ policy_version_id: string }> {
  return request<{ policy_version_id: string }>("/policies", {
    method: "POST",
    headers: { "Content-Type": "application/json", "Idempotency-Key": crypto.randomUUID() },
    body: JSON.stringify(body),
  });
}

export function decidePolicy(
  policyId: string,
  action: "approve" | "supersede",
  body: Record<string, unknown>,
): Promise<unknown> {
  const suffix = action === "approve" ? "approve" : "supersede";
  return request(`/policies/${encodeURIComponent(policyId)}/${suffix}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "Idempotency-Key": crypto.randomUUID() },
    body: JSON.stringify(body),
  });
}

export function rejectPolicy(policyId: string, reason: string): Promise<unknown> {
  return request(`/policies/${encodeURIComponent(policyId)}/reject`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "Idempotency-Key": crypto.randomUUID() },
    body: JSON.stringify({ reason }),
  });
}

export function submitLoanProductProposal(
  body: Record<string, unknown>,
): Promise<{ loan_product_id: string }> {
  return request<{ loan_product_id: string }>("/loan-products", {
    method: "POST",
    headers: { "Content-Type": "application/json", "Idempotency-Key": crypto.randomUUID() },
    body: JSON.stringify(body),
  });
}

export function approveSettingsLoanProduct(productId: string, reason: string): Promise<unknown> {
  const date = new Date().toLocaleDateString("en-CA", { timeZone: "Africa/Lagos" });
  return request(`/loan-products/${encodeURIComponent(productId)}/approve?on_date=${date}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "Idempotency-Key": crypto.randomUUID() },
    body: JSON.stringify({ reason }),
  });
}

export function rejectSettingsLoanProduct(productId: string, reason: string): Promise<unknown> {
  return request(`/loan-products/${encodeURIComponent(productId)}/reject`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "Idempotency-Key": crypto.randomUUID() },
    body: JSON.stringify({ reason }),
  });
}

export function getDashboardSummary(): Promise<DashboardSummary> {
  return request<DashboardSummary>("/dashboard/summary");
}

export async function getAuditEvents(
  params: {
    from?: string;
    to?: string;
    actorId?: string;
    action?: string;
    entityType?: string;
    page?: number;
    pageSize?: number;
  } = {},
): Promise<AuditEventPage> {
  const query = new URLSearchParams();
  if (params.from) query.set("from", params.from);
  if (params.to) query.set("to", params.to);
  if (params.actorId) query.set("actor_id", params.actorId);
  if (params.action) query.set("action", params.action);
  if (params.entityType) query.set("entity_type", params.entityType);
  query.set("page", String(params.page ?? 1));
  query.set("page_size", String(params.pageSize ?? 25));
  return request<AuditEventPage>(`/audit-events?${query.toString()}`);
}

export function verifyAuditChain(): Promise<AuditVerification> {
  return request<AuditVerification>("/audit-events/verify");
}

export function submitLoanApplication(body: {
  member_id: string;
  product_id: string;
  principal_kobo: number;
  tenor_months: number;
  destination_bank_account_id?: string;
}): Promise<{ application_id: string }> {
  return request<{ application_id: string }>("/loan-applications", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function decideLoanApplication(
  applicationId: string,
  body: { decision: "approved" | "rejected"; reason: string },
): Promise<{ loan_id: string | null; decision: string }> {
  return request<{ loan_id: string | null; decision: string }>(
    `/loan-applications/${applicationId}/decision`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    },
  );
}

export async function getDisbursements(
  params: {
    status?: string;
    search?: string;
    page?: number;
    pageSize?: number;
    action?: "needed";
  } = {},
): Promise<DisbursementPage> {
  const query = new URLSearchParams();
  if (params.status && params.status !== "all") query.set("status", params.status);
  if (params.search) query.set("search", params.search);
  if (params.action) query.set("action", params.action);
  query.set("page", String(params.page ?? 1));
  query.set("page_size", String(params.pageSize ?? 10));
  return request<DisbursementPage>(`/disbursements?${query.toString()}`);
}

export function getDisbursement(disbursementId: string): Promise<DisbursementRecord> {
  return request<DisbursementRecord>(`/disbursements/${disbursementId}`);
}

export async function getPayrollRuns(
  params: { page?: number; pageSize?: number; action?: "needed" } = {},
): Promise<PayrollRunPage> {
  const query = new URLSearchParams({
    page: String(params.page ?? 1),
    page_size: String(params.pageSize ?? 10),
  });
  if (params.action) query.set("action", params.action);
  return request<PayrollRunPage>(`/payroll/runs?${query.toString()}`);
}

export type PayrollProfile = {
  id: string;
  name: string;
  staff_no_column: string;
  amount_column: string;
  name_column: string | null;
  created_at: string;
};

export function getPayrollProfiles(): Promise<{ items: PayrollProfile[] }> {
  return request<{ items: PayrollProfile[] }>("/payroll/profiles");
}

export function createPayrollProfile(body: {
  staff_no_column: string;
  amount_column: string;
  name_column?: string | null;
  header_row?: number;
}): Promise<{ profile_id: string }> {
  return request<{ profile_id: string }>("/payroll/profiles", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export async function getPayrollRun(runId: string): Promise<PayrollRunDetail> {
  return unwrap(await api.GET("/payroll/runs/{run_id}", { params: { path: { run_id: runId } } }));
}

export function addPayrollResolutionNote(
  runId: string,
  itemId: string,
  note: string,
  idempotencyKey: string,
): Promise<PayrollResolutionResponse> {
  return request<PayrollResolutionResponse>(
    `/payroll/runs/${encodeURIComponent(runId)}/items/${encodeURIComponent(itemId)}/resolution`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json", "Idempotency-Key": idempotencyKey },
      body: JSON.stringify({ note }),
    },
  );
}

export function createPayrollRun(body: {
  profile_id: string;
  period_year: number;
  period_month: number;
}): Promise<{ run_id: string }> {
  return request<{ run_id: string }>("/payroll/runs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

function payrollFilePath(runId: string, action: "dry-run" | "import", file: File): string {
  const query = new URLSearchParams({ filename: file.name });
  return `/payroll/runs/${encodeURIComponent(runId)}/${action}?${query.toString()}`;
}

export function dryRunPayrollFile(runId: string, file: File): Promise<PayrollDryRunResponse> {
  return request<PayrollDryRunResponse>(payrollFilePath(runId, "dry-run", file), {
    method: "POST",
    headers: { "Content-Type": file.type },
    body: file,
  });
}

export function importPayrollFile(runId: string, file: File): Promise<PayrollImportResponse> {
  return request<PayrollImportResponse>(payrollFilePath(runId, "import", file), {
    method: "POST",
    headers: { "Content-Type": file.type },
    body: file,
  });
}

export async function downloadExpectedPayrollCSV(runId: string): Promise<Blob> {
  const response = await fetch(
    `${API_BASE}/payroll/runs/${encodeURIComponent(runId)}/expected.csv`,
    { credentials: "include" },
  );
  if (response.status === 401) window.dispatchEvent(new Event("ajo:unauthenticated"));
  if (!response.ok) {
    const errorBody = (await response
      .clone()
      .json()
      .catch(() => null)) as { message?: string; detail?: string } | null;
    throw new ApiError(
      response.status,
      response.status === 403
        ? "You do not have permission to download this file."
        : (errorBody?.message ?? errorBody?.detail ?? "Unable to download the expected CSV."),
      response.headers.get("X-Request-ID") ?? undefined,
    );
  }
  return response.blob();
}

export function postPayrollRun(runId: string): Promise<PayrollPostResponse> {
  return request<PayrollPostResponse>(`/payroll/runs/${encodeURIComponent(runId)}/post`, {
    method: "POST",
  });
}

export function signOffPayrollRun(
  runId: string,
  bankReceiptTotalKobo: number,
): Promise<PayrollSignOffResponse> {
  return request<PayrollSignOffResponse>(`/payroll/runs/${encodeURIComponent(runId)}/sign-off`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ bank_receipt_total_kobo: bankReceiptTotalKobo }),
  });
}

export async function getStaff(
  params: { page?: number; pageSize?: number } = {},
): Promise<StaffPage> {
  const query = new URLSearchParams({
    page: String(params.page ?? 1),
    page_size: String(params.pageSize ?? 25),
  });
  return request<StaffPage>(`/staff?${query.toString()}`);
}

export function createStaff(body: {
  full_name: string;
  email: string;
  requested_role?: string;
}): Promise<{
  user_id: string;
  email: string;
  full_name: string;
  temporary_password: string;
  requested_role: string | null;
  role_proposal: "created" | "not_requested" | "not_possible";
  role_proposal_reason: string | null;
}> {
  return request("/staff", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function resetStaffPassword(
  userId: string,
): Promise<{ user_id: string; temporary_password: string }> {
  return request(`/staff/${encodeURIComponent(userId)}/reset-password`, {
    method: "POST",
  });
}

export function deactivateStaff(
  userId: string,
): Promise<{ user_id: string; status: "active" | "disabled" }> {
  return request(`/staff/${encodeURIComponent(userId)}/deactivate`, {
    method: "POST",
  });
}

export function reactivateStaff(
  userId: string,
): Promise<{ user_id: string; status: "active" | "disabled" }> {
  return request(`/staff/${encodeURIComponent(userId)}/reactivate`, {
    method: "POST",
  });
}

export function updateStaffFullName(
  userId: string,
  fullName: string | null,
): Promise<{
  user_id: string;
  full_name: string | null;
}> {
  return request<{ user_id: string; full_name: string | null }>(
    `/staff/${encodeURIComponent(userId)}`,
    {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ full_name: fullName }),
    },
  );
}

export async function getRoleChangeProposals(
  params: {
    status?: "all" | "pending" | "approved" | "rejected" | "cancelled" | "expired";
    page?: number;
    pageSize?: number;
    action?: "needed";
  } = {},
): Promise<RoleChangeProposalPage> {
  const query = new URLSearchParams({
    status: params.status ?? "pending",
    page: String(params.page ?? 1),
    page_size: String(params.pageSize ?? 25),
  });
  if (params.action) query.set("action", params.action);
  return request<RoleChangeProposalPage>(`/role-change-proposals?${query.toString()}`);
}

export function createRoleChangeProposal(body: {
  target_user_id: string;
  role: "officer" | "committee" | "treasurer" | "admin" | "auditor";
  action: "add" | "remove";
  reason: string;
}): Promise<{ proposal_id: string; status: "pending" }> {
  return request<{ proposal_id: string; status: "pending" }>("/auth/role-change-proposals", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function decideRoleChangeProposal(
  proposalId: string,
  action: "approve" | "reject" | "cancel",
): Promise<Record<string, boolean>> {
  return request<Record<string, boolean>>(
    `/auth/role-change-proposals/${encodeURIComponent(proposalId)}/${action}`,
    { method: "POST" },
  );
}

export async function getReadyDisbursementLoans(
  params: { search?: string; page?: number; pageSize?: number } = {},
): Promise<ReadyDisbursementLoanPage> {
  const query = new URLSearchParams();
  if (params.search) query.set("search", params.search);
  query.set("page", String(params.page ?? 1));
  query.set("page_size", String(params.pageSize ?? 10));
  return request<ReadyDisbursementLoanPage>(`/disbursements/ready-loans?${query.toString()}`);
}

export function prepareDisbursement(loanId: string): Promise<{ disbursement_id: string }> {
  return request<{ disbursement_id: string }>(`/loans/${loanId}/disbursements`, { method: "POST" });
}

export function authorizeDisbursement(disbursementId: string): Promise<{ authorized: boolean }> {
  return request<{ authorized: boolean }>(`/disbursements/${disbursementId}/authorize`, {
    method: "POST",
  });
}

export function recordDisbursementTransfer(
  disbursementId: string,
  body: { reference: string; transfer_date: string },
): Promise<{ recorded: boolean }> {
  return request<{ recorded: boolean }>(`/disbursements/${disbursementId}/transfer`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function confirmDisbursementPaid(
  disbursementId: string,
): Promise<{ journal_entry_id: string }> {
  return request<{ journal_entry_id: string }>(`/disbursements/${disbursementId}/confirm-paid`, {
    method: "POST",
  });
}

export function failDisbursement(
  disbursementId: string,
  body: { reason: string },
): Promise<{ failed: boolean }> {
  return request<{ failed: boolean }>(`/disbursements/${disbursementId}/failed`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function reverseDisbursement(
  disbursementId: string,
  body: { reason: string },
): Promise<{ journal_entry_id: string }> {
  return request<{ journal_entry_id: string }>(`/disbursements/${disbursementId}/reverse`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export type BankStatementStatus = "unmatched" | "suggested" | "matched" | "ignored";

export type BankStatementColumnMap = {
  date: string;
  narration: string;
  amount?: string;
  credit?: string;
  debit?: string;
  reference?: string;
};

export type BankStatementPreviewRow = {
  row: number;
  date: string;
  narration: string;
  reference: string | null;
  credit_kobo: number;
  debit_kobo: number;
  fingerprint: string;
};

export type BankStatementRowError = {
  row: number;
  error?: string;
  message?: string;
};

export type BankStatementPreview = {
  filename: string;
  total_rows: number;
  preview: BankStatementPreviewRow[];
  errors: BankStatementRowError[];
  duplicate_file: boolean;
};

export type BankStatementImportResult = {
  filename: string;
  inserted_count: number;
  skipped_count: number;
  errors: BankStatementRowError[];
  duplicate_file?: boolean;
};

export type BankStatementLine = {
  id: string;
  import_id: string;
  line_date: string | null;
  narration: string;
  reference: string | null;
  credit_kobo: number;
  debit_kobo: number;
  status: BankStatementStatus;
  matched_payment_id: string | null;
  ignored_note: string | null;
};

export type BankStatementLinesPage = {
  items: BankStatementLine[];
  page: number;
  page_size: number;
  total: number;
};

export function getBankStatementLines(
  params: { page?: number; pageSize?: number; status?: BankStatementStatus } = {},
): Promise<BankStatementLinesPage> {
  const query = new URLSearchParams();
  query.set("page", String(params.page ?? 1));
  query.set("page_size", String(params.pageSize ?? 25));
  if (params.status) query.set("status", params.status);
  return request<BankStatementLinesPage>(`/bank-statements?${query.toString()}`);
}

function bankStatementForm(file: File, columnMap: BankStatementColumnMap): FormData {
  const form = new FormData();
  const mapped = Object.fromEntries(
    Object.entries(columnMap).filter(([, value]) => Boolean(value)),
  );
  form.append("file", file, file.name);
  form.append("mapping", JSON.stringify(mapped));
  return form;
}

export function previewBankStatementImport(
  file: File,
  columnMap: BankStatementColumnMap,
): Promise<BankStatementPreview> {
  return request<BankStatementPreview>("/bank-statements/preview", {
    method: "POST",
    body: bankStatementForm(file, columnMap),
  });
}

export function importBankStatementFile(
  file: File,
  columnMap: BankStatementColumnMap,
): Promise<BankStatementImportResult> {
  return request<BankStatementImportResult>("/bank-statements/import", {
    method: "POST",
    body: bankStatementForm(file, columnMap),
  });
}

export function matchBankStatementLines(): Promise<{
  matched_count: number;
  ambiguous_count: number;
  window_days: number;
}> {
  return request<{ matched_count: number; ambiguous_count: number; window_days: number }>(
    "/bank-statements/match?window_days=5",
    { method: "POST" },
  );
}

export function acceptBankStatementLine(
  lineId: string,
  idempotencyKey: string,
): Promise<{ line_id: string; payment_id: string; status: "matched" }> {
  return request<{ line_id: string; payment_id: string; status: "matched" }>(
    `/bank-statements/${encodeURIComponent(lineId)}/accept`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ idempotency_key: idempotencyKey }),
    },
  );
}

export function ignoreBankStatementLine(
  lineId: string,
  note: string,
): Promise<{ line_id: string; status: "ignored"; note: string }> {
  return request<{ line_id: string; status: "ignored"; note: string }>(
    `/bank-statements/${encodeURIComponent(lineId)}/ignore`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ note }),
    },
  );
}

export function undoBankStatementDecision(
  lineId: string,
): Promise<{ line_id: string; status: "unmatched" }> {
  return request<{ line_id: string; status: "unmatched" }>(
    `/bank-statements/${encodeURIComponent(lineId)}/undo`,
    {
      method: "POST",
    },
  );
}
