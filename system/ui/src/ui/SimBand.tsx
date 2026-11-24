import { useState } from "react";

import { ApiError, api } from "../api/client";
import type { Lang, Me } from "../api/engine";
import { useLoad } from "../api/useLoad";
import { fill, fmtDay } from "../format";
import { ui } from "../labels";
import { formatRoute, isDay, type Route } from "../route";
import { Icon } from "./Icon";
import { errorText } from "./States";

/**
 * Simulation mode (#51): the run, its range and progress, the simulated day's counts, and for
 * admin and mrp_controller a day picker that moves the clock (one audit row by the signed-in
 * user; the server checks the role and the range again). Shown only while the API's simulation
 * mode is on (`me.sim`).
 */
export function SimBand({ me, lang, route, notify, onMoved }: { me: Me; lang: Lang; route: Route; notify: (m: string) => void; onMoved: () => void }) {
  const t = ui[lang];
  const sim = useLoad(`sim|${me.sim?.day ?? ""}`, api.sim);
  const [day, setDay] = useState(me.sim?.day ?? "");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (sim.state !== "ok" || !sim.data.enabled) return null;
  const run = sim.data;
  const today = run.days.find((d) => d.day === run.day);
  const last = run.end < me.export_date ? run.end : me.export_date;

  const move = () => {
    if (!isDay(day)) return;
    setPending(true);
    setError(null);
    api.moveClock(day).then(
      () => {
        setPending(false);
        notify(fill(t.clockMoved, { date: fmtDay(day, lang) }));
        // every screen follows the clock: the new day is the default and the last day
        window.location.hash = formatRoute({ ...route, asOf: day });
        onMoved();
      },
      (failure: unknown) => {
        setPending(false);
        setError(errorText(failure instanceof ApiError ? failure.code : "agent_error", lang, run.day));
      },
    );
  };

  return (
    <section className="sim-band" aria-label={fill(t.simRun, { id: run.sim_id.slice(0, 8) })} data-testid="sim-band">
      <Icon name="clock" size={16} />
      <div>
        <strong>{fill(t.simRun, { id: run.sim_id.slice(0, 8) })}</strong>
        <span>
          {fill(t.simRange, { start: fmtDay(run.start, lang), end: fmtDay(run.end, lang) })} ·{" "}
          {fill(t.simProgress, { status: run.status, done: run.days_done, total: run.days_total })}
        </span>
        {today && <span>{fill(t.simDayCounts, { events: today.events, high: today.high })}</span>}
      </div>
      {me.can_move_clock && (
        <div className="sim-clock">
          <label>
            <span>{t.simClock}</span>
            <input type="date" value={day} min={run.start} max={last} onChange={(event) => setDay(event.target.value)} />
          </label>
          <button className="state-action" disabled={pending || !isDay(day) || day === run.day} onClick={move}>
            {t.moveClock}
          </button>
        </div>
      )}
      {error && (
        <p className="inline-alert" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}
