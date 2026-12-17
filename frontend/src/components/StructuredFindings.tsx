import { ChevronDown, ChevronRight, ListPlus, Plus, Trash2, Wand2 } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import type {
  AcnsVocab, Annotation, SeizureEntry, StructuredBackground, StructuredFindings, StructuredPattern, StudyDetail,
} from "../api";
import { fmtTime, parseTimeInput } from "../time";

type Fmt = "clock" | "elapsed";

const NEW_PATTERN: StructuredPattern = {
  extent: "L", kind: "PD", plus: "", location: "", frequency_hz: null, prevalence: "", duration: "",
  evolution: "", sharpness: "", stimulus_induced: false,
};

/** ACNS shorthand, e.g. "LPD+F" or "SI-GRDA". */
export const patternTerm = (p: StructuredPattern) =>
  `${p.stimulus_induced ? "SI-" : ""}${p.extent}${p.kind}${p.plus ? `+${p.plus}` : ""}`;

export const isEmptyStructured = (s: StructuredFindings | undefined) =>
  !s || (!s.patterns?.length && !s.seizures?.length && !Object.values(s.background ?? {}).some((v) => v !== "" && v !== null && v !== undefined));

const span = (secs: number) => {
  const s = Math.round(Math.max(0, secs));
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min ${s % 60} s`;
  return `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`;
};

export function seizureSummary(z: SeizureEntry[]): string {
  const lens = z.filter((x) => x.end !== null).map((x) => (x.end as number) - x.start);
  let out = `${z.length} event${z.length === 1 ? "" : "s"}`;
  if (lens.length) out += `; total ${span(lens.reduce((a, b) => a + b, 0))}, longest ${span(Math.max(...lens))}`;
  return out;
}

/** Plain sentences from the structured findings, for the Findings text. */
export function structuredText(s: StructuredFindings, v: AcnsVocab, study: StudyDetail, fmt: Fmt): string {
  const L = (vocab: string, code: string | undefined) => v.vocab[vocab]?.find((x) => x.code === code)?.label ?? "";
  const out: string[] = [];
  const bg = s.background ?? {};
  const parts: string[] = [];
  for (const f of v.background) {
    if (f.field === "asymmetry_side") continue; // said with symmetry
    const code = bg[f.field] as string | undefined;
    let val = L(f.vocab, code);
    if (f.field === "symmetry" && val && bg.asymmetry_side && code !== "symmetric") val = `${val}, lower / slower on the ${bg.asymmetry_side}`;
    if (f.field === "pdr" && bg.pdr_hz) val = val ? `${val}, ${bg.pdr_hz} Hz` : `${bg.pdr_hz} Hz`;
    if (f.field === "sporadic" && bg.sporadic_location) val = val ? `${val}, ${bg.sporadic_location}` : bg.sporadic_location;
    if (val) parts.push(`${f.label}: ${val.charAt(0).toLowerCase()}${val.slice(1)}`);
  }
  if (parts.length) out.push(`Background. ${parts.join("; ")}.`);
  for (const p of s.patterns ?? []) {
    const bits = [
      p.location, p.frequency_hz ? `${p.frequency_hz} Hz` : "",
      L("prevalence", p.prevalence), L("duration", p.duration), L("evolution", p.evolution), L("sharpness", p.sharpness),
    ].filter(Boolean).map((x) => x.charAt(0).toLowerCase() + x.slice(1));
    out.push(`${patternTerm(p)} (${L("extent", p.extent).toLowerCase()} ${L("kind", p.kind).toLowerCase()})${bits.length ? `: ${bits.join(", ")}` : ""}.`);
  }
  const z = s.seizures ?? [];
  if (z.length) {
    out.push(`Seizures: ${seizureSummary(z)}.`);
    for (const e of z) {
      const len = e.end !== null ? ` (${span(e.end - e.start)})` : "";
      const extra = [e.location && `onset ${e.location}`, e.clinical && `clinical: ${e.clinical}`].filter(Boolean).join("; ");
      out.push(`  ${fmtTime(study, e.start, fmt)}  ${L("seizure", e.kind)}${len}${extra ? `; ${extra}` : ""}`);
    }
  }
  return out.join("\n");
}

/** Pick-lists for the background and rhythmic/periodic patterns, and the seizure log. */
export default function StructuredFindingsEditor({
  value, onChange, vocab, study, annotations, timeFormat, editable, onWriteText,
}: {
  value: StructuredFindings;
  onChange: (v: StructuredFindings) => void;
  vocab: AcnsVocab;
  study: StudyDetail;
  annotations: Annotation[];
  timeFormat: Fmt;
  editable: boolean;
  onWriteText: () => void;
}) {
  const [open, setOpen] = useState(() => !isEmptyStructured(value));
  const [picking, setPicking] = useState(false);
  const bg = value.background ?? {};
  const patterns = value.patterns ?? [];
  const seizures = value.seizures ?? [];
  const opts = (k: string) => vocab.vocab[k] ?? [];
  const L = (k: string, code: string) => opts(k).find((x) => x.code === code)?.label ?? "";

  const setBg = (k: keyof StructuredBackground, v: string | number | null) => onChange({ ...value, background: { ...bg, [k]: v } });
  const setPattern = (i: number, p: Partial<StructuredPattern>) =>
    onChange({ ...value, patterns: patterns.map((x, j) => (j === i ? { ...x, ...p } : x)) });
  const setSeizure = (i: number, z: Partial<SeizureEntry>) =>
    onChange({ ...value, seizures: seizures.map((x, j) => (j === i ? { ...x, ...z } : x)) });
  const sortSeizures = (list: SeizureEntry[]) => [...list].sort((a, b) => a.start - b.start);

  const filled = vocab.background.filter((f) => bg[f.field] !== undefined && bg[f.field] !== "" && bg[f.field] !== null).length;
  const summary = [
    filled ? `${filled} background term${filled === 1 ? "" : "s"}` : "",
    patterns.length ? patterns.map(patternTerm).join(", ") : "",
    seizures.length ? `${seizures.length} seizure${seizures.length === 1 ? "" : "s"}` : "",
  ].filter(Boolean).join(" · ");

  if (!editable && isEmptyStructured(value)) return null;

  const sel = (k: string, val: string, onSel: (v: string) => void, aria: string, blank = "—") => (
    <select className="select sm" aria-label={aria} value={val} disabled={!editable} onChange={(e) => onSel(e.target.value)}>
      <option value="">{blank}</option>
      {opts(k).map((o) => <option key={o.code} value={o.code}>{o.label}</option>)}
    </select>
  );

  return (
    <div className="rp-section sf">
      <button className="rp-label sf-toggle" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        <span>{open ? <ChevronDown size={14} /> : <ChevronRight size={14} />} Standardized findings (ACNS)</span>
        {!open && <span className="faint sf-summary">{summary || "not used"}</span>}
      </button>
      {open && (
        <div className="sf-body">
          <div className="sf-group">
            <div className="sf-title">Background</div>
            <div className="sf-grid">
              {vocab.background.map((f) => {
                const v = (bg[f.field] as string | undefined) ?? "";
                if (f.field === "asymmetry_side" && !["mild", "marked"].includes(bg.symmetry ?? "")) return null;
                return (
                  <label key={f.field} className="sf-field">
                    <span>{f.label}</span>
                    <span className="sf-inline">
                      {sel(f.vocab, v, (x) => setBg(f.field, x), f.label)}
                      {f.field === "pdr" && bg.pdr === "present" && (
                        <NumberField value={bg.pdr_hz ?? null} onChange={(x) => setBg("pdr_hz", x)} min={1} max={20} unit="Hz" aria="Posterior dominant rhythm frequency" disabled={!editable} />
                      )}
                    </span>
                    {f.field === "sporadic" && v && v !== "none" && (
                      <input className="input sm sf-text" placeholder="Location, e.g. left temporal" maxLength={80} disabled={!editable}
                        value={bg.sporadic_location ?? ""} onChange={(e) => setBg("sporadic_location", e.target.value)} aria-label="Sporadic discharges location" />
                    )}
                  </label>
                );
              })}
            </div>
          </div>

          <div className="sf-group">
            <div className="sf-title">
              Rhythmic and periodic patterns
              {editable && patterns.length < 20 && (
                <button className="btn ghost sm" onClick={() => onChange({ ...value, patterns: [...patterns, { ...NEW_PATTERN }] })}>
                  <Plus size={13} /> Add pattern
                </button>
              )}
            </div>
            {patterns.length === 0 && <div className="faint sf-none">None recorded.</div>}
            {patterns.map((p, i) => (
              <div key={i} className="sf-pattern">
                <div className="sf-pattern-head">
                  <b className="mono">{patternTerm(p)}</b>
                  {editable && (
                    <button className="btn ghost icon sm" aria-label={`Remove ${patternTerm(p)}`} onClick={() => onChange({ ...value, patterns: patterns.filter((_, j) => j !== i) })}>
                      <Trash2 size={13} />
                    </button>
                  )}
                </div>
                <div className="sf-grid">
                  <label className="sf-field"><span>Extent</span>{sel("extent", p.extent, (x) => x && setPattern(i, { extent: x }), "Extent", "")}</label>
                  <label className="sf-field"><span>Type</span>{sel("kind", p.kind, (x) => x && setPattern(i, { kind: x }), "Type", "")}</label>
                  <label className="sf-field"><span>Plus</span>{sel("plus", p.plus, (x) => setPattern(i, { plus: x }), "Plus modifier", "none")}</label>
                  <label className="sf-field"><span>Location</span>
                    <input className="input sm sf-text" maxLength={80} disabled={!editable} value={p.location} placeholder="e.g. left temporal" aria-label="Pattern location"
                      onChange={(e) => setPattern(i, { location: e.target.value })} />
                  </label>
                  <label className="sf-field"><span>Frequency</span>
                    <NumberField value={p.frequency_hz} onChange={(x) => setPattern(i, { frequency_hz: x })} min={0.1} max={30} unit="Hz" aria="Pattern frequency" disabled={!editable} />
                  </label>
                  <label className="sf-field"><span>Prevalence</span>{sel("prevalence", p.prevalence, (x) => setPattern(i, { prevalence: x }), "Prevalence")}</label>
                  <label className="sf-field"><span>Duration</span>{sel("duration", p.duration, (x) => setPattern(i, { duration: x }), "Duration")}</label>
                  <label className="sf-field"><span>Evolution</span>{sel("evolution", p.evolution, (x) => setPattern(i, { evolution: x }), "Evolution")}</label>
                  <label className="sf-field"><span>Sharpness</span>{sel("sharpness", p.sharpness, (x) => setPattern(i, { sharpness: x }), "Sharpness")}</label>
                  <label className="sf-field sf-check">
                    <input type="checkbox" checked={p.stimulus_induced} disabled={!editable} onChange={(e) => setPattern(i, { stimulus_induced: e.target.checked })} />
                    <span>Stimulus-induced (SI-)</span>
                  </label>
                </div>
              </div>
            ))}
          </div>

          <div className="sf-group">
            <div className="sf-title">
              Seizure log
              {editable && (
                <span style={{ display: "flex", gap: 4 }}>
                  {annotations.length > 0 && (
                    <button className="btn ghost sm" onClick={() => setPicking((x) => !x)} title="Add seizures from the comments on the recording">
                      <ListPlus size={13} /> From comments
                    </button>
                  )}
                  <button className="btn ghost sm" disabled={seizures.length >= 500} onClick={() =>
                    onChange({ ...value, seizures: sortSeizures([...seizures, { start: 0, end: null, kind: "ESz", location: "", clinical: "", annotation_id: null }]) })}>
                    <Plus size={13} /> Add
                  </button>
                </span>
              )}
            </div>
            {picking && (
              <SeizurePicker
                study={study} annotations={annotations} timeFormat={timeFormat}
                taken={new Set(seizures.map((z) => z.annotation_id).filter(Boolean) as string[])}
                onClose={() => setPicking(false)}
                onAdd={(picked) => {
                  const add = picked.map<SeizureEntry>((a) => ({
                    start: a.onset, end: a.duration > 0 ? a.onset + a.duration : null, kind: "ESz",
                    location: "", clinical: a.text.slice(0, 200), annotation_id: a.id,
                  }));
                  onChange({ ...value, seizures: sortSeizures([...seizures, ...add]).slice(0, 500) });
                  setPicking(false);
                }}
              />
            )}
            {seizures.length === 0 ? (
              <div className="faint sf-none">No seizures logged.</div>
            ) : (
              <>
                <div className="faint sf-none">{seizureSummary(seizures)}</div>
                <div className="sf-log" role="list">
                  {seizures.map((z, i) => (
                    <div key={`${i}-${z.start}`} className="sf-seizure" role="listitem">
                      <span className="sf-n faint">{i + 1}</span>
                      <TimeField study={study} fmt={timeFormat} value={z.start} disabled={!editable} aria="Seizure start"
                        onChange={(t) => t !== null && onChange({ ...value, seizures: sortSeizures(seizures.map((x, j) => (j === i ? { ...x, start: t, end: x.end !== null && x.end < t ? null : x.end } : x))) })} />
                      <span className="faint">to</span>
                      <TimeField study={study} fmt={timeFormat} value={z.end} disabled={!editable} aria="Seizure end" optional
                        onChange={(t) => setSeizure(i, { end: t !== null && t < z.start ? null : t })} />
                      <select className="select sm" aria-label="Seizure type" value={z.kind} disabled={!editable} title={L("seizure", z.kind)}
                        onChange={(e) => setSeizure(i, { kind: e.target.value })}>
                        {opts("seizure").map((o) => <option key={o.code} value={o.code}>{o.code} · {o.label}</option>)}
                      </select>
                      {editable ? (
                        <button className="btn ghost icon sm" aria-label="Remove seizure" onClick={() => onChange({ ...value, seizures: seizures.filter((_, j) => j !== i) })}>
                          <Trash2 size={13} />
                        </button>
                      ) : <span />}
                      <span />
                      <input className="input sm sf-onset" maxLength={80} value={z.location} disabled={!editable} placeholder="Onset, e.g. left temporal" aria-label="Onset location"
                        onChange={(e) => setSeizure(i, { location: e.target.value })} />
                      <input className="input sm sf-clinical" maxLength={200} value={z.clinical} disabled={!editable} placeholder="Clinical signs" aria-label="Clinical signs"
                        onChange={(e) => setSeizure(i, { clinical: e.target.value })} />
                    </div>
                  ))}
                </div>
              </>
            )}
          </div>

          {editable && !isEmptyStructured(value) && (
            <div>
              <button className="btn ghost sm" onClick={onWriteText} title="Add these findings as sentences at the end of Findings">
                <Wand2 size={13} /> Write into Findings
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

/** A number box that accepts an empty value. */
function NumberField({ value, onChange, min, max, unit, aria, disabled }: {
  value: number | null; onChange: (v: number | null) => void; min: number; max: number; unit: string; aria: string; disabled?: boolean;
}) {
  const [text, setText] = useState(value === null ? "" : String(value));
  useEffect(() => setText(value === null ? "" : String(value)), [value]);
  const commit = () => {
    const n = Number(text);
    if (text.trim() === "") onChange(null);
    else if (Number.isFinite(n) && n >= min && n <= max) onChange(Math.round(n * 100) / 100);
    else setText(value === null ? "" : String(value));
  };
  return (
    <span className="sf-num">
      <input className="input sm" inputMode="decimal" aria-label={aria} value={text} disabled={disabled}
        onChange={(e) => setText(e.target.value)} onBlur={commit} onKeyDown={(e) => e.key === "Enter" && commit()} />
      <span className="faint">{unit}</span>
    </span>
  );
}

/** A recording time typed as hh:mm:ss (clock or elapsed, as the reader has chosen). */
function TimeField({ study, fmt, value, onChange, aria, disabled, optional }: {
  study: StudyDetail; fmt: Fmt; value: number | null; onChange: (v: number | null) => void; aria: string; disabled?: boolean; optional?: boolean;
}) {
  const shown = value === null ? "" : fmtTime(study, value, fmt);
  const [text, setText] = useState(shown);
  const [bad, setBad] = useState(false);
  useEffect(() => setText(shown), [shown]);
  const commit = () => {
    if (text.trim() === "" && optional) {
      setBad(false);
      if (value !== null) onChange(null);
      return;
    }
    const t = parseTimeInput(study, text, fmt);
    if (t === null || t < 0) {
      setBad(true);
      return;
    }
    setBad(false);
    if (t !== value) onChange(Math.round(t * 1000) / 1000);
  };
  return (
    <input className={`input sm mono sf-time ${bad ? "bad" : ""}`} aria-label={aria} aria-invalid={bad} value={text} disabled={disabled}
      placeholder={optional ? "—" : "hh:mm:ss"} title={bad ? "Use hh:mm:ss" : undefined}
      onChange={(e) => setText(e.target.value)} onBlur={commit} onKeyDown={(e) => e.key === "Enter" && commit()} />
  );
}

function SeizurePicker({ study, annotations, timeFormat, taken, onAdd, onClose }: {
  study: StudyDetail; annotations: Annotation[]; timeFormat: Fmt; taken: Set<string>;
  onAdd: (a: Annotation[]) => void; onClose: () => void;
}) {
  const list = useMemo(() => [...annotations].filter((a) => !taken.has(a.id)).sort((a, b) => a.onset - b.onset), [annotations, taken]);
  // Comments whose category mentions a seizure start ticked.
  const [on, setOn] = useState<Set<string>>(() => new Set(list.filter((a) => /seizure|ictal|status/i.test(a.category)).map((a) => a.id)));
  const toggle = (id: string) => setOn((s) => {
    const n = new Set(s);
    if (n.has(id)) n.delete(id);
    else n.add(id);
    return n;
  });
  return (
    <div className="rp-picker">
      <div className="rp-picker-list">
        {list.length === 0 && <div className="faint" style={{ padding: 8, fontSize: 12 }}>Every comment is already in the log.</div>}
        {list.map((a) => (
          <label key={a.id} className="rp-pick">
            <input type="checkbox" checked={on.has(a.id)} onChange={() => toggle(a.id)} />
            <span className="mono">{fmtTime(study, a.onset, timeFormat)}</span>
            <span className="rp-pick-text">{[a.category, a.text].filter(Boolean).join(": ") || "Comment"}{a.duration > 0 ? ` (${Math.round(a.duration)} s)` : ""}</span>
          </label>
        ))}
      </div>
      <div className="rp-picker-foot">
        <span className="faint" style={{ fontSize: 11.5, alignSelf: "center" }}>A comment's length becomes the seizure's end.</span>
        <div className="spacer" />
        <button className="btn ghost sm" onClick={onClose}>Cancel</button>
        <button className="btn primary sm" disabled={!on.size} onClick={() => onAdd(list.filter((a) => on.has(a.id)))}>Add {on.size || ""}</button>
      </div>
    </div>
  );
}
