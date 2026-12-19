import { CalendarDays, FilePenLine, FileText, MessageSquare, Search as SearchIcon } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from "react";
import { api, type Me, type SearchHit, type SearchResult, type SearchScope } from "../api";
import { categoryColor, maskName } from "../components/ui";
import { usePrefs } from "../prefs";
import { navigate } from "../router";
import { fmtHMS } from "../time";
import { PriorityBadge, ReviewBadge } from "./Studies";

const PAGE = 20;
const SCOPES: { id: SearchScope; label: string; title: string }[] = [
  { id: "comments", label: "Comments", title: "Comments on the recording, including those read from the study file" },
  { id: "reports", label: "Reports", title: "Report text, standardized findings, the seizure log and addenda" },
];

// The last search, kept in memory only so that coming back from a study shows it again.
// It can name a patient: it is never written to the address bar or to browser storage,
// and it is dropped at sign-out.
type Kept = { sub: string; q: string; scope: SearchScope[]; location: string; result: SearchResult | null };
let kept: Kept | null = null;
export function forgetSearch() {
  kept = null;
}

function Marked({ text, terms }: { text: string; terms: string[] }) {
  const re = useMemo(() => {
    const t = terms.filter(Boolean).map((x) => x.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).sort((a, b) => b.length - a.length);
    return t.length ? new RegExp(`(${t.join("|")})`, "gi") : null;
  }, [terms]);
  if (!re) return <>{text}</>;
  const out: ReactNode[] = [];
  text.split(re).forEach((part, i) => out.push(i % 2 ? <mark key={i}>{part}</mark> : part));
  return <>{out}</>;
}

