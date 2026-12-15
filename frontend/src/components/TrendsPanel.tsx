import { useEffect, useMemo, useRef } from "react";
import type { Annotation, Trends } from "../api";
import { commentColor } from "./ui";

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
  label: string;
  height: number;
  kind: "spec" | "aeeg" | "ratio";
}

export default function TrendsPanel({
  trends,
  windowStart,
  windowLen,
  annotations,
  onSeek,
}: {
  trends: Trends | null;
  windowStart: number;
  windowLen: number;
  annotations: Annotation[];
  onSeek: (t: number) => void;
}) {
  const wrap = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const width = useRef(0);

  const rows: Row[] = useMemo(() => {
    if (!trends) return [];
    const r: Row[] = [];
    for (const k of Object.keys(trends.spectrogram)) r.push({ key: k, label: `FFT ${k === "all" ? "" : k === "left" ? "Left" : "Right"}`.trim(), height: 56, kind: "spec" });
    if (Object.keys(trends.aeeg).length) r.push({ key: "aeeg", label: "aEEG", height: 56, kind: "aeeg" });
    if (trends.ratios && Object.keys(trends.ratios.adr ?? {}).length) r.push({ key: "adr", label: "Alpha/Delta", height: 40, kind: "ratio" });
    if (trends.ratios && Object.keys(trends.ratios.suppression ?? {}).length) r.push({ key: "suppression", label: "Suppression %", height: 34, kind: "ratio" });
    return r;
  }, [trends]);
  const height = rows.reduce((s, r) => s + r.height + 6, 6) + 4;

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
      } else if (row.kind === "aeeg") {
        const colors: Record<string, string> = { left: "#5b8cff", right: "#ff6b6b" };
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
        const colors: Record<string, string> = { left: "#5b8cff", right: "#ff6b6b", all: "#3ccf91" };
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
  };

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
      onClick={(e) => {
        if (!trends) return;
        const r = wrap.current!.getBoundingClientRect();
        const x = e.clientX - r.left - GUTTER;
        if (x < 0) return;
        onSeek((x / (r.width - GUTTER - 8)) * trends.duration);
      }}
    >
      <canvas ref={canvas} role="img" aria-label="Quantitative EEG trends" />
    </div>
  );
}
