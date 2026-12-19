import { SlidersHorizontal } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import type { Annotation, SeizureBurden, Trends } from "../api";
import { fmtDuration } from "../time";
import { categoryColor, commentColor } from "./ui";

const GUTTER = 92;

// Perceptual colormap stops (dark -> bright), similar to "inferno".
const STOPS: [number, number, number][] = [
  [0, 0, 4], [31, 12, 72], [85, 15, 109], [136, 34, 106], [186, 54, 85], [227, 89, 51], [249, 140, 10], [249, 201, 50], [252, 255, 164],
];
function cmap(x: number): [number, number, number] {
  const v = Math.min(1, Math.max(0, x)) * (STOPS.length - 1);
  const i = Math.min(STOPS.length - 2, Math.floor(v));
  const f = v - i;
  const a = STOPS[i], b = STOPS[i + 1];
  return [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f];
}

function percentile(values: number[], p: number) {
  const s = [...values].sort((a, b) => a - b);
  return s[Math.min(s.length - 1, Math.max(0, Math.floor(p * (s.length - 1))))];
}

/** aEEG semi-log scale: linear 0-10 µV in the lower half, log 10-100 µV in the upper half. */
function aeegY(v: number, top: number, h: number) {
  const f = v <= 10 ? (v / 10) * 0.5 : 0.5 + (Math.log10(Math.min(v, 100)) - 1) * 0.5;
  return top + h - f * h;
}

interface Row {
  key: string;
  group: string; // what the Rows menu shows or hides
  label: string;
  height: number;
  kind: "spec" | "rhythm" | "aeeg" | "ratio" | "asym" | "burden";
}

/** The trend rows a reader can show or hide, in display order. */
export const TREND_GROUPS: { id: string; label: string; hint: string }[] = [
  { id: "fft", label: "FFT spectrogram", hint: "Power by frequency, left and right" },
  { id: "rhythm", label: "Rhythmicity", hint: "Sustained rhythms by frequency: what stands out of the background" },
  { id: "aeeg", label: "aEEG", hint: "Amplitude-integrated EEG" },
  { id: "adr", label: "Alpha/delta ratio", hint: "Falls with slowing" },
  { id: "asym", label: "Asymmetry", hint: "Which side has more power (1–18 Hz)" },
  { id: "suppression", label: "Suppression %", hint: "Share of each epoch below 5 µV" },
  { id: "burden", label: "Seizure burden", hint: "Share of time marked as seizure; shown once seizures are marked" },
];
const SIDE = { left: "#5b8cff", right: "#ff6b6b", all: "#3ccf91" } as const;
const RHYTHM_LO = 4, RHYTHM_HI = 16; // dB above background: below is noise, above is a clear rhythm
const sideName = (k: string) => (k === "left" ? "Left" : k === "right" ? "Right" : "");

