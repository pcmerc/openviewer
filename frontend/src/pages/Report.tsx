import { ArrowLeft, Download, Printer, ShieldAlert, ShieldCheck } from "lucide-react";
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { api, type AcnsVocab, type StudyReport } from "../api";
import { isEmptyStructured, patternTerm, seizureSummary } from "../components/StructuredFindings";
import { commentColor, maskName } from "../components/ui";
import { usePrefs } from "../prefs";
import { navigate } from "../router";
import { fmtDuration, fmtHMS, fmtTime, recordingStartClock } from "../time";

const REVIEW_LABEL = { new: "Not reviewed", in_review: "In review", reviewed: "Reviewed" } as const;
const STAGE_LABEL = { in_progress: "In progress", complete: "Complete" } as const;
const SECTION_LABELS = [
  ["history", "Clinical history"],
  ["technique", "Technique"],
  ["findings", "Findings"],
  ["impression", "Impression"],
  ["correlation", "Clinical correlation"],
] as const;
const catLabel = (a: { category: string; origin: string }) => a.category || (a.origin === "file" ? "From study file" : "Uncategorized");

/** A printable summary of one study: details, review state and every comment. */
export default function Report({ id }: { id: string }) {
  const [prefs] = usePrefs();
  const [r, setR] = useState<StudyReport | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [withComments, setWithComments] = useState(true);
  const [vocab, setVocab] = useState<AcnsVocab | null>(null);

  useEffect(() => {
    api.report(id).then(setR, (e: Error) => setErr(e.message));
    api.reportTemplates().then((t) => setVocab(t.acns), () => {});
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
          <label className="report-opt">
            <input type="checkbox" checked={withComments} onChange={(e) => setWithComments(e.target.checked)} /> Include the comment list
          </label>
          <span className="faint">Contains patient information. Handle printed copies accordingly.</span>
          {r.interpretation && (
            <a className="btn" href={api.interpretationPdfUrl(r.id)} download title="The interpretation report as a PDF">
              <Download size={16} /> PDF
            </a>
          )}
          <button className="btn primary" onClick={() => window.print()}>
            <Printer size={16} /> Print
          </button>
        </div>

        <header className="report-head">
          <div>
            <h1>{r.interpretation ? "EEG report" : "EEG study report"}</h1>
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

        {r.interpretation && <Interpretation rep={r.interpretation} vocab={vocab} study={r} />}

        {r.daily.length > 0 && (
          <section className="card report-section report-interp">
            <h2>Daily reports</h2>
            {r.daily.map((d) => (
              <div key={d.index} className="report-interp-sec">
                <h3>
                  Day {d.index + 1}
                  {d.date && ` · ${new Date(`${d.date}T12:00:00`).toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short", year: "numeric" })}`}
                  {` · ${fmtDuration(d.end - d.start)}`}
                </h3>
                <div className="report-interp-text">{d.text}</div>
                <div className={d.integrity === "mismatch" ? "report-daily-sign bad" : "report-daily-sign faint"}>
                  {d.status === "signed"
                    ? <>Signed by {d.signed_by}{d.signed_at && ` on ${new Date(d.signed_at).toLocaleString()}`}{d.integrity === "mismatch" && ". Warning: the text no longer matches what was signed."}</>
                    : <>Not signed{d.updated_by && `. Last changed by ${d.updated_by}`}{d.updated_at && ` on ${new Date(d.updated_at).toLocaleString()}`}.</>}
                </div>
              </div>
            ))}
          </section>
        )}

        {withComments && <section className="card report-section">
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
                    <td className="report-text">{a.text}{a.channels?.length ? <span className="report-chans"> [{a.channels.join(", ")}]</span> : null}</td>
                    <td className="mono">{a.duration > 0 ? `${a.duration.toFixed(1)} s` : ""}</td>
                    <td>{a.author}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>}

        <footer className="report-foot faint">
          OpenViewer · study {r.id.slice(0, 8)} · {generated.toISOString()}
        </footer>
      </div>
    </div>
  );
}

function Interpretation({ rep, vocab, study }: { rep: NonNullable<StudyReport["interpretation"]>; vocab: AcnsVocab | null; study: StudyReport }) {
  const draft = rep.status !== "signed";
  const waiting = rep.status === "submitted";
  const s = rep.structured ?? {};
  const L = (k: string, code: string | undefined) => vocab?.vocab[k]?.find((x) => x.code === code)?.label ?? code ?? "";
  const bg = s.background ?? {};
  const bgRows = (vocab?.background ?? []).filter((f) => f.field !== "asymmetry_side").map((f) => {
    let v = L(f.vocab, bg[f.field] as string | undefined);
    if (f.field === "symmetry" && v && bg.asymmetry_side && bg.symmetry !== "symmetric") v = `${v}, lower / slower on the ${bg.asymmetry_side}`;
    if (f.field === "pdr" && bg.pdr_hz) v = v ? `${v}, ${bg.pdr_hz} Hz` : `${bg.pdr_hz} Hz`;
    if (f.field === "sporadic" && bg.sporadic_location) v = v ? `${v}, ${bg.sporadic_location}` : bg.sporadic_location;
    return [f.label, v] as const;
  }).filter(([, v]) => v);
  return (
    <section className={`card report-section report-interp ${draft ? "draft" : ""}`}>
      <h2>
        Interpretation
        {draft && <span className="badge warn" style={{ marginLeft: 10 }}>{waiting ? "Awaiting co-signature · not signed" : "Draft · not signed"}</span>}
      </h2>
      {SECTION_LABELS.filter(([k]) => rep.sections[k].trim()).map(([k, label]) => (
        <div key={k} className={`report-interp-sec ${k}`}>
          <h3>{label}</h3>
          <div className="report-interp-text">{rep.sections[k]}</div>
        </div>
      ))}
      {vocab && !isEmptyStructured(s) && (
        <div className="report-interp-sec">
          <h3>Standardized findings (ACNS terminology)</h3>
          {bgRows.length > 0 && (
            <div className="report-grid">
              {bgRows.map(([k, v]) => (
                <div key={k} className="report-field"><div className="k">{k}</div><div className="v">{v}</div></div>
              ))}
            </div>
          )}
          {(s.patterns ?? []).length > 0 && (
            <table className="tbl report-tbl" style={{ marginTop: 10 }}>
              <thead><tr><th>Pattern</th><th>Location</th><th>Frequency</th><th>Prevalence</th><th>Duration</th><th>Evolution</th><th>Sharpness</th></tr></thead>
              <tbody>
                {s.patterns!.map((p, i) => (
                  <tr key={i}>
                    <td><b className="mono">{patternTerm(p)}</b> <span className="faint">{L("extent", p.extent)} {L("kind", p.kind).toLowerCase()}</span></td>
                    <td>{p.location}</td>
                    <td>{p.frequency_hz ? `${p.frequency_hz} Hz` : ""}</td>
                    <td>{L("prevalence", p.prevalence)}</td>
                    <td>{L("duration", p.duration)}</td>
                    <td>{L("evolution", p.evolution)}</td>
                    <td>{L("sharpness", p.sharpness)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      )}
      {(s.seizures ?? []).length > 0 && (
        <div className="report-interp-sec">
          <h3>Seizure log</h3>
          <div className="muted" style={{ marginBottom: 6 }}>{seizureSummary(s.seizures!)}</div>
          <table className="tbl report-tbl">
            <thead><tr><th>#</th><th>Start</th><th>Elapsed</th><th>End</th><th>Type</th><th>Onset</th><th>Clinical signs</th></tr></thead>
            <tbody>
              {s.seizures!.map((z, i) => (
                <tr key={i}>
                  <td>{i + 1}</td>
                  <td className="mono">{fmtTime(study, z.start, "clock")}</td>
                  <td className="mono">{fmtTime(study, z.start, "elapsed")}</td>
                  <td className="mono">{z.end !== null ? fmtTime(study, z.end, "clock") : ""}</td>
                  <td title={L("seizure", z.kind)}>{z.kind}</td>
                  <td>{z.location}</td>
                  <td className="report-text">{z.clinical}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {rep.status === "signed" ? (
        <div className={`report-sign ${rep.integrity === "mismatch" ? "bad" : ""}`}>
          {rep.integrity === "mismatch" ? <ShieldAlert size={15} /> : <ShieldCheck size={15} />}
          <div>
            {rep.author && (
              <div>Prepared by <b>{rep.author}</b> (trainee){rep.submitted_at && `, sent for co-signature on ${new Date(rep.submitted_at).toLocaleString()}`}</div>
            )}
            Electronically {rep.author ? "co-signed" : "signed"} by <b>{rep.signed_by}</b> on {rep.signed_at && new Date(rep.signed_at).toLocaleString()}
            {rep.attestation && <div className="report-attest">Attending statement: {rep.attestation}</div>}
            {rep.integrity === "mismatch" && <div>Warning: the text no longer matches what was signed.</div>}
            <div className="faint mono report-hash">SHA-256 {rep.hash}</div>
          </div>
        </div>
      ) : (
        <div className="faint">
          {waiting
            ? <>Prepared by {rep.author} (trainee){rep.submitted_at && ` and sent for co-signature on ${new Date(rep.submitted_at).toLocaleString()}`}. </>
            : <>Last changed by {rep.updated_by}{rep.updated_at && ` on ${new Date(rep.updated_at).toLocaleString()}`}. </>}
          This report has not been signed.
        </div>
      )}
      {rep.addenda.map((a) => (
        <div key={a.id} className="report-interp-sec addendum">
          <h3>Addendum · {a.author}{a.created_at && ` · ${new Date(a.created_at).toLocaleString()}`}</h3>
          <div className="report-interp-text">{a.text}</div>
        </div>
      ))}
    </section>
  );
}
