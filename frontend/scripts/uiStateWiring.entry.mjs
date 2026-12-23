// Source for the generated page-render tests. Real page components are rendered
// with a stubbed query layer so pending, failed and empty states are deterministic.
import assert from "node:assert/strict";
import test from "node:test";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import MembersPage from "../src/pages/MembersPage";
import LoansPage, { NewLoanApplicationPage } from "../src/pages/LoansPage";
import PaymentsPage from "../src/pages/PaymentsPage";
import PaymentReceiptPage from "../src/pages/PaymentReceiptPage";
import { PaymentCashPanel } from "../src/pages/PaymentCashPanel";
import DisbursementsPage from "../src/pages/DisbursementsPage";
import DisbursementDetailPage from "../src/pages/DisbursementDetailPage";
import PayrollPage from "../src/pages/PayrollPage";
import PayrollDetailPage from "../src/pages/PayrollDetailPage";
import DividendsPage from "../src/pages/DividendsPage";
import SharePurchasesPage from "../src/pages/SharePurchasesPage";
import ShareRegisterPage from "../src/pages/ShareRegisterPage";
import BankStatementsPage from "../src/pages/BankStatementsPage";
import CooperativeSettingsPage from "../src/pages/CooperativeSettingsPage";
import AuditPage from "../src/pages/AuditPage";
import StaffPage from "../src/pages/StaffPage";
import MemberDetailPage from "../src/pages/MemberDetailPage";
import WithdrawalRequestsPage from "../src/pages/WithdrawalRequestsPage";
import AccountPage from "../src/pages/AccountPage";
import NotificationsPage from "../src/pages/NotificationsPage";
import LoanDetailPage from "../src/pages/LoanDetailPage";
import { PaymentRecordForm } from "../src/pages/PaymentRecordForm";

if (!globalThis.window) {
  globalThis.window = {
    location: { search: "" },
    confirm: () => true,
    prompt: () => null,
    setTimeout,
    clearTimeout,
  };
}

const roles = ["officer", "committee", "treasurer", "admin", "auditor"];
const session = { user_id: "u1", email: "ada@example.test", full_name: "Ada", roles };

function renderElement(element, path, config, entry = path) {
  config.data = { session, ...config.data };
  globalThis.__UI_STATE__ = config;
  globalThis.__UI_STATE_BUTTONS__ = [];
  const html = renderToStaticMarkup(
    React.createElement(
      MemoryRouter,
      { initialEntries: [entry] },
      React.createElement(Routes, null, React.createElement(Route, { path, element })),
    ),
  );
  return { html, buttons: globalThis.__UI_STATE_BUTTONS__ };
}

function renderPage(Page, path, config, entry) {
  return renderElement(React.createElement(Page), path, config, entry);
}

function retryHandler(buttons) {
  const retry = buttons.find((button) => /Try again/.test(button.text));
  assert.ok(retry, "a Try again button was rendered");
  return retry.onClick;
}

function stateTests(name, Page, path, key, { loading, empty, error }, data = {}, element, entry) {
  const render = (config) =>
    element ? renderElement(element, path, config, entry) : renderPage(Page, path, config, entry);

  test(`${name} renders loading text while its fetch is pending`, () => {
    const { html } = render({ data: { ...data }, pendingKeys: [key] });
    assert.match(html, loading);
  });

  test(`${name} renders an error and retry button when the fetch fails`, () => {
    const { html, buttons } = render({ data: { ...data }, errorKeys: [key] });
    assert.match(html, error);
    assert.match(html, /Try again/);
    assert.equal(typeof retryHandler(buttons), "function");
  });

  test(`${name} retry calls the same fetch again`, () => {
    const state = { data: { ...data }, errorKeys: [key], refetches: 0 };
    const { buttons } = render(state);
    retryHandler(buttons)();
    assert.equal(state.refetches, 1);
  });

  test(`${name} renders its empty message for an empty result`, () => {
    const { html } = render({ data: { ...data } });
    assert.match(html, empty);
  });
}

stateTests(
  "Members",
  MembersPage,
  "/members",
  "members",
  {
    loading: /Loading/i,
    empty: /No members found/,
    error: /Members could not be loaded/,
  },
  { members: [] },
);

stateTests("Loans", LoansPage, "/loans", "loan-applications", {
  loading: /Loading/i,
  empty: /No loan applications found/,
  error: /Loans could not be loaded/,
});

stateTests(
  "New loan application",
  NewLoanApplicationPage,
  "/loans/new",
  "members",
  {
    loading: /Loading members/,
    empty: /No members found/,
    error: /Members could not be loaded/,
  },
  { members: [], "loan-products": [] },
);

