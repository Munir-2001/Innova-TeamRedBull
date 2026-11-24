import { useEffect, useState } from "react";
import { api } from "./api/client";
import { saveLocale, session } from "./api/session";
import type { Lang, Me, Screen } from "./api/types";
import { useLoad } from "./api/useLoad";
import { fill, fmtDay } from "./format";
import { ui } from "./i18n";
import { Customers } from "./pages/Customers";
import { EventDetail } from "./pages/EventDetail";
import { OrdersAtRisk } from "./pages/OrdersAtRisk";
import type { PageProps } from "./pages/props";
import { Settings } from "./pages/Settings";
import { Today } from "./pages/Today";
import { formatRoute, isDay, parseRoute, type Page, type Route } from "./route";
import { Icon } from "./ui/Icon";
import { SimBand } from "./ui/SimBand";
import { ErrorState, Loading } from "./ui/States";

const TITLE: Record<Page, "today" | "risk" | "event" | "customers" | "settings"> = {
  today: "today",
  orders: "risk",
  event: "event",
  customers: "customers",
  settings: "settings",
};

/** The navigation, in this order; each entry only for a role whose `screens` (from the server) hold it. */
const NAV: { page: Exclude<Page, "event">; label: "today" | "risk" | "customers" | "settings"; icon: string }[] = [
  { page: "today", label: "today", icon: "mail" },
  { page: "orders", label: "risk", icon: "package" },
  { page: "customers", label: "customers", icon: "user" },
  { page: "settings", label: "settings", icon: "database" },
];

function initials(name: string): string {
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0].toUpperCase())
    .join("");
}

/** What the data is, always on screen: the replay on the export, a simulation, or test data. */
function DataBanner({ me, lang }: { me: Me; lang: Lang }) {
  const t = ui[lang];
  const text = me.sim
    ? fill(t.simBanner, { id: me.sim.id, date: fmtDay(me.sim.day, lang) })
    : fill(me.synthetic ? t.testBanner : t.replayBanner, { date: fmtDay(me.export_date, lang) });
  return (
    <p className={`data-banner ${me.synthetic ? "test" : "replay"}`} role="note">
      <Icon name="clock" size={14} />
      {text}
    </p>
  );
}

function PageView(props: PageProps) {
  const { page } = props.route;
  if (page === "today") return <Today {...props} />;
  if (page === "event") return <EventDetail {...props} key={`${props.route.key}|${props.asOf}|${props.mode}`} />;
  if (page === "customers") return <Customers {...props} />;
  if (page === "settings") return <Settings {...props} />;
  return <OrdersAtRisk {...props} />;
}

/** The first screen a role may open: where an app link that is not for it lands. */
export function homeOf(screens: readonly Screen[]): Page | null {
  return NAV.find((entry) => screens.includes(entry.page))?.page ?? null;
}

