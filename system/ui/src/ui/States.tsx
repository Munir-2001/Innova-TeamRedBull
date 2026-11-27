import { useSyncExternalStore } from "react";

import { computingDay, type ErrorCode } from "../api/client";
import type { Lang } from "../api/engine";
import { fill, fmtDay } from "../format";
import { ui, type UiKey } from "../labels";
import { formatRoute, type Route } from "../route";
import { Icon } from "./Icon";

/** "Loading…", or "Computing this day…" while the agent runs a day the page waits for (#51). */
export function Loading({ lang }: { lang: Lang }) {
  const computing = useSyncExternalStore(computingDay.subscribe, computingDay.get);
  return (
    <div className="board-empty" role="status" aria-busy="true">
      {computing ? (
        <span data-computing={computing.asOf}>
          {fill(ui[lang].computingDay, { date: fmtDay(computing.asOf, lang) })}
          <small className="state-hint">{ui[lang].computingHint}</small>
        </span>
      ) : (
        <span>{ui[lang].loading}</span>
      )}
    </div>
  );
}

/** "our estimate": on every computed date and number, always. */
export function Est({ lang }: { lang: Lang }) {
  return <em className="estimate-mark">{ui[lang].estimate}</em>;
}

export function errorText(code: ErrorCode, lang: Lang, lastDay: string): string {
  const key = `err_${code}` as UiKey;
  const text = key in ui[lang] ? ui[lang][key] : ui[lang].err_bad_request;
  return fill(text, { date: fmtDay(lastDay, lang) });
}

/**
 * What the page shows for a failed call, with the way out: a day the data holds, Today for an
 * item that left the list, a reload when the data changed, else a retry.
 */
export function ErrorState({
  code,
  lang,
  lastDay,
  route,
  onRetry,
  homeHref,
}: {
  code: ErrorCode;
  lang: Lang;
  /** the day to offer when the asked one is after the data */
  lastDay: string;
  route: Route;
  onRetry: () => void;
  /** a screen the role may open, offered on a 403 for a screen it may not */
  homeHref?: string;
}) {
  const t = ui[lang];
  const wrongDay = code === "after_data" || code === "bad_as_of";
  return (
    <div className="board-empty error-state" role="alert">
      <Icon name="clock" />
      <span>{errorText(code, lang, lastDay)}</span>
      {wrongDay && (
        <a className="state-action" href={formatRoute({ ...route, asOf: lastDay })}>
          {fill(t.goToDay, { date: fmtDay(lastDay, lang) })}
        </a>
      )}
      {code === "not_found" && (
        <a className="state-action" href={formatRoute({ page: "today", asOf: route.asOf, mode: route.mode })}>
          {t.backToday}
        </a>
      )}
      {code === "forbidden" && homeHref && (
        <a className="state-action" href={homeHref}>
          {t.goHome}
        </a>
      )}
      {code === "changed" && (
        <button className="state-action" onClick={onRetry}>
          {t.reload}
        </button>
      )}
      {["timeout", "network", "agent_error", "data_unavailable"].includes(code) && (
        <button className="state-action" onClick={onRetry}>
          {t.retry}
        </button>
      )}
    </div>
  );
}
