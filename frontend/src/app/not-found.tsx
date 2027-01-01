import Link from "next/link";

export default function NotFound() {
  return (
    <div className="flex min-h-dvh flex-col items-center justify-center gap-3 px-6 text-center">
      <p className="font-mono text-sm text-[var(--color-primary)]">404</p>
      <h1 className="text-lg font-semibold">Page not found</h1>
      <p className="text-sm text-[var(--color-muted)]">The page you are looking for does not exist.</p>
      <Link href="/dashboard" className="mt-2 text-sm font-medium text-[var(--color-primary)] hover:underline">
        Back to dashboard
      </Link>
    </div>
  );
}