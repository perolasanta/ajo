import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ApiError, ensureCsrf, request } from "../api/client";
import { DEFAULT_LANDING_PATH } from "../navigation.js";
import { Button } from "../ui/Button";
import { Card } from "../ui/Card";
import { Input } from "../ui/Input";

// The API client masks every 403 message as a generic permission error, which
// hid the real reason here ("Current password is incorrect"). Map the status
// and error code back to the server's reason; other statuses keep the
// server's message (password rules, lockout).
export function forcedChangeErrorMessage(
  status: number,
  code: string | undefined,
  message: string,
): string {
  if (status === 403 && code === "csrf_failed")
    return "Your session needs refreshing. Please try again.";
  if (status === 403)
    return "Current password is incorrect. Check the temporary password and try again.";
  if (status === 429) return message || "Too many attempts. Password change is temporarily locked.";
  if (message) return message;
  return "Unable to change password. Check the temporary password and password requirements.";
}

type ChangeBody = { current_password: string; new_password: string };

async function submitChange(body: ChangeBody): Promise<{ changed: boolean }> {
  const send = () =>
    request<{ changed: boolean }>("/me/password", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  try {
    return await send();
  } catch (submitError) {
    // A stale CSRF cookie means the request never reached the handler, so
    // refreshing it and sending once more cannot double-change the password.
    if (!(submitError instanceof ApiError) || submitError.code !== "csrf_failed") throw submitError;
    await ensureCsrf();
    return send();
  }
}

export function ForcedChangePasswordScreen({
  onChanged,
  initialError = "",
  initialSuccess = false,
  initialPending = false,
}: {
  onChanged?: () => void | Promise<void>;
  initialError?: string;
  initialSuccess?: boolean;
  initialPending?: boolean;
}) {
  const [error, setError] = useState(initialError);
  const [success, setSuccess] = useState(initialSuccess);
  const formRef = useRef<HTMLFormElement>(null);
  const change = useMutation({
    mutationFn: submitChange,
    onSuccess: () => {
      setError("");
      formRef.current?.reset();
      setSuccess(true);
    },
    onError: (mutationError) =>
      setError(
        mutationError instanceof ApiError
          ? forcedChangeErrorMessage(
              mutationError.status,
              mutationError.code,
              mutationError.message,
            )
          : forcedChangeErrorMessage(0, undefined, ""),
      ),
  });
  const pending = change.isPending || initialPending;
  return (
    <main className="mx-auto flex min-h-[100dvh] max-w-md items-center p-4 sm:p-5">
      <Card className="w-full">
        <h1 className="font-serif text-xl font-semibold text-primary">Change your password</h1>
        {success ? (
          <>
            <p
              role="status"
              className="mt-4 rounded-control bg-success-soft p-3 text-sm text-success"
            >
              Password changed. Your temporary password no longer works.
            </p>
            <Button className="mt-6 w-full" type="button" onClick={() => void onChanged?.()}>
              Continue
            </Button>
          </>
        ) : (
          <>
            <p className="mt-1 text-sm text-muted">
              You signed in with a temporary password. Choose a new password to continue. It must be
              12–128 characters and differ from the temporary password.
            </p>
            <form
              ref={formRef}
              className="mt-6 space-y-4"
              onSubmit={(event) => {
                event.preventDefault();
                if (pending) return;
                setError("");
                const fields = new FormData(event.currentTarget);
                change.mutate({
                  current_password: String(fields.get("current_password") ?? ""),
                  new_password: String(fields.get("new_password") ?? ""),
                });
              }}
            >
              <label className="block text-sm font-medium">
                Temporary password
                <Input
                  required
                  name="current_password"
                  type="password"
                  autoComplete="current-password"
                  aria-invalid={error ? true : undefined}
                  aria-describedby={error ? "change-password-error" : undefined}
                />
              </label>
              <label className="block text-sm font-medium">
                New password
                <Input
                  required
                  name="new_password"
                  type="password"
                  autoComplete="new-password"
                  minLength={12}
                  maxLength={128}
                  aria-invalid={error ? true : undefined}
                  aria-describedby={error ? "change-password-error" : undefined}
                />
              </label>
              {error && (
                <p id="change-password-error" role="alert" className="text-sm text-danger">
                  {error}
                </p>
              )}
              <Button className="w-full" type="submit" loading={pending} disabled={pending}>
                Change password
              </Button>
            </form>
          </>
        )}
      </Card>
    </main>
  );
}

type Session = { roles: string[]; must_change_password?: boolean };

export default function ChangePasswordPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  return (
    <ForcedChangePasswordScreen
      onChanged={async () => {
        // Refresh the cached session BEFORE navigating: the shell redirects
        // back here while the cached copy still says must_change_password,
        // which silently bounced a successful change back to this form.
        try {
          const session = await queryClient.fetchQuery({
            queryKey: ["session"],
            queryFn: () => request<Session>("/auth/me"),
            staleTime: 0,
          });
          const hasOfficerRole = session.roles.some((role) => role !== "member");
          navigate(hasOfficerRole ? DEFAULT_LANDING_PATH : "/account", { replace: true });
        } catch {
          navigate("/login", { replace: true });
        }
      }}
    />
  );
}
