# UI state wiring inventory

Scope: every page and tab component that loads data through `useQuery`. "Shared" means a component imported from `src/ui/Feedback.tsx` (`Skeleton`/`ListSkeleton`, `EmptyState`, `ErrorState`). A local wrapper built on `EmptyState` is **not** a shared error state.

| Page / tab | Data hook(s) and fetch | Shared loading | Shared empty | Shared error with Retry |
|---|---|---|---|---|
| Dashboard | `session` `/auth/me`, `dashboard` `getDashboardSummary`, `actionSummary` `getNotificationSummary` | yes | yes | yes (shared `ErrorState` for dashboard and action-count section) |
| Members | `members` `getMembers` | yes (`MemberSkeleton`) | yes | yes — shared `ErrorState` |
| Loans list | `session`, `summary`, `loans` `getLoanApplications` | yes | yes | yes — shared `ErrorState` |
| New loan application (Loans tab) | `members` `getMembers`, `products` `getLoanProducts`, `member` `getMember` | yes (`ListSkeleton`) | yes | yes — shared `ErrorState` for members and products |
| Loan detail | `detail` `getLoanApplication`, `session`, `beneficiary` `getMember` | yes (`Skeleton`) | yes | no — inline empty/error returns |
| Payments inbox (list + needed tab) | `session`, `summary`, `payments` `getPayments` | yes (`ListSkeleton`) | yes | yes — shared `ErrorState` for session and payments |
| Payments cash tab / `PaymentCashPanel` | `receipts` `getCashAwaitingDeposit`, `summary` `getCashOnHandSummary` | yes (`Skeleton`) | yes | yes — shared `ErrorState` for both queries |
| Payment receipt | `session`, `payment` `getPayment` | yes (`Skeleton`) | yes | yes — shared `ErrorState` with Retry for both queries |
| Payment record form | `members` `getMembers`, `loans` `getMemberLoans` | no (controls disabled) | no | no — inline alerts, manual retry link |
| Disbursements list | `session`, `readyLoans`, `summary`, `disbursements` | yes (`Skeleton`) | yes | yes — shared `ErrorState` |
| Disbursement detail | `session`, `detail` `getDisbursement` | yes (`Skeleton`) | yes | no — local `DetailError` (remaining) |
| Payroll list | `session`, `profiles`, `summary`, `runs` | yes (`ListSkeleton`) | yes | yes — shared `ErrorState` for runs |
| Payroll detail | `session`, `run` `getPayrollRun` | yes (`Skeleton`) | yes | no — local `DetailError` |
| Dividends list | `session`, `effectivePolicyQuery`, `runs`, `run` detail, `members` | yes (`Skeleton`) | yes | yes — shared `ErrorState` for periods, runs, run detail and member names |
| Share purchases | `session`, `summary`, `members`, `savings`, `purchases` | partial (`Skeleton`) | yes | yes — shared `ErrorState` for purchases, members, savings and summary |
| Share register | `register` `getShareRegister` | yes (`Skeleton`) | yes | yes — shared `ErrorState` |
| Bank statements | `session`, `lines` `getBankStatementLines` | yes (`Skeleton`) | yes | yes — shared `ErrorState` for session and lines |
| Audit | `session`, `audit` `getAuditEvents`, `verification` `verifyAuditChain` | yes (`Skeleton`) | yes | yes — shared `ErrorState` for audit and chain verification |
| Staff (staff tab + role proposals tab) | `session`, `staff` `getStaff`, `summary`, `proposals` | yes (`Skeleton`) | yes | yes — shared `ErrorState` for staff, proposals and summary |
| Settings tabs (policy, products, history, proposals) | `session`, `policyQuery`, `effectivePolicy`, `settingsLoanProducts`, `summary` | yes (`Skeleton`) | yes | yes — shared `ErrorState` for session, policy, history, products, summary and proposals |
| Account sections (profile, sessions, Telegram) | `profile`, `sessions`, `telegram` | no (plain text or inline) | no | no — inline text + Retry buttons |
| Member detail tabs (overview, statement, loans, activity) | `member`, `member-tab`, `member-withdrawals` | yes (`Skeleton`) | yes | yes — shared `ErrorState` for member, tabs and requests |
| Withdrawal requests | `session`, `summary`, `requests` | yes (`Skeleton`) | yes | yes — shared `ErrorState` for requests and summary |
| Notifications | `telegram` `/me/telegram` | no | no | no — inline text |

Wired in this change (with real-page render tests): Members, Loans list, New loan application, Payments inbox, Payments cash panel, Disbursements list, Payroll list, Dividends list and run detail, Share purchases, Share register, Bank statements, Settings tabs, Audit, Staff, Member detail tabs, Withdrawal requests. Payment receipt is wired but not yet render-tested.

Remaining gaps: shared error-with-retry in Loan detail, Payment record form, Disbursement detail, Payroll detail, Account sections and Notifications; loading/empty text in Account, Notifications and form sections; removal of silent `?? []` fallbacks on query errors.

Test harness: `scripts/build-state-tests.cjs` bundles `scripts/uiStateWiring.entry.mjs` with a query stand-in and a button handler recorder (installed `esbuild`, no new packages). Run `node scripts/build-state-tests.cjs && node --test src/uiStateWiring.generated.cjs`.
