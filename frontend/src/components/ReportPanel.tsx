import { Activity, CalendarDays, Download, FileText, Hourglass, ListPlus, Printer, Quote, Send, ShieldAlert, ShieldCheck, Trash2, Undo2 } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  api, ApiError, type Annotation, type DailyReports as Daily, type InterpretationState, type ReportPhrase, type ReportPhrases, type ReportSections,
  type ReportState, type ReportTemplates, type StructuredFindings, type StudyDetail,
} from "../api";
import { channelList } from "../channels";
import { navigate } from "../router";
import { fmtTime, relTime } from "../time";
import DailyReports, { dailySummaries } from "./DailyReports";
import Documents from "./Documents";
import { expandCode, insertPhrase, nextField, PhraseMenu, PhrasesDialog, phrasesFor, type Edit } from "./Phrases";
import PriorStudies from "./PriorStudies";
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

const STATUS_LABEL: Record<ReportState, string> = { draft: "Draft", submitted: "Awaiting co-signature", signed: "Signed" };

/** The interpretation report, written beside the EEG: shared draft, co-signature, sign-off, addenda. */
export default function ReportPanel({
  study,
  annotations,
  timeFormat,
  onSigned,
  onStatus,
  onSaved,
  priorBeside = null,
  onPriorBeside,
  onSeek,
}: {
  study: StudyDetail;
  annotations: Annotation[];
  timeFormat: "clock" | "elapsed";
  onSigned: () => void;
  onStatus: (s: ReportState | null) => void;
  onSaved?: () => void; // the report was saved (its seizure log may have changed)
  priorBeside?: string | null; // the earlier study shown beside the EEG
  onPriorBeside?: (priorId: string | null) => void;
  onSeek?: (t: number) => void; // show the recording from this time
}) {
  const [savedTick, setSavedTick] = useState(0);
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
  // Co-signature steps that need a word first: who to ask, the attending's statement, the note sent back.
  const [step, setStep] = useState<null | "submit" | "cosign" | "return">(null);
  const [attendings, setAttendings] = useState<{ id: string; name: string }[] | null>(null);
  const [reviewer, setReviewer] = useState("");
  const [attestation, setAttestation] = useState("");
  const [note, setNote] = useState("");
  const savedRef = useRef<ReportSections>(EMPTY); // what the server holds for the current revision
  const caretRef = useRef<number | null>(null); // where the reader last left the cursor in Findings
  const [phrases, setPhrases] = useState<ReportPhrases | null>(null);
  const [phraseMenu, setPhraseMenu] = useState<Key | null>(null); // the section whose phrase list is open
  const [managing, setManaging] = useState(false);
  const [daily, setDaily] = useState<Daily | null>(null); // a note per day, for recordings longer than a day
  const caretsRef = useRef<Partial<Record<Key, number>>>({}); // the cursor in each section when it was last left
  const selectRef = useRef<{ key: Key; start: number; end: number } | null>(null); // selection to restore after an insert

  const report = state?.report ?? null;
  const draft = report?.status === "draft";
  const waiting = report?.status === "submitted";
  const can = state?.can;
  const editable = !!report && !!can?.write && !conflict; // a trainee's submitted report is read-only for them
  const dirty = !!report && !!can?.write && (!same(text, savedRef.current) || !sameStruct(structured, savedStructRef.current));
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
    api.reportPhrases().then(setPhrases, () => {});
    setDaily(null);
    api.daily(study.id).then(setDaily, () => {});
  }, [study.id, adopt]);

  // After a phrase goes in, put the cursor on its first blank (or behind it).
  useEffect(() => {
    const s = selectRef.current;
    if (!s) return;
    selectRef.current = null;
    const el = document.getElementById(`rp-${s.key}`) as HTMLTextAreaElement | null;
    el?.focus();
    el?.setSelectionRange(s.start, s.end);
  }, [text]);

  // Pick up a colleague's changes while this reader is not typing.
  useEffect(() => {
    const iv = setInterval(() => {
      if (daily && daily.days.length > 1) api.daily(study.id, true).then(setDaily, () => {});
      if (dirty || saving || conflict) return;
      api.interpretation(study.id, true).then((s) => {
        const a = s.report, b = state?.report;
        if ((a?.rev ?? 0) !== (b?.rev ?? 0) || (a?.addenda.length ?? 0) !== (b?.addenda.length ?? 0) || !a !== !b) {
          adopt(s);
          setStep(null);
        }
      }, () => {});
    }, POLL_MS);
    return () => clearInterval(iv);
  }, [study.id, dirty, saving, conflict, state, adopt, daily]);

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
        onSaved?.();
        setSavedTick((n) => n + 1);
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
    if (await run(() => api.signInterpretation(study.id, report.rev), "Report signed")) {
      onSigned();
      api.daily(study.id, true).then(setDaily, () => {});
    }
  };
  const openSubmit = () => {
    setStep("submit");
    api.readers(study.id).then((r) => {
      const list = r.items.filter((x) => !x.trainee && !x.me);
      setAttendings(list);
      // The assigned reader is the likely attending.
      setReviewer((cur) => cur || (list.find((x) => x.id === study.assigned?.id)?.id ?? ""));
    }, () => setAttendings([]));
  };
  const submit = async () => {
    if (!report) return;
    if (await run(() => api.submitInterpretation(study.id, report.rev, reviewer || null), "Sent for co-signature")) setStep(null);
  };
  const recall = () => {
    if (!report) return;
    run(() => api.recallInterpretation(study.id, report.rev), "Report recalled. It is a draft again.");
  };
  const cosign = async () => {
    if (!report) return;
    if (await run(() => api.signInterpretation(study.id, report.rev, attestation), "Report co-signed")) {
      setStep(null);
      onSigned();
      api.daily(study.id, true).then(setDaily, () => {});
    }
  };
  const sendBack = async () => {
    if (!report) return;
    if (await run(() => api.returnInterpretation(study.id, report.rev, note), `Returned to ${report.author ?? "the trainee"}`)) {
      setStep(null);
      setNote("");
    }
  };
  const busy = !!conflict || dirty || saving;
  const noImpression = !report?.sections.impression.trim();
  const addAddendum = async () => {
    if (await run(() => api.addAddendum(study.id, addendum), "Addendum added")) setAddendum("");
  };

  const set = (k: Key, v: string) => setText((cur) => ({ ...cur, [k]: v }));

  const applyEdit = (k: Key, e: Edit) => {
    if (e.value.length > 8000) {
      toast("That would make the section longer than 8,000 characters.", "warn");
      return;
    }
    selectRef.current = { key: k, start: e.start, end: e.end };
    set(k, e.value);
  };
  const pickPhrase = (k: Key, p: ReportPhrase) => {
    const cur = text[k];
    const at = Math.min(caretsRef.current[k] ?? cur.length, cur.length);
    // A phrase picked from the menu starts on its own line unless the cursor is mid-sentence after a space.
    const lead = at > 0 && !/\s$/.test(cur.slice(0, at)) ? " " : "";
    const e = insertPhrase(cur, at, at, lead + p.text);
    applyEdit(k, e);
    setPhraseMenu(null);
  };
  // ".code" then Space or Tab puts the phrase in; F2 goes to the next [ ] blank.
  const onSectionKey = (k: Key, ev: React.KeyboardEvent<HTMLTextAreaElement>) => {
    const el = ev.currentTarget;
    if (ev.ctrlKey || ev.metaKey || ev.altKey) return;
    if (ev.key === "F2") {
      const f = nextField(el.value, el.selectionEnd);
      if (f) {
        ev.preventDefault();
        el.setSelectionRange(f.start, f.end);
      }
    } else if ((ev.key === " " || ev.key === "Tab") && !ev.shiftKey && el.selectionStart === el.selectionEnd) {
      const e = expandCode(el.value, el.selectionStart, phrasesFor(phrases, k));
      if (e) {
        ev.preventDefault();
        applyEdit(k, e);
      }
    }
  };

  const insertComments = (picked: Annotation[]) => {
    const lines = picked.map((a) => {
      const what = ([a.category, a.text].filter(Boolean).join(": ") || "Comment") + (a.channels?.length ? ` [${a.channels.join(", ")}]` : "");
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

  const insertAtCaret = (block: string) => {
    const cur = text.findings;
    const at = Math.min(caretRef.current ?? cur.length, cur.length);
    const before = cur.slice(0, at).replace(/\s+$/, ""), after = cur.slice(at).replace(/^\s+/, "");
    const value = [before, block, after].filter(Boolean).join("\n\n");
    if (value.length > 8000) {
      toast("That would make Findings longer than 8,000 characters.", "warn");
      return false;
    }
    set("findings", value);
    caretRef.current = (before ? before.length + 2 : 0) + block.length;
    return true;
  };
  const insertDaily = () => {
    if (daily && insertAtCaret(dailySummaries(daily))) toast("Daily notes added to Findings", "info");
  };
  const hasDailyNotes = !!daily && daily.days.length > 1 && daily.days.some((d) => d.note?.text.trim());

  // What was done (hyperventilation, photic stimulation, eye opening, sleep
  // stages), from the marks on the recording. The reader adds what it showed.
  const insertProtocol = async () => {
    try {
      const p = await api.protocol(study.id, false);
      if (!p.text) {
        toast("No activation or sleep marks on this recording yet. Add them with Activation in the toolbar (M).", "warn");
        return;
      }
      setText((cur) => ({ ...cur, findings: cur.findings.trim() ? `${cur.findings.replace(/\s+$/, "")}\n\n${p.text}` : p.text }));
      toast("Activation and sleep summary added to Findings", "info");
    } catch (e) {
      toast((e as Error).message, "warn");
    }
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
          {report && (
            <span className={`badge ${report.status === "signed" ? "ok" : waiting ? "warn" : ""}`} style={{ marginLeft: 8 }}>
              {report.status === "signed" && report.author ? "Co-signed" : STATUS_LABEL[report.status]}
            </span>
          )}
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
        <PriorStudies studyId={study.id} tick={savedTick} sideBySide={priorBeside} onSideBySide={onPriorBeside} />
        <Documents studyId={study.id} />
        {daily && daily.days.length > 1 && <DailyReports studyId={study.id} daily={daily} onChange={setDaily} phrases={phrases} onSeek={onSeek} />}
        {err && <div className="error-banner">{err}</div>}
        {conflict && (
          <div className="rp-conflict">
            <span>{conflict}</span>
            <span className="faint">Your text is still below if you want to copy it.</span>
            <button className="btn sm" onClick={reload}>Load the latest version</button>
          </div>
        )}

        {waiting && report && (
          <div className="rp-flow">
            <Hourglass size={15} />
            <div>
              <div>
                <b>{report.author}</b> sent this report for co-signature
                {report.submitted_at && <> · {relTime(report.submitted_at)}</>}
                {report.reviewer && <> · asked <b>{report.reviewer}</b></>}
              </div>
              <div className="faint">
                {can?.sign
                  ? "Check it against the recording. You can change the text before you co-sign, or return it with a note."
                  : can?.recall
                    ? "It can't be changed while it waits. Recall it to keep working on it."
                    : "It is waiting for an attending."}
              </div>
            </div>
          </div>
        )}
        {draft && report?.returned && (
          <div className="rp-flow returned">
            <Undo2 size={15} />
            <div>
              <div>
                <b>{report.returned.by}</b> returned this report{report.author && <> to <b>{report.author}</b></>}
                {report.returned.at && <> · {relTime(report.returned.at)}</>}
              </div>
              {report.returned.note && <div className="rp-text">{report.returned.note}</div>}
            </div>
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
              <label htmlFor={`rp-${key}`}>{label}{key === "impression" && draft && <span className="faint"> · needed to {state?.trainee ? "send" : "sign"}</span>}</label>
              {editable && (
                <span className="rp-label-tools">
                  {key === "findings" && hasDailyNotes && (
                    <button className="btn ghost sm" onClick={insertDaily} title="Add each day's note, with its date">
                      <CalendarDays size={14} /> Daily notes
                    </button>
                  )}
                  {key === "findings" && annotations.length > 0 && (
                    <>
                      <button className="btn ghost sm" onClick={insertProtocol} title="Add what was done: hyperventilation, photic stimulation, eye opening and sleep stages, from the marks on the recording">
                        <Activity size={14} /> Activation and sleep
                      </button>
                      <button className="btn ghost sm" onClick={() => setPicking((p) => !p)} title="Insert comments from the recording">
                        <ListPlus size={14} /> Insert comments
                      </button>
                    </>
                  )}
                  <span className="anchor">
                    <button
                      className={`btn ghost icon sm ${phraseMenu === key ? "active" : ""}`}
                      aria-label={`Phrases for ${label}`}
                      title="Insert a phrase (or type .code then Space)"
                      onMouseDown={(e) => e.preventDefault() /* keep the cursor where it is */}
                      onClick={() => setPhraseMenu((cur) => (cur === key ? null : key))}
                    >
                      <Quote size={14} />
                    </button>
                    {phraseMenu === key && (
                      <PhraseMenu
                        phrases={phrasesFor(phrases, key)}
                        canManage={!!state?.can_edit}
                        onPick={(p) => pickPhrase(key, p)}
                        onManage={() => { setPhraseMenu(null); setManaging(true); }}
                        onClose={() => setPhraseMenu(null)}
                      />
                    )}
                  </span>
                </span>
              )}
            </div>
            {key === "findings" && picking && <CommentPicker study={study} annotations={annotations} timeFormat={timeFormat} onInsert={insertComments} onClose={() => setPicking(false)} />}
            {editable ? (
              <AutoText
                id={`rp-${key}`}
                value={text[key]}
                onChange={(v) => set(key, v)}
                onCaret={(n) => {
                  caretsRef.current[key] = n;
                  if (key === "findings") caretRef.current = n;
                }}
                onKeyDown={(e) => onSectionKey(key, e)}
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
                {report.author && (
                  <div>Prepared by <b>{report.author}</b> (trainee){report.submitted_at && <> · sent {new Date(report.submitted_at).toLocaleString()}</>}</div>
                )}
                <div>{report.author ? "Co-signed" : "Signed"} by <b>{report.signed_by}</b> · {report.signed_at && new Date(report.signed_at).toLocaleString()}</div>
                {report.attestation && <div className="rp-attest">{report.attestation}</div>}
                {report.integrity === "mismatch" && <div>The text no longer matches what was signed. Tell an administrator.</div>}
              </div>
            </div>
            {report.addenda.map((a) => (
              <div key={a.id} className="rp-addendum">
                <div className="rp-label">Addendum · {a.author} · {a.created_at && new Date(a.created_at).toLocaleString()}</div>
                <div className="rp-text">{a.text}</div>
              </div>
            ))}
            {state?.can_edit && !state.can_add_addendum && <div className="faint">An attending adds addenda to a signed report.</div>}
            {state?.can_add_addendum && (
              <div className="rp-section">
                <label className="rp-label" htmlFor="rp-addendum">Add an addendum</label>
                <AutoText id="rp-addendum" value={addendum} onChange={setAddendum} />
                <div><button className="btn sm" disabled={!addendum.trim()} onClick={addAddendum}>Add addendum</button></div>
              </div>
            )}
          </>
        )}
      </div>

      {step === "submit" && can?.submit && (
        <div className="rp-step">
          <label className="rp-label" htmlFor="rp-reviewer">Send for co-signature to</label>
          <select id="rp-reviewer" className="select" value={reviewer} onChange={(e) => setReviewer(e.target.value)}>
            <option value="">Any attending</option>
            {attendings?.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
          </select>
          <span className="faint">
            {attendings?.length === 0
              ? "No attending for this location has signed in yet. Any attending who can see the study can still co-sign it."
              : "The attending is notified. You can recall the report until it is co-signed."}
          </span>
          <div className="rp-step-foot">
            <button className="btn ghost sm" onClick={() => setStep(null)}>Cancel</button>
            <button className="btn primary sm" disabled={busy || attendings === null} onClick={submit}><Send size={14} /> Send</button>
          </div>
        </div>
      )}
      {step === "cosign" && can?.sign && waiting && (
        <div className="rp-step">
          <label className="rp-label" htmlFor="rp-attest">Your statement (part of the signed report)</label>
          <textarea id="rp-attest" className="input rp-input" rows={3} maxLength={600} value={attestation} onChange={(e) => setAttestation(e.target.value)} />
          <span className="faint">
            Co-signing locks the report with {report?.author} as its author and you as the signer, and marks the study reviewed.
          </span>
          <div className="rp-step-foot">
            <button className="btn ghost sm" onClick={() => setStep(null)}>Cancel</button>
            <button className="btn primary sm" disabled={busy} onClick={cosign}><ShieldCheck size={14} /> Co-sign report</button>
          </div>
        </div>
      )}
      {step === "return" && can?.return && (
        <div className="rp-step">
          <label className="rp-label" htmlFor="rp-note">What should {report?.author ?? "the trainee"} change?</label>
          <textarea id="rp-note" className="input rp-input" rows={3} maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)} autoFocus />
          <span className="faint">The report becomes a draft again and {report?.author ?? "the trainee"} is notified. Your own changes to the text are kept.</span>
          <div className="rp-step-foot">
            <button className="btn ghost sm" onClick={() => setStep(null)}>Cancel</button>
            <button className="btn primary sm" disabled={busy} onClick={sendBack}><Undo2 size={14} /> Return report</button>
          </div>
        </div>
      )}

      {report && report.status !== "signed" && state?.can_edit && !step && (
        <div className="rp-foot">
          <span className="faint rp-status" aria-live="polite">{status}</span>
          {draft && <button className="btn ghost icon sm" title="Discard draft" aria-label="Discard draft" disabled={!!conflict} onClick={discard}><Trash2 size={14} /></button>}
          {can?.recall && (
            <button className="btn sm" disabled={!!conflict} onClick={recall} title="Take the report back to keep working on it">
              <Undo2 size={14} /> Recall
            </button>
          )}
          {can?.return && (
            <button className="btn sm" disabled={busy} onClick={() => setStep("return")} title="Send it back to the trainee with a note">
              Return…
            </button>
          )}
          {can?.submit && (
            <button className="btn primary sm" disabled={busy || noImpression} onClick={openSubmit}
              title={noImpression ? "Write an impression first" : "Send the report to an attending for co-signature"}>
              <Send size={14} /> Send for co-signature
            </button>
          )}
          {can?.sign && draft && (
            <button
              className="btn primary sm"
              disabled={busy || noImpression}
              title={noImpression ? "Write an impression first" : "Sign and lock the report"}
              onClick={sign}
            >
              Sign report
            </button>
          )}
          {can?.sign && waiting && (
            <button
              className="btn primary sm"
              disabled={busy || noImpression}
              title={noImpression ? "Write an impression first" : `Co-sign ${report.author ?? "the trainee"}'s report`}
              onClick={() => {
                setAttestation((cur) => cur || state.attestation_default);
                setStep("cosign");
              }}
            >
              Co-sign…
            </button>
          )}
        </div>
      )}
      {managing && <PhrasesDialog sections={sections} onSaved={setPhrases} onClose={() => setManaging(false)} />}
    </aside>
  );
}

/** A textarea that grows with its text. */
function AutoText({ id, value, onChange, onCaret, onKeyDown }: {
  id: string; value: string; onChange: (v: string) => void; onCaret?: (pos: number) => void;
  onKeyDown?: (e: React.KeyboardEvent<HTMLTextAreaElement>) => void;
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
      onKeyDown={onKeyDown}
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
            <span className="rp-pick-text">{[a.category, a.text].filter(Boolean).join(": ") || "Comment"}{a.channels?.length ? ` [${channelList(a.channels)}]` : ""}</span>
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
