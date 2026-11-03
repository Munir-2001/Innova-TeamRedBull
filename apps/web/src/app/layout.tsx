import type { Metadata } from "next";

import { AppProviders } from "@/components/providers/app-providers";
import { getLocale, getT } from "@/lib/i18n/server";

import { geistMono, geistSans } from "./fonts";
import "./globals.css";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getT();
  return {
    title: { default: t("app.title"), template: "%s · Innova" },
    description: t("app.description"),
    robots: { index: false, follow: false },
  };
}

export default async function RootLayout({ children }: LayoutProps<"/">) {
  const locale = await getLocale();
  return (
    <html
      lang={locale}
      suppressHydrationWarning
      className={`${geistSans.variable} ${geistMono.variable} h-full antialiased`}
    >
      <body className="min-h-full bg-background text-foreground">
        <AppProviders locale={locale}>{children}</AppProviders>
      </body>
    </html>
  );
}
