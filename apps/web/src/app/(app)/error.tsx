"use client";

import { TriangleAlertIcon } from "lucide-react";

import { EmptyState } from "@/components/data/empty-state";
import { Button } from "@/components/ui/button";

export default function AppError({ reset }: { error: Error & { digest?: string }; reset: () => void }) {
  return (
    <div className="rounded-xl border bg-card shadow-xs">
      <EmptyState
        icon={<TriangleAlertIcon className="size-4" strokeWidth={1.5} />}
        title="This view could not load"
        description="The agent service did not answer. Check that it is running (Settings → System status), then try again."
      />
      <div className="flex justify-center pb-10">
        <Button variant="outline" onClick={reset}>
          Try again
        </Button>
      </div>
    </div>
  );
}