stateTests(
  "Payments",
  PaymentsPage,
  "/payments",
  "payments",
  {
    loading: /Loading payments/,
    empty: /Nothing needs your action|No payments recorded/,
    error: /Payments could not be loaded/,
  },
  { "payment-members": [] },
);

stateTests(
  "Payments cash panel",
  null,
  "/payments",
  "cash-awaiting-deposit",
  {
    loading: /Loading/i,
    empty: /No cash awaiting deposit/,
    error: /Cash receipts could not be loaded/,
  },
  {
    "cash-awaiting-deposit": [],
    "cash-on-hand-summary": { ledger_balance_kobo: 0, unallocated_kobo: 0, officers: [] },
  },
  React.createElement(PaymentCashPanel, { roles: ["treasurer"], userId: "u1" }),
);

stateTests(
  "Disbursements",
  DisbursementsPage,
  "/disbursements",
  "disbursements",
  {
    loading: /Loading disbursements/,
    empty: /No disbursements found/,
    error: /Disbursements could not be loaded/,
  },
  { "ready-disbursement-loans": { items: [] } },
);

stateTests("Payroll", PayrollPage, "/payroll", "payroll-runs", {
  loading: /Loading payroll runs/,
  empty: /No payroll runs yet/,
  error: /Payroll runs could not be loaded/,
});

stateTests(
  "Dividends",
  DividendsPage,
  "/dividends",
  "dividend-runs",
  {
    loading: /Loading/i,
    empty: /No dividend runs/,
    error: /Dividend runs could not be loaded/,
  },
  { "dividend-runs": { items: [], total: 0, page: 1, page_size: 25 } },
);

stateTests(
  "Dividend run detail",
  DividendsPage,
  "/dividends/:runId",
  "dividend-run",
  {
    loading: /Loading/i,
    empty: /No allocations/,
    error: /Dividend run could not be loaded/,
  },
  {
    members: [],
    "dividend-run": {
      run_id: "r1",
      status: "unprocessed",
      pool_kobo: 0,
      period_key: "2026",
      record_date: "2026-01-01",
      prepared_by: "u1",
      prepared_at: "2026-01-01T00:00:00Z",
      items: [],
    },
  },
  null,
  "/dividends/r1",
);

stateTests(
  "Share purchases",
  SharePurchasesPage,
  "/share-purchases",
  "share-purchases",
  {
    loading: /Loading/i,
    empty: /No share purchases/,
    error: /Share purchases could not be loaded/,
  },
  {
    members: [],
    "share-purchases": { items: [], current_unit_price_naira: 100 },
  },
);

stateTests(
  "Share register",
  ShareRegisterPage,
  "/share-register",
  "share-register",
  {
    loading: /Loading/i,
    empty: /No members holding shares/,
    error: /Share register could not be loaded/,
  },
  {
    "share-register": {
      items: [],
      total: 0,
      total_shares: 0,
      members_holding_shares: 0,
      total_value_kobo: 0,
      current_unit_price_naira: 100,
    },
  },
);

stateTests(
  "Bank statements",
  BankStatementsPage,
  "/bank-statements",
  "bank-statement-lines",
  {
    loading: /Loading/i,
    empty: /No statement lines found/,
    error: /Statement lines could not be loaded/,
  },
  { "bank-statement-lines": { items: [], total: 0 } },
);

stateTests(
  "Settings",
  CooperativeSettingsPage,
  "/settings",
  "policy-versions",
  {
    loading: /Loading/i,
    empty: /No policy history/,
    error: /Policy history could not be loaded/,
  },
  { "policy-versions": [], "settings-loan-products": [] },
);

stateTests(
  "Audit",
  AuditPage,
  "/audit",
  "audit-events",
  {
    loading: /Loading/i,
    empty: /No audit events found/,
    error: /Audit events could not be loaded/,
  },
  {
    "audit-events": { items: [], total: 0 },
    "audit-verify": { ok: true, entries_checked: 0, first_broken_position: null },
  },
);

stateTests(
  "Staff",
  StaffPage,
  "/staff",
  "staff",
  {
    loading: /Loading/i,
    empty: /No staff records/,
    error: /Staff could not be loaded/,
  },
  { staff: { items: [], total: 0 } },
);

stateTests(
  "Withdrawal requests",
  WithdrawalRequestsPage,
  "/withdrawal-requests",
  "withdrawal-request-queue",
  {
    loading: /Loading/i,
    empty: /No withdrawal requests/,
    error: /Withdrawal requests could not be loaded/,
  },
  { "withdrawal-request-queue": { items: [], total: 0 } },
);

