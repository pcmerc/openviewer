import { Download, FileText, ListPlus, Printer, ShieldAlert, ShieldCheck, Trash2 } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  api, ApiError, type Annotation, type InterpretationState, type ReportSections, type ReportTemplates, type StructuredFindings,
  type StudyDetail,
} from "../api";
import { navigate } from "../router";
import { fmtTime, relTime } from "../time";
import Documents from "./Documents";
import StructuredFindingsEditor, { structuredText } from "./StructuredFindings";
import { useToast } from "./ui";

type Key = keyof ReportSections;
const EMPTY: ReportSections = { history: "", technique: "", findings: "", impression: "", correlation: "" };
const FALLBACK_SECTIONS: { key: Key; label: string }[] = [
  { key: "history", label: "Clinical history" },
  { key: "technique", label: "Technique" },
  { key: "findings", label: "Findings" },
  { key: "impression", label: "Impression" },
  { key: "correlation", label: "Clinical correlation" },
];
const SAVE_DELAY_MS = 1200;
const POLL_MS = 15000;

const same = (a: ReportSections, b: ReportSections) => FALLBACK_SECTIONS.every(({ key }) => a[key] === b[key]);
const sameStruct = (a: StructuredFindings, b: StructuredFindings) => JSON.stringify(a) === JSON.stringify(b);

