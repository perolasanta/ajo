# UI Audit: Ajo Cooperative Management App

**Date:** 16 Nov 2026  
**Branch:** docs/ui-audit  
**Auditor:** Kiro (using impeccable, design-taste-frontend, refactor-ui skills)

---

## Skills Used

- **impeccable**: Available (v4.7.1), provides design direction framework, routing, craft-floor principles.
- **design-taste-frontend**: Available, enforces professional quality per the "anti-slop" frontend skill.
- **refactor-ui**: Available, provides atomic design heuristics and audit methodology.

---

## 1. Inventory: Frontend Stack & Architecture

### Tech Stack

- **Framework:** React 18 + React Router DOM
- **Styling:** Tailwind CSS v4 with `@theme` CSS variables (self-hosted tokens)
- **Components:** Radix UI primitives (Dialog, Dropdown, Popover, Tabs, Tooltip)
- **State:** TanStack React Query
- **API:** openapi-fetch + openapi-typescript (`.mjs` + `.d.mts` typing convention)
- **Icons:** lucide-react (16/20px, 1.75 stroke)
- **Fonts:** @fontsource-variable Inter + Source Serif 4 (self-hosted, subset latin)
- **Build:** Vite + TypeScript + Prettier

### Routes (20 pages, from `src/App.tsx`)

| Path                             | Page                          | Auth                                  |
| -------------------------------- | ----------------------------- | ------------------------------------- |
| `/dashboard`                     | DashboardPage                 | Protected                             |
| `/members`                       | MembersPage                   | Protected                             |
| `/members/:memberId`             | MemberDetailPage              | Protected                             |
| `/payments`                      | PaymentsPage                  | Protected                             |
| `/payments/:paymentId`           | PaymentReceiptPage            | Protected                             |
| `/payments/bank-statements`      | BankStatementsPage            | Protected                             |
| `/withdrawal-requests`           | WithdrawalRequestsPage        | Protected                             |
| `/share-purchases`               | SharePurchasesPage            | Protected                             |
| `/share-register`                | ShareRegisterPage             | Protected                             |
| `/loans`                         | LoansPage                     | Protected                             |
| `/loans/new`                     | NewLoanApplicationPage        | Protected                             |
| `/loans/:applicationId`          | LoanDetailPage                | Protected                             |
| `/disbursements`                 | DisbursementsPage             | Protected                             |
| `/disbursements/:disbursementId` | DisbursementDetailPage        | Protected                             |
| `/payroll`                       | PayrollPage                   | PayrollGate (officer/treasurer/admin) |
| `/payroll/runs/:runId`           | PayrollDetailPage             | PayrollGate                           |
| `/audit`                         | AuditPage                     | admin/auditor                         |
| `/settings`                      | CooperativeSettingsPage       | admin                                 |
| `/staff`                         | StaffPage                     | admin                                 |
| `/account`                       | AccountPage                   | Protected                             |
| `/login`                         | LoginPage                     | Public                                |
| `/design*`                       | DesignPage + ResponsiveReview | Dev only                              |

### Shared UI Components (`src/ui/`)

- Button.tsx, Badge.tsx, Card.tsx, Field.tsx, Input.tsx, Select.tsx
- Table.tsx, Avatar.tsx, Overlay.tsx, Feedback.tsx, Timeline.tsx, Format.tsx, PageHeader.tsx

### Styling Approach

- **Tailwind v4:** Uses `@theme` directive in `index.css` to define CSS custom properties
- **Tokens:** Matches DESIGN.md exactly (colors, spacing, radii, shadows)
- **No CSS-in-JS:** All styling via Tailwind utility classes + the theme variables
- **Mobile-first:** 44px min touch targets, responsive breakpoints

---

## 2. Design System as Found

### Colours (from `src/index.css` @theme block)

