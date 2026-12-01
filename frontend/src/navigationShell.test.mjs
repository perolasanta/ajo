import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import {
  formatMenuBadge,
  menuActionCount,
  menuButtonLabel,
  navigation,
  navigationTarget,
  totalVisibleActionCount,
  visibleNavigation,
} from "./navigation.js";

const read = (name) => readFileSync(new URL(`./${name}`, import.meta.url), "utf8");
const app = read("App.tsx");
const pageHeader = read("ui/PageHeader.tsx");
const packageJson = read("../package.json");

test("navigation shell uses theme tokens for its surfaces and badges", () => {
  assert.match(app, /lg:grid-cols-\[240px_minmax\(0,1fr\)\]/);
  assert.match(app, /bg-bg\/95 px-4 backdrop-blur lg:hidden/);
  assert.match(app, /bg-primary\/55/);
  assert.match(app, /bg-sidebar/);
  assert.match(app, /bg-gold px-1\.5 text-\[11px\] font-semibold leading-none text-primary/);
  assert.match(
    app,
    /bg-gold px-1 text-\[10px\] font-semibold leading-none text-primary ring-2 ring-bg/,
  );
  assert.doesNotMatch(app, /bg-\[#[0-9A-Fa-f]{3,8}\]/);
});

test("active link state is visible and the header keeps breadcrumb, title and actions", () => {
  assert.match(app, /className=\{\(\{ isActive \}\) =>/);
  assert.match(app, /isActive \? "bg-white\/12 font-medium text-white" : ""/);
  assert.match(pageHeader, /breadcrumb && <p className="mb-1 text-xs text-muted">/);
  assert.match(pageHeader, /font-serif text-\[32px\] font-semibold/);
  assert.match(pageHeader, /\{children && <div className="w-full sm:w-auto">/);
});

test("badge counts follow the role eligibility rules", () => {
  const summary = {
    payroll: { awaiting_posting: 1, awaiting_sign_off: 2 },
    withdrawal_requests: { awaiting_approval: 3 },
    loans: { awaiting_decision: 4, disputed_or_paused: 5 },
  };
  assert.equal(menuActionCount("Payroll", summary, ["treasurer"]), 1);
  assert.equal(menuActionCount("Payroll", summary, ["admin"]), 2);
  assert.equal(menuActionCount("Payroll", summary, ["treasurer", "admin"]), 3);
  assert.equal(menuActionCount("Payroll", summary, ["committee"]), 0);
  assert.equal(menuActionCount("Withdrawal requests", summary, ["officer"]), 0);
  assert.equal(menuActionCount("Withdrawal requests", summary, ["treasurer"]), 3);
  assert.equal(menuActionCount("Loans", summary, ["committee"]), 4);
  assert.equal(menuActionCount("Loans", summary, ["treasurer"]), 5);
  assert.equal(
    totalVisibleActionCount(visibleNavigation(["committee"]), summary, ["committee"]),
    4,
  );
  assert.equal(formatMenuBadge(0), null);
  assert.equal(formatMenuBadge(100), "99+");
  assert.match(formatMenuBadge(7), /^7$/);
  assert.equal(menuButtonLabel(0), "Open navigation");
  assert.match(menuButtonLabel(2), /2 items need action/);
});

test("role-based menu items and badge links stay inside allowed routes", () => {
  for (const role of ["officer", "committee", "treasurer", "admin", "auditor"]) {
    const paths = visibleNavigation([role]).map((item) => item.path);
    for (const path of paths) {
      const item = navigation.find((entry) => entry.path === path);
      assert.ok(item.roles.includes(role), `${role} cannot open ${path}`);
    }
  }
  assert.ok(!visibleNavigation(["committee"]).some((item) => item.path === "/payroll"));
  assert.match(navigationTarget("Payments", 1), /\?action=needed$/);
  assert.match(navigationTarget("Withdrawal requests", 1), /\?mine=needed$/);
  assert.equal(navigationTarget("Payments", 0), "/payments");
});

test("mobile drawer opens, closes and keeps its controls labelled", () => {
  assert.match(app, /Dialog\.Root open=\{drawer\} onOpenChange=\{setDrawer\}/);
  assert.match(app, /aria-label=\{menuLabel\}/);
  assert.match(app, /aria-expanded=\{drawer\}/);
  assert.match(app, /Dialog\.Overlay/);
  assert.match(app, /Dialog\.Content/);
  assert.match(app, /Dialog\.Title className="sr-only">Navigation/);
  assert.match(app, /Dialog\.Close asChild/);
  assert.match(app, /aria-label="Close navigation"/);
  assert.match(app, /onClick=\{closeDrawer\}/);
  assert.match(packageJson, /"@radix-ui\/react-dialog"/);
});

test("skip link comes first in tab order and moves focus to main", () => {
  assert.ok(app.indexOf('href="#main-content"') < app.indexOf("<aside"));
  assert.match(app, /Skip to content/);
  assert.match(app, /focus:not-sr-only focus:fixed/);
  assert.match(app, /focus:rounded-control focus:bg-surface/);
  assert.match(app, /focus:px-4 focus:py-2 focus:text-sm focus:font-medium focus:text-ink/);
  assert.match(app, /id="main-content" tabIndex=\{-1\}/);
});