/** Find comments and report text across every study the person can access. */
export default function Search({ me }: { me: Me }) {
  const [prefs] = usePrefs();
  const start = kept && kept.sub === me.sub ? kept : null;
  const [q, setQ] = useState(start?.q ?? "");
  const [scope, setScope] = useState<SearchScope[]>(start?.scope ?? ["comments", "reports"]);
  const [location, setLocation] = useState(start?.location ?? "");
  const [result, setResult] = useState<SearchResult | null>(start?.result ?? null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const seq = useRef(0);

  useEffect(() => {
    kept = { sub: me.sub, q, scope, location, result };
  }, [me.sub, q, scope, location, result]);
  useEffect(() => input.current?.focus(), []);

  const run = async (opts: { more?: boolean; scope?: SearchScope[]; location?: string } = {}) => {
    const text = q.trim();
    if (!text) return;
    const n = ++seq.current;
    const sc = opts.scope ?? scope, loc = opts.location ?? location;
    setBusy(true);
    setErr("");
    try {
      const r = await api.search({ q: text, scope: sc, location: loc, offset: opts.more && result ? result.items.length : 0, limit: PAGE });
      if (n !== seq.current) return; // a newer search has started
      setResult(opts.more && result ? { ...r, items: [...result.items, ...r.items] } : r);
    } catch (e) {
      if (n === seq.current) setErr((e as Error).message);
    } finally {
      if (n === seq.current) setBusy(false);
    }
  };
  const submit = (e: FormEvent) => {
    e.preventDefault();
    run();
  };
  const toggle = (id: SearchScope) => {
    const next = scope.includes(id) ? scope.filter((s) => s !== id) : [...scope, id];
    if (!next.length) return; // one of the two stays on
    setScope(next);
    if (result) run({ scope: next });
  };
  const pickLocation = (id: string) => {
    setLocation(id);
    if (result) run({ location: id });
  };

  const open = (id: string, h?: SearchHit) => {
    if (!h) navigate(`/review/${id}`);
    else if (h.kind === "comment") navigate(`/review/${id}?t=${Math.max(0, Math.round((h.onset - 2) * 1000) / 1000)}`);
    else if (h.kind === "daily") navigate(`/review/${id}?t=${Math.max(0, Math.round(h.start * 1000) / 1000)}&panel=report`);
    else navigate(`/review/${id}?panel=report`);
  };

  return (
    <div className="page">
      <div className="page-inner search-page">
        <h1>Search</h1>
        <form className="search-form" onSubmit={submit} role="search">
          <div className="search">
            <SearchIcon size={16} />
            <input
              ref={input}
              className="input"
              type="search"
              aria-label="Search comments and reports"
              placeholder='Words or a "quoted phrase", for example: left temporal "sharp wave"'
              maxLength={200}
              autoComplete="off"
              spellCheck={false}
              value={q}
              onChange={(e) => setQ(e.target.value)}
            />
          </div>
          <button className="btn primary" type="submit" disabled={busy || !q.trim()}>Search</button>
        </form>
        <div className="search-opts">
          <div className="chips">
            {SCOPES.map((s) => (
              <button key={s.id} className={`chip ${scope.includes(s.id) ? "on" : ""}`} aria-pressed={scope.includes(s.id)} title={s.title} onClick={() => toggle(s.id)}>
                {s.label}
              </button>
            ))}
          </div>
          {result && result.locations.length > 1 && (
            <select className="select" aria-label="Location" value={location} onChange={(e) => pickLocation(e.target.value)}>
              <option value="">All locations</option>
              {result.locations.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}
            </select>
          )}
          <div className="spacer" />
          {result && (
            <span className="muted tnum" aria-live="polite">
              {result.total === 0 ? "No studies" : `${result.total} ${result.total === 1 ? "study" : "studies"}`}
            </span>
          )}
        </div>

        {err && <div className="error-banner">{err}</div>}

        {!result && !err && (
          <div className="empty">
            <SearchIcon size={30} />
            <div>
              Finds comments, report text, standardized findings and addenda in the studies you can access.
              <br />
              Every word has to appear in the same comment or the same report. To find a patient, use the Studies list.
            </div>
          </div>
        )}
        {result && result.total === 0 && (
          <div className="empty">
            <div>Nothing matches every word. Try fewer words, or turn both Comments and Reports on.</div>
          </div>
        )}

        {result?.items.map(({ study: s, hits, count }) => (
          <section key={s.id} className="card search-group">
            <button className="search-study" onClick={() => open(s.id)} title="Open the study">
              <span className="title">{maskName(s.patient_name, prefs.showPatientNames)}</span>
              <span className="sub">
                {s.patient_id && <span className="mono">{s.patient_id}</span>}
                <span>{s.test_date}{s.test_time && ` ${s.test_time}`}</span>
                <span>{s.location.name}</span>
              </span>
              <PriorityBadge s={s} />
              <ReviewBadge s={s} />
            </button>
            {hits.map((h, i) => (
              <button key={i} className="search-hit" onClick={() => open(s.id, h)}
                title={h.kind === "comment" ? "Open the recording at this comment" : h.kind === "daily" ? "Open the recording at the start of this day, with the daily reports" : "Open the study with its report"}>
                <span className={`search-kind ${h.kind}`}>
                  {h.kind === "comment" ? <MessageSquare size={13} /> : h.kind === "report" ? <FileText size={13} /> : h.kind === "daily" ? <CalendarDays size={13} /> : <FilePenLine size={13} />}
                </span>
                <span className="search-where">
                  {h.kind === "comment" ? <span className="mono">{fmtHMS(h.onset)}</span> : h.kind === "report" ? h.section : h.kind === "daily" ? `Daily note, day ${h.day + 1}` : "Addendum"}
                </span>
                <span className="search-text">
                  {h.kind === "comment" && h.category && (
                    <span className="search-cat" style={{ color: categoryColor(h.category) }}><Marked text={h.category} terms={result.terms} /> </span>
                  )}
                  <Marked text={h.text} terms={result.terms} />
                  {h.kind === "comment" && h.channels?.length ? <span className="faint mono"> [{h.channels.join(", ")}]</span> : null}
                </span>
                <span className="search-by faint">
                  {h.kind === "report" && h.status !== "signed" ? `${h.status === "submitted" ? "awaiting co-signature" : "draft"} · ` : ""}
                  {h.kind === "daily" && h.status !== "signed" ? "draft · " : ""}
                  {h.kind === "comment" && h.origin === "file" ? "study file" : h.by}
                </span>
              </button>
            ))}
            {count > hits.length && (
              <button className="search-more faint" onClick={() => open(s.id)}>
                {count - hits.length} more in this study
              </button>
            )}
          </section>
        ))}

        {result && result.items.length < result.total && (
          <div style={{ display: "grid", placeItems: "center" }}>
            <button className="btn" disabled={busy} onClick={() => run({ more: true })}>
              Show more studies ({result.total - result.items.length} left)
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
