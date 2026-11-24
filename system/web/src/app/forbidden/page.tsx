import type { Metadata } from "next";

import { AuthCard } from "@/components/auth/auth-card";
import { HOME } from "@/lib/access";
import { getT } from "@/lib/i18n/server";
import { requireUser } from "@/lib/session";

export async function generateMetadata(): Promise<Metadata> {
  return { title: (await getT())("title.forbidden") };
}

export default async function ForbiddenPage() {
  const user = await requireUser();
  const t = await getT();
  return (
    <AuthCard kicker={t("forbidden.kicker")} title={t("title.forbidden")}>
      <p>{t("forbidden.text", { role: user.role })}</p>
      <a href={HOME} className="auth-link">
        {t("forbidden.back")}
      </a>
    </AuthCard>
  );
}
