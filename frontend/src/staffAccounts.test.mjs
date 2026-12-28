import assert from "node:assert/strict";
import { mkdtempSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

// Render the REAL staff-account components with the same test-only query and
// button stand-ins as the member Telegram tests.
const here = path.dirname(fileURLToPath(import.meta.url));
const require = createRequire(import.meta.url);
const esbuild = require("esbuild");
const outfile = path.join(mkdtempSync(path.join(tmpdir(), "ajo-staff-accounts-")), "bundle.cjs");
await esbuild.build({
  stdin: {
    contents: `
      import React from "react";
      import { renderToStaticMarkup } from "react-dom/server";
      import { MemoryRouter } from "react-router-dom";
      import StaffPage, { AddStaffBox, StaffDeactivate, StaffResetPassword } from "./pages/StaffPage.tsx";
      import { ForcedChangePasswordScreen } from "./pages/ChangePasswordPage.tsx";
      function render(element) {
        globalThis.__UI_STATE__ = { data: {} };
        globalThis.__UI_STATE_BUTTONS__ = [];
        const html = renderToStaticMarkup(
          React.createElement(MemoryRouter, null, element));
        return { html, buttons: globalThis.__UI_STATE_BUTTONS__ };
      }
      export function renderAdd(props) {
        return render(React.createElement(AddStaffBox, props));
      }
      export function renderReset(props) {
        return render(React.createElement(StaffResetPassword, props));
      }
      export function renderDeactivate(props) {
        return render(React.createElement(StaffDeactivate, props));
      }
      export function renderStaffPage(state) {
        globalThis.__UI_STATE__ = state;
        globalThis.__UI_STATE_BUTTONS__ = [];
        const html = renderToStaticMarkup(
          React.createElement(MemoryRouter, null, React.createElement(StaffPage)));
        return { html, buttons: globalThis.__UI_STATE_BUTTONS__ };
      }
      export function renderForced(props) {
        return render(React.createElement(ForcedChangePasswordScreen, props));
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
const { renderAdd, renderReset, renderForced, renderDeactivate, renderStaffPage } = require(
  outfile,
);

const officer = {
  user_id: "u1",
  email: "officer@example.test",
  full_name: "Officer One",
  status: "active",
  roles: ["officer"],
  created_at: "2026-01-01T00:00:00Z",
};

test("add staff form asks for full name and email", () => {
  const { html, buttons } = renderAdd({});
  assert.match(html, /Add staff/);
  assert.match(html, /Full name/);
  assert.match(html, /Email/);
  assert.ok(buttons.some((button) => button.text === "Add staff"));
});

test("temporary password is shown once with Copy and the private-sharing text", () => {
  const { html, buttons } = renderAdd({ initialTemporaryPassword: "Temp-pass-123456" });
  assert.match(html, /Temp-pass-123456/);
  assert.match(
    html,
    /Share this with the person in private\. It is shown only once\. They must change it at first login\./,
  );
  assert.ok(buttons.some((button) => button.text === "Copy"));
});

test("reset password has a confirm step naming the person", () => {
  const { buttons } = renderReset({ person: officer, currentUserId: "admin1" });
  assert.ok(buttons.some((button) => button.text === "Reset password"));

  const confirming = renderReset({
    person: officer,
    currentUserId: "admin1",
    initialConfirming: true,
  });
  assert.match(confirming.html, /Reset password for Officer One \(officer@example\.test\)\?/);
  assert.ok(confirming.buttons.some((button) => button.text === "Confirm reset"));
  assert.ok(confirming.buttons.some((button) => button.text === "Cancel"));
});

test("no reset button for yourself, admins, or the disabled System account", () => {
  for (const props of [
    { person: officer, currentUserId: "u1" },
    { person: { ...officer, roles: ["admin"] }, currentUserId: "admin1" },
    {
      person: { ...officer, full_name: "System", status: "disabled", roles: [] },
      currentUserId: "admin1",
    },
  ]) {
    const { html } = renderReset(props);
    assert.equal(html, "");
  }
});

test("forced change screen asks for temporary and new password", () => {
  const { html, buttons } = renderForced({});
  assert.match(html, /Change your password/);
  assert.match(html, /Temporary password/);
  assert.match(html, /New password/);
  assert.ok(buttons.some((button) => button.text === "Change password"));
});

test("add staff form offers a role select with the approval help text", () => {
  const { html } = renderAdd({});
  assert.match(html, /Role/);
  assert.match(html, /No role yet/);
  for (const role of ["officer", "committee", "treasurer", "admin", "auditor"]) {
    assert.match(html, new RegExp(`value="${role}"`));
  }
  assert.match(
    html,
    /A different admin must approve this role before the person gets access to its pages\. They can log in and set their password in the meantime\./,
  );
});

test("add staff result states the role proposal outcome", () => {
  const created = renderAdd({
    initialTemporaryPassword: "Temp-pass-123456",
    initialRoleProposal: { status: "created", reason: null },
  });
  assert.match(created.html, /Role proposal sent for approval/);

  const notPossible = renderAdd({
    initialTemporaryPassword: "Temp-pass-123456",
    initialRoleProposal: {
      status: "not_possible",
      reason: "At least two active admins are required for maker-checker role changes",
    },
  });
  assert.match(notPossible.html, /two active admins are required/);
  assert.doesNotMatch(notPossible.html, /Role proposal sent for approval/);

  const notRequested = renderAdd({
    initialTemporaryPassword: "Temp-pass-123456",
    initialRoleProposal: { status: "not_requested", reason: null },
  });
  assert.match(notRequested.html, /No role was requested/);
});

test("deactivate button has a confirm step naming the person and the effect", () => {
  const { buttons } = renderDeactivate({ person: officer, currentUserId: "admin1" });
  assert.ok(buttons.some((button) => button.text === "Deactivate"));

  const confirming = renderDeactivate({
    person: officer,
    currentUserId: "admin1",
    initialConfirming: true,
  });
  assert.match(confirming.html, /Deactivate Officer One \(officer@example\.test\)\?/);
  assert.match(
    confirming.html,
    /They will be signed out and can no longer log in\. Past records keep their name\./,
  );
  assert.ok(confirming.buttons.some((button) => button.text === "Confirm deactivate"));
  assert.ok(confirming.buttons.some((button) => button.text === "Cancel"));
});

test("disabled rows offer reactivate; none for yourself or the System account", () => {
  const disabled = { ...officer, status: "disabled" };
  const { buttons } = renderDeactivate({ person: disabled, currentUserId: "admin1" });
  assert.ok(buttons.some((button) => button.text === "Reactivate"));
  assert.ok(!buttons.some((button) => button.text === "Deactivate"));

  for (const props of [
    { person: officer, currentUserId: "u1" },
    { person: disabled, currentUserId: "u1" },
    {
      person: {
        ...officer,
        email: "system@ajo.invalid",
        full_name: "System",
        status: "disabled",
        roles: [],
      },
      currentUserId: "admin1",
    },
  ]) {
    const { html } = renderDeactivate(props);
    assert.equal(html, "");
  }
});

test("admin rows show the remove-role-first hint instead of deactivate", () => {
  const { html, buttons } = renderDeactivate({
    person: { ...officer, roles: ["admin"] },
    currentUserId: "admin1",
  });
  assert.match(html, /Remove the admin role through a role-change proposal before deactivating/);
  assert.ok(!buttons.some((button) => button.text === "Deactivate"));
});

test("server refusal reason is shown plainly", () => {
  const { html } = renderDeactivate({
    person: officer,
    currentUserId: "admin1",
    initialConfirming: true,
    initialError: "This account is already disabled",
  });
  assert.match(html, /role="alert"/);
  assert.match(html, /This account is already disabled/);
});

test("staff page renders each row action once per layout", () => {
  const disabled = {
    ...officer,
    user_id: "u2",
    email: "treasurer@example.test",
    full_name: "Treasurer Two",
    status: "disabled",
    roles: ["treasurer"],
  };
  const { html } = renderStaffPage({
    data: {
      session: { user_id: "admin1", roles: ["admin"] },
      staff: { items: [officer, disabled], total: 2, page: 1, page_size: 25 },
      "notification-summary": { role_changes: { awaiting_approval: 0 } },
      "role-change-proposals": { items: [], total: 0, page: 1, page_size: 25 },
    },
  });
  const mobileStart = html.indexOf("md:hidden");
  assert.ok(mobileStart > 0);
  const layouts = [html.slice(0, mobileStart), html.slice(mobileStart)];
  const count = (text, label) => text.split(`>${label}<`).length - 1;
  for (const layout of layouts) {
    assert.equal(count(layout, "Deactivate"), 1);
    assert.equal(count(layout, "Reactivate"), 1);
    assert.equal(count(layout, "Reset password"), 1);
    assert.equal(count(layout, "Edit name"), 2);
  }
});