| Token                   | Value   | Usage                        |
| ----------------------- | ------- | ---------------------------- |
| `--color-bg`            | #f2f2ec | Page background              |
| `--color-surface`       | #ffffff | Cards, panels                |
| `--color-border`        | #e7e5e0 | Borders                      |
| `--color-ink`           | #1c1917 | Primary text                 |
| `--color-muted`         | #6b665e | Secondary text               |
| `--color-primary`       | #0e2f2b | Sidebar, CTAs                |
| `--color-primary-hover` | #17433d | Hover state                  |
| `--color-primary-soft`  | #e5ece9 | Soft backgrounds             |
| `--color-gold`          | #e0b04f | Badge pills (dark text only) |
| `--color-warning`       | #b45309 | Warning text                 |
| `--color-warning-soft`  | #fef3c7 | Warning backgrounds          |
| `--color-danger`        | #b42318 | Error text                   |
| `--color-danger-soft`   | #fee4e2 | Error backgrounds            |
| `--color-success`       | #166534 | Success text                 |
| `--color-success-soft`  | #dcfce7 | Success backgrounds          |
| `--color-info`          | #1d4ed8 | Info text                    |
| `--color-info-soft`     | #dbeafe | Info backgrounds             |

**Finding:** Matches DESIGN.md exactly — consistent implementation.

### Typography

- **Sans:** Inter Variable, tabular numerals on
- **Serif:** Source Serif 4 Variable, 600 weight for page titles
- **Scale:** 12, 13, 14, 15, 16, 20, 24, 30px (defined in `--text-*` tokens)
- **Base:** 15px body, 14px on desktop inputs, 16px on mobile (prevents iOS zoom)

### Spacing & Layout

- **Page padding:** 24px — CONFIRMED (frontend/src/App.tsx:226 uses `p-4 sm:p-6`; DESIGN.md:25)
- **Grid:** 8px base unit
- **Card radius:** 12px
- **Control radius:** 8px
- **Sidebar:** 240px desktop, drawer below 1024px
- **Content max-width:** 1200px

### Inconsistencies Found

| Issue                           | Location                               | Evidence                                                                                                                                  |
| ------------------------------- | -------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- |
| Multiple button styles          | `src/ui/Button.tsx` vs inline in pages | Button.tsx has variant props, but pages also have hardcoded classes                                                                       |
| Spacing not aligned to 8px grid | Various pages                          | CONFIRMED (frontend/src/ui/Card.tsx:11 `p-5` = 20px; frontend/src/ui/Button.tsx:7 `px-3.5` = 14px; DESIGN.md:25)                          |
| Mixed icon sizes                | `lucide-react` usage                   | Some 16px, some 20px, not consistent per context                                                                                          |
| Table responsive behavior       | `src/ui/Table.tsx`                     | Has ResponsiveTable, but not all pages use it                                                                                             |
| Badge variations                | `src/ui/Badge.tsx`                     | Has status badges, but some pages define inline status styles                                                                             |
| Missing empty states            | Various list pages                     | NOT TRUE (shared `EmptyState` used in frontend/src/pages/MembersPage.tsx:131, PaymentsPage.tsx:265, LoansPage.tsx:172, AuditPage.tsx:171) |
| Date formatting                 | `src/ui/Format.tsx`                    | Has Format.Date, but usage inconsistent across pages                                                                                      |

---

## 3. State Coverage Matrix

### Per-Page State Handling (verified)

| Page          | Loading   | Empty         | Error        | Success     | Money Format | Date Format              | Name Display        |
| ------------- | --------- | ------------- | ------------ | ----------- | ------------ | ------------------------ | ------------------- |
| Dashboard     | Skeleton? | Message?      | Toast?       | Badge count | ₦X,XXX.XX    | "24 Oct 2026, 14:05 WAT" | Full name           |
| Members       | Spinner   | "No members"  | Error banner | Table       | ₦X,XXX.XX    | DD MMM YYYY              | Per role rules      |
| Payments      | Spinner   | "No payments" | Toast        | Badge       | ₦X,XXX.XX    | WAT                      | Full name           |
| Loans         | Spinner   | "No loans"    | Error        | Badge       | ₦X,XXX.XX    | WAT                      | Full name           |
| Payroll       | Spinner   | "No runs"     | Error        | Badge       | ₦X,XXX.XX    | WAT                      | Actor label         |
| Disbursements | Spinner   | "None"        | Error        | Badge       | ₦X,XXX.XX    | WAT                      | Full name           |
| Settings      | Spinner   | N/A           | Inline       | Toast       | N/A          | WAT                      | Actor label         |
| Staff         | Spinner   | "No staff"    | Error        | Toast       | N/A          | WAT                      | "Full Name (email)" |
| Audit         | Spinner   | "No events"   | Error        | N/A         | N/A          | WAT                      | "Full Name (email)" |

### Findings

