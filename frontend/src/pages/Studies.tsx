import { ArrowRight, Bookmark, Brain, CheckCircle2, ChevronDown, ChevronRight, Clock, FileCheck2, FilePenLine, FileText, FolderOpen, Inbox, LayoutDashboard, MessageSquare, RefreshCw, Search, Siren, Timer, UserRound, Users, Video, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { api, type Annotation, type Dashboard, type Me, type PriorityLevel, type ReviewState, type StudyFilters, type StudyList, type StudySummary } from "../api";
import { commentColor, initials, maskName, useToast } from "../components/ui";
import { usePrefs, type SavedFilter } from "../prefs";
import { navigate } from "../router";
import { fmtDuration, fmtHMS, recordingStartClock, relTime } from "../time";

// "Live" means the data file grew recently, i.e. the study is still recording.
const isLive = (s: StudySummary) => !!s.last_growth_at && Date.now() - new Date(s.last_growth_at).getTime() < 120_000;

const STAGE_LABEL = { in_progress: "In progress", complete: "Complete" } as const;
const SORTS: [StudyFilters["sort"], string][] = [
  ["recent", "Recently updated"],
  ["recorded_desc", "Recorded, newest first"],
  ["recorded_asc", "Recorded, oldest first"],
  ["name", "Patient name"],
  ["duration", "Longest first"],
  ["priority", "Priority and due time"],
];

/** "in 2 h", "in 3 d", or how late it is. */
export function dueText(iso: string, now = Date.now()): string {
  const min = Math.round((new Date(iso).getTime() - now) / 60000);
  const a = Math.abs(min);
  const span = a < 60 ? `${Math.max(1, a)} min` : a < 48 * 60 ? `${Math.round(a / 6) / 10} h` : `${Math.round(a / 1440)} d`;
  return min < 0 ? `${span} overdue` : `due in ${span}`;
}

/** STAT or urgent, and the due time while the study is still to be read. */
export function PriorityBadge({ s }: { s: StudySummary }) {
  const p = s.priority;
  const open = s.review.state !== "reviewed";
  const when = p.due_at ? new Date(p.due_at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "";
  return (
    <>
      {p.level !== "routine" && (
        <span className={`badge ${p.level === "stat" ? "err" : "warn"} ${open ? "" : "done"}`} title={`${p.level === "stat" ? "STAT" : "Urgent"}${p.by ? `, set by ${p.by}` : ""}`}>
          {p.level === "stat" ? <><Siren size={11} /> STAT</> : "Urgent"}
        </span>
      )}
      {p.due_at && open && (
        <span className={`due ${p.overdue ? "late" : ""}`} title={`Due ${when}`}>
          <Timer size={11} /> {dueText(p.due_at)}
        </span>
      )}
    </>
  );
}

export function ReviewBadge({ s }: { s: StudySummary }) {
  if (s.report === "signed")
    return (
      <span className="badge ok" title="Report signed">
        <FileCheck2 size={11} /> Signed
      </span>
    );
  if (s.report === "submitted")
    return (
      <span className="badge warn" title="A trainee's report is waiting for an attending's co-signature">
        <FilePenLine size={11} /> To co-sign
      </span>
    );
  if (s.report === "draft")
    return (
      <span className="badge warn" title="Report started, not signed yet">
        <FilePenLine size={11} /> Draft report
      </span>
    );
  if (s.review.state === "reviewed")
    return (
      <span className="badge ok" title={s.review.by ? `Reviewed by ${s.review.by}` : undefined}>
        <CheckCircle2 size={11} /> Reviewed
      </span>
    );
  if (s.review.state === "in_review") return <span className="badge warn" title={s.review.by ? `${s.review.by} is reviewing` : undefined}>In review</span>;
  return null;
}

type View = Omit<SavedFilter, "name">;
const NO_FILTERS: Required<View> = { location: "", stage: "", review: "", assigned: "", report: "", priority: "" };

const fmtHours = (h: number) => (h < 1 ? `${Math.max(1, Math.round(h * 60))} min` : h < 48 ? `${Math.round(h * 10) / 10} h` : `${Math.round(h / 24)} d`);

/** Reading-room overview: tiles that filter the list, plus team workload. Counts only; no patient details. */
function DashboardStrip({ d, view, onView, onOpen }: { d: Dashboard; view: View; onView: (v: Partial<View>) => void; onOpen: (id: string) => void }) {
  const [team, setTeam] = useState(false);
  const c = d.counts;
  const is = (v: Partial<View>) => Object.entries({ ...NO_FILTERS, ...v }).every(([k, x]) => (view[k as keyof View] ?? "") === x || k === "location");
  const tiles: { k: string; n: number | undefined; v: Partial<View>; title: string }[] = [
    { k: "My queue", n: c.my_queue, v: { assigned: "me", review: "needs_review" }, title: "Assigned to you, not reviewed yet" },
    { k: "Unassigned", n: c.unassigned, v: { assigned: "unassigned", review: "needs_review" }, title: "Waiting for a reader: not assigned, not reviewed yet" },
    { k: "My drafts", n: c.my_drafts, v: { assigned: "me", report: "draft" }, title: "Your studies with a report started but not signed" },
    { k: "To sign", n: c.awaiting_signature, v: { report: "draft" }, title: "Reports started but not signed yet" },
    ...(c.awaiting_cosign || d.trainee || view.report === "submitted"
      ? [{
          k: d.trainee ? "Awaiting co-sign" : "To co-sign", n: c.awaiting_cosign, v: { report: "submitted" } as Partial<View>,
          title: d.trainee
            ? `Reports waiting for an attending's co-signature (${c.my_submitted ?? 0} yours${c.returned_to_me ? `; ${c.returned_to_me} returned to you as a draft` : ""})`
            : `Trainee reports waiting for an attending's co-signature (${c.cosign_for_me ?? 0} sent to you)`,
        }]
      : []),
    ...(c.stat || view.priority === "stat"
      ? [{ k: "STAT", n: c.stat, v: { priority: "stat" } as Partial<View>, title: "Marked STAT and not reviewed yet" }]
      : []),
    ...(c.overdue || view.priority === "overdue"
      ? [{ k: "Overdue", n: c.overdue, v: { priority: "overdue" } as Partial<View>, title: "Past the due time and not reviewed yet" }]
      : []),
    { k: "Signed 7 d", n: c.signed_7d, v: { report: "signed" }, title: "Reports signed in the last 7 days (the filter shows all signed reports)" },
  ];
  return (
    <div className="dash">
      <div className="dash-tiles">
        {tiles.map((t) => (
          <button key={t.k} className={`dash-tile ${is(t.v) ? "on" : ""} ${(t.k === "Overdue" || t.k === "STAT") && t.n ? "alert" : ""}`} title={t.title} onClick={() => onView(is(t.v) ? {} : t.v)}>
            <span className="v tnum">{t.n ?? 0}</span>
            <span className="k">{t.k}</span>
          </button>
        ))}
        <div className="dash-tile static" title={d.turnaround_n ? `Median time from arrival to signed report, ${d.turnaround_n} report${d.turnaround_n === 1 ? "" : "s"} in the last 30 days` : "No reports signed in the last 30 days"}>
          <span className="v tnum">{d.turnaround_hours !== null ? fmtHours(d.turnaround_hours) : "—"}</span>
          <span className="k">Turnaround</span>
        </div>
      </div>
      <div className="dash-foot">
        {d.oldest_waiting && (
          <button className="linkish" title="Open the study that has waited longest for review" onClick={() => onOpen(d.oldest_waiting!.id)}>
            <Clock size={12} /> Oldest waiting {fmtHours(d.oldest_waiting.hours)}
          </button>
        )}
        {d.workload.length > 0 && (
          <button className="linkish" aria-expanded={team} onClick={() => setTeam((x) => !x)}>
            {team ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
            <Users size={12} /> Team workload
          </button>
        )}
      </div>
      {team && (
        <table className="workload">
          <thead>
            <tr><th>Reader</th><th title="Assigned, not reviewed yet">Open</th><th title="Reports signed in the last 30 days">Signed 30 d</th></tr>
          </thead>
          <tbody>
            {d.workload.map((w) => {
              const max = Math.max(1, ...d.workload.map((x) => x.open));
              return (
                <tr key={w.id} className={w.me ? "me" : ""}>
                  <td>{w.name}{w.me ? " (me)" : ""}</td>
                  <td className="tnum">
                    <span className="bar-cell"><span style={{ width: `${(w.open / max) * 100}%` }} /></span>
                    {w.open}
                  </td>
                  <td className="tnum">{w.signed_30d}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </div>
  );
}

const REFRESH_MS = 15_000;
const PAGE = 200; // studies shown at first, and added by "Show more"
const MAX_SHOWN = 1000; // the most the server returns at once
const MAX_BULK = 200; // the most it assigns in one request

/** Act on several checked studies at once. */
function BulkBar({ ids, onDone, onClear }: { ids: string[]; onDone: (updated: StudySummary[]) => void; onClear: () => void }) {
  const toast = useToast();
  const [readers, setReaders] = useState<{ id: string; name: string; me: boolean }[] | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api.allReaders().then((r) => setReaders(r.items)).catch(() => setReaders([]));
  }, []);
  const run = async (reader: string | null) => {
    setBusy(true);
    try {
      const r: Awaited<ReturnType<typeof api.bulkAssign>> = { updated: [], skipped: [] };
      for (let i = 0; i < ids.length; i += MAX_BULK) {
        const part = await api.bulkAssign(ids.slice(i, i + MAX_BULK), reader);
        r.updated.push(...part.updated);
        r.skipped.push(...part.skipped);
      }
      onDone(r.updated);
      const who = reader ? readers?.find((x) => x.id === reader)?.name ?? "reader" : null;
      const n = r.updated.length;
      toast(`${n} ${n === 1 ? "study" : "studies"} ${who ? `assigned to ${who}` : "unassigned"}${r.skipped.length ? `; ${r.skipped.length} skipped (${r.skipped[0].reason})` : ""}`, r.skipped.length ? "warn" : undefined);
    } catch (e) {
      toast((e as Error).message, "warn");
    } finally {
      setBusy(false);
    }
  };
  const me = readers?.find((r) => r.me);
  return (
    <div className="bulk-bar" role="toolbar" aria-label="Selected studies">
      <b>{ids.length} selected</b>
      <select className="select sm" aria-label="Assign selected to" disabled={busy || !readers} value="" onChange={(e) => e.target.value && run(e.target.value)}>
        <option value="">Assign to…</option>
        {(readers ?? []).map((r) => (
          <option key={r.id} value={r.id}>{r.name}{r.me ? " (me)" : ""}</option>
        ))}
      </select>
      {me && <button className="btn sm" disabled={busy} onClick={() => run(me.id)}>Assign to me</button>}
      <button className="btn sm ghost" disabled={busy} onClick={() => run(null)}>Unassign</button>
      <span style={{ flex: 1 }} />
      <button className="btn sm ghost icon" title="Clear selection" aria-label="Clear selection" onClick={onClear}><X size={14} /></button>
    </div>
  );
}

export default function Studies() {
  const [prefs, setPrefs] = usePrefs();
  const [q, setQ] = useState("");
  const [debounced, setDebounced] = useState("");
  const [loc, setLoc] = useState("");
  const [stage, setStage] = useState<StudyFilters["stage"]>("");
  const [review, setReview] = useState<StudyFilters["review"]>("");
  const [assigned, setAssigned] = useState<StudyFilters["assigned"]>("");
  const [reportF, setReportF] = useState<NonNullable<StudyFilters["report"]>>("");
  const [priorityF, setPriorityF] = useState<NonNullable<StudyFilters["priority"]>>("");
  const sort = prefs.studySort;
  const [me, setMe] = useState<Me | null>(null);
  const canReview = !!me && (me.roles.includes("user") || me.roles.includes("admin"));
  const [reloadKey, setReloadKey] = useState(0);
  const [limit, setLimit] = useState(PAGE);
  const [focus, setFocus] = useState(""); // a study opened from the overview, which may be further down than the rows shown
  const [data, setData] = useState<StudyList | null>(null);
  const [err, setErr] = useState("");
  const [sel, setSel] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [patient, setPatient] = useState(""); // exact MRN: one patient's EEGs
  const [dash, setDash] = useState<Dashboard | null>(null);
  const [checked, setChecked] = useState<Set<string>>(new Set());
  const [naming, setNaming] = useState<string | null>(null); // name for a new saved filter
  const toast = useToast();

  useEffect(() => {
    const t = setTimeout(() => setDebounced(q), 250);
    return () => clearTimeout(t);
  }, [q]);

  useEffect(() => {
    api.me().then(setMe).catch(() => {});
  }, []);

  // Other studies: back to the first rows.
  useEffect(() => setLimit(PAGE), [debounced, loc, stage, review, sort, assigned, reportF, priorityF, patient]);

  useEffect(() => {
    let alive = true;
    let last = 0;
    const load = (background: boolean) => {
      last = Date.now();
      setRefreshing(true);
      api
        .studies({ q: debounced, location: loc, stage, review, sort, assigned, report: reportF, priority: priorityF, patient, limit, also: focus }, background)
        .then((d) => {
          if (!alive) return;
          setData(d);
          setErr("");
          setSel((cur) => (cur && (d.items.some((i) => i.id === cur) || d.also?.id === cur) ? cur : d.items[0]?.id ?? null));
          setChecked((cur) => (cur.size ? new Set(d.items.filter((i) => cur.has(i.id)).map((i) => i.id)) : cur));
        })
        .catch((e) => alive && setErr(e.message))
        .finally(() => alive && setRefreshing(false));
      api.dashboard(background).then((d) => alive && setDash(d)).catch(() => {});
    };
    load(false);
    // Pick up new and growing studies, but only while someone can see the list.
    const tick = () => {
      if (!document.hidden && Date.now() - last >= REFRESH_MS - 500) load(true);
    };
    const iv = setInterval(tick, REFRESH_MS);
    document.addEventListener("visibilitychange", tick);
    return () => {
      alive = false;
      clearInterval(iv);
      document.removeEventListener("visibilitychange", tick);
    };
  }, [debounced, loc, stage, review, sort, assigned, reportF, priorityF, patient, reloadKey, limit, focus]);

  const selected = data?.items.find((i) => i.id === sel) ?? (data?.also?.id === sel ? data.also : null);
  const counts = data?.counts ?? {};
  const filtered = !!(debounced || stage || review || assigned || reportF || priorityF || patient);
  const view: View = { location: loc, stage, review, assigned, report: reportF, priority: priorityF };
  const applyView = (v: Partial<View>) => {
    const f = { ...NO_FILTERS, ...v };
    setLoc(f.location);
    setStage(f.stage);
    setReview(f.review);
    setAssigned(f.assigned);
    setReportF(f.report);
    setPriorityF(f.priority);
    setPatient("");
    setQ("");
    setChecked(new Set());
  };
  const sameView = (a: View, b: View) => (Object.keys(NO_FILTERS) as (keyof View)[]).every((k) => (a[k] ?? "") === (b[k] ?? ""));
  const viewIsSet = !sameView(view, NO_FILTERS);
  const saveView = (name: string) => {
    const n = name.trim().slice(0, 40);
    if (!n) return;
    setPrefs({ savedFilters: [...prefs.savedFilters.filter((f) => f.name !== n), { name: n, ...view }].slice(-12) });
    setNaming(null);
    toast(`Saved filter "${n}"`);
  };
  // One patient's EEGs, across locations you can see, oldest filters cleared.
  const showPatient = (mrn: string) => {
    applyView({});
    setPatient(mrn);
  };
  const patientRows = patient ? data?.items ?? [] : [];
  const toggleCheck = (id: string) =>
    setChecked((cur) => {
      const n = new Set(cur);
      if (n.has(id)) n.delete(id);
      else n.add(id);
      return n;
    });
  const allChecked = !!data?.items.length && data.items.every((i) => checked.has(i.id));
  // Show the change at once, then reload so counts and the review filter catch up.
  const replace = (s: StudySummary) => {
    setData((d) => d && { ...d, items: d.items.map((x) => (x.id === s.id ? s : x)), also: d.also?.id === s.id ? s : d.also });
    setReloadKey((k) => k + 1);
  };

  return (
    <div className="studies">
      <section className="list-pane">
        <div className="pane-head">
          <h2>
            Studies
            {data && <span className="badge">{data.total.toLocaleString()}</span>}
            <span className="spacer" />
            {refreshing && <RefreshCw size={14} className="spin faint" />}
            <button
              className={`btn sm ghost icon ${prefs.showDashboard ? "on" : ""}`}
              title={prefs.showDashboard ? "Hide overview" : "Show overview"}
              aria-label="Toggle overview"
              aria-pressed={prefs.showDashboard}
              onClick={() => setPrefs({ showDashboard: !prefs.showDashboard })}
            >
              <LayoutDashboard size={15} />
            </button>
          </h2>
          {prefs.showDashboard && dash && <DashboardStrip d={dash} view={view} onView={applyView} onOpen={(id) => { applyView({}); setFocus(id); setSel(id); }} />}
          {patient && (
            <div className="patient-card">
              <UserRound size={16} />
              <div style={{ minWidth: 0, flex: 1 }}>
                <div className="title">{patientRows[0] ? maskName(patientRows[0].patient_name, prefs.showPatientNames) : "Patient"}</div>
                <div className="sub">
                  MRN <span className="mono">{patient}</span> · {data?.total ?? 0} EEG{data?.total === 1 ? "" : "s"} you can see
                </div>
              </div>
              <button className="btn sm ghost icon" title="Back to all studies" aria-label="Back to all studies" onClick={() => setPatient("")}><X size={14} /></button>
            </div>
          )}
          {(prefs.savedFilters.length > 0 || viewIsSet) && !patient && (
            <div className="chips saved">
              <Bookmark size={13} className="faint" />
              {prefs.savedFilters.map((f) => (
                <span key={f.name} className={`chip ${sameView(f, view) ? "on" : ""}`}>
                  <button className="chip-btn" onClick={() => applyView(sameView(f, view) ? {} : f)}>{f.name}</button>
                  <button className="chip-x" title={`Delete saved filter "${f.name}"`} aria-label={`Delete saved filter ${f.name}`} onClick={() => setPrefs({ savedFilters: prefs.savedFilters.filter((x) => x.name !== f.name) })}><X size={11} /></button>
                </span>
              ))}
              {viewIsSet && !prefs.savedFilters.some((f) => sameView(f, view)) && (
                naming === null ? (
                  <button className="chip dashed" title="Save these filters (not the search text) in this browser" onClick={() => setNaming("")}>+ Save filters</button>
                ) : (
                  <form className="save-filter" onSubmit={(e) => { e.preventDefault(); saveView(naming); }}>
                    <input className="input sm" autoFocus placeholder="Name" maxLength={40} value={naming} onChange={(e) => setNaming(e.target.value)} onKeyDown={(e) => e.key === "Escape" && setNaming(null)} aria-label="Saved filter name" />
                    <button className="btn sm" type="submit" disabled={!naming.trim()}>Save</button>
                  </form>
                )
              )}
            </div>
          )}
          <div className="search">
            <Search size={16} />
            <input
              className="input"
              placeholder="Search patient name, MRN or date"
              value={q}
              onChange={(e) => setQ(e.target.value)}
              aria-label="Search studies"
            />
          </div>
          {data && data.locations.length > 1 && (
            <div className="chips">
              <button className={`chip ${loc === "" ? "on" : ""}`} onClick={() => setLoc("")}>
                All locations
              </button>
              {data.locations.map((l) => (
                <button key={l.id} className={`chip ${loc === l.id ? "on" : ""}`} onClick={() => setLoc(l.id)}>
                  {l.name}
                </button>
              ))}
            </div>
          )}
          {canReview && (
            <div className="chips">
              {([["", "Everyone's studies", null], ["me", "My queue", "mine"], ["unassigned", "Unassigned", "unassigned"]] as const).map(([v, label, n]) => (
                <button key={v} className={`chip ${assigned === v ? "on" : ""}`} onClick={() => setAssigned(v)}>
                  {v === "me" && <Inbox size={13} />}
                  {label}
                  {n && counts[n] !== undefined ? <span className="chip-n" title={n === "mine" ? "Assigned to you and not yet reviewed" : "Not assigned and not yet reviewed"}>{counts[n]}</span> : null}
                </button>
              ))}
            </div>
          )}
          <div className="chips">
            {([["", "All"], ["needs_review", "Needs review"], ["in_review", "In review"], ["reviewed", "Reviewed"]] as const).map(([v, label]) => (
              <button key={v} className={`chip ${review === v ? "on" : ""}`} onClick={() => setReview(v)}>
                {label}
                {v && counts[v] !== undefined ? <span className="chip-n">{counts[v]}</span> : null}
              </button>
            ))}
            {(counts.report_draft || reportF === "draft") ? (
              <button className={`chip ${reportF === "draft" ? "on" : ""}`} onClick={() => setReportF((f) => (f === "draft" ? "" : "draft"))} title="Studies with a report started but not signed">
                Draft reports <span className="chip-n">{counts.report_draft ?? 0}</span>
              </button>
            ) : null}
            {(counts.report_submitted || reportF === "submitted") ? (
              <button className={`chip ${reportF === "submitted" ? "on" : ""}`} onClick={() => setReportF((f) => (f === "submitted" ? "" : "submitted"))} title="Trainee reports waiting for an attending's co-signature">
                To co-sign <span className="chip-n">{counts.report_submitted ?? 0}</span>
              </button>
            ) : null}
            {(counts.expedited || priorityF === "expedited" || priorityF === "stat" || priorityF === "urgent") ? (
              <button className={`chip ${priorityF && priorityF !== "overdue" ? "on" : ""}`} onClick={() => setPriorityF((f) => (f && f !== "overdue" ? "" : "expedited"))} title="Marked STAT or urgent and not reviewed yet">
                STAT and urgent <span className="chip-n">{counts.expedited ?? 0}</span>
              </button>
            ) : null}
            {(counts.overdue || priorityF === "overdue") ? (
              <button className={`chip ${priorityF === "overdue" ? "on" : ""}`} onClick={() => setPriorityF((f) => (f === "overdue" ? "" : "overdue"))} title="Past the due time and not reviewed yet">
                Overdue <span className="chip-n late">{counts.overdue ?? 0}</span>
              </button>
            ) : null}
          </div>
          <div className="chips" style={{ alignItems: "center" }}>
            {(counts.in_progress || counts.complete || stage) ? (
              ([["", "Any stage"], ["in_progress", "In progress"], ["complete", "Complete"]] as const).map(([v, label]) => (
                <button key={v} className={`chip ${stage === v ? "on" : ""}`} onClick={() => setStage(v)}>
                  {label}
                  {v && counts[v] !== undefined ? <span className="chip-n">{counts[v]}</span> : null}
                </button>
              ))
            ) : null}
            <span style={{ flex: 1 }} />
            {canReview && !!data?.items.length && (
              <label className="check-all" title="Select every study shown">
                <input type="checkbox" checked={allChecked} onChange={() => setChecked(allChecked ? new Set() : new Set(data!.items.map((i) => i.id)))} />
                All
              </label>
            )}
            <select className="select sm" aria-label="Sort studies" value={sort} onChange={(e) => setPrefs({ studySort: e.target.value as StudyFilters["sort"] })}>
              {SORTS.map(([v, label]) => (
                <option key={v} value={v}>{label}</option>
              ))}
            </select>
          </div>
        </div>
        <div className="list">
          {err && <div className="error-banner">{err}</div>}
          {data && data.items.length === 0 && (
            <div className="empty">
              <FolderOpen size={36} />
              <div>
                {data.locations.length === 0
                  ? "You don't have access to any study locations yet."
                  : filtered
                    ? "No studies match your search and filters."
                    : "No studies have arrived yet."}
              </div>
            </div>
          )}
          {data?.items.map((s) => (
            <div
              key={s.id}
              className={`study-row ${s.id === sel ? "sel" : ""} ${canReview ? "checkable" : ""} ${checked.has(s.id) ? "checked" : ""}`}
              onClick={() => setSel(s.id)}
              onDoubleClick={() => navigate(`/review/${s.id}`)}
              tabIndex={0}
              onKeyDown={(e) => e.key === "Enter" && navigate(`/review/${s.id}`)}
            >
              {canReview && (
                <input
                  type="checkbox"
                  className="row-check"
                  aria-label="Select study"
                  checked={checked.has(s.id)}
                  onClick={(e) => e.stopPropagation()}
                  onChange={() => toggleCheck(s.id)}
                />
              )}
              <div className="avatar">{initials(s.patient_name)}</div>
              <div style={{ minWidth: 0 }}>
                <div className="title">{maskName(s.patient_name, prefs.showPatientNames)}</div>
                <div className="sub">
                  <span className="mono">MRN {s.patient_id || "—"}</span>
                  <span>{s.test_date}</span>
                  {!patient && s.patient_id && (s.patient_studies ?? 1) > 1 && (
                    <button
                      className="linkish"
                      title="Show all of this patient's EEGs"
                      onClick={(e) => {
                        e.stopPropagation();
                        showPatient(s.patient_id);
                      }}
                      onDoubleClick={(e) => e.stopPropagation()}
                    >
                      {s.patient_studies} EEGs
                    </button>
                  )}
                </div>
              </div>
              <div className="meta">
                {s.status === "error" ? (
                  <span className="badge err">Unreadable</span>
                ) : isLive(s) ? (
                  <span className="badge live">Live</span>
                ) : (
                  <span className="tnum">{fmtDuration(s.duration_seconds)}</span>
                )}
                <PriorityBadge s={s} />
                <ReviewBadge s={s} />
                {s.videos > 0 && (
                  <span className="has-video" title={`Video recorded with this study (${s.videos} file${s.videos === 1 ? "" : "s"})`} aria-label="Has video">
                    <Video size={14} />
                  </span>
                )}
                {s.assigned && (
                  <span className={`assignee ${me && s.assigned.id === me.sub ? "me" : ""}`} title={`Assigned to ${s.assigned.name}`}>
                    {initials(s.assigned.name)}
                  </span>
                )}
                <span>
                  {s.stage ? `${STAGE_LABEL[s.stage]} · ` : ""}
                  {s.location.name}
                </span>
              </div>
            </div>
          ))}
          {data && data.total > data.items.length && (
            <div className="list-more">
              <span>Showing {data.items.length.toLocaleString()} of {data.total.toLocaleString()}</span>
              {limit < MAX_SHOWN ? (
                <button className="btn sm" disabled={refreshing} onClick={() => setLimit((n) => Math.min(MAX_SHOWN, n + PAGE))}>Show more</button>
              ) : (
                <span>Search or filter to find the rest.</span>
              )}
            </div>
          )}
        </div>
        {canReview && checked.size > 0 && (
          <BulkBar
            ids={[...checked]}
            onClear={() => setChecked(new Set())}
            onDone={(updated) => {
              const by = new Map(updated.map((u) => [u.id, u]));
              setData((d) => d && { ...d, items: d.items.map((x) => by.get(x.id) ?? x) });
              setChecked(new Set());
              setReloadKey((k) => k + 1);
            }}
          />
        )}
      </section>
      <section className="detail-pane">
        {selected ? <StudyDetailPane study={selected} canReview={canReview} needsAttending={!!me?.needs_attending} onChange={replace} onPatient={patient ? undefined : showPatient} /> : (
          <div className="empty">{assigned === "me" && data?.items.length === 0 ? "Nothing is assigned to you." : "Select a study"}</div>
        )}
      </section>
    </div>
  );
}

/** Shared review state with the actions that move it on. */
export function ReviewControl({ study, canReview, needsAttending, onChange }: { study: StudySummary; canReview: boolean; needsAttending: boolean; onChange: (s: StudySummary) => void }) {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const set = async (state: ReviewState) => {
    setBusy(true);
    try {
      onChange(await api.setReview(study.id, state));
    } catch (e) {
      toast((e as Error).message, "warn");
    } finally {
      setBusy(false);
    }
  };
  const r = study.review;
  const who = r.by ? ` by ${r.by}${r.at ? `, ${relTime(r.at)}` : ""}` : "";
  return (
    <div className="review-control">
      <span>
        {r.state === "reviewed" ? <><CheckCircle2 size={14} className="ok-text" /> Reviewed{who}</> : r.state === "in_review" ? `In review${who}` : "Not reviewed yet"}
      </span>
      {canReview && (
        <span style={{ display: "flex", gap: 6 }}>
          {r.state === "new" && <button className="btn sm" disabled={busy} onClick={() => set("in_review")}>Start review</button>}
          {r.state !== "reviewed" && !needsAttending && <button className="btn sm primary" disabled={busy} onClick={() => set("reviewed")}>Mark reviewed</button>}
          {needsAttending && <span className="faint">{r.state === "reviewed" ? "An attending can reopen it" : "An attending marks it reviewed"}</span>}
          {r.state !== "new" && !(needsAttending && r.state === "reviewed") && <button className="btn sm ghost" disabled={busy} onClick={() => set("new")}>Reopen</button>}
        </span>
      )}
    </div>
  );
}

/** Who the study is assigned to, with a picker of readers who can see it. */
export function AssignControl({ study, canReview, onChange }: { study: StudySummary; canReview: boolean; onChange: (s: StudySummary) => void }) {
  const toast = useToast();
  const [readers, setReaders] = useState<{ id: string; name: string; me: boolean }[] | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => setReaders(null), [study.id]);
  const load = () => {
    if (readers === null) api.readers(study.id).then((r) => setReaders(r.items)).catch(() => setReaders([]));
  };
  const assign = async (reader: string | null) => {
    setBusy(true);
    try {
      onChange(await api.assign(study.id, reader));
    } catch (e) {
      toast((e as Error).message, "warn");
    } finally {
      setBusy(false);
    }
  };
  const a = study.assigned;
  const mine = readers?.find((r) => r.me);
  return (
    <div className="review-control assign-control">
      <span>
        <UserRound size={14} />
        {a ? <>Assigned to <b>{a.name}</b>{a.by && a.by !== a.name ? ` by ${a.by}` : ""}{a.at ? `, ${relTime(a.at)}` : ""}</> : "Not assigned"}
      </span>
      {canReview && (
        <span style={{ display: "flex", gap: 6 }}>
          <select
            className="select sm"
            aria-label="Assign to"
            disabled={busy}
            value={a?.id ?? ""}
            onFocus={load}
            onMouseDown={load}
            onChange={(e) => assign(e.target.value || null)}
          >
            <option value="">{a ? "Unassign" : "Assign to…"}</option>
            {a && !readers?.some((r) => r.id === a.id) && <option value={a.id}>{a.name}</option>}
            {(readers ?? []).map((r) => (
              <option key={r.id} value={r.id}>{r.name}{r.me ? " (me)" : ""}</option>
            ))}
          </select>
          {!a && (
            <button
              className="btn sm"
              disabled={busy}
              onClick={async () => {
                const list = readers ?? (await api.readers(study.id).then((r) => r.items).catch(() => []));
                setReaders(list);
                const self = mine ?? list.find((r) => r.me);
                if (self) assign(self.id);
              }}
            >
              Assign to me
            </button>
          )}
        </span>
      )}
    </div>
  );
}

const pad = (n: number) => String(n).padStart(2, "0");
/** An ISO time as the value of a datetime-local input (local time, minutes). */
const toLocalInput = (iso: string) => {
  const d = new Date(iso);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
};

/** How soon the study should be read: routine, urgent or STAT, and an optional due time. */
export function PriorityControl({ study, canReview, onChange }: { study: StudySummary; canReview: boolean; onChange: (s: StudySummary) => void }) {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const p = study.priority;
  const save = async (level: PriorityLevel, due: string | null) => {
    setBusy(true);
    try {
      onChange(await api.setPriority(study.id, level, due));
    } catch (e) {
      toast((e as Error).message, "warn");
    } finally {
      setBusy(false);
    }
  };
  const inHours = (h: number) => new Date(Math.ceil((Date.now() + h * 3600_000) / 60000) * 60000).toISOString();
  return (
    <div className="review-control priority-control">
      <span>
        <Timer size={14} />
        {p.level === "routine" ? "Routine" : p.level === "stat" ? <b className="late">STAT</b> : <b>Urgent</b>}
        {p.due_at
          ? <> · due {new Date(p.due_at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}{study.review.state !== "reviewed" && <span className={p.overdue ? "late" : "faint"}> ({dueText(p.due_at)})</span>}</>
          : <span className="faint"> · no due time</span>}
      </span>
      {canReview && (
        <span className="priority-tools">
          <span className="seg" role="group" aria-label="Priority">
            {(["routine", "urgent", "stat"] as const).map((l) => (
              <button key={l} disabled={busy} className={p.level === l ? "on" : ""} onClick={() => p.level !== l && save(l, p.due_at)}>
                {l === "stat" ? "STAT" : l[0].toUpperCase() + l.slice(1)}
              </button>
            ))}
          </span>
          <select className="select sm" aria-label="Due" disabled={busy} value="" onChange={(e) => e.target.value && save(p.level, e.target.value === "none" ? null : inHours(Number(e.target.value)))}>
            <option value="">Due…</option>
            <option value="1">In 1 hour</option>
            <option value="4">In 4 hours</option>
            <option value="24">In 24 hours</option>
            <option value="72">In 3 days</option>
            {p.due_at && <option value="none">No due time</option>}
          </select>
          <input
            type="datetime-local"
            className="input sm"
            aria-label="Due date and time"
            disabled={busy}
            value={p.due_at ? toLocalInput(p.due_at) : ""}
            onChange={(e) => {
              const d = e.target.value ? new Date(e.target.value) : null;
              if (d === null) save(p.level, null);
              else if (!Number.isNaN(d.getTime())) save(p.level, d.toISOString());
            }}
          />
        </span>
      )}
    </div>
  );
}

function StudyDetailPane({ study, canReview, needsAttending, onChange, onPatient }: { study: StudySummary; canReview: boolean; needsAttending: boolean; onChange: (s: StudySummary) => void; onPatient?: (mrn: string) => void }) {
  const [prefs] = usePrefs();
  const [anns, setAnns] = useState<Annotation[] | null>(null);
  const [filter, setFilter] = useState("");

  useEffect(() => {
    setAnns(null);
    if (study.status !== "ok") return;
    api.annotations(study.id).then((r) => setAnns(r.items)).catch(() => setAnns([]));
  }, [study.id, study.status]);

  const start = recordingStartClock(study);
  const shown = useMemo(() => {
    const f = filter.toLowerCase();
    const list = (anns ?? []).filter((a) => !f || `${a.category} ${a.text} ${a.author}`.toLowerCase().includes(f));
    return prefs.commentSort === "desc" ? [...list].reverse() : list;
  }, [anns, filter, prefs.commentSort]);

  return (
    <>
      <div className="detail-head">
        <div className="avatar">{initials(study.patient_name)}</div>
        <div style={{ flex: 1, minWidth: 0 }}>
          <h2>{maskName(study.patient_name, prefs.showPatientNames)}</h2>
          <div className="muted" style={{ marginTop: 4 }}>
            MRN <span className="mono">{study.patient_id || "—"}</span> · {study.location.name}
            {study.stage && ` · ${STAGE_LABEL[study.stage]}`}
            {onPatient && study.patient_id && (study.patient_studies ?? 1) > 1 && (
              <>
                {" · "}
                <button className="linkish" onClick={() => onPatient(study.patient_id)}>
                  All {study.patient_studies} EEGs for this patient
                </button>
              </>
            )}
            {isLive(study) && (
              <span className="badge live" style={{ marginLeft: 10 }}>
                Recording
              </span>
            )}
          </div>
        </div>
        <button className="btn" disabled={study.status !== "ok"} title="Printable study report" onClick={() => navigate(`/report/${study.id}`)}>
          <FileText size={16} /> Report
        </button>
        <button className="btn primary" disabled={study.status !== "ok"} onClick={() => navigate(`/review/${study.id}`)}>
          Open review <ArrowRight size={16} />
        </button>
      </div>

      {study.status === "ok" && <ReviewControl study={study} canReview={canReview} needsAttending={needsAttending} onChange={onChange} />}
      {study.status === "ok" && <AssignControl study={study} canReview={canReview} onChange={onChange} />}
      {study.status === "ok" && <PriorityControl study={study} canReview={canReview} onChange={onChange} />}

      {study.status === "error" && (
        <div className="error-banner">This study's files could not be read. An administrator can see the reason on the Admin page.</div>
      )}

      <div className="stats">
        <div className="stat card">
          <div className="k">Recorded</div>
          <div className="v">{study.test_date || "—"}</div>
        </div>
        <div className="stat card">
          <div className="k">Start</div>
          <div className="v tnum">{start !== null ? fmtHMS(start) : "—"}</div>
        </div>
        <div className="stat card">
          <div className="k">Duration</div>
          <div className="v tnum">{fmtDuration(study.duration_seconds)}</div>
        </div>
        <div className="stat card">
          <div className="k">Channels</div>
          <div className="v tnum">
            {study.channel_count} <span className="faint" style={{ fontSize: 12, fontWeight: 500 }}>@ {study.sampling_rate} Hz</span>
          </div>
        </div>
      </div>

      <div className="section-title">
        <span style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <MessageSquare size={15} /> Comments {anns && <span className="badge">{anns.length}</span>}
        </span>
        <span className="faint" style={{ textTransform: "none", letterSpacing: 0, fontWeight: 500, display: "flex", gap: 6, alignItems: "center" }}>
          <Clock size={13} /> updated {relTime(study.updated_at)}
        </span>
      </div>
      <div className="search">
        <Search size={16} />
        <input className="input" placeholder="Filter comments" value={filter} onChange={(e) => setFilter(e.target.value)} />
      </div>
      <div className="card comments" style={{ padding: 6 }}>
        {anns === null && study.status === "ok" && <div className="empty">Loading…</div>}
        {anns && shown.length === 0 && (
          <div className="empty">
            <Brain size={30} />
            No comments yet
          </div>
        )}
        {shown.map((a) => (
          <div key={a.id} className="comment" onClick={() => navigate(`/review/${study.id}?t=${Math.max(0, a.onset - 2)}`)}>
            <div className="bar" style={{ background: commentColor(a) }} />
            <div>
              <div className="t">
                <span className="mono">{start !== null ? fmtHMS((start + a.onset) % 86400) : fmtHMS(a.onset)}</span>
                <span>· {a.author}</span>
              </div>
              <div className="c">
                {a.category && <b>{a.category}</b>}
                {a.category && a.text ? " — " : ""}
                {a.text}
                {a.channels?.length ? <span className="faint mono"> [{a.channels.join(", ")}]</span> : null}
              </div>
            </div>
            <div />
          </div>
        ))}
      </div>
    </>
  );
}
