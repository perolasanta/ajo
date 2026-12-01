import type { InputHTMLAttributes } from "react";
import { cn } from "../lib";

export function Input({ className, ...props }: InputHTMLAttributes<HTMLInputElement>) {
  return (
    <input
      className={cn(
        "block min-h-10 w-full rounded-control border border-border bg-surface px-3 text-base placeholder:text-muted/70 disabled:cursor-not-allowed disabled:bg-bg aria-[invalid=true]:border-danger aria-[invalid=true]:ring-2 aria-[invalid=true]:ring-danger/30 sm:text-sm",
        className,
      )}
      {...props}
    />
  );
}
