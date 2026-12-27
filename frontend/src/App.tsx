import * as Dialog from "@radix-ui/react-dialog";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { LogOut, Menu, X } from "lucide-react";
import { lazy, Suspense, useEffect, useState } from "react";
import {
  Link,
  Navigate,
  NavLink,
  Outlet,
  Route,
  Routes,
  useLocation,
  useNavigate,
} from "react-router-dom";
import { getNotificationSummary, request } from "./api/client";
import {
  ACCESS_DENIED_NOTICE,
  accountMenuBlocks,
  DEFAULT_LANDING_PATH,
  formatMenuBadge,
  getRouteDecision,
  menuButtonLabel,
  menuActionCount,
  navigationTarget,
  totalVisibleActionCount,
  visibleNavigation,
} from "./navigation";
import { canViewPayroll } from "./payrollPolicy.mjs";
import type { MemberListItem, NotificationSummary } from "./api/schema";
import { Avatar } from "./ui/Avatar";
import { Skeleton } from "./ui/Feedback";

type Session = {
  user_id: string;
  email: string;
  full_name?: string | null;
  roles: string[];
  mfa_enabled?: boolean;
  must_change_password?: boolean;
};

const LoginPage = lazy(() => import("./pages/LoginPage"));
const MembersPage = lazy(() => import("./pages/MembersPage"));
const MemberDetailPage = lazy(() => import("./pages/MemberDetailPage"));
const LoansPage = lazy(() => import("./pages/LoansPage"));
const NewLoanApplicationPage = lazy(() =>
  import("./pages/LoansPage").then((module) => ({ default: module.NewLoanApplicationPage })),
);
const LoanDetailPage = lazy(() => import("./pages/LoanDetailPage"));
const DisbursementsPage = lazy(() => import("./pages/DisbursementsPage"));
const DisbursementDetailPage = lazy(() => import("./pages/DisbursementDetailPage"));
const DesignPage = lazy(() => import("./pages/DesignPage"));
const PayrollPage = lazy(() => import("./pages/PayrollPage"));
const PayrollDetailPage = lazy(() => import("./pages/PayrollDetailPage"));
const BankStatementsPage = lazy(() => import("./pages/BankStatementsPage"));
const AuditPage = lazy(() => import("./pages/AuditPage"));
const DashboardPage = lazy(() => import("./pages/DashboardPage"));
const StaffPage = lazy(() => import("./pages/StaffPage"));
const CooperativeSettingsPage = lazy(() => import("./pages/CooperativeSettingsPage"));
const WithdrawalRequestsPage = lazy(() => import("./pages/WithdrawalRequestsPage"));
const SharePurchasesPage = lazy(() => import("./pages/SharePurchasesPage"));
const ShareRegisterPage = lazy(() => import("./pages/ShareRegisterPage"));
const DividendsPage = lazy(() => import("./pages/DividendsPage"));
const PaymentsPage = lazy(() => import("./pages/PaymentsPage"));
const CollectionRequestsPage = lazy(() => import("./pages/CollectionRequestsPage"));
const PaymentReceiptPage = lazy(() => import("./pages/PaymentReceiptPage"));
const AccountPage = lazy(() => import("./pages/AccountPage"));
const ChangePasswordPage = lazy(() => import("./pages/ChangePasswordPage"));

const fakeMembers: MemberListItem[] = [
  {
    id: "ada",
    member_no: "AJ-0001",
    full_name: "Ada Okafor",
    phone_e164: "+234 803 000 0001",
    email: "ada@example.test",
    status: "approved",
    joined_on: "2025-01-01",
  },
  {
    id: "uche",
    member_no: "AJ-0002",
    full_name: "Uche Nwosu",
    phone_e164: "+234 803 000 0002",
    email: "uche@example.test",
    status: "awaiting confirmation",
    joined_on: "2025-02-01",
  },
  {
    id: "tunde",
    member_no: "AJ-0003",
    full_name: "Tunde Adebayo",
    phone_e164: "+234 803 000 0003",
    email: "tunde@example.test",
    status: "repaying",
    joined_on: "2025-03-01",
  },
];

function LoadingPage() {
  return (
    <main className="p-6">
      <Skeleton className="h-7 w-40" />
      <Skeleton className="mt-6 h-60 w-full" />
    </main>
  );
}