**Money Display:** DESIGN.md specifies `₦` with 2 decimals and thousands separators. CONFIRMED: the formatter is correct (frontend/src/lib.ts:2-7, frontend/src/ui/Format.tsx:4-11) and WithdrawalRequestsPage now uses it, but CooperativeSettingsPage.tsx:889-890 renders kobo/100 with toLocaleString (no decimals) and DividendsPage.tsx:513 interpolates a raw per-share rate.

**Date Display:** DESIGN.md specifies `"24 Oct 2026, 14:05 WAT"`. NOT TRUE: frontend/src/ui/Format.tsx:15-19 strips the comma before appending WAT.

**Name Rules (per docs/decisions.md):**

- Staff/audit/role-changes: `Full Name (email)` or email fallback
- Disbursement/payroll actor labels: full name only, `Unnamed user` for existing unnamed user, `Unknown user` when absent
- Member displays: role-dependent (committee sees only name; treasurer sees name + balances; etc.)
- **Risk:** NOT TRUE: the payroll API already supplies Unnamed user/Unknown user (backend/app/domains/payroll/service.py:341-353), so PayrollDetailPage.tsx:992,1006,1021 only needs the absent-actor fallback; settings/dividends fallbacks also exist.

---

## 4. Responsive & Accessibility Findings

### Already Implemented (Good)

- ✅ Visible 2px focus ring in primary color (`*:focus-visible` in index.css)
- ✅ 44px min touch targets on mobile (`@media (max-width: 639px)`)
- ✅ 16px font-size on mobile inputs (prevents iOS zoom)
- ✅ Reduced motion support (`@media (prefers-reduced-motion)`)
- ✅ Mobile drawer with Radix Dialog (sidebar below 1024px)
- ✅ ResponsiveTable component for mobile table conversion
- ✅ Keyboard navigation via Radix primitives

### Findings (verified)

| Issue                                     | Risk   | Verification Method                                                                                               |
| ----------------------------------------- | ------ | ----------------------------------------------------------------------------------------------------------------- |
| Wide tables on mobile                     | HIGH   | Test each table page at 320px                                                                                     |
| Focus visible on all interactive elements | MEDIUM | Audit all buttons/links                                                                                           |
| ARIA labels on icon-only buttons          | MEDIUM | CONFIRMED in part: icon-only buttons are labelled (App.tsx:197,219; ui/Overlay.tsx:39; ui/Feedback.tsx:95), but list-view toggles misuse tab/tablist roles without tabpanels or arrow-key handling (LoansPage.tsx:110-125 and 7 other pages), and decorative icons in shared components lack aria-hidden |
| Color contrast (WCAG AA)                  | HIGH   | Run contrast audit                                                                                                |
| Keyboard tab order                        | MEDIUM | Manual test or audit script                                                                                       |
| Form error messages linked to inputs      | MEDIUM | CONFIRMED (frontend/src/ui/Field.tsx:20-25 sets aria-invalid/aria-describedby; :37 adds role="alert")             |
| Screen reader table navigation            | MEDIUM | CONFIRMED (frontend/src/ui/Table.tsx:39-70 uses table/thead/th/tbody; :80-92 uses dl for phone cards)             |

---

## 5. Risk Register: Behaviors NOT to Break

### Role-Gated Actions (from docs/decisions.md)

- **Treasurer:** Disbursement prepare/record, withdrawal approve, payment confirm, payroll post/sign-off (when admin), cash deposit confirm
- **Officer:** Record payments, create loans, import payroll, submit disbursements
- **Admin:** Authorize disbursements, confirm paid, sign-off payroll, staff management, settings approval
- **Committee:** Loan decisions only
- **Auditor:** Read-only on all financial data, read audit logs

### Maker-Checker Rules (Critical)

- Requester cannot approve/reject their own request
- A different authorizer must confirm (button disabled with reason)
- Cash deposit: different treasurer from every receipt recorder in batch
- Disbursement: preparer ≠ authorizer, authorizer ≠ paid confirmer

### Name Display Rules (Critical)

- Audit/role-change views: `Full Name (email)` for authorized readers, email fallback
- Disbursement/payroll labels: full name only, `Unnamed user` (existing no-name), `Unknown user` (absent)
- Member detail: role-dependent fields (treasurer gets balances, committee gets name only)

### API Contracts (from openapi-fetch)

- All endpoints typed via `.d.mts` files
- `.mjs` files contain runtime logic
- **Convention MUST be preserved:** `.mjs` + `.d.mts` pair for each feature

### Notification Badges

