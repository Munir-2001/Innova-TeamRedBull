import { useState } from "react";
import { Icon } from "./ui/Icon";
import { ui, type Lang } from "./i18n";

type Page = "today" | "risk";

export default function App() {
  const [page, setPage] = useState<Page>("today");
  const [sidebarOpen, setSidebarOpen] = useState(() => window.innerWidth > 760);
  const [lang, setLang] = useState<Lang>("it");

  const t = ui[lang];

  const changePage = (next: Page) => {
    setPage(next);
    window.scrollTo({ top: 0 });
  };

  return (
    <div className={`application theme-light ${sidebarOpen ? "nav-open" : "nav-closed"}`}>
      <aside className="sidebar">
        <div className="sidebar-brand">
          <strong className="brand-text">INNOVA</strong>
          <button onClick={() => setSidebarOpen(!sidebarOpen)} aria-label={t.menu}>
            <Icon name="menu" />
          </button>
        </div>
        <nav>
          <button className={page === "today" ? "active" : ""} onClick={() => changePage("today")}>
            <span>
              <Icon name="mail" />
            </span>
            <b>{t.today}</b>
          </button>
          <button className={page === "risk" ? "active" : ""} onClick={() => changePage("risk")}>
            <span>
              <Icon name="package" />
            </span>
            <b>{t.risk}</b>
          </button>
        </nav>
      </aside>

      <main className="main-area">
        <header className="topbar">
          <button
            className="mobile-menu"
            onClick={() => setSidebarOpen(!sidebarOpen)}
            aria-label={t.menu}
          >
            <Icon name="menu" />
          </button>
          <div className="breadcrumb">
            <span>INNOVA</span>
            <b>/</b>
            <strong>{t[page]}</strong>
          </div>
          <div className="top-actions">
            <div className="language-switch" role="group" aria-label={t.language}>
              <button className={lang === "en" ? "active" : ""} onClick={() => setLang("en")}>
                EN
              </button>
              <button className={lang === "it" ? "active" : ""} onClick={() => setLang("it")}>
                IT
              </button>
            </div>
          </div>
        </header>

        {page === "today" && (
          <div className="page-content">
            <section className="welcome">
              <div>
                <span className="page-kicker">{t.subtitle}</span>
                <h1 className="welcome-title">{t.today}</h1>
                <p>{t.description}</p>
              </div>
            </section>
            <div className="board-empty">
              <Icon name="check" />
              <span>{t.nothing}</span>
            </div>
          </div>
        )}

        {page === "risk" && (
          <div className="page-content risk-page">
            <section className="welcome">
              <div>
                <span className="page-kicker">{t.riskKicker}</span>
                <h1>{t.risk}</h1>
                <p>{t.riskDescription}</p>
              </div>
            </section>
            <div className="board-empty">
              <Icon name="check" />
              <span>{t.nothing}</span>
            </div>
          </div>
        )}
      </main>
    </div>
  );
}
