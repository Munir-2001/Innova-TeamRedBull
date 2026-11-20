import type { Metadata } from "next";

import { AuthCard } from "@/components/auth/auth-card";
import { safeRedirectPath } from "@/lib/access";
import { getT } from "@/lib/i18n/server";

import { LoginForm } from "./login-form";

export async function generateMetadata(): Promise<Metadata> {
  return { title: (await getT())("title.signIn") };
}

export default async function LoginPage({ searchParams }: PageProps<"/login">) {
  const { callbackUrl, ended } = await searchParams;
  const t = await getT();
  return (
    <AuthCard kicker={t("login.kicker")} title={t("login.title")}>
      <p>{t("login.description")}</p>
      {ended ? (
        <p className="auth-note" role="status">
          {t("login.ended")}
        </p>
      ) : null}
      <LoginForm
        callbackUrl={safeRedirectPath(callbackUrl)}
        labels={{ email: t("login.email"), password: t("login.password"), submit: t("login.submit"), pending: t("login.pending") }}
      />
    </AuthCard>
  );
}