export default function App() {
  const me = useLoad("me", api.me);
  const [route, setRoute] = useState<Route>(() => parseRoute(window.location.hash));
  const [sidebarOpen, setSidebarOpen] = useState(() => window.innerWidth > 760);
  const [chosenLang, setChosenLang] = useState<Lang | null>(null);
  const [toast, setToast] = useState("");

  const lang: Lang = chosenLang ?? (me.state === "ok" ? me.data.locale : "it");
  const t = ui[lang];
  const unauthorized = me.state === "error" && me.code === "unauthorized";

  useEffect(() => {
    const onHash = () => setRoute(parseRoute(window.location.hash));
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  useEffect(() => {
    document.documentElement.lang = lang;
  }, [lang]);

  useEffect(() => {
    if (unauthorized) session.goToLogin();
  }, [unauthorized]);

  useEffect(() => {
    window.scrollTo(0, 0);
  }, [route.page, route.key]);

  const chooseLang = (next: Lang) => {
    saveLocale(next);
    setChosenLang(next);
  };

  const notify = (message: string) => {
    setToast(message);
    window.setTimeout(() => setToast(""), 3000);
  };

  const data = me.state === "ok" ? me.data : null;
  // the day comes from the link, else from the server: never from the browser clock
  const asOf = route.asOf ?? data?.default_as_of ?? "";
  const go = (next: Route) => formatRoute({ ...next, asOf: route.asOf, mode: route.mode });
  const allowed = data ? data.screens.includes(route.page) : true;
  const home = data ? homeOf(data.screens) : null;

  // the app opens on Today; a role without it (sales) opens on its own first screen instead
  useEffect(() => {
    if (!allowed && route.page === "today" && home) window.location.replace(formatRoute({ ...route, page: home }));
  }, [allowed, route, home]);

  const signOut = () => {
    api.signOut().then(session.goToSignIn, session.goToSignIn);
  };

  return (
    <div className={`application theme-light ${sidebarOpen ? "nav-open" : "nav-closed"}`}>
      <aside className="sidebar">
        <div className="sidebar-brand">
          <img src="/ui/innova-logo-transparent.png" alt="Innova" />
          <button onClick={() => setSidebarOpen(!sidebarOpen)} aria-label={t.menu} aria-expanded={sidebarOpen}>
            <Icon name="menu" />
          </button>
        </div>
        <nav aria-label={t.mainNav}>
          {NAV.filter((entry) => data?.screens.includes(entry.page)).map((entry) => {
            const active = route.page === entry.page || (entry.page === "today" && route.page === "event");
            return (
              <a
                key={entry.page}
                className={active ? "active" : ""}
                aria-current={route.page === entry.page ? "page" : undefined}
                href={go({ page: entry.page, mode: route.mode })}
              >
                <span>
                  <Icon name={entry.icon} />
                </span>
                <b>{t[entry.label]}</b>
              </a>
            );
          })}
        </nav>
        {data && (
          <div className="sidebar-foot">
            <div className="user-card">
              <span aria-hidden="true">{initials(data.name)}</span>
              <div>
                <strong>{data.name}</strong>
                <small data-testid="current-role">{data.role}</small>
              </div>
            </div>
            <button className="sign-out" onClick={signOut}>
              <Icon name="arrow" size={15} />
              <b>{t.signOut}</b>
            </button>
          </div>
        )}
      </aside>

      <main className="main-area">
        <header className="topbar">
          <button className="mobile-menu" onClick={() => setSidebarOpen(!sidebarOpen)} aria-label={t.menu}>
            <Icon name="menu" />
          </button>
          <div className="breadcrumb">
            <span>INNOVA</span>
            <b>/</b>
            <strong>{t[TITLE[route.page]]}</strong>
          </div>
          <div className="top-actions">
            {data && (
              <label className="day-picker">
                <span>{t.day}</span>
                <input
                  type="date"
                  value={asOf}
                  max={data.max_as_of}
                  onChange={(event) => {
                    // an emptied or half-typed field is not a day: keep the current one
                    if (isDay(event.target.value)) window.location.hash = formatRoute({ ...route, asOf: event.target.value });
                  }}
                />
              </label>
            )}
            <div className="language-switch" role="group" aria-label={t.language}>
              <button className={lang === "en" ? "active" : ""} aria-pressed={lang === "en"} onClick={() => chooseLang("en")}>
                EN
              </button>
              <button className={lang === "it" ? "active" : ""} aria-pressed={lang === "it"} onClick={() => chooseLang("it")}>
                IT
              </button>
            </div>
          </div>
        </header>

        <div className="page-content">
          {me.state === "loading" && <Loading lang={lang} />}
          {me.state === "error" && !unauthorized && (
            <ErrorState code={me.code} lang={lang} lastDay="" route={route} onRetry={me.reload} />
          )}
          {data && (
            <>
              <DataBanner me={data} lang={lang} />
              {data.sim && <SimBand me={data} lang={lang} route={route} notify={notify} onMoved={me.reload} />}
              {allowed ? (
                <PageView me={data} lang={lang} asOf={asOf} mode={route.mode} route={route} notify={notify} />
              ) : (
                <ErrorState
                  code="forbidden"
                  lang={lang}
                  lastDay={asOf}
                  route={route}
                  onRetry={me.reload}
                  homeHref={home ? go({ page: home, mode: route.mode }) : undefined}
                />
              )}
            </>
          )}
        </div>
      </main>

      <div className={toast ? "toast" : "toast toast-idle"} role="status" aria-live="polite">
        {toast && (
          <>
            <Icon name="check" size={16} />
            {toast}
          </>
        )}
      </div>
    </div>
  );
}