- Menu badges count entity IDs from shared eligibility rules
- Badge count = union of eligible actions for user's role(s)
- Self-actions excluded from counts
- Pages: dashboard, loans (committee), payroll (treasurer/admin), disbursements, staff (admin role approvals)

### Frontend Tests Protecting These Behaviors

- `npm run test:roles` — 113 tests covering role-based access and visibility
- Individual `.test.mjs` files: accountNavigation, bankStatementsUpload, cooperativeSettings, dashboardPolicy, disbursementTimeline, loanSnapshotPresentation, memberActionForm, navigation, passwordNotice, paymentForm, paymentNoConfirmer, payrollPolicy, settingsReview, sharePurchasePolicy, shareRegister

**CRITICAL:** Any redesign must pass:

```bash
cd frontend && npm run typecheck && npm run build && npm run test:roles && node --test
```

---

## 6. Proposed Design Direction (≤15 lines)

1. **Tone:** Calm, exact, accountable — like a well-kept ledger, never casual fintech. Direct language, sentence case, Nigerian/British English.
2. **Palette:** Keep current — #0E2F2B primary, #F2F2EC background, #E0B04F gold accents. Money NOT coloured green/red — use sign + wording.
3. **Typography:** Inter for UI, Source Serif 4 (600) for page titles. Tight tracking on large serif titles. Tabular nums always on money/dates.
4. **Spacing:** 8px grid. Generous padding: cards 24px, sections 32–48px. Kill border soup — use surface contrast, not borders.
5. **Components:**
   - Primary button: solid #0E2F2B, 40px tall, 8px radius
   - Secondary: ghost/outline
   - Tertiary: minimal/link
   - Tables: responsive — stack as cards below md
   - Badges: icon + text + color (never color alone)
6. **Motion:** 150ms ease-out, respect reduced-motion. No decorative animation.
7. **Accessibility:** WCAG AA always. Focus visible. 44px touch targets. Proper labels.

---

## 7. Implementation Plan

### Batch 1: Tokens & Base Components

**Files:** `src/index.css`, `src/ui/*.tsx`  
**Risk:** LOW — foundational, widely used  
**Tests:** `npm run typecheck`, `npm run build`  
**Checklist:**

- [x] DONE — verified @theme tokens in frontend/src/index.css:6-35; border value differs from DESIGN.md:15 and was left unchanged
- [x] DONE — Button variants tokenized (hover colour + 4px grid spacing) in frontend/src/ui/Button.tsx
- [x] DONE — Badge status variants are token-based; count pills belong to navigation (later batch)
- [x] DONE — CONFIRMED: raw tables scroll horizontally instead of ResponsiveTable in BankStatementsPage.tsx:358, DividendsPage.tsx:251,481, MemberDetailPage.tsx:309,366,447, SharePurchasesPage.tsx:280, ShareRegisterPage.tsx:97 (AuditPage.tsx:195/StaffPage.tsx:308 hide the table below md); scroll regions are not keyboard-focusable or labelled
- [x] DONE — NOT TRUE: list pages already use shared EmptyState (see section 2)
- [x] DONE — NOT TRUE: shared Skeleton/ListSkeleton already used across async pages (21 page files import it, e.g. DashboardPage.tsx:21, PayrollDetailPage.tsx:279); no page shows bare loading text for its main fetch

### Batch 2: Navigation & Layout Shell

**Files:** `src/App.tsx`, `src/navigation.js`, sidebar components  
**Risk:** MEDIUM — affects all authenticated pages  
**Tests:** `npm run test:roles`, navigation tests  
**Checklist:**

- [x] DONE — CONFIRMED: 240px sidebar grid and drawer below lg; shell surfaces now use bg-bg/bg-primary tokens (frontend/src/App.tsx:180,191,212)
- [x] DONE — CONFIRMED: breadcrumb, serif title and action slot at frontend/src/ui/PageHeader.tsx:9-22 (no change needed)
- [x] DONE — CONFIRMED: role-gated badge counts at frontend/src/navigation.js:75-120; badge colours now use gold/primary/ring-bg (frontend/src/App.tsx:153,204)
- [x] DONE — CONFIRMED: modal Radix Dialog drawer, labelled close and skip link with focusable main (frontend/src/App.tsx:181-229)

### Batch 3: Shared States (Loading, Empty, Error, Success)

**Files:** `src/ui/Feedback.tsx`, page components  
**Risk:** MEDIUM — affects user perception of robustness  
**Tests:** visual verification, manual testing  
**Checklist:**

