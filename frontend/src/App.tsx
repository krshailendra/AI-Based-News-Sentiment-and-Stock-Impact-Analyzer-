import { lazy, Suspense, useEffect, useState } from "react";
import { NavLink, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { useHealth } from "./api/hooks";
import { fmtDate } from "./lib/format";
import { AlertDetailPage } from "./features/alerts/AlertDetailPage";
import { AlertsPage } from "./features/alerts/AlertsPage";
import { EventPage } from "./features/stories/EventPage";
import { StoryPage } from "./features/stories/StoryPage";
import { SearchPage } from "./features/search/SearchPage";
import { WatchlistsPage } from "./features/watchlists/WatchlistsPage";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { Skeleton } from "./components/States";
import { HeadlineTicker, IndexTape } from "./components/Tape";
import { PulsePage } from "./features/pulse/PulsePage";

const ModelDataPage = lazy(() => import("./features/model/ModelDataPage").then((m) => ({ default: m.ModelDataPage })));
const StockPage = lazy(() => import("./features/stocks/StockPage").then((m) => ({ default: m.StockPage })));
const StudyExplorer = lazy(() => import("./features/studies/StudyExplorer").then((m) => ({ default: m.StudyExplorer })));
const SectorPage = lazy(() => import("./features/sectors/SectorPage").then((m) => ({ default: m.SectorPage })));
const GlossaryPage = lazy(() => import("./features/glossary/GlossaryPage").then((m) => ({ default: m.GlossaryPage })));
const SectorsIndex = lazy(() => import("./features/sectors/SectorPage").then((m) => ({ default: m.SectorsIndex })));

const NAV = [
  { to: "/", label: "News Pulse", end: true },
  { to: "/alerts", label: "Alerts" },
  { to: "/search", label: "Search" },
  { to: "/sectors", label: "Sectors" },
  { to: "/studies", label: "Event studies" },
  { to: "/watchlists", label: "Watchlists" },
  { to: "/model", label: "Model & data" },
  { to: "/glossary", label: "Help" },
];

const TITLES: [RegExp, string][] = [
  [/^\/$/, "News Pulse"],
  [/^\/alerts$/, "Alerts"],
  [/^\/alerts\//, "Alert"],
  [/^\/stories\//, "Story"],
  [/^\/events\//, "Event"],
  [/^\/stocks\/([^/]+)/, "$1"],
  [/^\/sectors\/./, "Sector"],
  [/^\/sectors/, "Sectors"],
  [/^\/search/, "Search"],
  [/^\/studies/, "Event studies"],
  [/^\/watchlists/, "Watchlists"],
  [/^\/model/, "Model & data"],
  [/^\/glossary/, "Help & glossary"],
];

function useTitle() {
  const { pathname } = useLocation();
  useEffect(() => {
    for (const [re, t] of TITLES) {
      const m = pathname.match(re);
      if (m) {
        document.title = `${t.replace("$1", decodeURIComponent(m[1] ?? ""))} · News Impact Analyzer`;
        return;
      }
    }
  }, [pathname]);
}

function StockJump() {
  const [v, setV] = useState("");
  const nav = useNavigate();
  return (
    <form
      role="search"
      onSubmit={(e) => {
        e.preventDefault();
        const s = v.trim().toUpperCase();
        if (s) nav(`/stocks/${encodeURIComponent(s)}`);
        setV("");
      }}
    >
      <label htmlFor="jump" className="sr-only">
        Open stock by NSE or BSE symbol
      </label>
      <input
        id="jump"
        className="w-48 rounded-full border border-white/30 bg-white/10 px-4 py-1.5 text-sm uppercase text-white placeholder:normal-case placeholder:text-white/70 focus:bg-white focus:text-ink"
        placeholder="Stock symbol, e.g. TCS"
        value={v}
        onChange={(e) => setV(e.target.value)}
      />
    </form>
  );
}

function StatusBar() {
  const h = useHealth();
  if (!h.data) return null;
  const models = Object.values(h.data.models);
  const fallback = models.some((m) => !m.installed);
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted">
      <span>
        LLM: <span className="num text-ink">{h.data.llm_mode}</span>
      </span>
      {h.data.lite_mode ? (
        <span>online snapshot (data produced by the full pipeline; no live worker on this host)</span>
      ) : (
        <>
          {fallback && <span title="Trained models not installed; event types and sentiment come from rules and the LLM">models: rules + LLM fallback</span>}
          {h.data.status === "degraded" && <span className="text-warn">live worker has not run in the last 26 h</span>}
        </>
      )}
    </div>
  );
}

const REPO_URL = "https://github.com/krshailendra/AI-Based-News-Sentiment-and-Stock-Impact-Analyzer-";

/** Shown only on the online snapshot (free 512 MB hosting), never on a full install. */
function LiteNotice() {
  const h = useHealth();
  if (!h.data?.lite_mode) return null;
  const upTo = h.data.data_range?.documents_to;
  return (
    <div className="border-b border-warn/30 bg-warn-soft px-4 py-1.5 text-center text-xs text-ink">
      <b>Online snapshot</b>
      {typeof upTo === "string" && <> of data up to <span className="num">{fmtDate(upTo)}</span></>}, on free hosting: every
      story, alert and study here was produced by the full pipeline and trained models, but this copy does not fetch new
      filings, and search is keyword-only. The live version runs with Docker:{" "}
      <a href={`${REPO_URL}#run-it-on-your-machine`} target="_blank" rel="noreferrer noopener" className="font-medium underline">
        setup in the README
      </a>
      .
    </div>
  );
}

export function App() {
  useTitle();
  const [open, setOpen] = useState(false);
  const { pathname } = useLocation();
  useEffect(() => setOpen(false), [pathname]);
  return (
    <div className="min-h-screen">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:bg-surface focus:p-2">
        Skip to content
      </a>
      <HeadlineTicker />
      <header className="bg-header text-white shadow-card">
        <div className="mx-auto flex max-w-app items-center gap-6 px-4">
          <NavLink to="/" className="flex items-center gap-2 whitespace-nowrap py-2 text-white hover:no-underline" aria-label="News Impact Analyzer, home">
            <svg width="30" height="30" viewBox="0 0 32 32" aria-hidden="true">
              <rect width="32" height="32" rx="7" fill="#FFFFFF" />
              <path d="M6 22 L12 14 L17 18 L26 8" stroke="#2E9A45" strokeWidth="3" fill="none" strokeLinecap="round" strokeLinejoin="round" />
              <circle cx="26" cy="8" r="2.6" fill="#F29926" />
            </svg>
            <span className="leading-tight">
              <span className="block text-lg font-semibold tracking-tight">News Impact Analyzer</span>
              <span className="block text-xs text-white/80">News sentiment &amp; stock impact · NSE · BSE · RBI · SEBI</span>
            </span>
          </NavLink>
          <button type="button" className="ml-auto rounded-full border border-white/40 px-4 py-1.5 text-sm md:hidden" aria-expanded={open} aria-controls="mainnav" onClick={() => setOpen((o) => !o)}>
            Menu
          </button>
          <nav id="mainnav" aria-label="Main" className={`${open ? "flex" : "hidden"} absolute left-0 right-0 top-[88px] z-20 flex-col bg-header px-4 pb-3 md:static md:flex md:flex-row md:p-0`}>
            {NAV.map((n) => (
              <NavLink
                key={n.to}
                to={n.to}
                end={n.end}
                className={({ isActive }) =>
                  `border-b-2 px-2.5 py-2 text-md transition-colors hover:border-brand hover:text-white hover:no-underline md:py-4 ${isActive ? "border-brand font-medium text-white" : "border-transparent text-white/85"}`
                }
              >
                {n.label}
              </NavLink>
            ))}
          </nav>
          <div className="hidden md:ml-auto md:block">
            <StockJump />
          </div>
        </div>
      </header>
      <LiteNotice />
      <IndexTape />
      <main id="main" className="mx-auto max-w-app px-4 py-6">
        <ErrorBoundary resetKey={pathname}>
        <Suspense fallback={<Skeleton rows={8} />}>
        <Routes>
          <Route path="/" element={<PulsePage />} />
          <Route path="/alerts" element={<AlertsPage />} />
          <Route path="/alerts/:id" element={<AlertDetailPage />} />
          <Route path="/stories/:id" element={<StoryPage />} />
          <Route path="/events/:id" element={<EventPage />} />
          <Route path="/stocks/:symbol" element={<StockPage />} />
          <Route path="/sectors" element={<SectorsIndex />} />
          <Route path="/sectors/:sector" element={<SectorPage />} />
          <Route path="/search" element={<SearchPage />} />
          <Route path="/studies" element={<StudyExplorer />} />
          <Route path="/watchlists" element={<WatchlistsPage />} />
          <Route path="/model" element={<ModelDataPage />} />
          <Route path="/glossary" element={<GlossaryPage />} />
          <Route path="*" element={<p className="text-muted">No page here. Use the menu above.</p>} />
        </Routes>
        </Suspense>
        </ErrorBoundary>
      </main>
      <footer className="mx-auto max-w-app border-t border-line px-4 py-4">
        <StatusBar />
        <p className="mt-2 text-xs text-faint">
          Research tool built on public NSE/BSE disclosures and media links. Not investment advice. Times in IST. New to these terms? See <NavLink to="/glossary" className="underline">Help &amp; glossary</NavLink>.
        </p>
      </footer>
    </div>
  );
}
