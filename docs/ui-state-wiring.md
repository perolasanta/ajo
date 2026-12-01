# UI state wiring inventory

Scope: every page and tab component that loads data through `useQuery`. "Shared" means a component imported from `src/ui/Feedback.tsx` (`Skeleton`/`ListSkeleton`, `EmptyState`, `ErrorState`). A local wrapper built on `EmptyState` is **not** a shared error state.

| Page / tab | Data hook(s) and fetch | Shared loading | Shared empty | Shared error with Retry |
|---|---|---|---|---|
| Dashboard | `session` `/auth/me`, `dashboard` `getDashboardSummary`, `actionSummary` `getNotificationSummary` | yes | yes | yes (shared `ErrorState` for dashboard and action-count section) |
| Members | `members` `getMembers` | yes (`MemberSkeleton`) | yes | no — local `ErrorState` wrapper |
| Loans list | `session`, `summary`, `loans` `getLoanApplications` | yes | yes | no — local `ErrorState` wrapper |
| New loan application (Loans tab) | `members` `getMembers`, `products` `getLoanProducts`, `member` `getMember` | partial (inputs disabled, no Skeleton) | no | no — inline field errors |
| Loan detail | `detail` `getLoanApplication`, `session`, `beneficiary` `getMember` | yes (`Skeleton`) | yes | no — inline empty/error returns |
| Payments inbox (list + needed tab) | `session`, `summary`, `payments` `getPayments` | yes (`ListSkeleton`) | yes | no — local `PaymentsError` |
| Payments cash tab / `PaymentCashPanel` | `receipts` `getCashAwaitingDeposit`, `summary` `getCashOnHandSummary` | yes (`Skeleton`) | yes | no — inline `role="alert"` + Retry |
| Payment receipt | `session`, `payment` `getPayment` | yes (`Skeleton`) | yes | no — whole-page `EmptyState` error, no Retry |
| Payment record form | `members` `getMembers`, `loans` `getMemberLoans` | no (controls disabled) | no | no — inline alerts, manual retry link |
| Disbursements list | `session`, `readyLoans`, `summary`, `disbursements` | yes (`Skeleton`) | yes | no — local `ListError` |
| Disbursement detail | `session`, `detail` `getDisbursement` | yes (`Skeleton`) | yes | no — local `DetailError` |
| Payroll list | `session`, `profiles`, `summary`, `runs` | yes (`ListSkeleton`) | yes | no — local `ListError` |
| Payroll detail | `session`, `run` `getPayrollRun` | yes (`Skeleton`) | yes | no — local `DetailError` |
| Dividends list | `session`, `effectivePolicyQuery`, `runs`, `run` detail, `members` | yes (`Skeleton`) | yes | no — inline error paragraphs and local empty error |
| Share purchases | `session`, `summary`, `members`, `savings`, `purchases` | partial (`Skeleton`) | yes | no — inline errors, silent `savings` fallback |
| Share register | `register` `getShareRegister` | yes (`Skeleton`) | yes | no — inline error paragraph |
| Bank statements | `session`, `lines` `getBankStatementLines` | yes (`Skeleton`) | yes | no — inline error paragraph |
| Audit | `session`, `audit` `getAuditEvents`, `verification` `verifyAuditChain` | yes (`Skeleton`) | yes | no — local `ErrorState` wrapper |
| Staff (staff tab + role proposals tab) | `session`, `staff` `getStaff`, `summary`, `proposals` | yes (`Skeleton`) | yes | no — local `PageError` wrapper |
| Settings tabs (policy, products, history, proposals) | `session`, `policyQuery`, `effectivePolicy`, `settingsLoanProducts`, `summary` | partial (`Skeleton`) | partial | no — silent `data ?? []` fallbacks |
| Account sections (profile, sessions, Telegram) | `profile`, `sessions`, `telegram` | no (plain text or inline) | no | no — inline text + Retry buttons |
| Member detail tabs (overview, statement, loans, activity) | `member`, `member-tab`, `member-withdrawals` | yes (`Skeleton`) | yes | no — local `MemberError` and tab-level error props |
| Withdrawal requests | `session`, `summary`, `requests` | yes (`Skeleton`) | yes | no — inline error paragraph |
| Notifications | `telegram` `/me/telegram` | no | no | no — inline text |

Gaps to close: shared error-with-retry in every section, loading/empty text in the Account, Notifications, Settings, and form sections, and removal of silent `?? []` / `?? {}` fallbacks on query errors.
