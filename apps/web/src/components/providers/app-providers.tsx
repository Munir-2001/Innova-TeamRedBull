"use client";

import { ThemeProvider } from "next-themes";
import { Toaster } from "sonner";

import { TooltipProvider } from "@/components/ui/tooltip";
import type { Locale } from "@/lib/i18n/config";
import { LocaleProvider } from "@/lib/i18n/client";

export function AppProviders({ locale, children }: { locale: Locale; children: React.ReactNode }) {
  return (
    <LocaleProvider locale={locale}>
    <ThemeProvider
      attribute="class"
      defaultTheme="system"
      enableSystem
      disableTransitionOnChange
      value={{ light: "theme-light", dark: "dark" }}
    >
      <TooltipProvider delay={300}>
        {children}
        <Toaster
          position="bottom-right"
          toastOptions={{
            classNames: {
              toast:
                "!bg-popover !text-popover-foreground !border-border !rounded-lg !shadow-md !text-sm !font-sans",
              actionButton: "!bg-primary !text-primary-foreground",
            },
          }}
        />
      </TooltipProvider>
    </ThemeProvider>
    </LocaleProvider>
  );
}