/** The interpretation report, written beside the EEG: shared draft, sign-off, addenda. */
export default function ReportPanel({
  study,
  annotations,
  timeFormat,
  onSigned,
  onStatus,
}: {
  study: StudyDetail;
  annotations: Annotation[];
  timeFormat: "clock" | "elapsed";
  onSigned: () => void;
  onStatus: (s: "draft" | "signed" | null) => void;
}) {
  const toast = useToast();
  const [state, setState] = useState<InterpretationState | null>(null);
  const [templates, setTemplates] = useState<ReportTemplates | null>(null);
  const [text, setText] = useState<ReportSections>(EMPTY);
  const [structured, setStructured] = useState<StructuredFindings>({});
  const savedStructRef = useRef<StructuredFindings>({});
  const [saving, setSaving] = useState(false);
  const [conflict, setConflict] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [tpl, setTpl] = useState("");
  const [picking, setPicking] = useState(false);
  const [addendum, setAddendum] = useState("");
  const savedRef = useRef<ReportSections>(EMPTY); // what the server holds for the current revision
  const caretRef = useRef<number | null>(null); // where the reader last left the cursor in Findings

  const report = state?.report ?? null;
  const draft = report?.status === "draft";
  const editable = !!state?.can_edit && draft && !conflict;
  const dirty = draft && (!same(text, savedRef.current) || !sameStruct(structured, savedStructRef.current));
  const sections = templates?.sections ?? FALLBACK_SECTIONS;

  const statusRef = useRef(onStatus);
  statusRef.current = onStatus;
  const adopt = useCallback((s: InterpretationState) => {
    setState(s);
    statusRef.current(s.report?.status ?? null);
    const secs = s.report?.sections ?? EMPTY;
    savedRef.current = secs;
    setText(secs);
    const st = s.report?.structured ?? {};
    savedStructRef.current = st;
    setStructured(st);
  }, []);

  useEffect(() => {
    api.interpretation(study.id).then(adopt, (e: Error) => setErr(e.message));
    api.reportTemplates().then((t) => {
      setTemplates(t);
      setTpl((cur) => cur || t.items[0]?.name || "");
    }, () => {});
  }, [study.id, adopt]);

  // Pick up a colleague's changes while this reader is not typing.
  useEffect(() => {
    const iv = setInterval(() => {
      if (dirty || saving || conflict) return;
      api.interpretation(study.id, true).then((s) => {
        const a = s.report, b = state?.report;
        if ((a?.rev ?? 0) !== (b?.rev ?? 0) || (a?.addenda.length ?? 0) !== (b?.addenda.length ?? 0) || !a !== !b) adopt(s);
      }, () => {});
    }, POLL_MS);
    return () => clearInterval(iv);
  }, [study.id, dirty, saving, conflict, state, adopt]);

  // Autosave the draft shortly after typing stops.
  useEffect(() => {
    if (!editable || !dirty || saving || !report) return;
    const timer = setTimeout(async () => {
      const sent = text;
      const sentStruct = structured;
      setSaving(true);
      try {
        const s = await api.saveInterpretation(study.id, { sections: sent, structured: sentStruct, base_rev: report.rev });
        savedRef.current = sent;
        savedStructRef.current = sentStruct;
        setState(s); // keep the local text: the reader may have typed on while this was saving
      } catch (e) {
        if (e instanceof ApiError && e.status === 409) setConflict(e.message);
        else setErr((e as Error).message);
      } finally {
        setSaving(false);
      }
    }, SAVE_DELAY_MS);
    return () => clearTimeout(timer);
  }, [text, structured, editable, dirty, saving, report, study.id]);

  // Closing the panel or leaving the review screen: save what is still pending.
  const pendingRef = useRef<{ text: ReportSections; structured: StructuredFindings; rev: number } | null>(null);
  pendingRef.current = editable && dirty && !saving && report ? { text, structured, rev: report.rev } : null;
  useEffect(() => () => {
    const p = pendingRef.current;
    if (p) api.saveInterpretation(study.id, { sections: p.text, structured: p.structured, base_rev: p.rev }).catch(() => {});
  }, [study.id]);

  // Don't lose typing when leaving the page.
  useEffect(() => {
    if (!dirty) return;
    const h = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", h);
    return () => window.removeEventListener("beforeunload", h);
  }, [dirty]);

  const run = async (fn: () => Promise<InterpretationState>, ok?: string) => {
    try {
      adopt(await fn());
      setConflict(null);
      setErr(null);
      if (ok) toast(ok, "info");
      return true;
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) setConflict(e.message);
      else toast((e as Error).message, "warn");
      return false;
    }
  };

  const start = () => {
    const t = templates?.items.find((x) => x.name === tpl);
    run(() => api.saveInterpretation(study.id, { sections: t?.sections ?? EMPTY, template: t?.name ?? "", base_rev: null }));
  };
  const reload = () => {
    setConflict(null);
    api.interpretation(study.id).then(adopt, (e: Error) => setErr(e.message));
  };
  const discard = () => {
    if (!report || !confirm("Discard this draft report? Its text is removed for everyone.")) return;
    run(() => api.discardInterpretation(study.id, report.rev), "Draft discarded");
  };
  const sign = async () => {
    if (!report) return;
    if (!confirm("Sign this report? Signing locks it and marks the study reviewed. Later changes can only be added as addenda.")) return;
    if (await run(() => api.signInterpretation(study.id, report.rev), "Report signed")) onSigned();
  };
  const addAddendum = async () => {
    if (await run(() => api.addAddendum(study.id, addendum), "Addendum added")) setAddendum("");
  };

  const set = (k: Key, v: string) => setText((cur) => ({ ...cur, [k]: v }));

  const insertComments = (picked: Annotation[]) => {
    const lines = picked.map((a) => {
      const what = [a.category, a.text].filter(Boolean).join(": ") || "Comment";
      const len = a.duration > 0 ? ` (${a.duration.toFixed(0)} s)` : "";
      return `${fmtTime(study, a.onset, timeFormat)}  ${what}${len}`;
    });
    const cur = text.findings;
    const at = Math.min(caretRef.current ?? cur.length, cur.length);
    const before = cur.slice(0, at), after = cur.slice(at);
    const block = (before && !before.endsWith("\n") ? "\n" : "") + lines.join("\n") + (after && !after.startsWith("\n") ? "\n" : "");
    set("findings", before + block + after);
    caretRef.current = (before + block).length;
    setPicking(false);
  };

  const status = conflict
    ? null
    : saving
      ? "Saving…"
      : dirty
        ? "Unsaved changes"
        : report?.updated_at
          ? `Saved ${relTime(report.updated_at)} by ${report.updated_by}`
          : "";

  return (
    <aside className="side wide report-panel">
      <div className="side-head">
        <h3>
          Report
          {report && <span className={`badge ${report.status === "signed" ? "ok" : ""}`} style={{ marginLeft: 8 }}>{report.status === "signed" ? "Signed" : "Draft"}</span>}
        </h3>
        <span style={{ display: "flex", gap: 6 }}>
          {report && (
            <a className={`btn sm ${dirty || saving ? "disabled" : ""}`} href={api.interpretationPdfUrl(study.id)} download
              aria-disabled={dirty || saving} onClick={(e) => (dirty || saving) && e.preventDefault()}
              title={dirty || saving ? "Wait for the draft to save" : report.status === "signed" ? "Download the signed report as a PDF" : "Download the draft as a PDF (marked as not signed)"}>
              <Download size={14} /> PDF
            </a>
          )}
          <button className="btn sm" onClick={() => navigate(`/report/${study.id}`)} title="Printable study report with this interpretation">
            <Printer size={14} /> Print
          </button>
        </span>
      </div>

      <div className="side-body rp-body">
        <Documents studyId={study.id} />
        {err && <div className="error-banner">{err}</div>}
        {conflict && (
          <div className="rp-conflict">
            <span>{conflict}</span>
            <span className="faint">Your text is still below if you want to copy it.</span>
            <button className="btn sm" onClick={reload}>Load the latest version</button>
          </div>
        )}

        {state && !report && (
          state.can_edit ? (
            <div className="rp-start">
              <FileText size={28} className="faint" />
              <p className="muted">No report yet. Start one from a template; everyone who reviews this study can work on the draft.</p>
              <select className="select" value={tpl} onChange={(e) => setTpl(e.target.value)} aria-label="Template">
                {templates?.items.map((t) => <option key={t.name} value={t.name}>{t.name}</option>)}
                <option value="">Blank report</option>
              </select>
              <button className="btn primary" onClick={start}>Start report</button>
            </div>
          ) : (
            <div className="empty">No report yet.</div>
          )
        )}

        {report && sections.map(({ key, label }) => (
          <div key={key} style={{ display: "contents" }}>
          {key === "impression" && templates?.acns && (
            <StructuredFindingsEditor
              value={conflict || editable ? structured : report.structured}
              onChange={setStructured}
              vocab={templates.acns}
              study={study}
              annotations={annotations}
              timeFormat={timeFormat}
              editable={editable}
              onWriteText={() => {
                const block = structuredText(structured, templates.acns, study, timeFormat);
                set("findings", text.findings.trim() ? `${text.findings.replace(/\s+$/, "")}\n\n${block}` : block);
                toast("Added to Findings", "info");
              }}
            />
          )}
          <div className="rp-section">
            <div className="rp-label">
              <label htmlFor={`rp-${key}`}>{label}{key === "impression" && draft && <span className="faint"> · needed to sign</span>}</label>
              {key === "findings" && editable && annotations.length > 0 && (
                <button className="btn ghost sm" onClick={() => setPicking((p) => !p)} title="Insert comments from the recording">
                  <ListPlus size={14} /> Insert comments
                </button>
              )}
            </div>
            {key === "findings" && picking && <CommentPicker study={study} annotations={annotations} timeFormat={timeFormat} onInsert={insertComments} onClose={() => setPicking(false)} />}
            {editable ? (
              <AutoText
                id={`rp-${key}`}
                value={text[key]}
                onChange={(v) => set(key, v)}
                onCaret={key === "findings" ? (n) => (caretRef.current = n) : undefined}
              />
            ) : (
              <div className="rp-text">{(conflict ? text[key] : report.sections[key]) || <span className="faint">—</span>}</div>
            )}
          </div>
          </div>
        ))}

        {report?.status === "signed" && (
          <>
            <div className={`rp-signed ${report.integrity === "mismatch" ? "bad" : ""}`}>
              {report.integrity === "mismatch" ? <ShieldAlert size={16} /> : <ShieldCheck size={16} />}
              <div>
                <div>Signed by <b>{report.signed_by}</b> · {report.signed_at && new Date(report.signed_at).toLocaleString()}</div>
                {report.integrity === "mismatch" && <div>The text no longer matches what was signed. Tell an administrator.</div>}
              </div>
            </div>
            {report.addenda.map((a) => (
              <div key={a.id} className="rp-addendum">
                <div className="rp-label">Addendum · {a.author} · {a.created_at && new Date(a.created_at).toLocaleString()}</div>
                <div className="rp-text">{a.text}</div>
              </div>
            ))}
            {state?.can_edit && (
              <div className="rp-section">
                <label className="rp-label" htmlFor="rp-addendum">Add an addendum</label>
                <AutoText id="rp-addendum" value={addendum} onChange={setAddendum} />
                <div><button className="btn sm" disabled={!addendum.trim()} onClick={addAddendum}>Add addendum</button></div>
              </div>
            )}
          </>
        )}
      </div>

      {report && draft && state?.can_edit && (
        <div className="rp-foot">
          <span className="faint rp-status" aria-live="polite">{status}</span>
          <button className="btn ghost icon sm" title="Discard draft" aria-label="Discard draft" disabled={!!conflict} onClick={discard}><Trash2 size={14} /></button>
          <button
            className="btn primary sm"
            disabled={!!conflict || dirty || saving || !report.sections.impression.trim()}
            title={!report.sections.impression.trim() ? "Write an impression first" : "Sign and lock the report"}
            onClick={sign}
          >
            Sign report
          </button>
        </div>
      )}
    </aside>
  );
}

