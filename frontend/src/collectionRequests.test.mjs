import assert from "node:assert/strict";
import { mkdtempSync, readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import {
  buildCollectionPayload,
  canCreateCollectionRequests,
  canReadCollectionRequests,
  collectionStatusLabel,
  parseNairaAmountToKobo,
  subaccountLast4,
  validateCollectionDraft,
} from "./collectionRequests.mjs";
import { getRouteDecision, visibleNavigation } from "./navigation.js";

// Render the REAL page (and its form / pay-details components) with the same
// test-only query and button stand-ins as scripts/uiStateWiring.entry.mjs,
// bundled in-test with esbuild (already installed with Vite).
const here = path.dirname(fileURLToPath(import.meta.url));
const require = createRequire(import.meta.url);
const esbuild = require("esbuild");
const outfile = path.join(mkdtempSync(path.join(tmpdir(), "ajo-collection-")), "bundle.cjs");
await esbuild.build({
  stdin: {
    contents: `
      import React from "react";
      import { renderToStaticMarkup } from "react-dom/server";
      import { MemoryRouter, Route, Routes } from "react-router-dom";
      import CollectionRequestsPage, {
        CollectionCreateForm,
        CollectionPayDetails,
        PaystackSubaccountBox,
      } from "./pages/CollectionRequestsPage.tsx";
      function render(element, config, entry = "/collection-requests") {
        globalThis.__UI_STATE__ = config;
        globalThis.__UI_STATE_BUTTONS__ = [];
        const html = renderToStaticMarkup(
          React.createElement(MemoryRouter, { initialEntries: [entry] },
            React.createElement(Routes, null,
              React.createElement(Route, { path: "/collection-requests", element }),
              React.createElement(Route, { path: "/collection-requests/:requestId", element }))));
        return { html, buttons: globalThis.__UI_STATE_BUTTONS__ };
      }
      export function renderPage(config, entry) {
        return render(React.createElement(CollectionRequestsPage), config, entry);
      }
      export function renderForm(props, config) {
        return render(React.createElement(CollectionCreateForm, props), config);
      }
      export function renderPayDetails(request) {
        return render(React.createElement(CollectionPayDetails, { request }), { data: {} });
      }
      export function renderSubaccountBox(roles) {
        return render(React.createElement(PaystackSubaccountBox, { roles }), { data: {} });
      }
    `,
    resolveDir: here,
    loader: "tsx",
  },
  bundle: true,
  platform: "node",
  format: "cjs",
  target: "node20",
  outfile,
  alias: { "@tanstack/react-query": path.join(here, "testSupport", "queryStub.mjs") },
  plugins: [
    {
      name: "capture-buttons",
      setup(build) {
        build.onResolve({ filter: /Button$/ }, (args) =>
          args.path === "../ui/Button" || args.path === "./Button"
            ? { path: path.join(here, "testSupport", "buttonStub.mjs") }
            : undefined,
        );
      },
    },
  ],
  logLevel: "error",
});
const { renderPage, renderForm, renderPayDetails, renderSubaccountBox } = require(outfile);

const sessionFor = (roles) => ({ user_id: "u1", email: "ada@example.test", roles });
const openRequest = {
  id: "cr1",
  member_id: "m1",
  member_name: "Ada Okafor",
  member_no: "AJ-0001",
  purpose: "savings",
  loan_id: null,
  expected_amount_kobo: 100050,
  provider: "paystack",
  reference: "ajo-cr1",
  channel: "bank_transfer",
  status: "open",
  expires_at: "2026-12-26T10:00:00Z",
  account_number: "0123456789",
  account_name: "Ada Okafor",
  bank_name: "Wema Bank",
  checkout_url: null,
  member_on_telegram: false,
  payment_id: null,
  paid_amount_kobo: null,
  failure_reason: null,
  created_by: "u1",
  created_by_name: "Ada Officer",
  created_at: "2026-12-25T10:00:00Z",
};

test("kobo conversion is exact, including grouped naira", () => {
  assert.equal(parseNairaAmountToKobo("1,000.50"), 100050);
  assert.equal(parseNairaAmountToKobo("0.01"), 1);
  assert.equal(parseNairaAmountToKobo("250"), 25000);
  for (const value of ["0", "-5", "1.001", "abc", ""]) {
    assert.throws(() => parseNairaAmountToKobo(value));
  }
  assert.deepEqual(
    buildCollectionPayload({
      memberId: "m1",
      purpose: "savings",
      loanId: "",
      amountNaira: "1,000.50",
      roles: ["officer"],
    }),
    { member_id: "m1", purpose: "savings", loan_id: null, amount_kobo: 100050 },
  );
});

test("collection roles: officer/treasurer create, admin/auditor read only", () => {
  assert.equal(canCreateCollectionRequests(["officer"]), true);
  assert.equal(canCreateCollectionRequests(["treasurer"]), true);
  for (const role of ["admin", "auditor", "committee", "member"]) {
    assert.equal(canCreateCollectionRequests([role]), false, role);
  }
  for (const role of ["officer", "treasurer", "admin", "auditor"]) {
    assert.equal(canReadCollectionRequests([role]), true, role);
    assert.equal(getRouteDecision([role], "/collection-requests").allowed, true, role);
    assert.ok(
      visibleNavigation([role]).some((item) => item.path === "/collection-requests"),
      role,
    );
  }
  assert.equal(canReadCollectionRequests(["committee"]), false);
  assert.equal(getRouteDecision(["committee"], "/collection-requests").allowed, false);
  const names = visibleNavigation(["officer"]).map((item) => item.name);
  assert.equal(names.indexOf("Collection requests"), names.indexOf("Payments") + 1);
});

test("draft validation requires member, purpose, loan for repayment and amount", () => {
  const base = {
    memberId: "m1",
    purpose: "savings",
    loanId: "",
    amountNaira: "10",
    roles: ["officer"],
  };
  assert.equal(validateCollectionDraft(base), null);
  assert.match(validateCollectionDraft({ ...base, memberId: "" }), /Choose a member/);
  assert.match(validateCollectionDraft({ ...base, purpose: "loan_repayment" }), /Choose a loan/);
  assert.match(validateCollectionDraft({ ...base, amountNaira: "1.001" }), /two decimal/);
  assert.match(validateCollectionDraft({ ...base, roles: ["auditor"] }), /officer or treasurer/);
  assert.equal(collectionStatusLabel("part_paid"), "Part paid");
  assert.equal(subaccountLast4("ACCT_1234wxyz"), "wxyz");
});

test("pending fetch shows the shared loading skeleton", () => {
  const { html } = renderPage({
    data: { session: sessionFor(["officer"]), "collection-members": [] },
    pendingKeys: ["collection-requests"],
  });
  assert.match(html, /aria-label="Loading collection requests"/);
  assert.match(html, /animate-pulse/);
});

test("rejected fetch shows error state with a working retry", () => {
  const config = {
    data: { session: sessionFor(["treasurer"]), "collection-members": [] },
    errorKeys: ["collection-requests"],
    refetches: 0,
  };
  const { html, buttons } = renderPage(config);
  assert.match(html, /Collection requests could not be loaded/);
  assert.match(html, /Try again/);
  const retry = buttons.find((button) => /Try again/.test(button.text));
  assert.ok(retry, "retry button rendered");
  retry.onClick();
  assert.equal(config.refetches, 1);
});

test("empty list shows the empty message", () => {
  const { html } = renderPage({
    data: {
      session: sessionFor(["auditor"]),
      "collection-requests": [],
      "collection-members": [],
    },
  });
  assert.match(html, /No collection requests yet/);
});

test("list shows badge, member, formatNaira amount, expiry and detail link", () => {
  const { html } = renderPage({
    data: {
      session: sessionFor(["admin"]),
      "collection-requests": [
        openRequest,
        { ...openRequest, id: "cr2", status: "part_paid", paid_amount_kobo: 50000 },
        { ...openRequest, id: "cr3", status: "expired" },
        { ...openRequest, id: "cr4", status: "failed" },
        { ...openRequest, id: "cr5", status: "paid", payment_id: "p1" },
      ],
      "collection-members": [],
    },
  });
  assert.match(html, /Ada Okafor/);
  assert.match(html, /Member no\. AJ-0001/);
  assert.match(html, /₦1,000\.50/);
  for (const label of ["Open", "Part paid", "Expired", "Failed", "Paid"]) {
    assert.match(html, new RegExp(label));
  }
  assert.match(html, /href="\/collection-requests\/cr1"/);
  assert.match(html, /WAT/);
});

test("created request pay details show bank, account, amount, expiry and copy button", () => {
  const { html, buttons } = renderPayDetails(openRequest);
  assert.match(html, /Wema Bank/);
  assert.match(html, /0123456789/);
  assert.match(html, /₦1,000\.50/);
  assert.match(html, /Expires/);
  assert.doesNotMatch(html, /Transfer account expires/);
  assert.doesNotMatch(html, /Request expires/);
  assert.match(html, /Member not on Telegram/);
  assert.match(html, /Copy account number/);
  assert.ok(buttons.some((button) => /Copy account number/.test(button.text)));
});

test("detail view shows pay details and the linked pending payment", () => {
  const { html } = renderPage(
    {
      data: {
        session: sessionFor(["auditor"]),
        "collection-request": { ...openRequest, status: "paid", payment_id: "p9" },
      },
    },
    "/collection-requests/cr1",
  );
  assert.match(html, /Back to collection requests/);
  assert.match(html, /0123456789/);
  assert.match(html, /href="\/payments\/p9"/);
  assert.match(html, /Ada Officer/);
});

test("officer sees the create form; auditor and admin do not", () => {
  for (const [roles, expected] of [
    [["officer"], true],
    [["treasurer"], true],
    [["auditor"], false],
    [["admin"], false],
  ]) {
    const { html } = renderPage({
      data: {
        session: sessionFor(roles),
        "collection-requests": [],
        "collection-members": [],
      },
    });
    assert.equal(/New collection request/.test(html), expected, roles.join(","));
  }
});

test("failed submit keeps the typed values and shows its error", () => {
  const { html } = renderForm(
    {
      roles: ["officer"],
      initialDraft: {
        memberId: "m1",
        purpose: "savings",
        loanId: "",
        amountNaira: "1,000.50",
      },
      initialError: "Paystack is not configured",
    },
    {
      data: { "collection-members": [{ id: "m1", full_name: "Ada Okafor", member_no: "AJ-0001" }] },
    },
  );
  assert.match(html, /Paystack is not configured/);
  assert.match(html, /value="1,000\.50"/);
  assert.match(html, /Ada Okafor · AJ-0001/);
  // The submit catch path must not clear the draft (retry stays idempotent).
  const page = readFileSync(new URL("./pages/CollectionRequestsPage.tsx", import.meta.url), "utf8");
  const catchBlock = page.slice(page.indexOf("} catch (error) {"), page.indexOf("} finally {"));
  assert.match(catchBlock, /setFormError\(errorMessage\(error\)\)/);
  assert.doesNotMatch(catchBlock, /setDraft\(emptyDraft\)/);
  assert.match(page, /disabled=\{busy\}/);
});

test("sub-account box is admin only and never echoes a full code", () => {
  assert.match(renderSubaccountBox(["admin"]).html, /Paystack sub-account/);
  assert.doesNotMatch(renderSubaccountBox(["officer"]).html, /Paystack sub-account/);
  assert.doesNotMatch(renderSubaccountBox(["auditor"]).html, /Paystack sub-account/);
  const page = readFileSync(new URL("./pages/CollectionRequestsPage.tsx", import.meta.url), "utf8");
  assert.match(page, /subaccountLast4\(result\.subaccount_code\)/);
  assert.match(page, /Sub-account code set ····\{savedLast4\}/);
});