test("Member detail renders loading text while its fetch is pending", () => {
  const { html } = renderPage(
    MemberDetailPage,
    "/members/:memberId",
    {
      data: {},
      pendingKeys: ["member"],
    },
    "/members/m1",
  );
  assert.match(html, /Loading/i);
});

test("Member detail renders an error and retry button when the fetch fails", () => {
  const { html, buttons } = renderPage(
    MemberDetailPage,
    "/members/:memberId",
    {
      data: {},
      errorKeys: ["member"],
    },
    "/members/m1",
  );
  assert.match(html, /Member could not be loaded/);
  assert.match(html, /Try again/);
  assert.equal(typeof retryHandler(buttons), "function");
});

test("Member detail retry calls the same fetch again", () => {
  const state = { data: {}, errorKeys: ["member"], refetches: 0 };
  const { buttons } = renderPage(MemberDetailPage, "/members/:memberId", state, "/members/m1");
  retryHandler(buttons)();
  assert.equal(state.refetches, 1);
});

stateTests(
  "Account",
  AccountPage,
  "/account",
  "account-sessions",
  {
    loading: /Loading active sessions/,
    empty: /No active sessions to show/,
    error: /Active sessions could not be loaded/,
  },
  { "account-sessions": { items: [] }, "telegram-link": { linked: false } },
);

stateTests(
  "Notifications",
  NotificationsPage,
  "/notifications",
  "telegram-link",
  {
    loading: /Loading Telegram status/,
    empty: /Not connected/,
    error: /Telegram status could not be loaded/,
  },
  { "telegram-link": { linked: false } },
);

stateTests(
  "Payment record form",
  null,
  "/payments",
  "payment-members",
  {
    loading: /Loading members/,
    empty: /No members found/,
    error: /Members could not be loaded/,
  },
  { "payment-members": [] },
  React.createElement(PaymentRecordForm, { roles: ["officer", "treasurer"] }),
);

test("Loan detail renders loading text while its fetch is pending", () => {
  const { html } = renderPage(
    LoanDetailPage,
    "/loans/:applicationId",
    {
      data: {},
      pendingKeys: ["loan-application"],
    },
    "/loans/l1",
  );
  assert.match(html, /Loading/i);
});

test("Loan detail renders an error and retry button when the fetch fails", () => {
  const { html, buttons } = renderPage(
    LoanDetailPage,
    "/loans/:applicationId",
    {
      data: {},
      errorKeys: ["loan-application"],
    },
    "/loans/l1",
  );
  assert.match(html, /Loan application could not be loaded/);
  assert.match(html, /Try again/);
  assert.equal(typeof retryHandler(buttons), "function");
});

test("Loan detail retry calls the same fetch again", () => {
  const state = { data: {}, errorKeys: ["loan-application"], refetches: 0 };
  const { buttons } = renderPage(LoanDetailPage, "/loans/:applicationId", state, "/loans/l1");
  retryHandler(buttons)();
  assert.equal(state.refetches, 1);
});

const batch4Member = {
  id: "m1",
  member_no: "AJ-001",
  full_name: "Ada Obi",
  email: "ada@example.test",
  status: "approved",
  joined_on: "2026-01-01T00:00:00Z",
};

test("Members list shows the shared status badge and a keyboard-focusable link", () => {
  const { html } = renderPage(MembersPage, "/members", { data: { members: [batch4Member] } });
  assert.match(html, /Approved/);
  assert.match(html, /focus-visible:outline/);
  assert.match(html, /href="\/members\/m1"/);
  assert.doesNotMatch(html, /ada@example\.test/);
});

test("Members list renders the responsive table and mobile card layout", () => {
  const { html } = renderPage(MembersPage, "/members", { data: { members: [batch4Member] } });
  assert.match(html, /md:block/);
  assert.match(html, /md:hidden/);
});

test("Loans list formats principal as ₦X,XXX.XX", () => {
  const { html } = renderPage(LoansPage, "/loans", {
    data: {
      "loan-applications": {
        items: [
          {
            id: "l1",
            member_no: "AJ-001",
            full_name: "Ada Obi",
            product_name: "Salary loan",
            principal_kobo: 123456,
            tenor_months: 6,
            annual_rate_bps: 300,
            status: "approved",
            submitted_at: "2026-01-01T00:00:00Z",
            decision: null,
            decision_reason: null,
            decided_at: null,
            consent_statuses: [],
            guarantor_count: 0,
          },
        ],
        total: 1,
        page: 1,
        page_size: 10,
      },
    },
  });
  assert.match(html, /₦1,234\.56/);
  assert.match(html, /Approved/);
  assert.match(html, /md:hidden/);
});

