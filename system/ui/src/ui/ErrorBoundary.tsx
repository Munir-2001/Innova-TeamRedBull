/**
 * A render error shows a readable message with a reload instead of a blank screen. Two places:
 * around the page (the sidebar and the top bar stay, and opening another page or day clears it:
 * `resetKey`) and around the whole app (the last resort). The reload keeps the link, so the day.
 * Nothing about the error is shown, printed or sent (no componentDidCatch): its message can hold
 * real values, and the lint forbids console output.
 */
import { Component, type ReactNode } from "react";

import type { Lang } from "../api/engine";
import { session } from "../api/session";
import { fill, fmtDay } from "../format";
import { ui } from "../labels";
import { parseRoute } from "../route";
import { Icon } from "./Icon";

type Props = {
  children: ReactNode;
  /** null = the page's language (the app sets `<html lang>`), for the app-wide boundary */
  lang: Lang | null;
  /** the day the page shows; kept by the reload */
  asOf?: string;
  /** a new value (another page or day) clears the error */
  resetKey?: string;
  /** the app-wide boundary fills the screen */
  full?: boolean;
};
type State = { failed: boolean; key: string | undefined };

function pageLang(): Lang {
  return document.documentElement.lang === "en" ? "en" : "it";
}

export class ErrorBoundary extends Component<Props, State> {
  state: State = { failed: false, key: this.props.resetKey };

  static getDerivedStateFromError(): Partial<State> {
    return { failed: true };
  }

  static getDerivedStateFromProps(props: Props, state: State): Partial<State> | null {
    return props.resetKey !== state.key ? { failed: false, key: props.resetKey } : null;
  }

  render() {
    if (!this.state.failed) return this.props.children;
    const lang = this.props.lang ?? pageLang();
    const t = ui[lang];
    // the app-wide boundary reads the day from the link it reloads
    const asOf = this.props.asOf ?? parseRoute(window.location.hash).asOf;
    return (
      <div className={`board-empty error-state${this.props.full ? " error-full" : ""}`} role="alert" data-testid="page-error">
        <Icon name="alert" />
        <span>
          <strong>{t.pageError}</strong>
          <small className="state-hint">{asOf ? fill(t.pageErrorHintDay, { date: fmtDay(asOf, lang) }) : t.pageErrorHint}</small>
        </span>
        <button className="state-action" onClick={() => session.reload()}>
          {t.reload}
        </button>
      </div>
    );
  }
}
