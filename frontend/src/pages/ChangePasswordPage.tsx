import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { ApiError, request } from "../api/client";
import { DEFAULT_LANDING_PATH } from "../navigation.js";
import { Button } from "../ui/Button";
import { Card } from "../ui/Card";
import { Input } from "../ui/Input";

export function ForcedChangePasswordScreen({ onChanged }: { onChanged?: () => void }) {
  const [error, setError] = useState("");
  const change = useMutation({
    mutationFn: (body: { current_password: string; new_password: string }) =>
      request<{ changed: boolean }>("/me/password", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
    onSuccess: () => onChanged?.(),
    onError: (mutationError) =>
      setError(
        mutationError instanceof ApiError
          ? mutationError.message
          : "Unable to change password. Check the temporary password and password requirements.",
      ),
  });
  return (
    <main className="mx-auto flex min-h-[100dvh] max-w-md items-center p-4 sm:p-5">
      <Card className="w-full">
        <h1 className="font-serif text-xl font-semibold text-primary">Change your password</h1>
        <p className="mt-1 text-sm text-muted">
          You signed in with a temporary password. Choose a new password to continue. It must be
          12–128 characters and differ from the temporary password.
        </p>
        <form
          className="mt-6 space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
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
          <Button className="w-full" type="submit" loading={change.isPending}>
            Change password
          </Button>
        </form>
      </Card>
    </main>
  );
}

export default function ChangePasswordPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  return (
    <ForcedChangePasswordScreen
      onChanged={() => {
        void queryClient.invalidateQueries({ queryKey: ["session"] });
        navigate(DEFAULT_LANDING_PATH, { replace: true });
      }}
    />
  );
}
