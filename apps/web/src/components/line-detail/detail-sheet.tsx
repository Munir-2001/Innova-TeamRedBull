"use client";

import { ArrowUpRightIcon, XIcon } from "lucide-react";
import Link from "next/link";

import { Sheet, SheetClose, SheetContent, SheetDescription, SheetTitle } from "@/components/ui/sheet";

/** Right-side sheet (60%) so the list stays visible. */
export function DetailSheet({
  title,
  fullHref,
  onClose,
  children,
}: {
  title: string;
  fullHref: string;
  onClose: () => void;
  children: React.ReactNode;
}) {
  return (
    <Sheet open onOpenChange={(open) => (open ? null : onClose())}>
      <SheetContent
        side="right"
        showCloseButton={false}
        className="gap-0 overflow-y-auto p-0 data-[side=right]:w-[min(60vw,960px)] data-[side=right]:sm:max-w-none"
      >
        <div className="sticky top-0 z-10 flex h-12 shrink-0 items-center gap-3 border-b bg-popover px-6">
          <SheetTitle className="text-sm font-medium text-muted-foreground">PO line {title}</SheetTitle>
          <SheetDescription className="sr-only">State, promises, timeline and downstream orders</SheetDescription>
          <Link href={fullHref} className="ml-auto inline-flex items-center gap-1 text-sm text-primary hover:underline">
            Open <ArrowUpRightIcon className="size-3.5" />
          </Link>
          <SheetClose
            aria-label="Close"
            className="flex size-7 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground"
          >
            <XIcon className="size-4" />
          </SheetClose>
        </div>
        <div className="px-6 py-6">{children}</div>
      </SheetContent>
    </Sheet>
  );
}
