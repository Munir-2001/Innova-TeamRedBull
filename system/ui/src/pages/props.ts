import type { Lang, Me, Mode } from "../api/engine";
import type { Route } from "../route";

export type PageProps = {
  me: Me;
  lang: Lang;
  /** the day every call of the page carries */
  asOf: string;
  mode: Mode;
  route: Route;
  notify: (message: string) => void;
};
