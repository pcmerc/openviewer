import { ArrowDown, ArrowUp, Eye, EyeOff, RotateCcw } from "lucide-react";
import { useEffect, useRef } from "react";
import { orderedLabels } from "../channels";
import { SENSITIVITIES, type ChannelLayout } from "../prefs";

const EMPTY: ChannelLayout = { order: [], hidden: [], sens: {} };

/** Show, hide, reorder and scale the channels of the current montage. Saved per montage in this browser. */
export default function ChannelsPanel({
  labels,
  layout,
  montageName,
  onChange,
  onClose,
  signals = [],
  hiddenSignals = [],
  onSignals,
}: {
  labels: string[];
  layout?: ChannelLayout;
  montageName: string;
  onChange: (l: ChannelLayout | undefined) => void;
  onClose: () => void;
  /** Signals recorded at another rate (SpO2, respiration): shown or hidden, the same in every montage. */
  signals?: { label: string; unit: string; rate: number }[];
  hiddenSignals?: string[];
  onSignals?: (hidden: string[]) => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const cur = layout ?? EMPTY;
  const ordered = orderedLabels(labels, layout);
  const hidden = new Set(cur.hidden);

  useEffect(() => {
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) onClose();
    };
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    // Defer so the click that opened the panel does not close it.
    const id = setTimeout(() => document.addEventListener("mousedown", onDown));
    window.addEventListener("keydown", onKey);
    return () => {
      clearTimeout(id);
      document.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [onClose]);

  const set = (patch: Partial<ChannelLayout>) => onChange({ ...cur, order: ordered, ...patch });
  const move = (i: number, d: number) => {
    const j = i + d;
    if (j < 0 || j >= ordered.length) return;
    const next = [...ordered];
    [next[i], next[j]] = [next[j], next[i]];
    set({ order: next });
  };
  const toggle = (l: string) => set({ hidden: hidden.has(l) ? cur.hidden.filter((x) => x !== l) : [...cur.hidden, l] });
  const setSens = (l: string, v: number | null) => {
    const sens = { ...cur.sens };
    if (v === null) delete sens[l];
    else sens[l] = v;
    set({ sens });
  };

  return (
    <div className="popover channels-panel" ref={ref} role="dialog" aria-label="Channels">
      <div className="popover-head">
        <div>
          <b>Channels</b>
          <div className="faint" style={{ fontSize: 12 }}>
            {montageName} · {labels.length - hidden.size} of {labels.length} shown
          </div>
        </div>
        <button className="btn sm ghost" title="Show all channels in montage order at the page sensitivity" onClick={() => onChange(undefined)}>
          <RotateCcw size={14} /> Reset
        </button>
      </div>
      <div className="channel-list">
        {ordered.map((l, i) => (
          <div key={l} className={`channel-row ${hidden.has(l) ? "off" : ""}`}>
            <button className="btn ghost icon sm" aria-label={hidden.has(l) ? `Show ${l}` : `Hide ${l}`} title={hidden.has(l) ? "Show" : "Hide"} onClick={() => toggle(l)}>
              {hidden.has(l) ? <EyeOff size={14} /> : <Eye size={14} />}
            </button>
            <span className="mono name">{l}</span>
            <select
              className="select sm"
              aria-label={`Sensitivity for ${l}`}
              value={cur.sens[l] ?? ""}
              onChange={(e) => setSens(l, e.target.value === "" ? null : Number(e.target.value))}
            >
              <option value="">Page</option>
              {SENSITIVITIES.map((s) => (
                <option key={s} value={s}>{s} µV/mm</option>
              ))}
            </select>
            <button className="btn ghost icon sm" aria-label={`Move ${l} up`} disabled={i === 0} onClick={() => move(i, -1)}>
              <ArrowUp size={14} />
            </button>
            <button className="btn ghost icon sm" aria-label={`Move ${l} down`} disabled={i === ordered.length - 1} onClick={() => move(i, 1)}>
              <ArrowDown size={14} />
            </button>
          </div>
        ))}
      </div>
      {signals.length > 0 && (
        <div className="channel-list signals">
          <div className="faint" style={{ fontSize: 11.5, padding: "2px 4px 4px" }}>Other signals, shown under the EEG in their own unit</div>
          {signals.map((s) => {
            const off = hiddenSignals.includes(s.label);
            return (
              <div key={s.label} className={`channel-row ${off ? "off" : ""}`}>
                <button
                  className="btn ghost icon sm" aria-label={off ? `Show ${s.label}` : `Hide ${s.label}`} title={off ? "Show" : "Hide"}
                  onClick={() => onSignals?.(off ? hiddenSignals.filter((x) => x !== s.label) : [...hiddenSignals, s.label])}
                >
                  {off ? <EyeOff size={14} /> : <Eye size={14} />}
                </button>
                <span className="mono name">{s.label}</span>
                <span className="faint" style={{ fontSize: 11.5 }}>{s.unit ? `${s.unit} · ` : ""}{s.rate >= 1 ? `${+s.rate.toFixed(1)} Hz` : `every ${+(1 / s.rate).toFixed(1)} s`}</span>
              </div>
            );
          })}
        </div>
      )}
      <div className="faint" style={{ fontSize: 11.5, padding: "8px 12px" }}>Saved for this montage in this browser.</div>
    </div>
  );
}
