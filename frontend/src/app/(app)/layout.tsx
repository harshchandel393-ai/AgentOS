import { redirect } from "next/navigation";

import { AppShell } from "@/components/app-shell";
import { SessionProvider } from "@/lib/session-context";
import { getSession } from "@/lib/session";

export default async function AppLayout({ children }: { children: React.ReactNode }) {
  const session = await getSession();
  if (!session) redirect("/login");

  return (
    <SessionProvider user={session.user} organizations={session.organizations}>
      <AppShell>{children}</AppShell>
    </SessionProvider>
  );
}