function Shell({
  session,
  onLogout,
  children,
  notificationSummary,
}: {
  session: Session;
  onLogout?: () => void;
  children: React.ReactNode;
  notificationSummary?: NotificationSummary;
}) {
  const [drawer, setDrawer] = useState(false);
  const location = useLocation();
  const links = visibleNavigation(session.roles);
  const totalActionCount = totalVisibleActionCount(links, notificationSummary, session.roles);
  const menuLabel = menuButtonLabel(totalActionCount);
  const locationState = location.state as { notice?: string } | null;
  const notice = locationState?.notice === ACCESS_DENIED_NOTICE ? locationState.notice : undefined;
  const closeDrawer = () => setDrawer(false);
  const navigationContent = (
    <>
      <Link
        to="/dashboard"
        className="font-serif text-[30px] font-semibold leading-none tracking-[-0.04em] text-white"
        onClick={closeDrawer}
      >
        Ajo
      </Link>
      <p className="mt-2 text-xs text-white/65">Example Cooperative Society</p>
      <nav className="mt-8 space-y-1" aria-label="Main navigation">
        {links.map(({ name, path }) => {
          const actionCount = menuActionCount(name, notificationSummary, session.roles);
          const badgeText = formatMenuBadge(actionCount);
          const target = navigationTarget(name, actionCount);
          return (
            <NavLink
              key={path}
              to={target}
              onClick={closeDrawer}
              className={({ isActive }) =>
                `flex min-h-11 items-center justify-between rounded-control px-3 text-sm text-white/85 transition hover:bg-white/10 lg:min-h-10 ${isActive ? "bg-white/12 font-medium text-white" : ""}`
              }
            >
              <span>{name}</span>
              {badgeText !== null && (
                <span
                  aria-label={`${actionCount} action ${actionCount === 1 ? "item" : "items"}`}
                  className="ml-3 inline-flex h-5 min-w-5 items-center justify-center rounded-full bg-gold px-1.5 text-[11px] font-semibold leading-none text-primary"
                >
                  {badgeText}
                </span>
              )}
            </NavLink>
          );
        })}
      </nav>
      <AccountIdentityLink session={session} onClick={closeDrawer} />
      {onLogout && (
        <button
          type="button"
          className="mt-3 flex min-h-11 items-center rounded-control px-3 text-sm text-white/85 transition hover:bg-white/10 lg:min-h-10"
          onClick={() => {
            closeDrawer();
            onLogout();
          }}
        >
          <LogOut className="mr-2 size-4" aria-hidden="true" />
          Log out
        </button>
      )}
    </>
  );

  return (
    <div className="min-h-[100dvh] bg-bg lg:grid lg:grid-cols-[240px_minmax(0,1fr)]">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-control focus:bg-surface focus:px-4 focus:py-2 focus:text-sm focus:font-medium focus:text-ink focus:shadow-lg"
      >
        Skip to content
      </a>
      <aside className="hidden flex-col bg-sidebar p-5 lg:sticky lg:top-0 lg:flex lg:h-dvh lg:overflow-y-auto">
        {navigationContent}
      </aside>
      <div className="min-w-0">
        <header className="sticky top-0 z-30 flex h-14 items-center justify-between border-b border-border bg-bg/95 px-4 backdrop-blur lg:hidden">
          <Dialog.Root open={drawer} onOpenChange={setDrawer}>
            <Dialog.Trigger asChild>
              <button
                type="button"
                className="relative grid size-11 place-items-center rounded-control"
                aria-label={menuLabel}
                aria-expanded={drawer}
              >
                <Menu className="size-5" aria-hidden="true" />
                {totalActionCount > 0 && (
                  <span
                    aria-hidden="true"
                    className="absolute -right-0.5 -top-0.5 inline-flex h-5 min-w-5 items-center justify-center rounded-full bg-gold px-1 text-[10px] font-semibold leading-none text-primary ring-2 ring-bg"
                  >
                    {formatMenuBadge(totalActionCount)}
                  </span>
                )}
              </button>
            </Dialog.Trigger>
            <Dialog.Portal>
              <Dialog.Overlay className="fixed inset-0 z-40 bg-primary/55 data-[state=closed]:animate-out data-[state=open]:animate-in" />
              <Dialog.Content className="fixed inset-y-0 left-0 z-50 flex w-[min(86vw,300px)] flex-col bg-sidebar px-[max(1.25rem,env(safe-area-inset-left))] pb-[max(1.25rem,env(safe-area-inset-bottom))] pt-[max(1.25rem,env(safe-area-inset-top))] shadow-xl transition-transform duration-200 data-[state=closed]:-translate-x-full data-[state=open]:translate-x-0 motion-reduce:transition-none">
                <Dialog.Title className="sr-only">Navigation</Dialog.Title>
                <Dialog.Close asChild>
                  <button
                    type="button"
                    className="absolute right-3 top-3 grid size-11 place-items-center rounded-control text-white"
                    aria-label="Close navigation"
                  >
                    <X className="size-5" aria-hidden="true" />
                  </button>
                </Dialog.Close>
                {navigationContent}
              </Dialog.Content>
            </Dialog.Portal>
          </Dialog.Root>
          <Link to="/dashboard" className="font-serif text-2xl font-semibold tracking-[-0.04em]">
            Ajo
          </Link>
        </header>
        <main id="main-content" tabIndex={-1} className="mx-auto min-w-0 max-w-[1200px] p-4 sm:p-6">
          {notice && (
            <p
              role="status"
              className="mb-4 rounded-control bg-warning-soft p-3 text-sm text-warning"
            >
              {notice}
            </p>
          )}
          {children}
        </main>
      </div>
    </div>
  );
}