test("Member detail formats balances as ₦X,XXX.XX and shows the status badge", () => {
  const { html } = renderPage(
    MemberDetailPage,
    "/members/:memberId",
    {
      data: {
        member: {
          ...batch4Member,
          balances: {
            savings_kobo: 123456,
            shares_kobo: 200000,
            dues_paid_kobo: 0,
            locked_kobo: 0,
            available_kobo: 123456,
            active_loans_count: 1,
          },
        },
      },
    },
    "/members/m1",
  );
  assert.match(html, /₦1,234\.56/);
  assert.match(html, /Approved/);
});

// Batch 5: payments and disbursements render with shared money, badges, warnings and responsive tables.
const batch5Payment = {
  id: "p1",
  member_id: "m1",
  member_no: "AJ-001",
  member_name: "Ada Obi",
  loan_id: null,
  loan_name: null,
  purpose: "savings",
  amount_kobo: 123456,
  channel: "bank_transfer",
  status: "pending",
  recorded_by: "u2",
  recorded_by_name: "Other Officer",
  rejected_reason: null,
  recorded_at: "2026-01-01T10:00:00Z",
  received_on: "2026-01-01",
  receipt_no: null,
  no_eligible_confirmer: true,
};

test("Payments list formats money, badges status and warns about an unused confirmer", () => {
  const { html } = renderPage(PaymentsPage, "/payments", {
    data: {
      payments: { items: [batch5Payment], total: 1, page: 1, page_size: 25 },
      "payment-members": [],
    },
  });
  assert.match(html, /₦1,234\.56/);
  assert.match(html, /Pending/);
  assert.match(html, /No other eligible person can confirm this/i);
  assert.match(html, /md:hidden/);
});

test("Payments view toggles are keyboard-reachable pressed buttons in a labelled group", () => {
  const { html } = renderPage(PaymentsPage, "/payments", { data: { "payment-members": [] } });
  assert.match(html, /role="group" aria-label="Payments list view"/);
  assert.match(html, /aria-pressed="true"/);
  assert.doesNotMatch(html, /role="tab"/);
  assert.match(html, /<button type="button"/);
});

test("Payment receipt disables confirmation for the recorder and gives the reason", () => {
  const { html, buttons } = renderPage(
    PaymentReceiptPage,
    "/payments/:paymentId",
    {
      data: {
        session: { user_id: "u1", roles: ["officer"] },
        payment: {
          ...batch5Payment,
          provider_reference: "TRF-1",
          confirmed_by: null,
          confirmed_at: null,
          recorded_by: "u1",
        },
      },
    },
    "/payments/p1",
  );
  assert.match(html, /You recorded this; another person must confirm/);
  const confirm = buttons.find((button) => button.text === "Confirm");
  assert.ok(confirm, "the Confirm action is rendered");
  assert.equal(confirm.disabled, true);
});

test("Payment receipt shows the rejection reason to the recorder with warning tokens", () => {
  const { html } = renderPage(
    PaymentReceiptPage,
    "/payments/:paymentId",
    {
      data: {
        session: { user_id: "u1", roles: ["officer"] },
        payment: {
          ...batch5Payment,
          status: "rejected",
          provider_reference: "TRF-1",
          confirmed_by: "u2",
          confirmed_at: "2026-01-02T10:00:00Z",
          rejected_reason: "Duplicate transfer",
          recorded_by: "u1",
        },
      },
    },
    "/payments/p1",
  );
  assert.match(html, /Transfer rejected: Duplicate transfer/);
  assert.match(html, /bg-warning-soft/);
});

const batch5Receipt = {
  id: "r1",
  member_id: "m1",
  member_no: "AJ-001",
  member_name: "Ada Obi",
  receipt_no: 7,
  purpose: "savings",
  amount_kobo: 123456,
  received_on: "2026-01-01",
  recorded_at: "2026-01-01T10:00:00Z",
  recorded_by: "u1",
  recorded_by_name: "Ada",
  cash_banking_days: 2,
  age_days: 3,
  overdue: true,
  no_eligible_confirmer: true,
};

