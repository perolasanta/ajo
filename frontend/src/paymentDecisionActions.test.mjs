import assert from "node:assert/strict";
import { mkdtempSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

// Render the REAL payment decision component (used by the inbox and the
// payment detail page) and the REAL detail page, with the same test-only
// query and button stand-ins as the other page-render tests.
const here = path.dirname(fileURLToPath(import.meta.url));
const require = createRequire(import.meta.url);
const esbuild = require("esbuild");
const outfile = path.join(mkdtempSync(path.join(tmpdir(), "ajo-payment-decision-")), "bundle.cjs");
await esbuild.build({
  stdin: {
    contents: `
      import React from "react";
      import { renderToStaticMarkup } from "react-dom/server";
      import { MemoryRouter, Route, Routes } from "react-router-dom";
      import { PaymentDecisionActions } from "./pages/PaymentDecisionActions.tsx";
      import PaymentReceiptPage from "./pages/PaymentReceiptPage.tsx";
      function render(element, state = { data: {} }) {
        globalThis.__UI_STATE__ = state;
        globalThis.__UI_STATE_BUTTONS__ = [];
        const html = renderToStaticMarkup(
          React.createElement(MemoryRouter, { initialEntries: ["/payments/p1"] },
            React.createElement(Routes, null,
              React.createElement(Route, { path: "/payments/:paymentId", element }))));
        return { html, buttons: globalThis.__UI_STATE_BUTTONS__ };
      }
      export function renderActions(props) {
        return render(React.createElement(PaymentDecisionActions, props));
      }
      export function renderDetail(state) {
        return render(React.createElement(PaymentReceiptPage), state);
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
const { renderActions, renderDetail } = require(outfile);

const payment = (overrides = {}) => ({
  id: "p1",
  member_id: "m1",
  member_no: "AJ-0001",
  member_name: "Ada Okafor",
  loan_id: null,
  loan_name: null,
  purpose: "savings",
  amount_kobo: 500000,
  channel: "paystack",
  status: "pending",
  recorded_by: "system-user",
  recorded_by_name: "System",
  rejected_reason: null,
  mismatch_reason: null,
  recorded_at: "2026-12-28T10:00:00Z",
  received_on: "2026-12-28",
  receipt_no: null,
  no_eligible_confirmer: false,
  can_confirm: true,
  can_reject: true,
  cannot_decide_reason: null,
  ...overrides,
});

test("eligible staff see Confirm and Reject on paystack and virtual_account payments", () => {
  for (const channel of ["paystack", "virtual_account", "bank_transfer"]) {
    const { buttons } = renderActions({
      payment: payment({ channel }),
      userId: "officer-1",
      roles: ["officer"],
    });
    assert.deepEqual(
      buttons.map((button) => button.text),
      ["Confirm", "Reject"],
      channel,
    );
    assert.ok(
      buttons.every((button) => !button.disabled),
      channel,
    );
  }
});

test("request creator sees no enabled buttons and the reason", () => {
  const { html, buttons } = renderActions({
    payment: payment({
      can_confirm: false,
      can_reject: false,
      cannot_decide_reason: "You created the request for this payment",
    }),
    userId: "officer-1",
    roles: ["officer"],
  });
  assert.ok(buttons.every((button) => button.disabled));
  assert.match(html, /You created the request for this payment/);
});

test("non-staff roles see no decision buttons", () => {
  for (const roles of [["admin"], ["auditor"], ["committee"], ["member"]]) {
    const { buttons } = renderActions({
      payment: payment({ can_confirm: false, can_reject: false }),
      userId: "someone",
      roles,
    });
    assert.deepEqual(buttons, [], roles.join(","));
  }
});

test("mismatch payment shows the buttons and the mismatch reason", () => {
  const { html, buttons } = renderActions({
    payment: payment({ mismatch_reason: "Expected 500000 kobo, received 450000 kobo" }),
    userId: "treasurer-1",
    roles: ["treasurer"],
  });
  assert.deepEqual(
    buttons.map((button) => button.text),
    ["Confirm", "Reject"],
  );
  assert.match(html, /Expected 500000 kobo, received 450000 kobo/);
});

test("payment detail page shows decision actions for a webhook payment", () => {
  const detail = {
    ...payment(),
    provider_reference: "ajo-p1",
    confirmed_by: null,
    confirmed_at: null,
  };
  const { html, buttons } = renderDetail({
    data: {
      session: { user_id: "treasurer-1", roles: ["treasurer"] },
      payment: detail,
    },
  });
  assert.match(html, /awaiting confirmation/i);
  assert.deepEqual(
    buttons.map((button) => button.text),
    ["Confirm", "Reject"],
  );
});