function AccountIdentityLink({ session, onClick }: { session: Session; onClick?: () => void }) {
  const [account] = accountMenuBlocks(session);
  const roles = account.roles.length > 0 ? account.roles.join(" · ") : "member";
  return (
    <Link
      to={account.path}
      onClick={onClick}
      className="mt-auto flex min-w-0 items-center gap-3 border-t border-white/15 pt-4 text-left"
      aria-label={`Account: ${account.displayName}`}
    >
      <Avatar name={account.avatarName.slice(0, 1)} className="bg-white/15 text-white" />
      <span className="min-w-0">
        <span className="block truncate text-sm font-medium text-white">{account.displayName}</span>
        <span className="block truncate text-xs text-white/65">{roles}</span>
      </span>
    </Link>
  );
}

function ProtectedShell() {
  const navigate = useNavigate();
  const location = useLocation();
  const queryClient = useQueryClient();
  const session = useQuery({
    queryKey: ["session"],
    queryFn: () => request<Session>("/auth/me"),
    retry: false,
  });
  const notificationSummary = useQuery({
    queryKey: ["notification-summary", session.data?.user_id],
    queryFn: getNotificationSummary,
    enabled: Boolean(session.data) && !session.data?.must_change_password,
    refetchInterval: () => (document.visibilityState === "visible" ? 60_000 : false),
    refetchOnWindowFocus: true,
  });
  useEffect(() => {
    const refreshWhenVisible = () => {
      if (document.visibilityState === "visible") {
        void queryClient.invalidateQueries({
          queryKey: ["notification-summary", session.data?.user_id],
        });
      }
    };
    document.addEventListener("visibilitychange", refreshWhenVisible);
    window.addEventListener("focus", refreshWhenVisible);
    return () => {
      document.removeEventListener("visibilitychange", refreshWhenVisible);
      window.removeEventListener("focus", refreshWhenVisible);
    };
  }, [queryClient, session.data?.user_id]);
  useEffect(() => {
    const expired = () => {
      queryClient.removeQueries({ queryKey: ["session"] });
      navigate("/login", { replace: true });
    };
    window.addEventListener("ajo:unauthenticated", expired);
    return () => window.removeEventListener("ajo:unauthenticated", expired);
  }, [navigate, queryClient]);
  if (session.isPending) return <LoadingPage />;
  if (session.isError || !session.data) return <Navigate to="/login" replace />;
  const currentPath = location.pathname.split(/[?#]/, 1)[0].replace(/\/+$/, "");
  if (session.data.must_change_password && currentPath !== "/change-password")
    return <Navigate to="/change-password" replace />;
  if (
    !session.data.roles.some((role) => role !== "member") &&
    currentPath !== "/account" &&
    currentPath !== "/change-password" &&
    currentPath !== "/notifications"
  )
    return <main className="p-8">Your account does not have officer access.</main>;
  const routeDecision = getRouteDecision(session.data.roles, location.pathname);
  if (!routeDecision.allowed) {
    return (
      <Navigate
        to={routeDecision.redirectTo}
        replace
        state={routeDecision.notice ? { notice: routeDecision.notice } : undefined}
      />
    );
  }
  const logout = async () => {
    try {
      await request("/auth/logout", { method: "POST" });
    } finally {
      queryClient.clear();
      navigate("/login", { replace: true });
    }
  };
  return (
    <Shell
      session={session.data}
      onLogout={() => void logout()}
      notificationSummary={notificationSummary.data}
    >
      <Suspense fallback={<LoadingPage />}>
        <Outlet />
      </Suspense>
    </Shell>
  );
}

function PayrollGate() {
  const session = useQuery({
    queryKey: ["session"],
    queryFn: () => request<Session>("/auth/me"),
    retry: false,
  });
  if (session.isPending) return <LoadingPage />;
  if (session.isError || !session.data) return <Navigate to="/login" replace />;
  if (!canViewPayroll(session.data.roles)) return <Navigate to="/dashboard" replace />;
  return <Outlet />;
}

function DesignShell() {
  return (
    <Shell
      session={{
        user_id: "design",
        email: "aisha.bello@example.test",
        roles: ["officer", "admin"],
      }}
    >
      <MembersPage fakeMembers={fakeMembers} />
    </Shell>
  );
}
function ResponsiveReview() {
  return (
    <main className="min-h-[100dvh] bg-bg p-4">
      <h1 className="font-serif text-[32px] font-semibold tracking-[-0.035em]">
        Responsive review
      </h1>
      <div className="mt-6 grid gap-6 overflow-x-auto pb-4 xl:grid-cols-2">
        {[320, 390, 768, 1280].map((width) => (
          <figure key={width} className="w-fit">
            <figcaption className="mb-2 text-sm font-medium">{width}px</figcaption>
            <iframe
              title={`Shell at ${width}px`}
              src="/design/shell"
              className="h-[760px] border border-border bg-bg"
              style={{ width }}
            />
          </figure>
        ))}
      </div>
    </main>
  );
}

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<Navigate to={DEFAULT_LANDING_PATH} replace />} />
      <Route
        path="/login"
        element={
          <Suspense fallback={<LoadingPage />}>
            <LoginPage />
          </Suspense>
        }
      />
      {import.meta.env.DEV && (
        <>
          <Route
            path="/design"
            element={
              <Suspense fallback={<LoadingPage />}>
                <DesignPage />
              </Suspense>
            }
          />
          <Route
            path="/design/shell"
            element={
              <Suspense fallback={<LoadingPage />}>
                <DesignShell />
              </Suspense>
            }
          />
          <Route path="/design/responsive" element={<ResponsiveReview />} />
        </>
      )}
      <Route element={<ProtectedShell />}>
        <Route path="/dashboard" element={<DashboardPage />} />
        <Route path="/members" element={<MembersPage />} />
        <Route path="/payments" element={<PaymentsPage />} />
        <Route path="/payments/:paymentId" element={<PaymentReceiptPage />} />
        <Route path="/collection-requests" element={<CollectionRequestsPage />} />
        <Route path="/collection-requests/:requestId" element={<CollectionRequestsPage />} />
        <Route path="/bank-statements" element={<BankStatementsPage />} />
        <Route path="/payments/bank-statements" element={<BankStatementsPage />} />
        <Route path="/withdrawal-requests" element={<WithdrawalRequestsPage />} />
        <Route path="/share-purchases" element={<SharePurchasesPage />} />
        <Route path="/share-register" element={<ShareRegisterPage />} />
        <Route path="/dividends" element={<DividendsPage />} />
        <Route path="/dividends/:runId" element={<DividendsPage />} />
        <Route path="/members/:memberId" element={<MemberDetailPage />} />
        <Route path="/loans" element={<LoansPage />} />
        <Route path="/loans/new" element={<NewLoanApplicationPage />} />
        <Route path="/loans/:applicationId" element={<LoanDetailPage />} />
        <Route path="/disbursements" element={<DisbursementsPage />} />
        <Route path="/disbursements/:disbursementId" element={<DisbursementDetailPage />} />
        <Route element={<PayrollGate />}>
          <Route path="/payroll" element={<PayrollPage />} />
          <Route path="/payroll/runs/:runId" element={<PayrollDetailPage />} />
        </Route>
        <Route path="/audit" element={<AuditPage />} />
        <Route path="/settings" element={<CooperativeSettingsPage />} />
        <Route path="/staff" element={<StaffPage />} />
        <Route path="/account" element={<AccountPage />} />
        <Route path="/change-password" element={<ChangePasswordPage />} />
        <Route path="/notifications" element={<Navigate to="/account" replace />} />
      </Route>
      <Route path="*" element={<Navigate to={DEFAULT_LANDING_PATH} replace />} />
    </Routes>
  );
}