test("Cash receipts disable self-recorded selection, warn and stack on small screens", () => {
  const { html } = renderElement(
    React.createElement(PaymentCashPanel, { roles: ["treasurer"], userId: "u1" }),
    "/payments",
    {
      data: {
        "cash-awaiting-deposit": [batch5Receipt],
        "cash-on-hand-summary": {
          ledger_balance_kobo: 123456,
          unallocated_kobo: 123456,
          officers: [],
        },
      },
    },
  );
  assert.match(html, /You recorded this; another treasurer must confirm/);
  assert.match(html, /No other eligible person can confirm this/i);
  assert.match(html, /Overdue/);
  assert.match(html, /₦1,234\.56/);
  assert.match(html, /aria-label="Select receipt 7"/);
  assert.match(html, /disabled=""/);
  assert.match(html, /md:hidden/);
});

const batch5Request = {
  id: "req1",
  member_id: "m1",
  member_no: "AJ-001",
  member_name: "Ada Obi",
  requested_by: "u2",
  requester_name: "Other Treasurer",
  requested_at: "2026-01-01T10:00:00Z",
  amount_kobo: 123456,
  status: "pending",
  rejection_reason: null,
};

function renderWithdrawalRequests(items, userId = "u1") {
  return renderPage(WithdrawalRequestsPage, "/withdrawal-requests", {
    data: {
      session: { user_id: userId, roles: ["treasurer"] },
      "notification-summary": {},
      "withdrawal-request-queue": { items, total: items.length },
    },
  });
}

test("Withdrawal requests format money, badge status and stack on small screens", () => {
  const { html } = renderWithdrawalRequests([batch5Request]);
  assert.match(html, /₦1,234\.56/);
  assert.match(html, /Pending/);
  assert.match(html, /md:hidden/);
  assert.match(html, /id="withdrawal-req1"/);
});

test("Withdrawal requests hide the decision buttons from the requester", () => {
  const { html, buttons } = renderWithdrawalRequests([
    { ...batch5Request, requested_by: "u1", requester_name: "Ada" },
  ]);
  assert.match(html, /You requested this; another treasurer must approve/);
  assert.equal(
    buttons.some((button) => button.text === "Approve"),
    false,
  );
  assert.equal(
    buttons.some((button) => button.text === "Reject"),
    false,
  );
});

test("Withdrawal approval confirms the shared money format", () => {
  const originalConfirm = globalThis.window.confirm;
  let confirmText = "";
  globalThis.window.confirm = (text) => {
    confirmText = text;
    return false;
  };
  try {
    const { buttons } = renderWithdrawalRequests([batch5Request]);
    const approve = buttons.find((button) => button.text === "Approve");
    assert.ok(approve, "a treasurer sees the Approve action");
    assert.equal(approve.disabled, false);
    approve.onClick();
    assert.match(confirmText, /Approve ₦1,234\.56 for Ada Obi/);
  } finally {
    globalThis.window.confirm = originalConfirm;
  }
});

const batch5Disbursement = {
  id: "d1",
  loan_id: "l1",
  application_id: "a1",
  member_no: "AJ-001",
  full_name: "Ada Obi",
  amount_kobo: 123456,
  status: "pending_authorization",
  prepared_by: "u1",
  prepared_by_name: "Ada",
  authorized_by: null,
  authorized_by_name: null,
  transfer_reference: null,
  transfer_date: null,
  confirmed_by: null,
  confirmed_by_name: null,
  failure_reason: null,
  reversal_reason: null,
  created_at: "2026-01-01T10:00:00Z",
  authorized_at: null,
  transfer_recorded_at: null,
  paid_at: null,
  failed_at: null,
  reversed_at: null,
};

test("Disbursement detail shows workflow steps, money, status and the maker-checker reason", () => {
  const { html, buttons } = renderPage(
    DisbursementDetailPage,
    "/disbursements/:disbursementId",
    {
      data: {
        session: { user_id: "u1", roles: ["admin", "treasurer"] },
        disbursement: batch5Disbursement,
      },
    },
    "/disbursements/d1",
  );
  assert.match(html, /₦1,234\.56/);
  assert.match(html, /Pending authorization/);
  assert.match(html, /Prepared/);
  assert.match(html, /You prepared this disbursement, so you cannot authorize it/);
  assert.equal(
    buttons.some((button) => button.text === "Authorize"),
    false,
  );
});

