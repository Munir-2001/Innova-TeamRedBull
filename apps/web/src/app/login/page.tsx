import type { Metadata } from "next";

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { safeRedirectPath } from "@/lib/access";

import { LoginForm } from "./login-form";

export const metadata: Metadata = { title: "Sign in" };

export default async function LoginPage({ searchParams }: PageProps<"/login">) {
  const { callbackUrl, ended } = await searchParams;
  return (
    <main className="flex flex-1 items-center justify-center bg-muted/40 px-4 py-16">
      <Card className="w-full max-w-sm">
        <CardHeader>
          <CardTitle>Supplier follow-up</CardTitle>
          <CardDescription>Innova material planning. Sign in with your work account.</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          {ended ? (
            <p className="text-sm text-muted-foreground">
              Your session ended because your account changed. Sign in again.
            </p>
          ) : null}
          <LoginForm callbackUrl={safeRedirectPath(callbackUrl)} />
        </CardContent>
      </Card>
    </main>
  );
}
