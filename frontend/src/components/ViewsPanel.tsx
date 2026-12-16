import { Check, Plus, Trash2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { ViewPreset } from "../prefs";

const fmtFilter = (v: number | null) => (v === null ? "off" : `${v}`);

export function describeView(v: ViewPreset, montageName: string) {
  return `${montageName} · ${v.timebase} s · ${v.sensitivity} µV/mm · ${fmtFilter(v.lff)}–${fmtFilter(v.hff)} Hz${v.notch ? ` · notch ${v.notch}` : ""}`;
}

/** Saved display settings (montage, timebase, sensitivity, filters), kept in this browser. */
export default function ViewsPanel({
  views,
  current,
  montageName,
  onApply,
  onChange,
  onClose,
}: {
  views: ViewPreset[];
  current: Omit<ViewPreset, "name">;
  montageName: (id: string) => string | null; // null: the montage does not apply to this study
  onApply: (v: ViewPreset) => void;
  onChange: (views: ViewPreset[]) => void;
  onClose: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [name, setName] = useState("");

  useEffect(() => {
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) onClose();
    };
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    const id = setTimeout(() => document.addEventListener("mousedown", onDown));
    window.addEventListener("keydown", onKey);
    return () => {
      clearTimeout(id);
      document.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [onClose]);

  const same = (v: ViewPreset) =>
    v.montage === current.montage && v.timebase === current.timebase && v.sensitivity === current.sensitivity &&
    v.lff === current.lff && v.hff === current.hff && v.notch === current.notch;
  const trimmed = name.trim();
  const save = () => {
    if (!trimmed) return;
    // Saving under an existing name replaces it.
    const next = views.filter((v) => v.name.toLowerCase() !== trimmed.toLowerCase());
    onChange([...next, { name: trimmed.slice(0, 40), ...current }].slice(-20));
    setName("");
  };

  return (
    <div className="popover views-panel" ref={ref} role="dialog" aria-label="Saved views">
      <div className="popover-head">
        <div>
          <b>Saved views</b>
          <div className="faint" style={{ fontSize: 12 }}>Montage, timebase, sensitivity and filters. Saved in this browser.</div>
        </div>
      </div>
      <div className="views-list">
        {views.length === 0 && <div className="faint" style={{ padding: "10px 12px", fontSize: 12.5 }}>No saved views yet.</div>}
        {views.map((v, i) => {
          const m = montageName(v.montage);
          return (
            <div key={v.name} className={`view-row ${same(v) ? "on" : ""}`}>
              <button className="view-apply" onClick={() => onApply(v)} title={m ? "Apply this view" : "Apply (its montage is not available for this study, so the current one is kept)"}>
                <span className="name">
                  {same(v) && <Check size={13} />} {v.name} {i < 9 && <kbd>{i + 1}</kbd>}
                </span>
                <span className="faint desc" title={describeView(v, m ?? "montage n/a")}>{describeView(v, m ?? "montage n/a")}</span>
              </button>
              <button className="btn ghost icon sm" aria-label={`Delete view ${v.name}`} title="Delete" onClick={() => onChange(views.filter((x) => x !== v))}>
                <Trash2 size={14} />
              </button>
            </div>
          );
        })}
      </div>
      <form
        className="views-save"
        onSubmit={(e) => {
          e.preventDefault();
          save();
        }}
      >
        <input className="input sm" aria-label="View name" placeholder="Name for the current view" maxLength={40} value={name} onChange={(e) => setName(e.target.value)} />
        <button className="btn sm primary" disabled={!trimmed}>
          <Plus size={14} /> Save
        </button>
      </form>
    </div>
  );
}
