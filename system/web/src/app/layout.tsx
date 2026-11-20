import type { Metadata } from "next";

import { getLocale, getT } from "@/lib/i18n/server";

import "./auth.css";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getT();
  return {
    title: { default: t("app.title"), template: "%s · Innova" },
    description: t("app.description"),
    robots: { index: false, follow: false },
  };
}

/** Only the sign-in and forbidden pages render here; the app is the system/ui bundle at /ui. */
export default async function RootLayout({ children }: LayoutProps<"/">) {
  const locale = await getLocale();
  return (
    <html lang={locale}>
      <body>{children}</body>
    </html>
  );
}