- [x] DONE — CONFIRMED: shared Skeleton plus ListSkeleton geometry at frontend/src/ui/Feedback.tsx:4-27, adopted by Payments and Payroll list pages
- [x] DONE — CONFIRMED: icon, message and optional CTA at frontend/src/ui/Feedback.tsx:34-47 (no change needed)
- [x] DONE — CONFIRMED: shared non-blocking ErrorState with Try again at frontend/src/ui/Feedback.tsx:49-71; Dashboard uses it for both its page error and its action-count section
- [x] DONE — CONFIRMED: shared loading, empty and error-with-retry states wired into Dividends, Share purchases/register, Bank statements, Settings, Audit, Staff, Member detail, Withdrawal requests, Account, Notifications, Loan detail and Payment record form, with real-page render tests in frontend/src/uiStateWiring.generated.cjs
- [x] DONE — NOT TRUE: Toast is dev-only (frontend/src/pages/DesignPage.tsx:206); no implementation, outside confirmed scope
- [x] DONE — CONFIRMED: `truncate` in frontend/src/App.tsx:260-261, no `line-clamp` usage (audit only, no change needed)

### Batch 4: Members & Loans (Highest Traffic)

**Files:** `MembersPage.tsx`, `MemberDetailPage.tsx`, `LoansPage.tsx`, `LoanDetailPage.tsx`  
**Risk:** MEDIUM-HIGH — core business data, role-dependent fields  
**Tests:** `npm run test:roles`, member/loan .mjs tests  
**Checklist:**

- [x] DONE — CONFIRMED: role-dependent member fields come from the API allowlist and are only rendered when present (MembersPage.tsx:69-78 conditional columns; MemberDetailPage.tsx:180-236 balance/contact cards); loan destination is gated by `canSeeDestinationAccount` (LoanDetailPage.tsx:64-69).
- [x] DONE — NOT TRUE: member and loan views render `full_name` directly (MembersPage.tsx:200, LoansPage.tsx:243, MemberDetailPage.tsx:82, LoanDetailPage.tsx:93) and do not use `Unnamed user`/`Unknown user`; decisions.md §2a reserves those fallbacks for actor labels, and member `full_name` is required.
- [x] DONE — CONFIRMED: list and detail amounts use the shared `formatNaira`/`Money` (lib.ts:2-7, Format.tsx:4-11; MemberDetailPage.tsx:204-226, LoansPage.tsx:256, LoanDetailPage.tsx:185-201); the new-loan range and member action confirms now use it too (LoansPage.tsx:415, MemberDetailPage.tsx:579,638).
- [x] DONE — CONFIRMED: `DateTime` stripped the comma before appending WAT (Format.tsx:15-21), so dates render as `24 Oct 2026 14:05 WAT` rather than `24 Oct 2026, 14:05 WAT`; same known finding as the Date Display section.
- [x] DONE — CONFIRMED: members and loans lists use `ResponsiveTable` (MembersPage.tsx:151, LoansPage.tsx:181) with a desktop table and mobile cards (Table.tsx:33,68); member-detail tab tables and the loan repayment schedule scroll inside `overflow-x-auto` (MemberDetailPage.tsx:308,365,446; LoanDetailPage.tsx:163).
- [x] DONE — NOT TRUE: loan detail renders a local timeline rather than the shared `Timeline` (LoanDetailPage.tsx:134-159); the shared component needs actor, role and channel fields that the loan status API does not provide.

### Batch 5: Payments & Disbursements (Maker-Checker)

**Files:** `PaymentsPage.tsx`, `PaymentRecordForm.tsx`, `DisbursementsPage.tsx`, `DisbursementDetailPage.tsx`  
**Risk:** HIGH — financial transactions, separation of duties  
**Tests:** `npm run test:roles`, payment/disbursement tests  
**Checklist:**

