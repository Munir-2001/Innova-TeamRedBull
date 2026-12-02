import { useCallback, useEffect, useState } from "react";

import { api } from "./api/client";
import { hasData, type Lang, type Me, type MeResponse, type Screen } from "./api/engine";
import { ZOOMS, loadNavCollapsed, loadTheme, loadZoom, saveNavCollapsed, saveTheme, saveZoom, type Theme } from "./api/prefs";
import { saveLocale, session } from "./api/session";
import { useLoad } from "./api/useLoad";
import { fill, fmtDay, fmtDayTime } from "./format";
import { ui as iadi } from "./i18n";
import { ui } from "./labels";
import { ConfirmationsPage } from "./pages/ConfirmationsPage";
import { Customers } from "./pages/Customers";
import { FollowUpPage } from "./pages/FollowUpPage";
import type { PageProps } from "./pages/props";
import { RiskPage } from "./pages/RiskPage";
import { Settings } from "./pages/Settings";
import { SuppliersPage } from "./pages/SuppliersPage";
import { formatRoute, isDay, type Page, type Route } from "./route";
import { parseRoute } from "./route";
import { Icon } from "./ui/Icon";
import { ErrorBoundary } from "./ui/ErrorBoundary";
import { SimBand } from "./ui/SimBand";
import { ErrorState, Loading } from "./ui/States";

type NavPage = Exclude<Page, "event">;

/** The navigation, in this order; each entry only for a role whose `screens` (from the server) hold it. */
type NavLabel = "today" | "risk" | "suppliers" | "confirmations" | "customers" | "settings";

const NAV: { page: NavPage; label: NavLabel; icon: string }[] = [
  { page: "today", label: "today", icon: "mail" },
  { page: "orders", label: "risk", icon: "package" },
  { page: "suppliers", label: "suppliers", icon: "trophy" },
  { page: "confirmations", label: "confirmations", icon: "clipboard" },
  { page: "customers", label: "customers", icon: "user" },
  { page: "settings", label: "settings", icon: "database" },
];

const TITLE: Record<Page, NavLabel> = {
  today: "today",
  event: "today",
  orders: "risk",
  suppliers: "suppliers",
  confirmations: "confirmations",
  customers: "customers",
  settings: "settings",
};

function initials(name: string): string {
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => part[0].toUpperCase())
    .join("");
}

/** What the data is, always on screen: the replay on the export, the live data (with a warning
 * when it is out of date), a simulation, or test data. */
