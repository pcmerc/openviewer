import { ArrowRight, Brain, Clock, FolderOpen, MessageSquare, RefreshCw, Search } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { api, type Annotation, type StudySummary } from "../api";
import { commentColor, initials, maskName } from "../components/ui";
import { usePrefs } from "../prefs";
import { navigate } from "../router";
import { fmtDuration, fmtHMS, recordingStartClock, relTime } from "../time";

// "Live" means the data file grew recently, i.e. the study is still recording.
const isLive = (s: StudySummary) => !!s.last_growth_at && Date.now() - new Date(s.last_growth_at).getTime() < 120_000;

export default function Studies() {
  const [prefs] = usePrefs();
  const [q, setQ] = useState("");
  const [debounced, setDebounced] = useState("");
  const [loc, setLoc] = useState("");
  const [data, setData] = useState<{ items: StudySummary[]; locations: { id: string; name: string }[] } | null>(null);
  const [err, setErr] = useState("");
  const [sel, setSel] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  useEffect(() => {
    const t = setTimeout(() => setDebounced(q), 250);
    return () => clearTimeout(t);
  }, [q]);

  useEffect(() => {
    let alive = true;
    const load = (background: boolean) => {
      setRefreshing(true);
      api
        .studies(debounced, loc, background)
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
  }, [debounced, loc]);

  const selected = data?.items.find((i) => i.id === sel) ?? null;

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
        </div>
        <div className="list">
          {err && <div className="error-banner">{err}</div>}
          {data && data.items.length === 0 && (
            <div className="empty">
              <FolderOpen size={36} />
              <div>
                {data.locations.length === 0
                  ? "You don't have access to any study locations yet."
                  : debounced
                    ? "No studies match your search."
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
                <span>{s.location.name}</span>
              </div>
            </div>
          ))}
        </div>
      </section>
      <section className="detail-pane">{selected ? <StudyDetailPane study={selected} /> : <div className="empty">Select a study</div>}</section>
    </div>
  );
}

function StudyDetailPane({ study }: { study: StudySummary }) {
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
            {isLive(study) && (
              <span className="badge live" style={{ marginLeft: 10 }}>
                Recording
              </span>
            )}
          </div>
        </div>
        <button className="btn primary" disabled={study.status !== "ok"} onClick={() => navigate(`/review/${study.id}`)}>
          Open review <ArrowRight size={16} />
        </button>
      </div>

      {study.status === "error" && (
        <div className="error-banner">This study's files could not be read. An administrator can check the System page for details.</div>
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
