import { ArrowDown, ArrowUp, Plus, Trash2, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { api, type DerivationDef, type StudyDetail } from "../api";
import { useToast } from "./ui";

// Standard 10-20 electrodes, so a montage can include channels another recording has.
const STANDARD = ["FP1", "FP2", "F7", "F3", "FZ", "F4", "F8", "T3", "C3", "CZ", "C4", "T4", "T5", "P3", "PZ", "P4", "T6", "O1", "O2", "A1", "A2"];
const AVG = "AVG";

/**
 * Build a montage from derivations (channel minus reference), starting from any
 * montage. Saved montages are private unless an admin shares them.
 */
export default function MontageEditor({
  study,
  montageId,
  onSaved,
  onDeleted,
  onClose,
}: {
  study: StudyDetail;
  montageId: string;
  onSaved: (id: string) => void;
  onDeleted: () => void;
  onClose: () => void;
}) {
  const current = study.montages.find((m) => m.id === montageId);
  const editing = current?.custom && current.editable ? current : null;
  const [name, setName] = useState(editing ? editing.name : "");
  const [rows, setRows] = useState<DerivationDef[]>([]);
  const [includeOther, setIncludeOther] = useState(true);
  const [shared, setShared] = useState(!!editing?.shared);
  const [isAdmin, setIsAdmin] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const toast = useToast();

  const load = (id: string) =>
    api
      .montageDerivations(study.id, id)
      .then((r) => {
        setRows(r.derivations);
        setIncludeOther(r.include_other);
      })
      .catch((e) => setErr((e as Error).message));

  useEffect(() => {
    load(montageId);
    api.me().then((m) => setIsAdmin(m.roles.includes("admin"))).catch(() => {});
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const options = useMemo(() => {
    const inStudy = new Map(study.electrodes.map((e) => [e.name, e.label]));
    const names = [...study.electrodes.map((e) => e.name), ...STANDARD.filter((n) => !inStudy.has(n))];
    return [...new Set(names)].map((n) => ({ name: n, label: inStudy.get(n) ?? n, present: inStudy.has(n) }));
  }, [study.electrodes]);
  const present = new Set(options.filter((o) => o.present).map((o) => o.name));
  const missing = rows.filter((r) => !present.has(r.plus) || (r.minus && r.minus !== AVG && !present.has(r.minus))).length;
  const dupes = rows.length - new Set(rows.map((r) => `${r.plus}|${r.minus}`)).size;

  const update = (i: number, patch: Partial<DerivationDef>) => setRows((rs) => rs.map((r, k) => (k === i ? { ...r, ...patch } : r)));
  const move = (i: number, d: number) =>
    setRows((rs) => {
      const j = i + d;
      if (j < 0 || j >= rs.length) return rs;
      const next = [...rs];
      [next[i], next[j]] = [next[j], next[i]];
      return next;
    });

  const save = async (asNew: boolean) => {
    setErr("");
    if (!name.trim()) return setErr("Give the montage a name.");
    if (!rows.length) return setErr("Add at least one derivation.");
    setBusy(true);
    try {
      const body = { name: name.trim(), derivations: rows, include_other: includeOther, shared: isAdmin && shared };
      const m = editing && !asNew ? await api.updateMontage(editing.id, body) : await api.createMontage(body);
      toast(`Montage "${m.name}" saved`);
      onSaved(m.id);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    if (!editing || !confirm(`Delete the montage "${editing.name}"?${editing.shared ? " It is shared with everyone." : ""}`)) return;
    setBusy(true);
    try {
      await api.deleteMontage(editing.id);
      toast("Montage deleted");
      onDeleted();
    } catch (e) {
      setErr((e as Error).message);
      setBusy(false);
    }
  };

  const sel = (value: string, onChange: (v: string) => void, label: string, withRefs: boolean) => (
    <select className="select sm" aria-label={label} value={value} onChange={(e) => onChange(e.target.value)}>
      {withRefs && (
        <>
          <option value="">As recorded</option>
          <option value={AVG}>Average</option>
        </>
      )}
      {options.map((o) => (
        <option key={o.name} value={o.name}>
          {o.label}
          {o.present ? "" : " (not in this study)"}
        </option>
      ))}
    </select>
  );

  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal card montage-editor" role="dialog" aria-labelledby="me-title">
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <h3 id="me-title" style={{ flex: 1 }}>{editing ? "Edit montage" : "New montage"}</h3>
          <button className="btn ghost icon sm" aria-label="Close" onClick={onClose}><X size={16} /></button>
        </div>
        <div style={{ display: "flex", gap: 10 }}>
          <div className="field" style={{ flex: 1 }}>
            <label htmlFor="me-name">Name</label>
            <input id="me-name" className="input" maxLength={80} value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Temporal chains" />
          </div>
          <div className="field">
            <label htmlFor="me-from">Start from</label>
            <select id="me-from" className="select" value="" onChange={(e) => e.target.value && load(e.target.value)}>
              <option value="">Choose a montage…</option>
              {study.montages.map((m) => (
                <option key={m.id} value={m.id}>{m.name}</option>
              ))}
            </select>
          </div>
        </div>

        <div className="deriv-list">
          <div className="deriv-row head">
            <span>#</span><span>Channel</span><span>Reference</span><span />
          </div>
          {rows.map((r, i) => (
            <div className="deriv-row" key={i}>
              <span className="faint tnum">{i + 1}</span>
              {sel(r.plus, (v) => update(i, { plus: v }), `Channel ${i + 1}`, false)}
              {sel(r.minus ?? "", (v) => update(i, { minus: v || null }), `Reference ${i + 1}`, true)}
              <span style={{ display: "flex" }}>
                <button className="btn ghost icon sm" aria-label={`Move ${i + 1} up`} disabled={i === 0} onClick={() => move(i, -1)}><ArrowUp size={14} /></button>
                <button className="btn ghost icon sm" aria-label={`Move ${i + 1} down`} disabled={i === rows.length - 1} onClick={() => move(i, 1)}><ArrowDown size={14} /></button>
                <button className="btn ghost icon sm" aria-label={`Remove ${i + 1}`} onClick={() => setRows((rs) => rs.filter((_, k) => k !== i))}><Trash2 size={14} /></button>
              </span>
            </div>
          ))}
          <button
            className="btn sm ghost"
            style={{ alignSelf: "flex-start", margin: "6px 0" }}
            disabled={rows.length >= 64}
            onClick={() => setRows((rs) => [...rs, { plus: options[0]?.name ?? "FP1", minus: null }])}
          >
            <Plus size={14} /> Add derivation
          </button>
        </div>

        <label className="check">
          <input type="checkbox" checked={includeOther} onChange={(e) => setIncludeOther(e.target.checked)} />
          Show other channels (ECG, EOG, …) below the montage
        </label>
        {isAdmin && (
          <label className="check">
            <input type="checkbox" checked={shared} onChange={(e) => setShared(e.target.checked)} />
            Share with everyone
          </label>
        )}
        {(missing > 0 || dupes > 0) && (
          <div className="warn-banner">
            {missing > 0 && `${missing} derivation${missing === 1 ? " uses" : "s use"} channels this study doesn't have; they are skipped here and used where present. `}
            {dupes > 0 && "Each derivation may appear only once."}
          </div>
        )}
        {err && <div className="error-banner">{err}</div>}
        <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
          {editing && (
            <button className="btn ghost danger" disabled={busy} onClick={remove}>
              <Trash2 size={15} /> Delete
            </button>
          )}
          <span style={{ flex: 1 }} />
          {editing && <button className="btn" disabled={busy} onClick={() => save(true)}>Save as new</button>}
          <button className="btn primary" disabled={busy || dupes > 0} onClick={() => save(false)}>Save</button>
        </div>
        <div className="faint" style={{ fontSize: 12 }}>
          {isAdmin && shared
            ? "Shared with everyone. Changes apply to all users; only admins can edit it."
            : "Only you can see this montage unless an admin shares it."}
        </div>
      </div>
    </div>
  );
}