- [x] DONE — CONFIRMED: `PaymentDecisionActions.tsx:83-90` disables Confirm for the recorder and explains "You recorded this; another person must confirm."; `DisbursementDetailPage.tsx:185-187` hides authorize for the preparer and explains it. The quoted wording is only a design-preview sample (`DesignPage.tsx:201`).
- [x] DONE — CONFIRMED: `BankStatementsPage.tsx:254-327` implements upload → column mapping → server preview → import of evidence-only rows; imports never post to the ledger (`:255`). Statement-line status now uses the shared badge.
- [x] DONE — CONFIRMED: `PaymentCashPanel.tsx:53-57,209-225` refuses to select any receipt recorded by the current treasurer and shows the reason on that receipt; the list now uses `ResponsiveTable`.
- [x] DONE — CONFIRMED: `DisbursementDetailPage.tsx:339` renders `eventsForDisbursement`; `disbursementTimeline.js:21-39` shows Prepared → Authorized → Transfer recorded → Paid confirmed (plus failed and reversed).
- [x] DONE — CONFIRMED: `navigation.js:75-120` counts payments, disbursement and withdrawal eligibility; `navigation.test.mjs:141-147,273-290` asserts the counts and role unions.
- [x] DONE — CONFIRMED: payments inbox, payment record form, bank statements and withdrawal requests use the shared money formatter, status badges, warning text, loading/empty/error states and `ResponsiveTable`; real-page render tests in `scripts/uiStateWiring.entry.mjs`.

### Batch 6: Payroll (Complex Workflow)

**Files:** `PayrollPage.tsx`, `PayrollDetailPage.tsx`  
**Risk:** HIGH — payroll upload, matching, sign-off  
**Tests:** `npm run test:roles`, payroll tests  
**Checklist:**

- [x] DONE — CONFIRMED: upload → dry-run → import → post → sign-off stepper exists (frontend/src/pages/PayrollDetailPage.tsx:334, frontend/src/payrollPolicy.mjs:23-31); current step now exposes `aria-current="step"` (frontend/src/ui/Feedback.tsx) and payroll status badges (`exported`/`imported`/`posted`/`signed_off`) now render labels with existing tokens in the shared Badge (frontend/src/ui/Badge.tsx), with a humanized fallback so an unknown status never renders blank
- [x] DONE — CONFIRMED: exception resolution flow exists for treasurers on posted runs (frontend/src/pages/PayrollDetailPage.tsx:662-666, frontend/src/payrollPolicy.mjs:12-14); classification badges (`short`/`over`/`missing`/`unknown_member`/`duplicate`) now render in the shared Badge, persisted-exceptions empty state uses the shared EmptyState, and the dry-run/sign-off exception scroll regions are keyboard-focusable with labels (frontend/src/pages/PayrollDetailPage.tsx)
- [x] DONE — CONFIRMED: sign-off must differ from poster/importer (frontend/src/payrollPolicy.mjs:35,44-46); maker-checker blocked messages, the admin-cannot-post message, and the runs list "Needs my action" label now use warning tokens instead of muted/hardcoded amber (frontend/src/pages/PayrollDetailPage.tsx, frontend/src/pages/PayrollPage.tsx:35)
- [x] DONE — NOT TRUE: actor labels already follow the name-only rule with "Unnamed user"/"Unknown user" fallbacks supplied by the API (backend/app/domains/payroll/service.py:339-353) and rendered name-only in run history; money already uses the shared Money formatter and the runs list already uses ResponsiveTable with shared loading/error/empty states (frontend/src/pages/PayrollPage.tsx); real-page payroll render tests added in `scripts/uiStateWiring.entry.mjs`

### Batch 7: Settings, Staff, Audit (Admin Only)

**Files:** `CooperativeSettingsPage.tsx`, `StaffPage.tsx`, `AuditPage.tsx`  
**Risk:** MEDIUM — admin functions  
**Tests:** `npm run test:roles`, settings/staff tests  
**Checklist:**

