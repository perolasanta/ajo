import assert from "node:assert/strict";
import { mkdtempSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

// Render the REAL member Telegram box with the same test-only query and
// button stand-ins as the collection-requests page tests.
const here = path.dirname(fileURLToPath(import.meta.url));
const require = createRequire(import.meta.url);
const esbuild = require("esbuild");
const outfile = path.join(mkdtempSync(path.join(tmpdir(), "ajo-member-telegram-")), "bundle.cjs");
await esbuild.build({
  stdin: {
    contents: `
      import React from "react";
      import { renderToStaticMarkup } from "react-dom/server";
      import { MemoryRouter } from "react-router-dom";
      import { MemberTelegramBox } from "./pages/MemberDetailPage.tsx";
      export function renderBox(props, config) {
        globalThis.__UI_STATE__ = config;
        globalThis.__UI_STATE_BUTTONS__ = [];
        const html = renderToStaticMarkup(
          React.createElement(MemoryRouter, null,
            React.createElement(MemberTelegramBox, props)));
        return { html, buttons: globalThis.__UI_STATE_BUTTONS__ };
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
const { renderBox } = require(outfile);

const officer = { memberId: "m1", roles: ["officer"] };
const linked = { data: { "member-telegram": { linked: true } } };
const notLinked = { data: { "member-telegram": { linked: false } } };

test("pending status shows loading", () => {
  const { html } = renderBox(officer, { pendingKeys: ["member-telegram"], data: {} });
  assert.match(html, /Telegram/);
  assert.match(html, /animate-pulse|Loading/);
});

test("rejected status shows error and Retry", () => {
  const { html, buttons } = renderBox(officer, {
    errorKeys: ["member-telegram"],
    errorMessage: "Network offline",
    data: {},
  });
  assert.match(html, /Network offline|Please try again/);
  assert.ok(buttons.some((button) => button.text === "Try again"));
});

test("not linked shows Create link code for officer and treasurer", () => {
  for (const roles of [["officer"], ["treasurer"]]) {
    const { html, buttons } = renderBox({ memberId: "m1", roles }, notLinked);
    assert.match(html, /Not linked/);
    assert.ok(buttons.some((button) => button.text === "Create link code"));
  }
});

test("created code is shown once with instructions and Copy", () => {
  const { html, buttons } = renderBox({ ...officer, initialCode: "abc-CODE123" }, notLinked);
  assert.match(html, /abc-CODE123/);
  assert.match(
    html,
    /Ask the member to open @ajoappbot and send \/start CODE\. Valid for 24 hours\./,
  );
  assert.ok(buttons.some((button) => button.text === "Copy"));
});

test("created code shows the Telegram deep link with its own Copy", () => {
  const deepLink = "https://t.me/ajoappbot?start=abc-CODE123";
  const { html, buttons } = renderBox(
    { ...officer, initialCode: "abc-CODE123", initialDeepLink: deepLink },
    notLinked,
  );
  assert.match(html, /abc-CODE123/);
  assert.match(html, /https:\/\/t\.me\/ajoappbot\?start=abc-CODE123/);
  assert.match(
    html,
    /Ask the member to open @ajoappbot and send \/start CODE\. Valid for 24 hours\./,
  );
  assert.ok(buttons.filter((button) => button.text === "Copy").length >= 2);
});

test("linked shows Linked and Unlink, with a confirm step", () => {
  const { html, buttons } = renderBox(officer, linked);
  assert.match(html, /Linked/);
  assert.doesNotMatch(html, /Not linked/);
  assert.ok(buttons.some((button) => button.text === "Unlink"));

  const confirming = renderBox({ ...officer, initialConfirmingUnlink: true }, linked);
  assert.match(confirming.html, /Unlink this member from Telegram\?/);
  assert.ok(confirming.buttons.some((button) => button.text === "Confirm unlink"));
  assert.ok(confirming.buttons.some((button) => button.text === "Cancel"));
});

test("admin, auditor, committee and member do not see the box", () => {
  for (const roles of [["admin"], ["auditor"], ["committee"], ["member"], []]) {
    const { html } = renderBox({ memberId: "m1", roles }, notLinked);
    assert.equal(html, "");
  }
});
