import { useEffect, useState } from "react";
import { api } from "./api/client";
import { saveLocale, session } from "./api/session";
import type { Lang, Me } from "./api/types";
import { useLoad } from "./api/useLoad";
import { fill, fmtDay } from "./format";
import { ui } from "./i18n";
import { EventDetail } from "./pages/EventDetail";
import type { PageProps } from "./pages/props";
import { Today } from "./pages/Today";
import { formatRoute, isDay, parseRoute, type Page, type Route } from "./route";
import { Icon } from "./ui/Icon";
import { ErrorState, Loading } from "./ui/States";

const TITLE: Record<Page, "today" | "risk" | "event"> = { today: "today", orders: "risk", event: "event" };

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

function Placeholder({ lang, route }: PageProps) {
  const t = ui[lang];
  return (
    <>
      <section className="welcome">
        <div>
          <span className="page-kicker">{t.subtitle}</span>
          <h1>{t[TITLE[route.page]]}</h1>
        </div>
      </section>
      <div className="board-empty">
        <Icon name="check" />
        <span>{t.nothing}</span>
      </div>
    </>
  );
}

function PageView(props: PageProps) {
  if (props.route.page === "today") return <Today {...props} />;
  if (props.route.page === "event") return <EventDetail {...props} key={`${props.route.key}|${props.asOf}|${props.mode}`} />;
  return <Placeholder {...props} />;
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
  const canSeeCustomers = data?.capabilities.includes("view_customers") ?? false;

  return (
    <div className={`application theme-light ${sidebarOpen ? "nav-open" : "nav-closed"}`}>
      <aside className="sidebar">
        <div className="sidebar-brand">
          <strong className="brand-text">INNOVA</strong>
          <button onClick={() => setSidebarOpen(!sidebarOpen)} aria-label={t.menu} aria-expanded={sidebarOpen}>
            <Icon name="menu" />
          </button>
        </div>
        <nav aria-label={t.mainNav}>
          <a
            className={route.page !== "orders" ? "active" : ""}
            aria-current={route.page === "today" ? "page" : undefined}
            href={go({ page: "today", mode: route.mode })}
          >
            <span>
              <Icon name="mail" />
            </span>
            <b>{t.today}</b>
          </a>
          <a
            className={route.page === "orders" ? "active" : ""}
            aria-current={route.page === "orders" ? "page" : undefined}
            href={go({ page: "orders", mode: route.mode })}
          >
            <span>
              <Icon name="package" />
            </span>
            <b>{t.risk}</b>
          </a>
          {canSeeCustomers && (
            <a href={`/customers?as_of=${encodeURIComponent(asOf)}`} title={t.webApp}>
              <span>
                <Icon name="user" />
              </span>
              <b>{t.customers}</b>
            </a>
          )}
        </nav>
        {data && (
          <div className="sidebar-foot">
            <div className="user-card">
              <span aria-hidden="true">{initials(data.name)}</span>
              <div>
                <strong>{data.name}</strong>
                <small>{data.role}</small>
              </div>
            </div>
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
              <PageView me={data} lang={lang} asOf={asOf} mode={route.mode} route={route} notify={notify} />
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