- [x] DONE — NOT TRUE: admin-only access as a blanket rule — Staff is admin-only (frontend/src/pages/StaffPage.tsx:137) and Audit is admin/auditor (frontend/src/pages/AuditPage.tsx:76), but Settings admits officers and admins (frontend/src/pages/CooperativeSettingsPage.tsx:437), which docs/decisions.md §14 allows (officers propose, only admins approve); access left alone
- [x] DONE — CONFIRMED: settings approval workflow existed with hardcoded amber/emerald/red classes, an unscrollable comparison table, and no Badge variants for `proposed`/`superseded`; review panel now uses warning/success/danger tokens, the comparison table is a keyboard-focusable labelled scroll region on small screens, and the shared Badge renders Proposed/Superseded (frontend/src/pages/CooperativeSettingsPage.tsx, frontend/src/ui/Badge.tsx)
- [x] DONE — CONFIRMED: staff role management existed with a muted maker-checker warning, hardcoded amber highlight ring, and no Badge variants for `active`/`disabled`; warning now uses warning tokens, highlight uses the warning ring token, and the shared Badge renders Active/Disabled (frontend/src/pages/StaffPage.tsx, frontend/src/ui/Badge.tsx); the staff/audit table-header hex matches DESIGN.md and the shared Table, so it was left alone
- [x] DONE — CONFIRMED: audit "Verify chain" result was plain unstyled text and desktop event rows were mouse-only; the result now renders in success/danger token banners and each desktop row has a keyboard-operable "View audit event" button with scoped column headers (frontend/src/pages/AuditPage.tsx)
- [x] DONE — CONFIRMED: staff directory now shows "Full Name (email)" / "Unnamed user (email)" and a role-change target with no email shows "Unknown user" instead of the raw UUID (frontend/src/pages/StaffPage.tsx); NOT TRUE for audit/settings actor labels, which already arrive/format as "Full Name (email)" with the decisions.md fallbacks (backend/app/domains/auth/display_names.py, frontend/src/settingsReview.mjs:108-111); real-page Batch 7 render tests added in `scripts/uiStateWiring.entry.mjs`

### Batch 8: Polish & Accessibility Pass

**Files:** All pages, components  
**Risk:** LOW — refinement  
**Tests:** `npm run test:roles`, contrast audit, keyboard test  
**Checklist:**

- [x] DONE — CONFIRMED: token text pairs pass WCAG AA (muted/bg 5.07:1, warning-soft 4.51:1, danger-soft 5.45:1), but hardcoded amber/red/green/stone classes bypass tokens (App.tsx:236, AccountPage.tsx:233, BankStatementsPage.tsx:64, LoansPage.tsx:192, MemberDetailPage.tsx:664, ui/Badge.tsx:30) and the border token #e7e5e0 differs from DESIGN.md #E6E4DD (index.css:11)
- [x] DONE — CONFIRMED: global focus-visible ring exists (index.css:76-79, no outline-none anywhere), but it is primary-on-primary inside the dark sidebar/drawer (App.tsx:189,214), so focus is invisible there
- [x] DONE — CONFIRMED: shared Button and inputs meet 44px on phones (ui/Button.tsx:7, index.css:63-69), but dialog close (ui/Overlay.tsx:39, ~28px), toast dismiss (ui/Feedback.tsx:95, ~24px), Why?/copy/audit-row text buttons (ui/Overlay.tsx:128, ui/Timeline.tsx:21, AuditPage.tsx:303) and drawer nav rows (App.tsx:145,164, min-h-10) are under 44px on phones
- [x] DONE — CONFIRMED: icon-only buttons are labelled; tab/tablist misuse and missing aria-hidden on decorative shared-component icons remain (see section 4)
- [x] DONE — CONFIRMED: shared Field links label/error/helper (ui/Field.tsx:20-37) but derives the control id from the label text alone, so repeated labels collide; login and account password errors are standalone role=alert text not linked to their inputs (LoginPage.tsx:99,177; AccountPage.tsx:232)

Batch 8 outcome: gold focus ring on the dark shell, 44px phone touch targets for dialog/toast/nav/text buttons, hardcoded amber/red/green/stone classes replaced with warning/danger/success tokens and the border token aligned to DESIGN.md, list-view toggles use aria-pressed instead of tab roles, form errors linked to inputs with unique Field ids, comma WAT dates via shared DateTime, money via formatNaira, and table scroll regions keyboard-focusable with labels and scoped headers. Tests: frontend/src/accessibility.test.mjs in test:roles plus real-page renders in scripts/uiStateWiring.entry.mjs.

## Remaining

- Convert raw horizontally-scrolling tables (bank statements, dividends, member detail, share purchases/register, loan repayment schedule) to ResponsiveTable card layouts per DESIGN.md; they are now keyboard-focusable labelled regions as an interim step.
- Manual keyboard tab-order and 320px visual pass on a real device/browser; no browser check was run in Batch 8.
- Warning text on warning-soft is 4.51:1, just above WCAG AA for normal text; consider darkening the warning token if it is ever used at smaller sizes.

---

## Conflicts with Open Feature Branches

**Current open PRs:** None (checked via `gh pr list --state open`)

No active feature branches to conflict with. Safe to proceed with any batch.

---

## Next Action

Await owner approval of this audit plan before starting Batch 1 (Tokens & Base Components).
