import { ArrowRight, Brain, CheckCircle2, Clock, FileCheck2, FilePenLine, FileText, FolderOpen, Inbox, MessageSquare, RefreshCw, Search, UserRound } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { api, type Annotation, type Me, type ReviewState, type StudyCounts, type StudyFilters, type StudySummary } from "../api";
import { commentColor, initials, maskName, useToast } from "../components/ui";
import { usePrefs } from "../prefs";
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
];

export function ReviewBadge({ s }: { s: StudySummary }) {
  if (s.report === "signed")
    return (
      <span className="badge ok" title="Report signed">
        <FileCheck2 size={11} /> Signed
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

export default function Studies() {
  const [prefs, setPrefs] = usePrefs();
  const [q, setQ] = useState("");
  const [debounced, setDebounced] = useState("");
  const [loc, setLoc] = useState("");
  const [stage, setStage] = useState<StudyFilters["stage"]>("");
  const [review, setReview] = useState<StudyFilters["review"]>("");
  const [assigned, setAssigned] = useState<StudyFilters["assigned"]>("");
  const [reportF, setReportF] = useState<NonNullable<StudyFilters["report"]>>("");
  const sort = prefs.studySort;
  const [me, setMe] = useState<Me | null>(null);
  const canReview = !!me && (me.roles.includes("user") || me.roles.includes("admin"));
  const [reloadKey, setReloadKey] = useState(0);
  const [data, setData] = useState<{ items: StudySummary[]; locations: { id: string; name: string }[]; counts: Partial<StudyCounts> } | null>(null);
  const [err, setErr] = useState("");
  const [sel, setSel] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  useEffect(() => {
    const t = setTimeout(() => setDebounced(q), 250);
    return () => clearTimeout(t);
  }, [q]);

  useEffect(() => {
    api.me().then(setMe).catch(() => {});
  }, []);

  useEffect(() => {
    let alive = true;
    const load = (background: boolean) => {
      setRefreshing(true);
      api
        .studies({ q: debounced, location: loc, stage, review, sort, assigned, report: reportF }, background)
        .then((d) => {
          if (!alive) return;
          setData(d);
          setErr("");
          setSel((cur) => (cur && d.items.some((i) => i.id === cur) ? cur : d.items[0]?.id ?? null));
        })
        .catch((e) => alive && setErr(e.message))
        .finally(() => alive && setRefreshing(false));
    };
    load(false);
    const iv = setInterval(() => load(true), 15_000); // pick up new and growing studies
    return () => {
      alive = false;
      clearInterval(iv);
    };
  }, [debounced, loc, stage, review, sort, assigned, reportF, reloadKey]);

  const selected = data?.items.find((i) => i.id === sel) ?? null;
  const counts = data?.counts ?? {};
  const filtered = !!(debounced || stage || review || assigned || reportF);
  // Show the change at once, then reload so counts and the review filter catch up.
  const replace = (s: StudySummary) => {
    setData((d) => d && { ...d, items: d.items.map((x) => (x.id === s.id ? s : x)) });
    setReloadKey((k) => k + 1);
  };

  return (
    <div className="studies">
      <section className="list-pane">
        <div className="pane-head">
          <h2>
            Studies
            {data && <span className="badge">{data.items.length}</span>}
            <span className="spacer" />
            {refreshing && <RefreshCw size={14} className="spin faint" />}
          </h2>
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
              className={`study-row ${s.id === sel ? "sel" : ""}`}
              onClick={() => setSel(s.id)}
              onDoubleClick={() => navigate(`/review/${s.id}`)}
              tabIndex={0}
              onKeyDown={(e) => e.key === "Enter" && navigate(`/review/${s.id}`)}
            >
              <div className="avatar">{initials(s.patient_name)}</div>
              <div style={{ minWidth: 0 }}>
                <div className="title">{maskName(s.patient_name, prefs.showPatientNames)}</div>
                <div className="sub">
                  <span className="mono">MRN {s.patient_id || "—"}</span>
                  <span>{s.test_date}</span>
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
                <ReviewBadge s={s} />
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
        </div>
      </section>
      <section className="detail-pane">
        {selected ? <StudyDetailPane study={selected} canReview={canReview} onChange={replace} /> : (
          <div className="empty">{assigned === "me" && data?.items.length === 0 ? "Nothing is assigned to you." : "Select a study"}</div>
        )}
      </section>
    </div>
  );
}

/** Shared review state with the actions that move it on. */
export function ReviewControl({ study, canReview, onChange }: { study: StudySummary; canReview: boolean; onChange: (s: StudySummary) => void }) {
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
          {r.state !== "reviewed" && <button className="btn sm primary" disabled={busy} onClick={() => set("reviewed")}>Mark reviewed</button>}
          {r.state !== "new" && <button className="btn sm ghost" disabled={busy} onClick={() => set("new")}>Reopen</button>}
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

function StudyDetailPane({ study, canReview, onChange }: { study: StudySummary; canReview: boolean; onChange: (s: StudySummary) => void }) {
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

      {study.status === "ok" && <ReviewControl study={study} canReview={canReview} onChange={onChange} />}
      {study.status === "ok" && <AssignControl study={study} canReview={canReview} onChange={onChange} />}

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
              </div>
            </div>
            <div />
          </div>
        ))}
      </div>
    </>
  );
}