export default function TrendsPanel({
  trends,
  windowStart,
  windowLen,
  annotations,
  onSeek,
  burden = null,
  hidden = [],
  onHidden,
  timeLabel,
}: {
  trends: Trends | null;
  windowStart: number;
  windowLen: number;
  annotations: Annotation[];
  onSeek: (t: number) => void;
  burden?: SeizureBurden | null;
  hidden?: string[];
  onHidden?: (groups: string[]) => void;
  timeLabel?: (t: number) => string;
}) {
  const wrap = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const width = useRef(0);
  const [hover, setHover] = useState<{ x: number; y: number } | null>(null);
  const [menu, setMenu] = useState(false);

  const rows: Row[] = useMemo(() => {
    if (!trends) return [];
    const r: Row[] = [];
    for (const k of Object.keys(trends.spectrogram)) r.push({ key: k, group: "fft", label: `FFT ${sideName(k)}`.trim(), height: 56, kind: "spec" });
    for (const k of Object.keys(trends.rhythmicity?.data ?? {})) r.push({ key: k, group: "rhythm", label: `Rhythm ${sideName(k)}`.trim(), height: 48, kind: "rhythm" });
    if (Object.keys(trends.aeeg).length) r.push({ key: "aeeg", group: "aeeg", label: "aEEG", height: 56, kind: "aeeg" });
    if (trends.ratios && Object.keys(trends.ratios.adr ?? {}).length) r.push({ key: "adr", group: "adr", label: "Alpha/Delta", height: 40, kind: "ratio" });
    if (trends.ratios?.asymmetry?.all?.length) r.push({ key: "asym", group: "asym", label: "Asymmetry", height: 40, kind: "asym" });
    if (trends.ratios && Object.keys(trends.ratios.suppression ?? {}).length) r.push({ key: "suppression", group: "suppression", label: "Suppression %", height: 34, kind: "ratio" });
    if (burden && burden.events > 0) r.push({ key: "burden", group: "burden", label: "Sz burden", height: 34, kind: "burden" });
    return r.filter((x) => !hidden.includes(x.group));
  }, [trends, burden, hidden]);
  const height = Math.max(40, rows.reduce((s, r) => s + r.height + 6, 6) + 4);

  // Pre-render spectrograms to offscreen images (one pixel per epoch x frequency bin).
  const images = useMemo(() => {
    if (!trends) return {} as Record<string, HTMLCanvasElement>;
    const all = Object.values(trends.spectrogram).flat(2);
    if (!all.length) return {};
    const lo = percentile(all, 0.05), hi = percentile(all, 0.99);
    const out: Record<string, HTMLCanvasElement> = {};
    for (const [k, cols] of Object.entries(trends.spectrogram)) {
      const nF = trends.freqs.length, nT = cols.length;
      const off = document.createElement("canvas");
      off.width = Math.max(1, nT);
      off.height = Math.max(1, nF);
      const ctx = off.getContext("2d")!;
      const img = ctx.createImageData(off.width, off.height);
      for (let x = 0; x < nT; x++) {
        for (let f = 0; f < nF; f++) {
          const [r, g, b] = cmap((cols[x][f] - lo) / (hi - lo || 1));
          const i = ((nF - 1 - f) * nT + x) * 4;
          img.data[i] = r; img.data[i + 1] = g; img.data[i + 2] = b; img.data[i + 3] = 255;
        }
      }
      ctx.putImageData(img, 0, 0);
      out[k] = off;
    }
    return out;
  }, [trends]);

  // Rhythmicity: black where nothing stands out of the background, bright where a rhythm does.
  const rhythmImages = useMemo(() => {
    const out: Record<string, HTMLCanvasElement> = {};
    const rh = trends?.rhythmicity;
    if (!rh || !rh.freqs.length) return out;
    for (const [k, cols] of Object.entries(rh.data)) {
      const nF = rh.freqs.length, nT = cols.length;
      const off = document.createElement("canvas");
      off.width = Math.max(1, nT);
      off.height = Math.max(1, nF);
      const ctx = off.getContext("2d")!;
      const img = ctx.createImageData(off.width, off.height);
      for (let x = 0; x < nT; x++) {
        for (let f = 0; f < nF; f++) {
          const [r, g, b] = cmap((cols[x][f] - RHYTHM_LO) / (RHYTHM_HI - RHYTHM_LO));
          const i = ((nF - 1 - f) * nT + x) * 4;
          img.data[i] = r; img.data[i + 1] = g; img.data[i + 2] = b; img.data[i + 3] = 255;
        }
      }
      ctx.putImageData(img, 0, 0);
      out[k] = off;
    }
    return out;
  }, [trends]);

  /** The rows with their top edge, as drawn. */
  const layout = () => {
    let y = 6;
    return rows.map((r) => {
      const top = y;
      y += r.height + 6;
      return { ...r, top };
    });
  };

  const draw = () => {
    const c = canvas.current;
    if (!c || !width.current) return;
    const w = width.current;
    const dpr = window.devicePixelRatio || 1;
    c.width = w * dpr;
    c.height = height * dpr;
    c.style.width = `${w}px`;
    c.style.height = `${height}px`;
    const ctx = c.getContext("2d")!;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const cs = getComputedStyle(document.documentElement);
    const v = (n: string) => cs.getPropertyValue(n).trim();
    ctx.fillStyle = v("--eeg-bg");
    ctx.fillRect(0, 0, w, height);
    if (!trends || !trends.times.length) {
      ctx.fillStyle = v("--eeg-label");
      ctx.font = `500 12px ${v("--font")}`;
      ctx.textAlign = "center";
      ctx.fillText(trends ? "Not enough data for trends yet" : "Computing trends…", w / 2, height / 2);
      return;
    }
    const plotW = w - GUTTER - 8;
    const dur = Math.max(trends.duration, 1);
    const xOf = (t: number) => GUTTER + (t / dur) * plotW;
    let y = 6;
    ctx.font = `600 11px ${v("--font")}`;
    ctx.textBaseline = "middle";
    const t0 = trends.times[0] - trends.epoch_seconds / 2;
    const tEnd = trends.times[trends.times.length - 1] + trends.epoch_seconds / 2;
    for (const row of rows) {
      ctx.fillStyle = v("--eeg-label");
      ctx.textAlign = "right";
      ctx.fillText(row.label, GUTTER - 12, y + row.height / 2);
      ctx.fillStyle = v("--surface-2");
      ctx.fillRect(GUTTER, y, plotW, row.height);
      if (row.kind === "spec" && images[row.key]) {
        ctx.imageSmoothingEnabled = true;
        ctx.drawImage(images[row.key], xOf(t0), y, xOf(tEnd) - xOf(t0), row.height);
      } else if (row.kind === "rhythm" && rhythmImages[row.key]) {
        ctx.imageSmoothingEnabled = true;
        ctx.drawImage(rhythmImages[row.key], xOf(t0), y, xOf(tEnd) - xOf(t0), row.height);
      } else if (row.kind === "asym" && trends.ratios?.asymmetry?.all) {
        // Above the middle line: more power on the right. Below: more on the left.
        const vals = trends.ratios.asymmetry.all;
        const mid = y + row.height / 2, half = row.height / 2 - 2;
        for (const [sign, color] of [[1, SIDE.right], [-1, SIDE.left]] as const) {
          ctx.fillStyle = color + "aa";
          ctx.beginPath();
          ctx.moveTo(xOf(trends.times[0]), mid);
          vals.forEach((val, i) => ctx.lineTo(xOf(trends.times[i]), mid - Math.max(0, sign * val) * sign * half));
          ctx.lineTo(xOf(trends.times[vals.length - 1]), mid);
          ctx.fill();
        }
        ctx.strokeStyle = v("--eeg-grid-major");
        ctx.beginPath();
        ctx.moveTo(GUTTER, Math.round(mid) + 0.5);
        ctx.lineTo(GUTTER + plotW, Math.round(mid) + 0.5);
        ctx.stroke();
        ctx.fillStyle = v("--eeg-label");
        ctx.textAlign = "left";
        ctx.font = `600 9px ${v("--font")}`;
        ctx.fillText("R", GUTTER + 3, y + 7);
        ctx.fillText("L", GUTTER + 3, y + row.height - 6);
        ctx.font = `600 11px ${v("--font")}`;
      } else if (row.kind === "burden" && burden) {
        const color = categoryColor("Seizure");
        ctx.fillStyle = color + "99";
        burden.burden.forEach((pct, i) => {
          if (pct <= 0) return;
          const a = xOf(i * burden.bin_seconds), b = xOf(Math.min(dur, (i + 1) * burden.bin_seconds));
          const hh = Math.max(2, (pct / 100) * (row.height - 6));
          ctx.fillRect(a + 1, y + row.height - 5 - hh, Math.max(1, b - a - 2), hh);
        });
        // The marked seizures themselves, along the bottom of the row.
        ctx.fillStyle = color;
        for (const [s0, s1] of burden.intervals) ctx.fillRect(xOf(s0), y + row.height - 4, Math.max(2, xOf(s1) - xOf(s0)), 4);
        ctx.fillStyle = v("--eeg-label");
        ctx.textAlign = "right";
        ctx.fillText(
          `${burden.events} seizure${burden.events === 1 ? "" : "s"} · ${fmtDuration(burden.seconds)} · ${burden.percent}% of the recording`,
          GUTTER + plotW - 6, y + 9,
        );
      } else if (row.kind === "aeeg") {
        const colors: Record<string, string> = SIDE;
        for (const [side, band] of Object.entries(trends.aeeg)) {
          ctx.fillStyle = colors[side] + "88";
          ctx.beginPath();
          trends.times.forEach((t, i) => (i ? ctx.lineTo(xOf(t), aeegY(band.max[i], y, row.height)) : ctx.moveTo(xOf(t), aeegY(band.max[i], y, row.height))));
          for (let i = trends.times.length - 1; i >= 0; i--) ctx.lineTo(xOf(trends.times[i]), aeegY(band.min[i], y, row.height));
          ctx.fill();
        }
        ctx.strokeStyle = v("--eeg-grid-major");
        for (const ref of [5, 10, 25, 50]) {
          const yy = Math.round(aeegY(ref, y, row.height)) + 0.5;
          ctx.beginPath();
          ctx.moveTo(GUTTER, yy);
          ctx.lineTo(GUTTER + plotW, yy);
          ctx.stroke();
        }
      } else if (row.kind === "ratio" && trends.ratios) {
        const series = (trends.ratios as Record<string, Record<string, number[]>>)[row.key] ?? {};
        const colors: Record<string, string> = SIDE;
        const maxV = row.key === "suppression" ? 100 : Math.max(1, ...Object.values(series).flat());
        for (const [side, vals] of Object.entries(series)) {
          ctx.strokeStyle = colors[side] ?? "#3ccf91";
          ctx.lineWidth = 1.4;
          ctx.beginPath();
          vals.forEach((val, i) => {
            const yy = y + row.height - (Math.min(val, maxV) / maxV) * (row.height - 4) - 2;
            if (i) ctx.lineTo(xOf(trends.times[i]), yy);
            else ctx.moveTo(xOf(trends.times[i]), yy);
          });
          ctx.stroke();
        }
      }
      y += row.height + 6;
    }
    // comment ticks
    for (const a of annotations) {
      ctx.fillStyle = commentColor(a);
      ctx.fillRect(Math.round(xOf(a.onset)), 0, 2, height);
    }
    // current window
    const x0 = xOf(windowStart), x1 = Math.max(x0 + 2, xOf(windowStart + windowLen));
    ctx.fillStyle = "rgba(255,255,255,0.14)";
    ctx.fillRect(x0, 0, x1 - x0, height);
    ctx.strokeStyle = v("--accent");
    ctx.lineWidth = 1.5;
    ctx.strokeRect(x0 + 0.5, 1, x1 - x0, height - 2);
    // the time under the pointer
    if (hover && hover.x >= GUTTER && hover.x <= GUTTER + plotW) {
      ctx.strokeStyle = v("--eeg-label");
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(Math.round(hover.x) + 0.5, 0);
      ctx.lineTo(Math.round(hover.x) + 0.5, height);
      ctx.stroke();
    }
  };

  /** What the pointer is over: the time, and that row's values there. */
  const tip = (() => {
    if (!hover || !trends || !trends.times.length || !width.current) return null;
    const plotW = width.current - GUTTER - 8;
    if (hover.x < GUTTER || hover.x > GUTTER + plotW) return null;
    const t = ((hover.x - GUTTER) / plotW) * Math.max(trends.duration, 1);
    const row = layout().find((r) => hover.y >= r.top && hover.y <= r.top + r.height);
    // nearest epoch
    let i = 0;
    for (let k = 1; k < trends.times.length; k++) if (Math.abs(trends.times[k] - t) < Math.abs(trends.times[i] - t)) i = k;
    const parts: { color?: string; text: string }[] = [];
    const freqAt = (freqs: number[], r: { top: number; height: number }) =>
      freqs[Math.min(freqs.length - 1, Math.max(0, Math.round((1 - (hover.y - r.top) / r.height) * (freqs.length - 1))))];
    const sides = (o: Record<string, number[]> | undefined, fmt: (n: number) => string) => {
      for (const [k, vals] of Object.entries(o ?? {})) if (vals[i] !== undefined) parts.push({ color: SIDE[k as keyof typeof SIDE], text: `${sideName(k) || "All"} ${fmt(vals[i])}` });
    };
    if (row?.kind === "spec") parts.push({ text: `${freqAt(trends.freqs, row).toFixed(1)} Hz` });
    else if (row?.kind === "rhythm" && trends.rhythmicity) {
      const f = freqAt(trends.rhythmicity.freqs, row);
      const db = trends.rhythmicity.data[row.key]?.[i]?.[trends.rhythmicity.freqs.indexOf(f)] ?? 0;
      parts.push({ text: `${f.toFixed(1)} Hz · ${db < RHYTHM_LO ? "no clear rhythm" : `${db.toFixed(0)} dB above background`}` });
    } else if (row?.kind === "aeeg") {
      for (const [k, band] of Object.entries(trends.aeeg)) parts.push({ color: SIDE[k as keyof typeof SIDE], text: `${sideName(k)} ${band.min[i]?.toFixed(0)}–${band.max[i]?.toFixed(0)} µV` });
    } else if (row?.key === "adr") sides(trends.ratios?.adr, (n) => n.toFixed(2));
    else if (row?.key === "suppression") sides(trends.ratios?.suppression, (n) => `${n.toFixed(0)}%`);
    else if (row?.kind === "asym") {
      const a = trends.ratios?.asymmetry?.all?.[i] ?? 0;
      const pct = Math.round(Math.abs(a) * 100);
      parts.push(pct < 5 ? { text: "Symmetric" } : { color: a > 0 ? SIDE.right : SIDE.left, text: `${pct}% more power on the ${a > 0 ? "right" : "left"}` });
    } else if (row?.kind === "burden" && burden) {
      const b = Math.min(burden.burden.length - 1, Math.floor(t / burden.bin_seconds));
      parts.push({ color: categoryColor("Seizure"), text: `${burden.burden[b] ?? 0}% of these ${fmtDuration(burden.bin_seconds)} · worst hour ${fmtDuration(burden.worst_hour_seconds)}` });
    }
    return { left: Math.min(hover.x + 10, width.current - 230), top: Math.max(2, Math.min(hover.y - 26, height - 24)), time: timeLabel ? timeLabel(t) : fmtDuration(t), parts };
  })();

  useEffect(() => {
    const el = wrap.current!;
    const ro = new ResizeObserver(() => {
      width.current = Math.floor(el.getBoundingClientRect().width);
      draw();
    });
    ro.observe(el);
    return () => ro.disconnect();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(draw);

  return (
    <div
      className="trends"
      ref={wrap}
      style={{ height, cursor: "pointer" }}
      onPointerMove={(e) => {
        if (e.pointerType === "touch") return;
        const r = wrap.current!.getBoundingClientRect();
        setHover({ x: e.clientX - r.left, y: e.clientY - r.top });
      }}
      onPointerLeave={() => setHover(null)}
      onClick={(e) => {
        if (!trends) return;
        const r = wrap.current!.getBoundingClientRect();
        const x = e.clientX - r.left - GUTTER;
        if (x < 0) return;
        onSeek((x / (r.width - GUTTER - 8)) * trends.duration);
      }}
    >
      <canvas ref={canvas} role="img" aria-label="Quantitative EEG trends" />
      {tip && !menu && (
        <div className="trends-tip" style={{ left: tip.left, top: tip.top }}>
          <span className="mono">{tip.time}</span>
          {tip.parts.map((p, i) => (
            <span key={i}>{p.color && <i style={{ background: p.color }} />}{p.text}</span>
          ))}
        </div>
      )}
      {onHidden && (
        <div className="trends-menu" onClick={(e) => e.stopPropagation()} onPointerMove={(e) => e.stopPropagation()}>
          <button className={`btn ghost icon sm ${menu ? "active" : ""}`} title="Choose trend rows" aria-label="Choose trend rows" aria-expanded={menu} onClick={() => setMenu((m) => !m)}>
            <SlidersHorizontal size={13} />
          </button>
          {menu && (
            <div className="popover trends-rows" role="dialog" aria-label="Trend rows">
              {TREND_GROUPS.map((g) => (
                <label key={g.id} title={g.hint}>
                  <input
                    type="checkbox"
                    checked={!hidden.includes(g.id)}
                    onChange={(e) => onHidden(e.target.checked ? hidden.filter((x) => x !== g.id) : [...hidden, g.id])}
                  />
                  <span>{g.label}</span>
                </label>
              ))}
              <span className="faint">Left is blue, right is red.</span>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
