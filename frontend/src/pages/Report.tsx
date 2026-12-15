import { ArrowLeft, Printer } from "lucide-react";
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { api, type StudyReport } from "../api";
import { commentColor, maskName } from "../components/ui";
import { usePrefs } from "../prefs";
import { navigate } from "../router";
import { fmtDuration, fmtHMS, fmtTime, recordingStartClock } from "../time";

const REVIEW_LABEL = { new: "Not reviewed", in_review: "In review", reviewed: "Reviewed" } as const;
const STAGE_LABEL = { in_progress: "In progress", complete: "Complete" } as const;
const catLabel = (a: { category: string; origin: string }) => a.category || (a.origin === "file" ? "From study file" : "Uncategorized");

/** A printable summary of one study: details, review state and every comment. */
export default function Report({ id }: { id: string }) {
  const [prefs] = usePrefs();
  const [r, setR] = useState<StudyReport | null>(null);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    api.report(id).then(setR, (e: Error) => setErr(e.message));
  }, [id]);

  const start = r ? recordingStartClock(r) : null;
  const anns = useMemo(() => (r ? [...r.annotations].sort((a, b) => a.onset - b.onset) : []), [r]);
  const categories = useMemo(() => {
    const m = new Map<string, number>();
    for (const a of anns) m.set(catLabel(a), (m.get(catLabel(a)) ?? 0) + 1);
    return [...m.entries()].sort((a, b) => b[1] - a[1]);
  }, [anns]);

  if (err)
    return (
      <div className="page">
        <div className="page-inner">
          <div className="error-banner">{err}</div>
          <div>
            <button className="btn" onClick={() => navigate("/")}>
              <ArrowLeft size={16} /> Back to studies
            </button>
          </div>
        </div>
      </div>
    );
  if (!r) return <div className="page"><div className="page-inner"><div className="empty">Loading report…</div></div></div>;

  const generated = new Date(r.generated_at);
  const field = (k: string, v: ReactNode) => (
    <div className="report-field">
      <div className="k">{k}</div>
      <div className="v">{v || "—"}</div>
    </div>
  );

  return (
    <div className="page report-page">
      <div className="page-inner report">
        <div className="report-actions no-print">
          <button className="btn" onClick={() => (history.length > 1 ? history.back() : navigate("/"))}>
            <ArrowLeft size={16} /> Back
          </button>
          <div className="spacer" />
          <span className="faint">Contains patient information. Handle printed copies accordingly.</span>
          <button className="btn primary" onClick={() => window.print()}>
            <Printer size={16} /> Print
          </button>
        </div>

        <header className="report-head">
          <div>
            <h1>EEG study report</h1>
            <div className="muted">
              Generated {generated.toLocaleString()} by {r.generated_by}
            </div>
          </div>
          <div className="report-state">
            <span className={`badge ${r.review.state === "reviewed" ? "ok" : ""}`}>{REVIEW_LABEL[r.review.state]}</span>
            {r.review.by && (
              <div className="faint">
                {r.review.by}
                {r.review.at && ` · ${new Date(r.review.at).toLocaleString()}`}
              </div>
            )}
          </div>
        </header>

        <section className="card report-section">
          <h2>Patient</h2>
          <div className="report-grid">
            {field("Name", maskName(r.patient.name || r.patient_name, prefs.showPatientNames))}
            {field("MRN", <span className="mono">{r.patient.id || r.patient_id}</span>)}
            {field("Sex", r.patient.sex)}
            {field("Date of birth", r.patient.birth_date)}
          </div>
        </section>

        <section className="card report-section">
          <h2>Recording</h2>
          <div className="report-grid">
            {field("Recorded", r.test_date)}
            {field("Start", start !== null ? fmtHMS(start) : "")}
            {field("Duration", fmtDuration(r.duration_seconds))}
            {field("Channels", `${r.channels.length} @ ${r.sampling_rate} Hz`)}
            {field("Location", r.location.name)}
            {field("Stage", r.stage ? STAGE_LABEL[r.stage] : "")}
            {field("Format", r.format)}
            {field("Comments", String(anns.length))}
          </div>
          <div className="report-channels">
            <div className="k">Channels</div>
            <div className="mono">{r.channels.join(", ")}</div>
          </div>
        </section>

        <section className="card report-section">
          <h2>Comments</h2>
          {categories.length > 0 && (
            <div className="report-cats">
              {categories.map(([c, n]) => (
                <span key={c} className="report-cat">
                  {c} <b>{n}</b>
                </span>
              ))}
            </div>
          )}
          {anns.length === 0 ? (
            <div className="muted">No comments.</div>
          ) : (
            <table className="tbl report-tbl">
              <thead>
                <tr>
                  <th>Clock</th>
                  <th>Elapsed</th>
                  <th>Category</th>
                  <th>Comment</th>
                  <th>Length</th>
                  <th>Author</th>
                </tr>
              </thead>
              <tbody>
                {anns.map((a) => (
                  <tr key={a.id}>
                    <td className="mono">{start !== null ? fmtTime(r, a.onset, "clock") : "—"}</td>
                    <td className="mono">{fmtTime(r, a.onset, "elapsed")}</td>
                    <td>
                      <span className="report-dot" style={{ background: commentColor(a) }} />
                      {catLabel(a)}
                    </td>
                    <td className="report-text">{a.text}</td>
                    <td className="mono">{a.duration > 0 ? `${a.duration.toFixed(1)} s` : ""}</td>
                    <td>{a.author}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>

        <footer className="report-foot faint">
          OpenViewer · study {r.id.slice(0, 8)} · {generated.toISOString()}
        </footer>
      </div>
    </div>
  );
}