/** A textarea that grows with its text. */
function AutoText({ id, value, onChange, onCaret }: {
  id: string; value: string; onChange: (v: string) => void; onCaret?: (pos: number) => void;
}) {
  const ref = useRef<HTMLTextAreaElement | null>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(480, el.scrollHeight + 2)}px`;
  }, [value]);
  return (
    <textarea
      id={id}
      ref={ref}
      onBlur={onCaret ? (e) => onCaret(e.target.selectionEnd) : undefined}
      className="input rp-input"
      rows={2}
      maxLength={8000}
      value={value}
      onChange={(e) => onChange(e.target.value)}
    />
  );
}

function CommentPicker({ study, annotations, timeFormat, onInsert, onClose }: {
  study: StudyDetail; annotations: Annotation[]; timeFormat: "clock" | "elapsed";
  onInsert: (a: Annotation[]) => void; onClose: () => void;
}) {
  const sorted = useMemo(() => [...annotations].sort((a, b) => a.onset - b.onset), [annotations]);
  // Comments with a category are the marked events; plain notes start unticked.
  const [on, setOn] = useState<Set<string>>(() => new Set(sorted.filter((a) => a.category).map((a) => a.id)));
  const toggle = (id: string) => setOn((s) => {
    const n = new Set(s);
    if (n.has(id)) n.delete(id);
    else n.add(id);
    return n;
  });
  return (
    <div className="rp-picker">
      <div className="rp-picker-list">
        {sorted.map((a) => (
          <label key={a.id} className="rp-pick">
            <input type="checkbox" checked={on.has(a.id)} onChange={() => toggle(a.id)} />
            <span className="mono">{fmtTime(study, a.onset, timeFormat)}</span>
            <span className="rp-pick-text">{[a.category, a.text].filter(Boolean).join(": ") || "Comment"}</span>
          </label>
        ))}
      </div>
      <div className="rp-picker-foot">
        <button className="btn ghost sm" onClick={() => setOn(on.size ? new Set() : new Set(sorted.map((a) => a.id)))}>{on.size ? "None" : "All"}</button>
        <div className="spacer" />
        <button className="btn ghost sm" onClick={onClose}>Cancel</button>
        <button className="btn primary sm" disabled={!on.size} onClick={() => onInsert(sorted.filter((a) => on.has(a.id)))}>Insert {on.size || ""}</button>
      </div>
    </div>
  );
}
