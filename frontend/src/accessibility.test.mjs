import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import test from "node:test";

const read = (name) => readFileSync(new URL(`./${name}`, import.meta.url), "utf8");
const css = read("index.css");
const pages = readdirSync(new URL("./pages/", import.meta.url))
  .filter((name) => name.endsWith(".tsx"))
  .map((name) => [name, read(`pages/${name}`)]);

test("focus ring is visible on light and dark shell surfaces", () => {
  assert.match(css, /\*:focus-visible \{\n\s+outline: 2px solid var\(--color-primary\)/);
  assert.match(css, /\.bg-sidebar :focus-visible \{\n\s+outline-color: var\(--color-gold\)/);
  for (const [name, source] of pages) {
    assert.doesNotMatch(source, /outline-none/, name);
  }
});

test("icon-only and text buttons meet 44px touch targets on phones", () => {
  assert.match(read("ui/Overlay.tsx"), /grid size-11 shrink-0 place-items-center/);
  assert.match(read("ui/Feedback.tsx"), /grid size-11 shrink-0 place-items-center/);
  assert.match(read("ui/Overlay.tsx"), /min-h-11 items-center .*sm:min-h-0/);
  assert.match(read("App.tsx"), /min-h-11 items-center justify-between .*lg:min-h-10/);
});

test("status colours use tokens, not hardcoded palette classes", () => {
  for (const [name, source] of [...pages, ["App.tsx", read("App.tsx")]]) {
    assert.doesNotMatch(source, /(amber|red|green|stone)-\d/, name);
  }
  assert.match(css, /--color-border: #e6e4dd;/);
});

test("list view toggles use pressed buttons, not tab roles", () => {
  for (const [name, source] of pages) {
    assert.doesNotMatch(source, /role="tab(list)?"/, name);
    assert.doesNotMatch(source, /aria-selected=/, name);
  }
});

test("form errors are linked to their inputs and Field ids are unique", () => {
  assert.match(read("ui/Field.tsx"), /useId\(\)/);
  assert.match(read("pages/LoginPage.tsx"), /aria-describedby=\{error \? "login-error"/);
  assert.match(read("pages/LoginPage.tsx"), /aria-describedby=\{error \? "code-error"/);
  assert.match(
    read("pages/AccountPage.tsx"),
    /aria-describedby=\{passwordValidationError \? "password-error"/,
  );
});

test("dates keep the comma WAT format and money uses the shared formatter", () => {
  assert.doesNotMatch(read("ui/Format.tsx"), /replace\(",", ""\)/);
  assert.match(read("pages/AuditPage.tsx"), /<DateTime value=\{event\.timestamp\} \/>/);
  assert.match(read("pages/CooperativeSettingsPage.tsx"), /formatNaira\(item\.min_amount_kobo\)/);
  for (const [name, source] of pages) {
    assert.doesNotMatch(source, /_kobo \/ 100\)\.toLocaleString/, name);
  }
});

test("table scroll regions are keyboard-focusable and labelled", () => {
  for (const [name, source] of pages) {
    for (const match of source.matchAll(/<div className="[^"]*overflow-x-auto[^"]*"[^>]*>/g)) {
      assert.match(match[0], /tabIndex=\{0\}/, `${name}: ${match[0]}`);
      assert.match(match[0], /aria-label="[^"]+ table"/, `${name}: ${match[0]}`);
    }
    assert.doesNotMatch(source, /<th className=/, name);
  }
});
