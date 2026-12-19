import { ChevronDown, ChevronRight, Columns2, ExternalLink, History, ShieldAlert } from "lucide-react";
import { useEffect, useState } from "react";
import { api, type PriorReport, type PriorStudy } from "../api";
import { relTime } from "../time";

const gap = (days: number) =>
  days === 0 ? "earlier the same day" : days === 1 ? "1 day before" : days < 60 ? `${days} days before` : days < 730 ? `${Math.round(days / 30.4)} months before` : `${(days / 365.25).toFixed(1)} years before`;

/**
 * Earlier EEGs of the same patient (same record number, in locations this
 * person can open): the signed report of one of them, what changed in the
 * standardized findings since, and a way to put the two recordings side by side.
 */
export default function PriorStudies({
  studyId,
  tick,
  sideBySide,
  onSideBySide,
}: {
  studyId: string;
  tick: number; // changes when this study's report is saved, so the comparison is refreshed
  sideBySide: string | null; // the earlier study shown beside the EEG, if any
  onSideBySide?: (priorId: string | null) => void;
}) {
  const [items, setItems] = useState<PriorStudy[] | null>(null);
  const [open, setOpen] = useState(false);
  const [sel, setSel] = useState("");
  const [data, setData] = useState<PriorReport | null>(null);
  const [showFindings, setShowFindings] = useState(false);
  const [err, setErr] = useState("");

  useEffect(() => {
    let alive = true;
    setItems(null);
    setData(null);
    api.priors(studyId).then(
      (r) => {
        if (!alive) return;
        setItems(r.items);
        // Start on the most recent one that has a signed report, else the most recent.
        setSel((r.items.find((i) => i.signed_by) ?? r.items[0])?.id ?? "");
      },
      () => alive && setItems([]),
    );
    return () => {
      alive = false;
    };
  }, [studyId]);

  useEffect(() => {
    if (!open || !sel) return;
    let alive = true;
    setErr("");
    api.priorReport(studyId, sel).then(
      (r) => alive && setData(r),
      (e) => alive && setErr((e as Error).message),
    );
    return () => {
      alive = false;
    };
  }, [studyId, sel, open, tick]);

  if (!items || items.length === 0) return null;
  const cur = items.find((i) => i.id === sel) ?? items[0];
  const shown = data && data.study.id === cur.id ? data : null;

  return (
    <section className="priors">
      <button className="priors-head" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        {open ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
        <History size={14} />
        <b>Earlier EEGs</b>
        <span className="badge">{items.length}</span>
        {!open && <span className="faint priors-last">last {gap(items[0].days_before)}{items[0].signed_by ? " · signed" : ""}</span>}
      </button>
      {open && (
        <div className="priors-body">
          <select className="select" aria-label="Earlier EEG" value={cur.id} onChange={(e) => { setSel(e.target.value); setShowFindings(false); }}>
            {items.map((i) => (
              <option key={i.id} value={i.id}>
                {i.test_date || "No date"} · {gap(i.days_before)} · {i.location.name} · {i.signed_by ? "signed report" : i.report ? "report not signed" : "no report"}
              </option>
            ))}
          </select>
          {cur.name_differs && (
            <div className="warn-banner priors-warn">
              <ShieldAlert size={14} /> Same record number, but the name on that recording is written differently ({cur.patient_name || "no name"}). Check that it is the same patient.
            </div>
          )}
          <div className="priors-actions">
            {onSideBySide && (
              <button className={`btn sm ${sideBySide === cur.id ? "active" : ""}`} onClick={() => onSideBySide(sideBySide === cur.id ? null : cur.id)}
                title="Show that recording beside this one, with the same montage, filters and scale">
                <Columns2 size={14} /> {sideBySide === cur.id ? "Close side by side" : "Side by side"}
              </button>
            )}
            <a className="btn sm" href={`/review/${cur.id}`} target="_blank" rel="noopener" title="Open that recording in a new tab">
              <ExternalLink size={14} /> Open
            </a>
          </div>
          {err && <div className="error-banner">{err}</div>}
          {!shown && !err && <div className="faint">Loading…</div>}
          {shown && !shown.report && (
            <p className="faint">{cur.report ? "The report on that recording has not been signed, so it is not shown here." : "That recording has no report."}</p>
          )}
          {shown?.report && (
            <>
              <div className="rp-label"><span>Impression then</span><span className="faint priors-sig">{shown.report.signed_by}{shown.report.signed_at ? ` · ${relTime(shown.report.signed_at)}` : ""}</span></div>
              <div className="rp-text priors-quote">{shown.report.sections.impression || "No impression written."}</div>
              <button className="btn ghost sm priors-more" aria-expanded={showFindings} onClick={() => setShowFindings((x) => !x)}>
                {showFindings ? <ChevronDown size={14} /> : <ChevronRight size={14} />} Findings then
                {shown.report.addenda.length > 0 && <span className="badge">{shown.report.addenda.length} addend{shown.report.addenda.length === 1 ? "um" : "a"}</span>}
              </button>
              {showFindings && (
                <div className="rp-text priors-quote">
                  {[shown.report.sections.findings, shown.report.findings_text, ...shown.report.addenda.map((a) => `Addendum (${a.author}): ${a.text}`)].filter(Boolean).join("\n\n") || "No findings written."}
                </div>
              )}
              <div className="rp-label"><span>What changed since</span></div>
              {!shown.comparable ? (
                <p className="faint">Pick standardized findings in this report, and it will be compared with the ones in that report{cur.has_findings ? "" : " (that report has none)"}.</p>
              ) : shown.changes.length === 0 ? (
                <p className="faint">No change in the standardized findings.</p>
              ) : (
                <table className="priors-changes">
                  <thead><tr><th>Finding</th><th>Then</th><th>Now</th></tr></thead>
                  <tbody>
                    {shown.changes.map((c) => (
                      <tr key={c.what}><th scope="row">{c.what}</th><td>{c.before}</td><td>{c.after}</td></tr>
                    ))}
                  </tbody>
                </table>
              )}
            </>
          )}
        </div>
      )}
    </section>
  );
}