test("Disbursement detail shows later workflow steps when timestamps exist", () => {
  const { html } = renderPage(
    DisbursementDetailPage,
    "/disbursements/:disbursementId",
    {
      data: {
        session: { user_id: "u3", roles: ["admin"] },
        disbursement: {
          ...batch5Disbursement,
          status: "paid",
          authorized_by: "u2",
          authorized_by_name: "Other Admin",
          authorized_at: "2026-01-01T11:00:00Z",
          transfer_reference: "TRF-1",
          transfer_recorded_at: "2026-01-01T12:00:00Z",
          confirmed_by: "u3",
          confirmed_by_name: "Third Admin",
          paid_at: "2026-01-01T13:00:00Z",
        },
      },
    },
    "/disbursements/d1",
  );
  assert.match(html, /Authorized/);
  assert.match(html, /Transfer recorded/);
  assert.match(html, /Paid confirmed/);
  assert.match(html, /Paid/);
});

test("Bank statements show statement-line status through the shared badge", () => {
  const { html } = renderPage(BankStatementsPage, "/payments/bank-statements", {
    data: {
      session: { user_id: "u1", roles: ["officer"] },
      "bank-statement-lines": {
        items: [
          {
            id: "s1",
            narration: "POS payment",
            status: "suggested",
            line_date: "2026-01-01",
            reference: "REF-1",
            credit_kobo: 123456,
            debit_kobo: 0,
          },
        ],
        total: 1,
        page: 1,
        page_size: 25,
      },
    },
  });
  assert.match(html, /Suggested/);
  assert.match(html, /₦1,234\.56/);
});

test("Payment record form stays hidden from read-only roles", () => {
  const { html } = renderElement(
    React.createElement(PaymentRecordForm, { roles: ["admin", "auditor"] }),
    "/payments",
    { data: { "payment-members": [] } },
  );
  assert.doesNotMatch(html, /Record a payment/);
});

