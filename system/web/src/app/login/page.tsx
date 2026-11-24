import type { Metadata } from "next";

import { safeRedirectPath } from "@/lib/access";
import { getT } from "@/lib/i18n/server";

import { LoginForm } from "./login-form";

export async function generateMetadata(): Promise<Metadata> {
  return { title: (await getT())("title.signIn") };
}

/** The landing page in Iadi's latest look (dark, Innova's butterfly, one line of copy), with the real sign-in. */
export default async function LoginPage({ searchParams }: PageProps<"/login">) {
  const { callbackUrl, ended } = await searchParams;
  const t = await getT();
  return (
    <main className="auth-page auth-splash">
      <section className="splash-card" aria-labelledby="splash-title">
        <span className="splash-mark" aria-hidden="true">
          {/* eslint-disable-next-line @next/next/no-img-element -- a static asset, no optimisation needed */}
          <img src="/innova-logo-transparent.png" alt="" />
        </span>
        <h1 id="splash-title" className="splash-word">
          innova<span className="sr-only"> · {t("login.title")}</span>
        </h1>
        <span className="splash-kicker">{t("login.kicker")}</span>
        <p className="splash-tagline">{t("login.tagline")}</p>
        {ended ? (
          <p className="auth-note" role="status">
            {t("login.ended")}
          </p>
        ) : null}
        <LoginForm
          callbackUrl={safeRedirectPath(callbackUrl)}
          labels={{ email: t("login.email"), password: t("login.password"), submit: t("login.submit"), pending: t("login.pending") }}
        />
        <p className="splash-footer">{t("login.footer")}</p>
      </section>
    </main>
  );
}
