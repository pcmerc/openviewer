import { ArrowDown, ArrowUp, Plus, Quote, Trash2, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { api, type ReportPhrase, type ReportPhrases, type ReportSections } from "../api";
import { useToast } from "./ui";

type SectionKey = keyof ReportSections;
export interface PhraseSection { key: SectionKey; label: string }

/** The report's sections, for places that have not loaded them from the server. */
export const REPORT_SECTIONS: PhraseSection[] = [
  { key: "history", label: "Clinical history" },
  { key: "technique", label: "Technique" },
  { key: "findings", label: "Findings" },
  { key: "impression", label: "Impression" },
  { key: "correlation", label: "Clinical correlation" },
];

const CODE_RE = /^[a-z0-9][a-z0-9_-]{0,23}$/;
const FIELD_RE = /\[[^\][\n]*\]/g; // a blank to fill in, written [ ] or [like this]

/** The phrases offered in a section: the reader's own first, so their code wins over a shared one. */
export function phrasesFor(all: ReportPhrases | null, section: SectionKey): (ReportPhrase & { shared: boolean })[] {
  if (!all) return [];
  const fits = (p: ReportPhrase) => !p.section || p.section === section;
  const mine = all.mine.filter(fits).map((p) => ({ ...p, shared: false }));
  const codes = new Set(mine.map((p) => p.code));
  return [...mine, ...all.shared.filter((p) => fits(p) && !codes.has(p.code)).map((p) => ({ ...p, shared: true }))];
}

export interface Edit { value: string; start: number; end: number }

/** Put text at a position; the selection lands on its first blank, or after it. */
export function insertPhrase(value: string, from: number, to: number, text: string): Edit {
  const next = value.slice(0, from) + text + value.slice(to);
  const m = new RegExp(FIELD_RE.source).exec(text);
  return m ? { value: next, start: from + m.index, end: from + m.index + m[0].length } : { value: next, start: from + text.length, end: from + text.length };
}

/**
 * ".code" typed at the start of a line or after a space, with the cursor right
 * behind it: replace it with the phrase. Null when there is no such phrase.
 */
export function expandCode(value: string, caret: number, phrases: ReportPhrase[]): Edit | null {
  const m = /(^|\s)\.([A-Za-z0-9][A-Za-z0-9_-]{0,23})$/.exec(value.slice(0, caret));
  if (!m) return null;
  const p = phrases.find((x) => x.code === m[2].toLowerCase());
  return p ? insertPhrase(value, caret - m[2].length - 1, caret, p.text) : null;
}

/** The next blank after the cursor, wrapping to the first one. */
export function nextField(value: string, from: number): { start: number; end: number } | null {
  const all = [...value.matchAll(new RegExp(FIELD_RE.source, "g"))].map((m) => ({ start: m.index, end: m.index + m[0].length }));
  return all.find((f) => f.start >= from) ?? all[0] ?? null;
}

/** The phrase list of one report section, opened from its label. */
export function PhraseMenu({ phrases, canManage, onPick, onManage, onClose }: {
  phrases: (ReportPhrase & { shared: boolean })[];
  canManage: boolean;
  onPick: (p: ReportPhrase) => void;
  onManage: () => void;
  onClose: () => void;
}) {
  const [q, setQ] = useState("");
  const [sel, setSel] = useState(0);
  const box = useRef<HTMLDivElement>(null);
  const needle = q.trim().toLowerCase();
  const shown = phrases.filter((p) => !needle || p.code.includes(needle) || p.title.toLowerCase().includes(needle) || p.text.toLowerCase().includes(needle));
  useEffect(() => {
    const away = (e: MouseEvent) => !box.current?.contains(e.target as Node) && onClose();
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [onClose]);
  const onKey = (e: React.KeyboardEvent) => {
    e.stopPropagation();
    if (e.key === "Escape") onClose();
    else if (e.key === "ArrowDown") { e.preventDefault(); setSel((s) => Math.min(shown.length - 1, s + 1)); }
    else if (e.key === "ArrowUp") { e.preventDefault(); setSel((s) => Math.max(0, s - 1)); }
    else if (e.key === "Enter" && shown[sel]) { e.preventDefault(); onPick(shown[sel]); }
  };
  return (
    <div className="popover phrase-menu" ref={box} role="dialog" aria-label="Report phrases" onKeyDown={onKey}>
      <input className="input" autoFocus placeholder="Find a phrase" value={q} onChange={(e) => { setQ(e.target.value); setSel(0); }} aria-label="Find a phrase" />
      <div className="phrase-list">
        {shown.map((p, i) => (
          <button key={`${p.shared}-${p.code}`} className={`phrase-item ${i === sel ? "on" : ""}`} onMouseEnter={() => setSel(i)} onClick={() => onPick(p)}>
            <span className="phrase-top"><b>{p.title}</b><kbd>.{p.code}</kbd>{p.shared && <span className="faint">shared</span>}</span>
            <span className="phrase-text faint">{p.text}</span>
          </button>
        ))}
        {shown.length === 0 && (
          <div className="faint phrase-none">
            {phrases.length === 0 ? "No phrases for this section yet." : "No phrase matches."}
          </div>
        )}
      </div>
      <div className="phrase-foot">
        <span className="faint">Or type <kbd>.code</kbd> then Space · <kbd>F2</kbd> next [ ] blank</span>
        {canManage && <button className="btn ghost sm" onClick={onManage}>My phrases…</button>}
      </div>
    </div>
  );
}

/**
 * The list editor: the reader's own phrases, or the shared set (admins).
 * Nothing is saved until Save.
 */
export function PhraseEditor({ scope, sections, onSaved }: {
  scope: "mine" | "shared";
  sections: PhraseSection[];
  onSaved?: (all: ReportPhrases) => void;
}) {
  const toast = useToast();
  const [data, setData] = useState<ReportPhrases | null>(null);
  const [items, setItems] = useState<ReportPhrase[]>([]);
  const [open, setOpen] = useState(0);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  useEffect(() => {
    api.reportPhrases().then((r) => {
      setData(r);
      setItems(r[scope]);
    }, (e: Error) => setErr(e.message));
  }, [scope]);
  const saved = data?.[scope] ?? [];
  const strip = (xs: ReportPhrase[]) => JSON.stringify(xs.map((p) => [p.code.trim().toLowerCase(), p.title.trim(), p.section, p.text]));
  const dirty = strip(items) !== strip(saved);
  const problem = useMemo(() => {
    const codes = items.map((p) => p.code.trim().toLowerCase());
    const bad = codes.find((c) => !CODE_RE.test(c));
    if (bad !== undefined) return bad ? `"${bad}" can't be a code. Use letters, digits, - or _, with no spaces.` : "Every phrase needs a code.";
    if (codes.some((c, i) => codes.indexOf(c) !== i)) return "Each code may appear only once.";
    if (items.some((p) => !p.text.trim())) return "Every phrase needs some text.";
    return "";
  }, [items]);
  if (!data) return err ? <div className="error-banner">{err}</div> : null;

  const edit = (i: number, patch: Partial<ReportPhrase>) => setItems((xs) => xs.map((p, k) => (k === i ? { ...p, ...patch } : p)));
  const move = (i: number, d: number) => setItems((xs) => {
    const j = i + d;
    if (j < 0 || j >= xs.length) return xs;
    const next = [...xs];
    [next[i], next[j]] = [next[j], next[i]];
    setOpen(j);
    return next;
  });
  const save = async () => {
    setBusy(true);
    setErr("");
    try {
      const body = items.map((p) => ({ ...p, code: p.code.trim().toLowerCase(), title: p.title.trim() }));
      const r = await (scope === "mine" ? api.saveMyPhrases(body) : api.saveSharedPhrases(body));
      setData(r);
      setItems(r[scope]);
      onSaved?.(r);
      toast(scope === "mine" ? "Your phrases are saved" : "Shared phrases saved");
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const p = items[open];
  return (
    <>
      <div className="tpl-grid">
        <div className="tpl-list">
          {items.map((x, i) => (
            <div key={i} className={`tpl-item ${i === open ? "on" : ""}`}>
              <button className="tpl-name" onClick={() => setOpen(i)}>
                {x.title.trim() || x.code.trim() || <i className="faint">New phrase</i>} {x.code.trim() && <span className="faint mono">.{x.code.trim().toLowerCase()}</span>}
              </button>
              <button className="btn ghost icon sm" aria-label="Move up" disabled={i === 0} onClick={() => move(i, -1)}><ArrowUp size={14} /></button>
              <button className="btn ghost icon sm" aria-label="Move down" disabled={i === items.length - 1} onClick={() => move(i, 1)}><ArrowDown size={14} /></button>
              <button className="btn ghost icon sm" aria-label="Remove phrase" onClick={() => { setItems((xs) => xs.filter((_, k) => k !== i)); setOpen(0); }}><Trash2 size={14} /></button>
            </div>
          ))}
          <button className="btn sm ghost" disabled={items.length >= data.max} onClick={() => { setItems((xs) => [...xs, { code: "", title: "", section: "", text: "" }]); setOpen(items.length); }}>
            <Plus size={14} /> Add phrase
          </button>
        </div>
        {p ? (
          <div className="tpl-form">
            <div className="phrase-row">
              <label className="tpl-field">
                <span>Code (typed as .code)</span>
                <input className="input mono" maxLength={24} value={p.code} onChange={(e) => edit(open, { code: e.target.value })} placeholder="nl" autoCapitalize="off" spellCheck={false} />
              </label>
              <label className="tpl-field" style={{ flex: 2 }}>
                <span>Name</span>
                <input className="input" maxLength={80} value={p.title} onChange={(e) => edit(open, { title: e.target.value })} placeholder="Normal awake" />
              </label>
              <label className="tpl-field">
                <span>Offered in</span>
                <select className="select" value={p.section} onChange={(e) => edit(open, { section: e.target.value as ReportPhrase["section"] })}>
                  <option value="">Every section</option>
                  {sections.map((s) => <option key={s.key} value={s.key}>{s.label}</option>)}
                </select>
              </label>
            </div>
            <label className="tpl-field">
              <span>Text · write [ ] where something is filled in each time</span>
              <textarea className="input rp-input" rows={7} maxLength={data.max_chars} value={p.text} onChange={(e) => edit(open, { text: e.target.value })} />
            </label>
          </div>
        ) : (
          <div className="empty">
            {scope === "mine" ? "You have no phrases of your own yet." : "No shared phrases yet."}
          </div>
        )}
      </div>
      <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
        <span className="faint" style={{ flex: 1, fontSize: 12 }}>Don't put patient information in phrases.</span>
        {dirty && <button className="btn sm" disabled={busy} onClick={() => { setItems(saved); setOpen(0); }}>Discard</button>}
        <button className="btn sm primary" disabled={busy || !dirty || !!problem} onClick={save}>Save</button>
      </div>
      {((dirty && problem) || err) && <div className="error-banner">{err || problem}</div>}
    </>
  );
}

/** The reader's own phrases, edited in a dialog. */
export function PhrasesDialog({ sections, onSaved, onClose }: {
  sections: PhraseSection[];
  onSaved?: (all: ReportPhrases) => void;
  onClose: () => void;
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      e.stopImmediatePropagation(); // typing here must not reach the review screen
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [onClose]);
  return (
    <div className="overlay">
      <div className="card modal phrases" role="dialog" aria-modal="true" aria-label="My report phrases">
        <div className="modal-head">
          <Quote size={18} />
          <h3>My report phrases</h3>
          <button className="btn ghost icon sm" aria-label="Close" onClick={onClose}><X size={16} /></button>
        </div>
        <div className="faint" style={{ fontSize: 13 }}>
          Text you use often. In a report, type a full stop and the code, then Space, or pick the phrase from the section's menu.
          Only you see these; your administrator manages the shared ones.
        </div>
        <PhraseEditor scope="mine" sections={sections} onSaved={onSaved} />
      </div>
    </div>
  );
}