function DataBanner({ me, lang }: { me: Me; lang: Lang }) {
  const t = ui[lang];
  const live = !me.sim && !me.synthetic && me.mode === "live" ? me.live : null;
  if (live) {
    const at = fmtDayTime(live.updated_at, lang);
    const warning = [
      fill(t.staleBanner, { date: fmtDay(me.export_date, lang), days: live.age_workdays }),
      live.stale_feeds.length ? fill(t.staleFeeds, { feeds: live.stale_feeds.join(", ") }) : "",
    ].filter(Boolean);
    return (
      <>
        <p className="data-banner live" role="note">
          <Icon name="clock" size={14} />
          {fill(t.liveBanner, { date: at.day, time: at.time })}
        </p>
        {live.stale && (
          <p className="data-banner stale" role="alert">
            <Icon name="alert" size={14} />
            {warning.join(" ")}
          </p>
        )}
      </>
    );
  }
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

/** A fresh install before the first ERP export: what the data is not, and the way to get it. */
function NoDataBanner({ lang }: { lang: Lang }) {
  return (
    <p className="data-banner stale" role="note" data-testid="no-data-banner">
      <Icon name="alert" size={14} />
      {ui[lang].noDataBanner}
    </p>
  );
}

function NoDataState({ lang, settingsHref }: { lang: Lang; settingsHref?: string }) {
  const t = ui[lang];
  return (
    <div className="board-empty" role="status" data-testid="no-data">
      <Icon name="database" />
      <span>{settingsHref ? t.noDataBody : t.noDataAsk}</span>
      {settingsHref && (
        <a className="state-action" href={settingsHref}>
          {t.noDataLink}
        </a>
      )}
    </div>
  );
}

function PageView(props: PageProps & { setCount: (page: NavPage) => (n: number) => void }) {
  const { page } = props.route;
  if (page === "today" || page === "event") return <FollowUpPage {...props} onCountChange={props.setCount("today")} />;
  if (page === "orders") return <RiskPage {...props} onCountChange={props.setCount("orders")} />;
  if (page === "suppliers") return <SuppliersPage {...props} />;
  if (page === "confirmations") return <ConfirmationsPage {...props} />;
  if (page === "customers") return <Customers {...props} />;
  return <Settings {...props} />;
}

/** The first screen a role may open: where an app link that is not for it lands. */
export function homeOf(screens: readonly Screen[]): Page | null {
  return NAV.find((entry) => screens.includes(entry.page))?.page ?? null;
}

export default function App() {
  const me = useLoad("me", api.me);
  const [route, setRoute] = useState<Route>(() => parseRoute(window.location.hash));
  // phones start with the menu hidden; wide screens open it unless this browser collapsed it
  const [sidebarOpen, setSidebarOpen] = useState(() => window.innerWidth > 760 && !loadNavCollapsed());
  const [chosenLang, setChosenLang] = useState<Lang | null>(null);
  const [toast, setToast] = useState("");
  const [userMenu, setUserMenu] = useState(false);
  const [theme, setTheme] = useState<Theme>(loadTheme);
  const [zoom, setZoom] = useState(loadZoom);
  const [viewport, setViewport] = useState(() => window.innerWidth);
  const [counts, setCounts] = useState<Partial<Record<NavPage, number>>>({});

  const lang: Lang = chosenLang ?? (me.state === "ok" ? me.data.locale : "it");
  const t = ui[lang];
  const ti = iadi[lang];
  const unauthorized = me.state === "error" && me.code === "unauthorized";

  useEffect(() => {
    const onHash = () => setRoute(parseRoute(window.location.hash));
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  useEffect(() => {
    const onResize = () => setViewport(window.innerWidth);
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);
  useEffect(() => saveTheme(theme), [theme]);
  useEffect(() => saveZoom(zoom), [zoom]);
  useEffect(() => {
    document.documentElement.lang = lang;
  }, [lang]);
  useEffect(() => {
    if (unauthorized) session.goToLogin();
  }, [unauthorized]);
  useEffect(() => {
    window.scrollTo(0, 0);
  }, [route.page]);
  // close the avatar menu on Esc or any click outside it
  useEffect(() => {
    if (!userMenu) return;
    const close = (e: Event) => {
      if (e instanceof KeyboardEvent && e.key !== "Escape") return;
      if (e.target instanceof Element && e.target.closest(".user-menu-wrap")) return;
      setUserMenu(false);
    };
    window.addEventListener("mousedown", close);
    window.addEventListener("keydown", close);
    return () => {
      window.removeEventListener("mousedown", close);
      window.removeEventListener("keydown", close);
    };
  }, [userMenu]);

  // phones keep 100%; the layout breakpoints follow the zoomed width (`.bp-1100` in her CSS)
  const z = viewport <= 760 ? 1 : zoom;
  const narrow = viewport > 760 && viewport / z <= 1100;
  const stepZoom = (dir: -1 | 1) => setZoom((cur) => ZOOMS[Math.min(ZOOMS.length - 1, Math.max(0, ZOOMS.indexOf(cur as (typeof ZOOMS)[number]) + dir))]);

  const chooseLang = (next: Lang) => {
    saveLocale(next);
    setChosenLang(next);
  };

  const notify = useCallback((message: string) => {
    setToast(message);
    window.setTimeout(() => setToast((cur) => (cur === message ? "" : cur)), 3600);
  }, []);

  const setCount = useCallback((page: NavPage) => (n: number) => setCounts((c) => (c[page] === n ? c : { ...c, [page]: n })), []);

  const data: MeResponse | null = me.state === "ok" ? me.data : null;
  // no package yet (fresh install): the shell and Settings work, the data screens say how to get it
  const withData: Me | null = data && hasData(data) ? data : null;
  const noData = data !== null && withData === null;
  // the day comes from the link, else from the server: never from the browser clock
  const asOf = route.asOf ?? withData?.default_as_of ?? "";
  const go = (next: Route) => formatRoute({ ...next, asOf: route.asOf, mode: route.mode });
  const allowed = data ? data.screens.includes(route.page) : true;
  const home = data ? homeOf(data.screens) : null;

  // the app opens on Supplier follow-up; a role without it (sales) opens on its own first screen
  useEffect(() => {
    if (!allowed && route.page === "today" && home) window.location.replace(formatRoute({ ...route, page: home }));
  }, [allowed, route, home]);
  // without data an admin opens on Settings, where Connections runs the first export
  const canSettings = data ? data.screens.includes("settings") : false;
  useEffect(() => {
    if (noData && canSettings && route.page === "today" && !route.key) window.location.replace(formatRoute({ ...route, page: "settings" }));
  }, [noData, canSettings, route]);

  const phone = viewport <= 760;
  // on a wide screen the toggle collapses the menu to its icon rail and the choice is kept;
  // on a phone it slides the menu in and out, as before, and nothing is kept
  const toggleSidebar = () => {
    const next = !sidebarOpen;
    setSidebarOpen(next);
    if (!phone) saveNavCollapsed(!next);
  };

  const signOut = () => {
    setUserMenu(false);
    api.signOut().then(session.goToSignIn, session.goToSignIn);
  };

  return (
    <div className={`application theme-${theme} ${sidebarOpen ? "nav-open" : "nav-closed"} ${narrow ? "bp-1100" : ""}`} style={{ zoom: z, "--z": z } as React.CSSProperties}>
      <aside className="sidebar">
        <div className="sidebar-brand">
          <img src="/ui/innova-logo-transparent.png" alt="Innova" />
          <button
            onClick={toggleSidebar}
            aria-label={phone ? t.menu : sidebarOpen ? t.collapseMenu : t.expandMenu}
            title={phone ? undefined : sidebarOpen ? t.collapseMenu : t.expandMenu}
            aria-expanded={sidebarOpen}
            data-testid="nav-toggle"
          >
            <Icon name="menu" />
          </button>
        </div>
        <nav aria-label={t.mainNav}>
          {NAV.filter((entry) => data?.screens.includes(entry.page)).map((entry) => {
            const active = route.page === entry.page || (entry.page === "today" && route.page === "event");
            const count = counts[entry.page];
            return (
              <a
                key={entry.page}
                className={active ? "active" : ""}
                aria-current={route.page === entry.page ? "page" : undefined}
                href={go({ page: entry.page, mode: route.mode })}
                title={t[entry.label]}
                // the rail hides the label text, so the link keeps its name here
                aria-label={sidebarOpen ? undefined : count ? `${t[entry.label]} (${count})` : t[entry.label]}
              >
                <span>
                  <Icon name={entry.icon} />
                </span>
                <b>{t[entry.label]}</b>
                {count ? <em>{count}</em> : null}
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
              <button className="logout-button" onClick={signOut} title={t.signOut} aria-label={t.signOut}>
                <Icon name="logout" size={16} />
              </button>
            </div>
          </div>
        )}
      </aside>
      {sidebarOpen && phone && <div className="nav-scrim" onClick={() => setSidebarOpen(false)} />}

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
            {withData && (
              <label className="day-picker">
                <span>{t.day}</span>
                <input
                  type="date"
                  value={asOf}
                  max={withData.max_as_of}
                  onChange={(event) => {
                    // an emptied or half-typed field is not a day: keep the current one
                    if (isDay(event.target.value)) window.location.hash = formatRoute({ ...route, asOf: event.target.value });
                  }}
                />
              </label>
            )}
            <div className="text-size" role="group" aria-label={ti.textSize}>
              {/* the name is the sr-only text: a label unlike the visible "A−" fails WCAG 2.5.3 */}
              <button onClick={() => stepZoom(-1)} disabled={zoom === ZOOMS[0]} title={ti.smaller}>
                <span aria-hidden="true">
                  A<sup>−</sup>
                </span>
                <span className="sr-only">{ti.smaller}</span>
              </button>
              <span>{Math.round(zoom * 100)}%</span>
              <button onClick={() => stepZoom(1)} disabled={zoom === ZOOMS[ZOOMS.length - 1]} title={ti.bigger}>
                <span aria-hidden="true">
                  A<sup>+</sup>
                </span>
                <span className="sr-only">{ti.bigger}</span>
              </button>
            </div>
            <button className="theme-toggle" onClick={() => setTheme(theme === "light" ? "dark" : "light")} aria-label={theme === "light" ? ti.darkMode : ti.lightMode}>
              <Icon name={theme === "light" ? "moon" : "sun"} size={17} />
            </button>
            <div className="language-switch" role="group" aria-label={t.language}>
              <button className={lang === "en" ? "active" : ""} aria-pressed={lang === "en"} onClick={() => chooseLang("en")}>
                EN
              </button>
              <button className={lang === "it" ? "active" : ""} aria-pressed={lang === "it"} onClick={() => chooseLang("it")}>
                IT
              </button>
            </div>
            {data && (
              <div className="user-menu-wrap">
                <button className="top-avatar" onClick={() => setUserMenu(!userMenu)} aria-haspopup="menu" aria-expanded={userMenu} title={data.name}>
                  <span aria-hidden="true">{initials(data.name)}</span>
                  <span className="sr-only">{data.name}</span>
                </button>
                {userMenu && (
                  <div className="user-menu" role="menu">
                    <div>
                      <strong>{data.name}</strong>
                      <small>{data.role}</small>
                    </div>
                    <button role="menuitem" onClick={signOut}>
                      <Icon name="logout" size={15} />
                      {t.signOut}
                    </button>
                  </div>
                )}
              </div>
            )}
          </div>
        </header>

        <div className="page-content">
          {me.state === "loading" && <Loading lang={lang} />}
          {me.state === "error" && !unauthorized && <ErrorState code={me.code} lang={lang} lastDay="" route={route} onRetry={me.reload} />}
          {data && noData && (
            <>
              <NoDataBanner lang={lang} />
              {!allowed ? (
                <ErrorState code="forbidden" lang={lang} lastDay="" route={route} onRetry={me.reload} homeHref={home ? go({ page: home, mode: route.mode }) : undefined} />
              ) : route.page === "settings" ? (
                <ErrorBoundary lang={lang} asOf="" resetKey={`${route.page}|nodata`}>
                  <Settings me={data} lang={lang} asOf="" mode={route.mode} route={route} notify={notify} />
                </ErrorBoundary>
              ) : (
                <NoDataState lang={lang} settingsHref={canSettings ? go({ page: "settings", mode: route.mode }) : undefined} />
              )}
            </>
          )}
          {withData && (
            <>
              <DataBanner me={withData} lang={lang} />
              {withData.sim && <SimBand me={withData} lang={lang} route={route} notify={notify} onMoved={me.reload} />}
              {allowed ? (
                <ErrorBoundary lang={lang} asOf={asOf} resetKey={`${route.page}|${route.key ?? ""}|${asOf}|${route.mode}`}>
                  <PageView key={`${asOf}|${route.mode}`} me={withData} lang={lang} asOf={asOf} mode={route.mode} route={route} notify={notify} setCount={setCount} />
                </ErrorBoundary>
              ) : (
                <ErrorState code="forbidden" lang={lang} lastDay={asOf} route={route} onRetry={me.reload} homeHref={home ? go({ page: home, mode: route.mode }) : undefined} />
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
