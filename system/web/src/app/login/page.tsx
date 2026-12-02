import type { Metadata } from "next";

import { safeRedirectPath } from "@/lib/access";
import { serverGoogleConfig } from "@/lib/google-signin";
import { getLocale, getT } from "@/lib/i18n/server";

import { GoogleSignInButton } from "./google-button";
import { LoginForm } from "./login-form";
import { GlowingButterfly, Tagline } from "./splash";

export async function generateMetadata(): Promise<Metadata> {
  return { title: (await getT())("title.signIn") };
}

/**
 * Iadi's sign-in screen (her LoginScreen of 19 Nov 2026: the glowing butterfly, the arcs, the
 * rotating line) around the real sign-in: email and password, Auth.js. Her demo's one-click
 * "Log in" with a made-up planner is not here.
 */
export default async function LoginPage({ searchParams }: PageProps<"/login">) {
  const { callbackUrl, ended, error } = await searchParams;
  const [t, locale] = await Promise.all([getT(), getLocale()]);
  const safeCallback = safeRedirectPath(callbackUrl);
  // Auth.js sends a refused Google sign-in back here: AccessDenied = no active account for that
  // email (or not verified / not an allowed domain), said the same way for all, never which.
  const googleError = typeof error === "string" ? (error === "AccessDenied" ? t("login.googleRefused") : t("login.unavailable")) : null;
  return (
    <main className="login-screen">
      <div className="login-arcs" aria-hidden="true">
        <i />
        <i />
        <i />
        <i />
      </div>
      <section className="login-card" aria-labelledby="login-title">
        <GlowingButterfly />
        <h1 id="login-title" className="login-word">
          innova<span className="sr-only"> · {t("login.title")}</span>
        </h1>
        <span className="login-kicker">{t("login.kicker")}</span>
        <Tagline locale={locale} />
        {ended ? (
          <p className="auth-note" role="status">
            {t("login.ended")}
          </p>
        ) : null}
        {googleError ? (
          <p className="auth-note" role="alert">
            {googleError}
          </p>
        ) : null}
        {serverGoogleConfig().enabled ? <GoogleSignInButton callbackUrl={safeCallback} label={t("login.google")} or={t("login.or")} /> : null}
        <LoginForm
          callbackUrl={safeCallback}
          labels={{ email: t("login.email"), password: t("login.password"), submit: t("login.submit"), pending: t("login.pending") }}
        />
      </section>
      <footer className="login-foot">{t("login.footer")}</footer>
    </main>
  );
}
