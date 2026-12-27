import assert from "node:assert/strict";
import { mkdtempSync, readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

// Render the REAL forced change-password screen with the same test-only query
// and button stand-ins as the staff-account tests.
const here = path.dirname(fileURLToPath(import.meta.url));
const require = createRequire(import.meta.url);
const esbuild = require("esbuild");
const outfile = path.join(mkdtempSync(path.join(tmpdir(), "ajo-forced-password-")), "bundle.cjs");
await esbuild.build({
  stdin: {
    contents: `
      import React from "react";
      import { renderToStaticMarkup } from "react-dom/server";
      import { MemoryRouter } from "react-router-dom";
      import {
        ForcedChangePasswordScreen,
        forcedChangeErrorMessage,
      } from "./pages/ChangePasswordPage.tsx";
      export function renderForced(props) {
        globalThis.__UI_STATE__ = { data: {} };
        globalThis.__UI_STATE_BUTTONS__ = [];
        const html = renderToStaticMarkup(
          React.createElement(
            MemoryRouter,
            null,
            React.createElement(ForcedChangePasswordScreen, props),
          ),
        );
        return { html, buttons: globalThis.__UI_STATE_BUTTONS__ };
      }
      export { forcedChangeErrorMessage };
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
const { renderForced, forcedChangeErrorMessage } = require(outfile);

test("success shows a confirmation and Continue redirects into the app", () => {
  let continued = 0;
  const { html, buttons } = renderForced({
    initialSuccess: true,
    onChanged: () => {
      continued += 1;
    },
  });
  assert.match(html, /Password changed\./);
  assert.match(html, /role="status"/);
  // The form is gone, so the temporary password cannot be resubmitted.
  assert.doesNotMatch(html, /Temporary password/);
  const continueButton = buttons.find((button) => button.text === "Continue");
  assert.ok(continueButton);
  continueButton.onClick();
  assert.equal(continued, 1);
});

test("each server failure reason is shown, never a blank or generic 403", () => {
  assert.match(
    forcedChangeErrorMessage(
      403,
      "forbidden",
      "You do not have permission to view this information.",
    ),
    /Current password is incorrect/,
  );
  assert.match(
    forcedChangeErrorMessage(
      422,
      "unprocessable_entity",
      "The new password must differ from the current password",
    ),
    /must differ from the current password/,
  );
  assert.match(
    forcedChangeErrorMessage(
      422,
      "unprocessable_entity",
      "New password must be between 12 and 128 characters",
    ),
    /between 12 and 128 characters/,
  );
  assert.match(
    forcedChangeErrorMessage(429, "rate_limited", "Password change is temporarily locked"),
    /temporarily locked|too many attempts/i,
  );
  assert.match(
    forcedChangeErrorMessage(
      403,
      "csrf_failed",
      "You do not have permission to view this information.",
    ),
    /session|try again/i,
  );
  assert.match(forcedChangeErrorMessage(0, undefined, ""), /Unable to change password/);
});

test("failure renders in an alert region and retry stays possible", () => {
  const message = forcedChangeErrorMessage(403, "forbidden", "masked");
  const { html, buttons } = renderForced({ initialError: message });
  assert.match(html, /role="alert"/);
  assert.match(html, /Current password is incorrect/);
  assert.match(html, /aria-describedby="change-password-error"/);
  const submit = buttons.find((button) => button.text === "Change password");
  assert.ok(submit);
  assert.equal(submit.disabled, false);
});

test("submit button is disabled while the change is pending", () => {
  const { buttons } = renderForced({ initialPending: true });
  const submit = buttons.find((button) => button.text === "Change password");
  assert.ok(submit);
  assert.equal(submit.disabled, true);
});

test("page refreshes the session before navigating, so the shell cannot bounce back", () => {
  const source = readFileSync(path.join(here, "pages", "ChangePasswordPage.tsx"), "utf8");
  assert.match(source, /fetchQuery|refetchQueries/);
  assert.match(source, /await queryClient\.(fetchQuery|refetchQueries)/);
  assert.match(source, /navigate\(/);
});
