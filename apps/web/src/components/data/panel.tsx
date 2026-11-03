import { ArrowRightIcon } from "lucide-react";
import Link from "next/link";

export function Panel({
  title,
  action,
  id,
  children,
}: {
  title: string;
  /** anchor target (e.g. `#draft`); scrolls clear of the sticky top bar */
  id?: string;
  action?: { label: string; href: string };
  children: React.ReactNode;
}) {
  return (
    <section id={id} className="animate-rise flex scroll-mt-20 flex-col overflow-hidden rounded-xl border bg-card shadow-xs [--i:3]">
      <div className="flex h-12 items-center justify-between border-b px-5">
        <h2 className="text-sm font-semibold">{title}</h2>
        {action ? (
          <Link
            href={action.href}
            className="group/action inline-flex items-center gap-1 text-sm text-muted-foreground transition-colors hover:text-foreground"
          >
            {action.label}
            <ArrowRightIcon className="size-3.5 transition-transform duration-200 ease-out group-hover/action:translate-x-0.5" aria-hidden />
          </Link>
        ) : null}
      </div>
      {children}
    </section>
  );
}
