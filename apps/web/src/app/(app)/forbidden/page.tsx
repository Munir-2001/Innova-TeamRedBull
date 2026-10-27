import type { Metadata } from "next";
import Link from "next/link";

import { requireUser } from "@/lib/session";

export const metadata: Metadata = { title: "No access" };

export default async function ForbiddenPage() {
  const user = await requireUser();
  return (
    <section className="flex flex-col gap-2">
      <p className="text-sm text-muted-foreground">
        Your role ({user.role}) cannot open that page. Ask an admin if you need it.
      </p>
      <Link href="/" className="text-sm underline underline-offset-4">
        Back to Today
      </Link>
    </section>
  );
}
