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
import { PaymentCashPanel } from "../src/pages/PaymentCashPanel";
import DisbursementsPage from "../src/pages/DisbursementsPage";
import PayrollPage from "../src/pages/PayrollPage";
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