test("Payment record form keeps its amount field labelled and keyboard reachable", () => {
  const { html } = renderElement(
    React.createElement(PaymentRecordForm, { roles: ["officer"] }),
    "/payments",
    { data: { "payment-members": [] } },
  );
  assert.match(html, /for="amount-/);
  assert.match(html, /type="number"/);
});

const batch6Run = {
  run_id: "pr1",
  period_year: 2026,
  period_month: 12,
  status: "posted",
  expected_total_kobo: 123456,
  file_total_kobo: 120000,
  bank_receipt_total_kobo: null,
  variance_kobo: null,
  counts: { matched: 3, short: 1 },
  component_totals_kobo: { loan: 100000, savings: 20000, dues: 3456 },
  created_by: "u2",
  created_by_name: "Unnamed user",
  imported_by: "u2",
  imported_by_name: "Bola Ade",
  posted_by: "u1",
  posted_by_name: "Ada Obi",
  signed_off_by: null,
  signed_off_by_name: null,
  created_at: "2026-12-01T10:00:00Z",
  imported_at: "2026-12-02T10:00:00Z",
  posted_at: "2026-12-03T10:00:00Z",
  signed_off_at: null,
  exceptions: [
    {
      item_id: "e1",
      staff_no_raw: "STF-9",
      classification: "short",
      actual_kobo: 110000,
      resolution_note: null,
    },
  ],
};

function renderPayrollDetail(run, roles = ["admin"]) {
  return renderPage(
    PayrollDetailPage,
    "/payroll/runs/:runId",
    { data: { session: { user_id: "u1", roles }, "payroll-run": run } },
    "/payroll/runs/pr1",
  );
}

test("Payroll list formats money, badges posted status and stacks on small screens", () => {
  const { html } = renderPage(
    PayrollPage,
    "/payroll",
    {
      data: {
        session: { user_id: "u1", roles: ["admin"] },
        "notification-summary": { payroll: { awaiting_sign_off: 1, awaiting_posting: 0 } },
        "payroll-profiles": { items: [] },
        "payroll-runs": { items: [batch6Run], total: 1, page: 1, page_size: 10 },
      },
    },
    "/payroll?action=needed",
  );
  assert.match(html, /₦1,234\.56/);
  assert.match(html, /Posted/);
  assert.match(html, /Needs my action/);
  assert.match(html, /text-warning/);
  assert.doesNotMatch(html, /text-amber-800/);
  assert.match(html, /md:hidden/);
});

test("Payroll view toggles are keyboard-reachable pressed buttons in a labelled group", () => {
  const { html } = renderPage(PayrollPage, "/payroll", {
    data: { "payroll-profiles": { items: [] } },
  });
  assert.match(html, /role="group" aria-label="Payroll list view"/);
  assert.match(html, /aria-pressed="true"/);
  assert.doesNotMatch(html, /role="tab"/);
  assert.match(html, /<button type="button"/);
});

test("Payroll detail hides sign-off from the poster and warns with warning tokens", () => {
  const { html, buttons } = renderPayrollDetail(batch6Run);
  assert.match(html, /A different administrator must sign off because you imported or posted/);
  assert.match(html, /bg-warning-soft/);
  assert.equal(
    buttons.some((button) => button.text === "Sign off run"),
    false,
  );
  assert.match(html, /aria-current="step"/);
  assert.match(html, /Posted/);
  assert.match(html, /Short/);
  assert.match(html, /₦1,234\.56/);
  assert.match(html, /Unnamed user/);
  assert.match(html, /Resolution note not yet added/);
});

test("Payroll detail offers sign-off to a different admin and shows the shared empty state", () => {
  const { html, buttons } = renderPayrollDetail({
    ...batch6Run,
    posted_by: "u2",
    exceptions: [],
  });
  const signOff = buttons.find((button) => button.text === "Sign off run");
  assert.ok(signOff, "a different admin sees the Sign off run action");
  assert.equal(signOff.disabled, false);
  assert.match(html, /No persisted payroll exceptions/);
});

test("Payroll detail warns admins that posting is reserved for treasurers", () => {
  const { html, buttons } = renderPayrollDetail({ ...batch6Run, status: "imported" });
  assert.match(html, /Posting is reserved for treasurers; administrators cannot post runs/);
  assert.match(html, /bg-warning-soft/);
  assert.match(html, /Imported/);
  assert.equal(
    buttons.some((button) => button.text === "Post run"),
    false,
  );
});

const batch7Policy = {
  id: "pv2",
  version: 2,
  status: "proposed",
  effective_from: "2027-01-01",
  effective_to: null,
  salary_basis: "net",
  deduction_cap_bps: 7000,
  max_active_loans: 1,
  guarantors_required: 2,
  min_savings_kobo: 100000,
  loan_to_savings_multiple_x100: 300,
  interest_method: "reducing_balance",
  payroll_allocation_order: ["dues", "interest", "principal"],
  confirmation_expiry_minutes: 1440,
  otp_validity_seconds: 300,
  cash_banking_days: 2,
  dividend_frequency: "annual",
  settings: {},
  proposed_by: "u1",
  proposed_by_name: "Ada Obi",
  proposed_by_email: "ada@example.test",
  approved_by_name: null,
  approved_by_email: null,
  created_at: "2026-12-01T10:00:00Z",
};

test("Settings history badges proposed and superseded versions with actor names", () => {
  const { html } = renderPage(CooperativeSettingsPage, "/settings", {
    data: {
      session: { user_id: "u1", roles: ["admin"] },
      "policy-versions": [
        batch7Policy,
        { ...batch7Policy, id: "pv1", version: 1, status: "superseded" },
      ],
      "settings-loan-products": [],
      "effective-policy": { ...batch7Policy, version: 1, status: "approved" },
    },
  });
  assert.match(html, /Proposed/);
  assert.match(html, /Superseded/);
  assert.match(html, /Ada Obi \(ada@example\.test\)/);
  assert.match(html, /Unknown user/);
});

test("Settings approval warns the proposer with warning tokens and a scrollable table", () => {
  globalThis.window.location.search = "?tab=approval";
  try {
    const { html, buttons } = renderPage(CooperativeSettingsPage, "/settings", {
      data: {
        session: { user_id: "u1", roles: ["admin"] },
        "policy-versions": [batch7Policy],
        "settings-loan-products": [],
        "effective-policy": { ...batch7Policy, version: 1, status: "approved" },
      },
    });
    assert.match(html, /You proposed this; another admin must approve\./);
    assert.match(html, /bg-warning-soft/);
    assert.match(html, /text-warning/);
    assert.doesNotMatch(html, /amber-|emerald-|text-red-/);
    assert.match(html, /overflow-x-auto/);
    assert.match(html, /tabindex="0"/);
    assert.match(html, /comparison table/);
    assert.equal(
      buttons.some((button) => button.text === "Approve"),
      false,
    );
  } finally {
    globalThis.window.location.search = "";
  }
});

test("Staff directory formats names, badges status and stacks on small screens", () => {
  const { html } = renderPage(StaffPage, "/staff", {
    data: {
      session: { user_id: "u1", roles: ["admin"] },
      staff: {
        items: [
          {
            user_id: "u2",
            email: "bola@example.test",
            full_name: "Bola Ade",
            status: "active",
            roles: ["officer"],
            created_at: "2026-12-01T10:00:00Z",
          },
          {
            user_id: "u3",
            email: "chidi@example.test",
            full_name: null,
            status: "disabled",
            roles: [],
            created_at: "2026-12-01T10:00:00Z",
          },
        ],
        total: 2,
        page: 1,
        page_size: 25,
      },
      "role-change-proposals": { items: [], total: 0, page: 1, page_size: 25 },
    },
  });
  assert.match(html, /Bola Ade \(bola@example\.test\)/);
  assert.match(html, /Unnamed user \(chidi@example\.test\)/);
  assert.match(html, /Active/);
  assert.match(html, /Disabled/);
  assert.match(html, /md:hidden/);
});

test("Staff proposal hides approval from the proposer and never shows a raw target id", () => {
  const { html, buttons } = renderPage(StaffPage, "/staff", {
    data: {
      session: { user_id: "u1", roles: ["admin"] },
      staff: { items: [], total: 0, page: 1, page_size: 25 },
      "role-change-proposals": {
        items: [
          {
            proposal_id: "p1",
            target_user_id: "target-uuid-123",
            target_email: null,
            proposer_user_id: "u1",
            proposer_email: "ada@example.test",
            proposer_display_name: "Ada Obi (ada@example.test)",
            decided_by_display_name: null,
            role: "admin",
            action: "add",
            reason: "Cover for leave",
            status: "pending",
            created_at: "2026-12-01T10:00:00Z",
            expires_at: "2026-12-08T10:00:00Z",
            decided_at: null,
            decided_by: null,
          },
        ],
        total: 1,
        page: 1,
        page_size: 25,
      },
    },
  });
  assert.match(html, /Unknown user/);
  assert.doesNotMatch(html, /target-uuid-123/);
  assert.match(html, /Ada Obi \(ada@example\.test\)/);
  assert.match(html, /Pending/);
  assert.match(html, /The proposer cannot approve\./);
  assert.match(html, /text-warning/);
  const approve = buttons.find((button) => button.text === "Approve");
  assert.ok(approve, "approve action is rendered disabled for the proposer");
  assert.equal(approve.disabled, true);
});

const batch7AuditEvent = {
  event_id: "e1",
  timestamp: "2026-12-01T10:00:00Z",
  actor_id: "u2",
  actor_display_name: "Bola Ade (bola@example.test)",
  actor_role: "admin",
  action: "policy_approved",
  entity_type: "policy",
  entity_id: "pv2",
  safe_summary: { version: 2 },
};

test("Audit log shows verified chain, actor name and keyboard-operable rows", () => {
  const { html } = renderPage(AuditPage, "/audit", {
    data: {
      session: { user_id: "u1", roles: ["auditor"] },
      "audit-events": { items: [batch7AuditEvent], total: 1 },
      "audit-verify": { ok: true, entries_checked: 42, first_broken_position: null },
    },
  });
  assert.match(html, /Chain verified across 42 events\./);
  assert.match(html, /bg-success-soft/);
  assert.match(html, /Bola Ade \(bola@example\.test\)/);
  assert.match(html, /aria-label="View audit event policy_approved"/);
  assert.match(html, /scope="col"/);
  assert.match(html, /md:hidden/);
});

test("Audit log shows a broken chain with danger tokens", () => {
  const { html } = renderPage(AuditPage, "/audit", {
    data: {
      session: { user_id: "u1", roles: ["admin"] },
      "audit-events": { items: [batch7AuditEvent], total: 1 },
      "audit-verify": { ok: false, entries_checked: 42, first_broken_position: 7 },
    },
  });
  assert.match(html, /Chain broken at position 7\./);
  assert.match(html, /bg-danger-soft/);
  assert.match(html, /text-danger/);
});

test("Batch 8: audit table region is labelled, focusable and dates use comma WAT format", () => {
  const { html } = renderPage(AuditPage, "/audit", {
    data: {
      session: { user_id: "u1", roles: ["auditor"] },
      "audit-events": { items: [batch7AuditEvent], total: 1 },
      "audit-verify": { ok: true, entries_checked: 42, first_broken_position: null },
    },
  });
  assert.match(html, /role="region" aria-label="Audit events table"/);
  assert.match(html, /tabindex="0"/);
  assert.match(html, /1 Dec 2026, 11:00 WAT/);
  assert.match(html, /min-h-11/);
});

test("Batch 8: loans view toggles expose pressed state without tab roles", () => {
  const { html } = renderPage(LoansPage, "/loans", { data: {} });
  assert.match(html, /role="group" aria-label="Loan list view"/);
  assert.match(html, /aria-pressed=/);
  assert.doesNotMatch(html, /role="tab"/);
});
