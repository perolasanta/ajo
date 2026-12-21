import {
  AlertTriangle,
  Banknote,
  Check,
  CircleArrowRight,
  CircleDot,
  Clock,
  Eye,
  Lock,
  Pencil,
  Repeat2,
  TimerOff,
  X,
} from "lucide-react";
import type { PropsWithChildren } from "react";
import { cn } from "../lib";

const statuses = {
  draft: { label: "Draft", className: "bg-bg text-muted", Icon: Pencil },
  "awaiting confirmation": {
    label: "Awaiting confirmation",
    className: "bg-warning-soft text-warning",
    Icon: Clock,
  },
  "under review": { label: "Under review", className: "bg-info-soft text-info", Icon: Eye },
  approved: { label: "Approved", className: "bg-success-soft text-success", Icon: Check },
  ready: { label: "Ready", className: "bg-info-soft text-info", Icon: CircleArrowRight },
  disbursed: { label: "Disbursed", className: "bg-primary-soft text-primary", Icon: Banknote },
  repaying: { label: "Repaying", className: "bg-primary-soft text-primary", Icon: Repeat2 },
  closed: { label: "Closed", className: "bg-stone-200 text-stone-700", Icon: Lock },
  disputed: { label: "Disputed", className: "bg-danger-soft text-danger", Icon: AlertTriangle },
  expired: { label: "Expired", className: "bg-bg text-muted", Icon: TimerOff },
  pending: { label: "Pending", className: "bg-warning-soft text-warning", Icon: Clock },
  received: { label: "Received", className: "bg-info-soft text-info", Icon: CircleArrowRight },
  "pending_authorization": {
    label: "Pending authorization",
    className: "bg-warning-soft text-warning",
    Icon: Clock,
  },
  authorized: { label: "Authorized", className: "bg-info-soft text-info", Icon: CircleArrowRight },
  "transfer_recorded": {
    label: "Transfer recorded",
    className: "bg-info-soft text-info",
    Icon: Banknote,
  },
  confirmed: { label: "Confirmed", className: "bg-success-soft text-success", Icon: Check },
  banked: { label: "Banked", className: "bg-success-soft text-success", Icon: Banknote },
  paid: { label: "Paid", className: "bg-success-soft text-success", Icon: Check },
  rejected: { label: "Rejected", className: "bg-danger-soft text-danger", Icon: X },
  cancelled: { label: "Cancelled", className: "bg-bg text-muted", Icon: X },
  failed: { label: "Failed", className: "bg-danger-soft text-danger", Icon: AlertTriangle },
  reversed: { label: "Reversed", className: "bg-danger-soft text-danger", Icon: AlertTriangle },
  overdue: { label: "Overdue", className: "bg-warning-soft text-warning", Icon: Clock },
  unmatched: { label: "Unmatched", className: "bg-warning-soft text-warning", Icon: CircleDot },
  suggested: { label: "Suggested", className: "bg-info-soft text-info", Icon: Eye },
  matched: { label: "Matched", className: "bg-success-soft text-success", Icon: Check },
  ignored: { label: "Ignored", className: "bg-bg text-muted", Icon: X },
} as const;

export function Badge({
  children,
  status,
  className,
}: PropsWithChildren<{ status?: string; className?: string }>) {
  const item = statuses[(status ?? String(children)).toLowerCase() as keyof typeof statuses] ?? {
    label: children,
    className: "bg-bg text-muted",
    Icon: CircleDot,
  };
  const Icon = item.Icon;

  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-full px-2 py-1 text-xs font-medium",
        item.className,
        className,
      )}
    >
      <Icon className="size-3.5" aria-hidden="true" />
      {item.label}
    </span>
  );
}
