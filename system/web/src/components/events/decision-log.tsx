import type { DecisionEntry } from "@/lib/api/events";
import { anyPlannerActionLabel, anyProposalLabel } from "@/lib/events";
import { formatTime } from "@/lib/format";
import type { T } from "@/lib/i18n/translate";
import { shortSimId } from "@/lib/sim";

/** The decisions logged on the item, oldest first; one recorded in a simulation says which run. */
export function DecisionLog({ entries, t }: { entries: DecisionEntry[]; t: T }) {
  if (!entries.length) return <p className="px-5 py-4 text-sm text-muted-foreground">{t("event.noDecision")}</p>;
  return (
    <ol aria-label={t("event.decisionLog")} className="flex flex-col">
      {entries.map((e) => (
        <li key={e.id} className="flex flex-col gap-0.5 border-b px-5 py-2.5 text-sm last:border-b-0">
          <span>
            <span className="font-medium">{anyPlannerActionLabel(e.planner_action, t)}</span>
            <span className="text-muted-foreground">
              {" "}
              · {t("event.logProposal", { proposal: anyProposalLabel(e.proposal, t) })} · {t("event.logEntry", { id: e.id })} · {formatTime(e.at, t.locale)} · {e.actor}
            </span>
          </span>
          {e.sim_id ? <span className="text-xs text-muted-foreground">{t("event.recordedInSim", { id: shortSimId(e.sim_id) })}</span> : null}
          {e.reason ? <span className="text-muted-foreground">“{e.reason}”</span> : null}
        </li>
      ))}
    </ol>
  );
}
