import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

const read = (name) => readFileSync(new URL(`./${name}`, import.meta.url), "utf8");
const feedback = read("ui/Feedback.tsx");
const dashboard = read("pages/DashboardPage.tsx");
const payments = read("pages/PaymentsPage.tsx");
const payroll = read("pages/PayrollPage.tsx");

test("shared loading skeletons keep caller geometry and an accessible label", () => {
  assert.match(feedback, /animate-pulse rounded-control bg-border/);
  assert.match(feedback, /export function ListSkeleton/);
  assert.match(feedback, /<div className="space-y-3" aria-label=\{label\}>/);
  assert.match(feedback, /Array\.from\(\{ length: rows \}/);
  assert.match(
    payments,
    /ListSkeleton rows=\{3\} className="h-\[88px\] w-full" label="Loading payments"/,
  );
  assert.match(
    payroll,
    /SharedListSkeleton rows=\{3\} className="h-\[88px\] w-full" label="Loading payroll runs"/,
  );
});

test("empty state keeps its icon, message and optional call to action", () => {
  assert.match(feedback, /Inbox className="mx-auto size-6 text-muted" aria-hidden="true"/);
  assert.match(feedback, /<h2 className="mt-3 font-serif text-lg font-semibold">\{title\}<\/h2>/);
  assert.match(feedback, /\{action && <div className="mt-4">\{action\}<\/div>\}/);
});

test("error state is non-blocking, announced and offers retry", () => {
  assert.match(feedback, /export function ErrorState/);
  assert.match(
    feedback,
    /role="alert" className="rounded-card border border-border bg-surface p-4"/,
  );
  assert.match(feedback, /AlertTriangle className="mt-0\.5 size-5 shrink-0 text-danger"/);
  assert.match(
    feedback,
    /<Button type="button" variant="secondary" className="mt-3" onClick=\{retry\}>/,
  );
  assert.match(feedback, /Try again/);
});

test("a failed action-count call stays inside its section and does not blank the page", () => {
  assert.match(dashboard, /actionSummary\.isError && \(/);
  assert.match(dashboard, /title="Action counts could not be loaded"/);
  assert.match(dashboard, /detail=\{errorDetail\(actionSummary\.error\)\}/);
  assert.match(dashboard, /retry=\{\(\) => void actionSummary\.refetch\(\)\}/);
  assert.match(dashboard, /!actionSummary\.isError && cards\.every\(/);
  assert.match(dashboard, /\{cards\.map\(\(card\) =>/);
  assert.match(dashboard, /Request ID: \$\{error\.requestId\}/);
});
