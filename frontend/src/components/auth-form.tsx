"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { ShieldCheck } from "lucide-react";

import { ApiError, messageFromError } from "@/lib/api-error";
import { Alert, Button, Field, Input } from "@/components/ui";

type Mode = "login" | "register";

export function AuthForm({ mode }: { mode: Mode }) {
  const router = useRouter();
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  async function onSubmit(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    setLoading(true);

    try {
      const endpoint = mode === "login" ? "/api/auth/login" : "/api/auth/register";
      const body =
        mode === "login"
          ? { email, password }
          : { full_name: fullName, email, password };

      const response = await fetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });

      if (!response.ok) {
        const data = await response.json().catch(() => ({}));
        throw new ApiError(response.status, data.detail ?? "Request failed.");
      }

      const data = await response.json();
      if (mode === "register" && data.autoLogin === false) {
        router.push("/login");
        return;
      }
      router.push("/dashboard");
    } catch (err) {
      setError(messageFromError(err));
    } finally {
      setLoading(false);
    }
  }

  const isLogin = mode === "login";

  return (
    <div className="w-full max-w-sm">
      <div className="mb-8 flex items-center gap-2.5">
        <span className="flex size-9 items-center justify-center rounded-lg bg-[var(--color-primary)] text-white">
          <ShieldCheck className="size-5" aria-hidden />
        </span>
        <span className="text-base font-semibold tracking-tight">AgentOS</span>
      </div>

      <h1 className="text-xl font-semibold tracking-tight">
        {isLogin ? "Sign in to your workspace" : "Create your workspace"}
      </h1>
      <p className="mt-1.5 text-sm text-[var(--color-muted)]">
        {isLogin
          ? "Access governed agents, tools and executions."
          : "You will own the organization created for this account."}
      </p>

      <form onSubmit={onSubmit} className="mt-6 flex flex-col gap-4">
        {error && <Alert>{error}</Alert>}

        {!isLogin && (
          <Field label="Full name" htmlFor="full_name">
            <Input
              id="full_name"
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
              minLength={2}
              maxLength={150}
              required
              autoComplete="name"
            />
          </Field>
        )}

        <Field label="Work email" htmlFor="email">
          <Input
            id="email"
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            required
            autoComplete="email"
          />
        </Field>

        <Field
          label="Password"
          htmlFor="password"
          hint={isLogin ? undefined : "At least 12 characters."}
        >
          <Input
            id="password"
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
            minLength={isLogin ? 1 : 12}
            maxLength={128}
            autoComplete={isLogin ? "current-password" : "new-password"}
          />
        </Field>

        <Button type="submit" loading={loading} className="mt-1 w-full">
          {isLogin ? "Sign in" : "Create account"}
        </Button>
      </form>

      <p className="mt-6 text-sm text-[var(--color-muted)]">
        {isLogin ? "No account yet? " : "Already have an account? "}
        <Link href={isLogin ? "/register" : "/login"} className="font-medium text-[var(--color-primary)] hover:underline">
          {isLogin ? "Create one" : "Sign in"}
        </Link>
      </p>
    </div>
  );
}
