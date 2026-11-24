import type { Metadata } from "next";

import { safeRedirectPath } from "@/lib/access";
import { getLocale, getT } from "@/lib/i18n/server";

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
  const { callbackUrl, ended } = await searchParams;
  const [t, locale] = await Promise.all([getT(), getLocale()]);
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
        <LoginForm
          callbackUrl={safeRedirectPath(callbackUrl)}
          labels={{ email: t("login.email"), password: t("login.password"), submit: t("login.submit"), pending: t("login.pending") }}
        />
      </section>
      <footer className="login-foot">{t("login.footer")}</footer>
    </main>
  );
}
