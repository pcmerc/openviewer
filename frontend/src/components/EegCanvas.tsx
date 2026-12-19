import { useEffect, useRef, useState } from "react";
import type { Annotation, Detection, ExtraData, StudyDetail, WindowData } from "../api";
import { channelGroup, channelList, layoutRows, markRows, type ChannelGroup } from "../channels";
import type { ChannelLayout } from "../prefs";
import { fmtTime } from "../time";
import { commentColor, markLabel } from "./ui";

const GUTTER = 92;
const AXIS = 26;
const PX_PER_MM = 96 / 25.4;

export interface EegView {
  t: number; // window start (s)
  timebase: number; // seconds visible
  sensitivity: number; // µV/mm
  showGrid: boolean;
  showCalibration: boolean;
  timeFormat: "clock" | "elapsed";
  traceColors: "single" | "hemisphere";
}

/** Colours the painter uses; read from the theme on screen, fixed for print snapshots. */
interface Palette {
  bg: string;
  trace: string;
  grid: string;
  major: string;
  label: string;
  accent: string;
  surface: string;
  text: string;
  axis: string;
  border: string;
  groups: Record<ChannelGroup, string>;
  candidate: string; // automated candidates (status "warning" amber)
}

const PRINT: Palette = {
  bg: "#ffffff", trace: "#111111", grid: "#ececec", major: "#cfcfcf", label: "#333333", accent: "#1d4ed8",
  surface: "#ffffff", text: "#111111", axis: "#f5f5f5", border: "#cccccc",
  groups: { left: "#1d4ed8", right: "#c62828", mid: "#111111", other: "#2e7d32" },
  candidate: "#b45309",
};

/** Options for a snapshot of what is on screen. */
export interface SnapshotOptions {
  print: boolean; // white background, dark traces
  scale: number; // pixel density
}
export type SnapshotFn = (o: SnapshotOptions) => HTMLCanvasElement | null;

interface Props {
  study: StudyDetail;
  view: EegView;
  viewRef: React.RefObject<EegView>; // live view for rAF-driven playback
  getChunk: (k: number) => WindowData | undefined;
  version: number;
  annotations: Annotation[];
  cursor: number | null;
  onPick: (t: number, label?: string) => void; // the time, and the channel row that was clicked
  onSize: (plotWidth: number) => void;
  drawTick: number;
  layout?: ChannelLayout;
  onLabels?: (labels: string[]) => void;
  snapRef?: React.RefObject<SnapshotFn | null>;
  detections?: Detection[]; // open candidates, drawn as dashed markers
  onMeasure?: (m: { tA: number; tB: number } | null) => void;
  /** The recording time the video window shows, drawn as a line (not part of snapshots). */
  videoTime?: React.RefObject<(() => number) | null>;
  /** Touch gestures. Swipe: 1 = next page. Pinch: 1 = fingers apart (zoom in), sideways for time, up-down for amplitude. */
  onSwipe?: (dir: 1 | -1) => void;
  onPinch?: (axis: "time" | "amp", dir: 1 | -1) => void;
  onHold?: (t: number) => void; // tap and hold
  /** Touch: a one-finger drag measures (as a mouse drag does) instead of turning the page. */
  measuring?: boolean;
  /** Extra signals (SpO2, respiration...) not to show, by label. */
  hiddenSignals?: string[];
}

const HOLD_MS = 550;
const SWIPE_PX = 50;
const SLOP_PX = 10;
const GRAB_PX = 30; // how near a caliper corner a finger must land to move it

/** A caliper measurement on one channel, kept in time and µV so it survives zoom and resize. */
interface Measure {
  label: string;
  tA: number;
  vA: number;
  tB: number;
  vB: number;
}

interface GeomRow {
  label: string;
  base: number; // y of the value 0
  scale: number; // px per unit, negative-up for EEG
  unit?: string; // set for an extra signal
  top: number;
  h: number;
}

/** The row under a y position (the nearest one above or below the rows). */
function rowUnder(rows: GeomRow[], y: number): GeomRow | undefined {
  return rows.find((r) => y < r.top + r.h) ?? rows[rows.length - 1];
}

/** A round step for an axis of about ``span`` in a few steps. */
function niceStep(span: number): number {
  const raw = span / 4;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const f = raw / mag;
  return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10) * mag;
}

/**
 * The value range an extra signal's row covers, from the data loaded around
 * the page. A percentage (SpO2) is shown on 90 to 100 unless it goes lower,
 * so ordinary noise near 97 % is not blown up to look like a change.
 */
function extraRange(parts: ExtraData[], unit: string): [number, number] {
  let lo = Infinity, hi = -Infinity;
  for (const e of parts)
    for (let i = 0; i < e.values.length; i++) {
      const x = e.values[i];
      if (x < lo) lo = x;
      if (x > hi) hi = x;
    }
  if (!isFinite(lo)) return [0, 1];
  if (unit === "%" && lo >= 0 && hi <= 100) return [Math.min(90, Math.floor(lo / 5) * 5), 100];
  const step = niceStep(Math.max(hi - lo, Math.abs(hi) * 0.02, 1e-6));
  lo = Math.floor(lo / step) * step;
  hi = Math.ceil(hi / step) * step;
  return hi > lo ? [lo, hi] : [lo, lo + step];
}

const fmtVal = (x: number) => (Math.abs(x) >= 100 || Number.isInteger(x) ? String(Math.round(x)) : Math.abs(x) >= 10 ? x.toFixed(1) : x.toFixed(2));

function fmtDt(s: number): string {
  return s >= 1 ? `${s.toFixed(2)} s` : `${Math.round(s * 1000)} ms`;
}

function css(name: string) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

function screenPalette(): Palette {
  const dark = document.documentElement.dataset.theme !== "light";
  return {
    bg: css("--eeg-bg"), trace: css("--eeg-trace"), grid: css("--eeg-grid"), major: css("--eeg-grid-major"), label: css("--eeg-label"),
    accent: css("--accent"), surface: css("--surface"), text: css("--text"), axis: css("--bg-2"), border: css("--border"),
    groups: dark
      ? { left: "#7fa6ff", right: "#ff8f8f", mid: css("--eeg-trace"), other: "#5fd6a0" }
      : { left: "#1d4ed8", right: "#c62828", mid: css("--eeg-trace"), other: "#2e7d32" },
    candidate: dark ? "#fbb315" : "#b45309",
  };
}

export default function EegCanvas({ study, view, viewRef, getChunk, version, annotations, cursor, onPick, onSize, drawTick, layout, onLabels, snapRef, detections, onMeasure, videoTime, onSwipe, onPinch, onHold, measuring, hiddenSignals }: Props) {
  const wrap = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const size = useRef({ w: 0, h: 0 });
  const [measure, setMeasure] = useState<Measure | null>(null);
  // Geometry of the last draw, used to turn mouse positions into time, channel and µV.
  // An extra signal's row carries its unit; an EEG row is in µV.
  const geom = useRef<{ rows: GeomRow[]; plotH: number }>({ rows: [], plotH: 0 });
  const lastLabels = useRef("");
  // While a finger drags a caliper corner: guide lines through it, since the finger hides the point.
  const guide = useRef<{ x: number; y: number } | null>(null);

  useEffect(() => {
    onMeasure?.(measure ? { tA: Math.min(measure.tA, measure.tB), tB: Math.max(measure.tA, measure.tB) } : null);
  }, [measure]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setMeasure(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  useEffect(() => {
    const el = wrap.current!;
    const ro = new ResizeObserver(() => {
      const r = el.getBoundingClientRect();
      size.current = { w: Math.floor(r.width), h: Math.floor(r.height) };
      const dpr = window.devicePixelRatio || 1;
      const c = canvas.current!;
      c.width = size.current.w * dpr;
      c.height = size.current.h * dpr;
      c.style.width = `${size.current.w}px`;
      c.style.height = `${size.current.h}px`;
      onSize(Math.max(100, size.current.w - GUTTER));
      draw();
    });
    ro.observe(el);
    return () => ro.disconnect();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const draw = () => {
    const c = canvas.current;
    if (!c || !size.current.w) return;
    const dpr = window.devicePixelRatio || 1;
    const ctx = c.getContext("2d")!;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const v = viewRef.current ?? view;
    const pal = screenPalette();
    paint(ctx, size.current.w, size.current.h, v, pal);
    if (guide.current) {
      // Lines through the caliper corner under the finger (not part of snapshots).
      const gx = Math.round(guide.current.x) + 0.5, gy = Math.round(guide.current.y) + 0.5;
      ctx.save();
      ctx.strokeStyle = pal.accent;
      ctx.globalAlpha = 0.55;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(gx, 0);
      ctx.lineTo(gx, geom.current.plotH);
      ctx.moveTo(GUTTER, gy);
      ctx.lineTo(size.current.w, gy);
      ctx.stroke();
      ctx.restore();
    }
    const vt = videoTime?.current?.();
    if (vt === undefined || vt < v.t - 1e-6 || vt > v.t + v.timebase) return;
    // Where the video is: a solid line with a small flag, in its own colour.
    const x = Math.round(GUTTER + ((vt - v.t) / v.timebase) * (size.current.w - GUTTER)) + 0.5;
    ctx.strokeStyle = ctx.fillStyle = css("--video");
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(x, 0);
    ctx.lineTo(x, geom.current.plotH);
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(x, 0);
    ctx.lineTo(x + 8, 5);
    ctx.lineTo(x, 10);
    ctx.fill();
  };

  if (snapRef)
    snapRef.current = ({ print, scale }) => {
      const { w, h } = size.current;
      if (!w) return null;
      const out = document.createElement("canvas");
      out.width = Math.round(w * scale);
      out.height = Math.round(h * scale);
      const ctx = out.getContext("2d")!;
      ctx.setTransform(scale, 0, 0, scale, 0, 0);
      // Scale bars are always part of a snapshot.
      paint(ctx, w, h, { ...(viewRef.current ?? view), showCalibration: true }, print ? PRINT : screenPalette());
      return out;
    };

  const paint = (ctx: CanvasRenderingContext2D, w: number, h: number, v: EegView, pal: Palette) => {
    const { bg, trace, grid, major, label } = pal;
    const traceOf = (lbl: string) => (v.traceColors === "hemisphere" ? pal.groups[channelGroup(lbl)] : trace);
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, w, h);

    const plotW = w - GUTTER;
    const plotH = h - AXIS;
    const pxPerSec = plotW / v.timebase;
    const t0 = v.t, t1 = v.t + v.timebase;
    const xOf = (t: number) => GUTTER + (t - t0) * pxPerSec;

    // comment spans (behind traces)
    for (const a of annotations) {
      const end = a.onset + Math.max(a.duration, 0);
      if (end < t0 || a.onset > t1) continue;
      const col = commentColor(a);
      if (a.duration > 0) {
        ctx.fillStyle = col + "1c";
        ctx.fillRect(Math.max(GUTTER, xOf(a.onset)), 0, Math.min(xOf(end), w) - Math.max(GUTTER, xOf(a.onset)), plotH);
      }
    }

    // grid
    if (v.showGrid) {
      const minor = pxPerSec >= 80 ? 0.2 : pxPerSec >= 25 ? 1 : 5;
      for (let s = Math.ceil(t0 / minor) * minor; s <= t1; s += minor) {
        const isMajor = Math.abs(s - Math.round(s)) < 1e-6 && (minor < 1 || Math.round(s) % (minor >= 5 ? 10 : 1) === 0);
        ctx.strokeStyle = isMajor ? major : grid;
        ctx.lineWidth = 1;
        const x = Math.round(xOf(s)) + 0.5;
        ctx.beginPath();
        ctx.moveTo(x, 0);
        ctx.lineTo(x, plotH);
        ctx.stroke();
      }
    }

    const k0 = Math.floor(t0 / v.timebase);
    const chunks = [getChunk(k0), getChunk(k0 + 1)];
    const labels = chunks.find(Boolean)?.labels ?? [];
    const joined = labels.join("\u0000");
    if (labels.length && joined !== lastLabels.current) {
      lastLabels.current = joined;
      queueMicrotask(() => onLabels?.(labels));
    }
    const rows = layoutRows(labels, layout);
    // Signals at another rate (SpO2, respiration) get rows of their own under the EEG.
    const hiddenSig = new Set(hiddenSignals ?? []);
    const extras = (chunks.find(Boolean)?.extra ?? []).map((e, j) => ({ e, j })).filter(({ e }) => !hiddenSig.has(e.label)).map(({ e, j }, k) => {
      const parts = chunks.flatMap((c) => (c?.extra[j] ? [c.extra[j]] : []));
      return { label: e.label, unit: e.unit, parts, range: extraRange(parts, e.unit), k: rows.length + k };
    });
    // An extra row is tall enough to read its scale, as long as the EEG keeps most of the page.
    const extraH = extras.length ? Math.min(Math.max(34, plotH * 0.07), (plotH * (rows.length ? 0.4 : 1)) / extras.length) : 0;
    const eegH = plotH - extraH * extras.length;
    const rowH = eegH / Math.max(1, rows.length);
    const scaleOf = (r: { sens: number | null }) => PX_PER_MM / (r.sens ?? v.sensitivity); // px per µV
    // An extra row maps its range onto the middle 70 % of the row, larger values up.
    const extraGeom = extras.map((x, q) => {
      const top = eegH + q * extraH;
      const scale = -(extraH * 0.7) / (x.range[1] - x.range[0]);
      return { label: x.label, unit: x.unit || " ", scale, base: top + extraH * 0.85 - x.range[0] * scale, top, h: extraH };
    });
    const rowBox = (k: number) => (k < rows.length ? { top: k * rowH, h: rowH } : { top: eegH + (k - rows.length) * extraH, h: extraH });
    geom.current = {
      rows: [...rows.map((r, k) => ({ label: r.label, base: rowH * (k + 0.5), scale: scaleOf(r), top: k * rowH, h: rowH })), ...extraGeom],
      plotH,
    };

    // labels + baselines
    ctx.textBaseline = "middle";
    for (let k = 0; k < rows.length; k++) {
      const y = rowH * (k + 0.5);
      ctx.fillStyle = label;
      ctx.textAlign = "right";
      ctx.font = `600 11.5px ${css("--font")}`;
      if (rows[k].sens !== null && rowH >= 22) {
        ctx.fillText(rows[k].label, GUTTER - 12, y - 6);
        ctx.font = `500 9.5px ${css("--font")}`;
        ctx.fillStyle = pal.accent;
        ctx.fillText(`${rows[k].sens} µV/mm`, GUTTER - 12, y + 7);
      } else {
        // Too little room for a second line: mark a sensitivity override by colour.
        if (rows[k].sens !== null) ctx.fillStyle = pal.accent;
        ctx.fillText(rows[k].label, GUTTER - 12, y);
      }
    }
    for (let q = 0; q < extras.length; q++) {
      const x = extras[q], g = extraGeom[q];
      const y = g.top + g.h / 2;
      ctx.fillStyle = label;
      ctx.textAlign = "right";
      ctx.font = `600 11.5px ${css("--font")}`;
      const scaleText = `${fmtVal(x.range[0])}–${fmtVal(x.range[1])}${x.unit ? ` ${x.unit}` : ""}`;
      if (g.h >= 26) {
        ctx.fillText(x.label.slice(0, 11), GUTTER - 12, y - 6);
        ctx.font = `500 9.5px ${css("--font")}`;
        ctx.fillText(scaleText, GUTTER - 12, y + 7);
      } else {
        ctx.fillText(x.label.slice(0, 11), GUTTER - 12, y);
      }
      // A rule above each of the other signals, so they read as their own strips.
      ctx.strokeStyle = major;
      ctx.beginPath();
      ctx.moveTo(0, Math.round(g.top) + 0.5);
      ctx.lineTo(w, Math.round(g.top) + 0.5);
      ctx.stroke();
    }
    ctx.strokeStyle = major;
    ctx.beginPath();
    ctx.moveTo(GUTTER + 0.5, 0);
    ctx.lineTo(GUTTER + 0.5, plotH);
    ctx.stroke();

    // traces (kept out of the strips of the other signals)
    ctx.save();
    ctx.beginPath();
    ctx.rect(GUTTER, 0, plotW, extras.length ? eegH : plotH);
    ctx.clip();
    ctx.strokeStyle = trace;
    ctx.lineWidth = 1;
    ctx.lineJoin = "round";
    for (const d of chunks) {
      if (!d || !d.points) continue;
      const fs = d.sampling_rate;
      const cStart = d.start_sample / fs;
      const cDur = d.n_samples / fs;
      const P = d.points;
      const timeAt = d.decimated
        ? (i: number) => cStart + ((Math.floor(i / 2) + 0.5) / (P / 2)) * cDur
        : (i: number) => cStart + i / fs;
      // visible index range
      let i0 = 0, i1 = P - 1;
      if (!d.decimated) {
        i0 = Math.max(0, Math.floor((t0 - cStart) * fs) - 1);
        i1 = Math.min(P - 1, Math.ceil((t1 - cStart) * fs) + 1);
      }
      if (i1 <= i0) continue;
      for (let k = 0; k < rows.length; k++) {
        const arr = d.channels[rows[k].i];
        if (!arr) continue;
        const base = rowH * (k + 0.5);
        const scale = scaleOf(rows[k]);
        ctx.strokeStyle = traceOf(rows[k].label);
        ctx.beginPath();
        for (let i = i0; i <= i1; i++) {
          const x = xOf(timeAt(i));
          const y = base + arr[i] * scale; // EEG convention: negative up
          if (i === i0) ctx.moveTo(x, y);
          else ctx.lineTo(x, y);
        }
        ctx.stroke();
      }
    }
    ctx.restore();
    // extra signals: each at its own rate, on its own scale
    ctx.save();
    ctx.strokeStyle = pal.groups.other;
    ctx.lineWidth = 1.25;
    ctx.lineJoin = "round";
    for (let q = 0; q < extras.length; q++) {
      const g = extraGeom[q];
      ctx.restore();
      ctx.save();
      ctx.beginPath();
      ctx.rect(GUTTER, g.top + 1, plotW, g.h - 1);
      ctx.clip();
      ctx.strokeStyle = pal.groups.other;
      ctx.lineWidth = 1.25;
      ctx.lineJoin = "round";
      ctx.beginPath();
      let pen = false;
      for (const e of extras[q].parts) {
        if (!e.points) continue;
        const cStart = e.start_sample / e.rate, cDur = e.n_samples / e.rate;
        const timeAt = e.decimated
          ? (i: number) => cStart + ((Math.floor(i / 2) + 0.5) / (e.points / 2)) * cDur
          : (i: number) => cStart + i / e.rate;
        for (let i = 0; i < e.points; i++) {
          const tt = timeAt(i);
          if (tt < t0 - 2 / e.rate - cDur / e.points || tt > t1 + 2 / e.rate + cDur / e.points) continue;
          const x = xOf(tt), y = g.base + e.values[i] * g.scale;
          if (pen) ctx.lineTo(x, y);
          else ctx.moveTo(x, y);
          pen = true;
        }
      }
      ctx.stroke();
    }
    ctx.restore();

    // comment markers
    ctx.font = `600 11px ${css("--font")}`;
    const rowLabels = [...rows.map((r) => r.label), ...extras.map((x) => x.label)];
    for (const a of annotations) {
      // A mark about particular channels is drawn on those rows: a band over
      // its duration and a heavy line at its start. The thin line through the
      // other rows only shows where in time it is.
      const on = a.channels?.length ? markRows(a.channels, rowLabels) : null;
      const col = commentColor(a);
      if (on && a.duration > 0 && a.onset + a.duration > t0 && a.onset < t1) {
        const xa = Math.max(GUTTER, xOf(a.onset)), xb = Math.min(w, xOf(a.onset + a.duration));
        ctx.fillStyle = col + "2e";
        for (const k of on) ctx.fillRect(xa, rowBox(k).top, Math.max(1, xb - xa), rowBox(k).h);
      }
      if (a.onset < t0 || a.onset > t1) continue;
      const x = Math.round(xOf(a.onset)) + 0.5;
      ctx.strokeStyle = col;
      ctx.lineWidth = 1.5;
      ctx.setLineDash([]);
      if (on) {
        ctx.globalAlpha = 0.35;
        ctx.lineWidth = 1;
      }
      ctx.beginPath();
      ctx.moveTo(x, 0);
      ctx.lineTo(x, plotH);
      ctx.stroke();
      ctx.globalAlpha = 1;
      if (on) {
        ctx.lineWidth = 3;
        ctx.beginPath();
        for (const k of on) {
          ctx.moveTo(x, rowBox(k).top + 1);
          ctx.lineTo(x, rowBox(k).top + rowBox(k).h - 1);
        }
        ctx.stroke();
      }
      const chans = channelList(a.channels, 2);
      const text = (chans ? `${markLabel(a).slice(0, 30)} · ${chans}` : markLabel(a)).slice(0, 48);
      const tw = ctx.measureText(text).width + 14;
      ctx.fillStyle = col;
      ctx.beginPath();
      ctx.roundRect(x, 6, tw, 20, [0, 6, 6, 0]);
      ctx.fill();
      ctx.fillStyle = "#0b0f18";
      ctx.textAlign = "left";
      ctx.fillText(text, x + 7, 16.5);
    }

    // automated candidates: dashed, so they never read as a reader's finding
    if (detections?.length) {
      const cand = pal.candidate;
      ctx.save();
      ctx.font = `600 10.5px ${css("--font")}`;
      ctx.setLineDash([3, 4]);
      ctx.lineWidth = 1;
      for (const d of detections) {
        const end = d.onset + d.duration;
        if (end < t0 || d.onset > t1) continue;
        const xa = Math.max(GUTTER, xOf(d.onset)), xb = Math.min(w, xOf(end));
        ctx.strokeStyle = cand;
        if (d.kind === "seizure") {
          ctx.fillStyle = cand + "14";
          ctx.fillRect(xa, 0, Math.max(1, xb - xa), plotH);
          ctx.strokeRect(Math.round(xa) + 0.5, 30.5, Math.max(1, xb - xa - 1), plotH - 31);
        } else {
          const x = Math.round(xOf(d.onset)) + 0.5;
          ctx.beginPath();
          ctx.moveTo(x, 30);
          ctx.lineTo(x, plotH);
          ctx.stroke();
        }
        if (d.onset >= t0) {
          const text = d.kind === "spike" ? "Spike?" : "Seizure?";
          const tw = ctx.measureText(text).width + 12;
          const x = Math.round(xOf(d.onset)) + 0.5;
          ctx.fillStyle = pal.bg;
          ctx.fillRect(x, 31, tw, 16);
          ctx.strokeRect(x, 31, tw, 16);
          ctx.fillStyle = pal.text;
          ctx.textAlign = "left";
          ctx.fillText(text, x + 6, 39.5);
        }
      }
      ctx.restore();
    }

    // cursor
    if (cursor !== null && cursor >= t0 && cursor <= t1) {
      const x = Math.round(xOf(cursor)) + 0.5;
      ctx.strokeStyle = pal.accent;
      ctx.setLineDash([4, 4]);
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(x, 0);
      ctx.lineTo(x, plotH);
      ctx.stroke();
      ctx.setLineDash([]);
    }

    // caliper measurement
    const mrow = measure && geom.current.rows.find((r) => r.label === measure.label);
    if (measure && mrow) {
      const xA = xOf(measure.tA), xB = xOf(measure.tB);
      const yA = mrow.base + measure.vA * mrow.scale, yB = mrow.base + measure.vB * mrow.scale;
      const acc = pal.accent;
      ctx.save();
      ctx.beginPath();
      ctx.rect(GUTTER, 0, plotW, plotH);
      ctx.clip();
      ctx.strokeStyle = acc;
      ctx.fillStyle = acc + "22";
      ctx.lineWidth = 1;
      ctx.setLineDash([4, 3]);
      ctx.fillRect(Math.min(xA, xB), Math.min(yA, yB), Math.abs(xB - xA), Math.abs(yB - yA));
      ctx.strokeRect(Math.round(Math.min(xA, xB)) + 0.5, Math.round(Math.min(yA, yB)) + 0.5, Math.abs(xB - xA), Math.abs(yB - yA));
      ctx.setLineDash([]);
      const dt = Math.abs(measure.tB - measure.tA);
      const dv = Math.abs(measure.vB - measure.vA);
      const parts = [measure.label, `Δt ${fmtDt(dt)}`];
      if (dt > 0.005) parts.push(`${(1 / dt).toFixed(1)} Hz`);
      parts.push(mrow.unit ? `Δ ${fmtVal(dv)} ${mrow.unit.trim()}`.trimEnd() : `ΔV ${dv < 10 ? dv.toFixed(1) : Math.round(dv)} µV`);
      const text = parts.join("  ·  ");
      ctx.font = `600 11.5px ${css("--font")}`;
      const tw = ctx.measureText(text).width + 16;
      const bx = Math.min(Math.max(GUTTER + 4, Math.max(xA, xB) + 8), w - tw - 4);
      const by = Math.max(4, Math.min(Math.min(yA, yB) - 26, plotH - 26));
      ctx.fillStyle = pal.surface;
      ctx.strokeStyle = acc;
      ctx.beginPath();
      ctx.roundRect(bx, by, tw, 22, 6);
      ctx.fill();
      ctx.stroke();
      ctx.fillStyle = pal.text;
      ctx.textAlign = "left";
      ctx.fillText(text, bx + 8, by + 11.5);
      ctx.restore();
    }
    // time axis
    ctx.fillStyle = pal.axis;
    ctx.fillRect(0, plotH, w, AXIS);
    ctx.strokeStyle = pal.border;
    ctx.beginPath();
    ctx.moveTo(0, plotH + 0.5);
    ctx.lineTo(w, plotH + 0.5);
    ctx.stroke();
    ctx.fillStyle = label;
    ctx.font = `500 11px ${css("--mono")}`;
    ctx.textAlign = "center";
    const step = [1, 2, 5, 10, 15, 30, 60].find((s) => s * pxPerSec >= 90) ?? 60;
    for (let s = Math.ceil(t0 / step) * step; s <= t1 - 0.01; s += step) {
      const x = xOf(s);
      if (x < GUTTER + 30) continue;
      ctx.fillText(fmtTime(study, s, v.timeFormat), x, plotH + AXIS / 2 + 1);
    }

    // Artifact reduction: said on the EEG itself, so a snapshot says it too.
    const arOn = chunks.filter((c) => c?.ar?.applied);
    if (arOn.length) {
      const kinds = [...new Set(arOn.flatMap((c) => c!.ar!.kinds))].map((k) => (k === "ecg" ? "ECG" : k));
      const text = `Artifact reduction on${kinds.length ? `: ${kinds.join(", ")} removed` : ": nothing removed here"}`;
      ctx.font = `600 11px ${css("--font")}`;
      const tw = ctx.measureText(text).width + 16;
      ctx.fillStyle = pal.candidate;
      ctx.beginPath();
      ctx.roundRect(GUTTER + 8, eegH - 26, tw, 20, 6);
      ctx.fill();
      ctx.fillStyle = "#0b0f18";
      ctx.textAlign = "left";
      ctx.textBaseline = "middle";
      ctx.fillText(text, GUTTER + 16, eegH - 15.5);
    }

    // calibration mark: 10 mm tall, 1 s wide
    if (v.showCalibration && labels.length) {
      const barH = 10 * PX_PER_MM;
      const x = w - 24 - pxPerSec;
      const y = eegH - 18; // above the strips of the other signals, whose scale is not in µV
      // A backing box keeps the scale readable over busy traces.
      ctx.font = `600 11px ${css("--font")}`;
      const tw = ctx.measureText(`${v.sensitivity * 10} µV`).width;
      ctx.save();
      ctx.globalAlpha = 0.85;
      ctx.fillStyle = bg;
      ctx.fillRect(x - 8, y - barH - 8, Math.max(pxPerSec, tw + 6) + 16, barH + 14);
      ctx.restore();
      ctx.strokeStyle = trace;
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.moveTo(x, y - barH);
      ctx.lineTo(x, y);
      ctx.lineTo(x + pxPerSec, y);
      ctx.stroke();
      ctx.fillStyle = trace;
      ctx.font = `600 11px ${css("--font")}`;
      ctx.textAlign = "left";
      ctx.fillText(`${v.sensitivity * 10} µV`, x + 6, y - barH + 6);
      ctx.textAlign = "center";
      ctx.fillText("1 s", x + pxPerSec / 2, y - 9);
    }

    if (!labels.length || !rows.length) {
      ctx.fillStyle = label;
      ctx.font = `500 13px ${css("--font")}`;
      ctx.textAlign = "center";
      ctx.fillText(labels.length ? "All channels are hidden. Use Channels to show them." : "Loading waveforms…", GUTTER + plotW / 2, plotH / 2);
    }
  };

  useEffect(draw);
  useEffect(() => {
    draw();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [version, drawTick]);

  // Click: place the comment cursor. Drag on a channel: measure time, frequency and amplitude.
  const onMouseDown = (e: React.MouseEvent) => {
    if (e.button !== 0) return;
    const r = wrap.current!.getBoundingClientRect();
    const x0 = e.clientX - r.left, y0 = e.clientY - r.top;
    const g = geom.current;
    if (x0 < GUTTER || y0 > g.plotH || !g.rows.length) return;
    const v = viewRef.current ?? view;
    const timeAt = (x: number) => v.t + ((x - GUTTER) / (r.width - GUTTER)) * v.timebase;
    const row = rowUnder(g.rows, y0)!;
    const valAt = (y: number) => (y - row.base) / row.scale;
    let moved = false;
    const move = (ev: MouseEvent) => {
      const x = Math.max(GUTTER, Math.min(r.width, ev.clientX - r.left)), y = Math.max(0, Math.min(g.plotH, ev.clientY - r.top));
      if (!moved && Math.hypot(x - x0, y - y0) < 4) return;
      moved = true;
      setMeasure({ label: row.label, tA: timeAt(x0), vA: valAt(y0), tB: timeAt(x), vB: valAt(y) });
    };
    const up = () => {
      window.removeEventListener("mousemove", move);
      window.removeEventListener("mouseup", up);
      if (!moved) {
        setMeasure(null);
        onPick(timeAt(x0), row.label);
      }
    };
    window.addEventListener("mousemove", move);
    window.addEventListener("mouseup", up);
    e.preventDefault();
  };

  // Touch: tap places the comment cursor, tap and hold starts a comment there,
  // a sideways swipe turns the page, and a two-finger pinch changes the time
  // base (fingers side by side) or the sensitivity (one above the other).
  // With `measuring` on, a one-finger drag draws a caliper instead of swiping.
  const fingers = useRef(new Map<number, { x: number; y: number }>());
  const touch = useRef<{ kind: "tap" | "pan" | "pinch" | "measure" | "done"; x0: number; y0: number; at: number; hold: number; axis: "time" | "amp"; span: number } | null>(null);
  // The caliper a finger is drawing: the fixed corner, and the row it is on.
  const caliper = useRef<{ row: GeomRow; tA: number; vA: number; moved: boolean } | null>(null);
  const span = (axis: "time" | "amp") => {
    const [a, b] = [...fingers.current.values()];
    return Math.max(30, axis === "time" ? Math.abs(a.x - b.x) : Math.abs(a.y - b.y));
  };
  const rowAt = (y: number): string | undefined => {
    const g = geom.current;
    return rowUnder(g.rows, y)?.label;
  };
  const onPointerDown = (e: React.PointerEvent) => {
    if (e.pointerType !== "touch") return;
    e.preventDefault(); // no simulated mouse events for this touch
    const r = wrap.current!.getBoundingClientRect();
    const x = e.clientX - r.left, y = e.clientY - r.top;
    if (!touch.current) fingers.current.clear(); // a new gesture: forget any finger whose lift was never reported
    fingers.current.set(e.pointerId, { x, y });
    (e.currentTarget as Element).setPointerCapture?.(e.pointerId);
    const g = touch.current;
    if (fingers.current.size === 1) {
      if (x < GUTTER || y > geom.current.plotH) {
        touch.current = { kind: "done", x0: x, y0: y, at: 0, hold: 0, axis: "time", span: 0 };
        return;
      }
      const v = viewRef.current ?? view;
      const at = v.t + ((x - GUTTER) / (r.width - GUTTER)) * v.timebase;
      if (measuring && geom.current.rows.length) {
        // Measure mode: a drag draws a caliper on the channel under the finger.
        // Landing on a corner of the one already there moves that corner instead.
        const rows = geom.current.rows;
        const xOf = (t: number) => GUTTER + ((t - v.t) / v.timebase) * (r.width - GUTTER);
        const mrow = measure && rows.find((q) => q.label === measure.label);
        let fixed: { tA: number; vA: number } | null = null;
        if (measure && mrow) {
          const dA = Math.hypot(x - xOf(measure.tA), y - (mrow.base + measure.vA * mrow.scale));
          const dB = Math.hypot(x - xOf(measure.tB), y - (mrow.base + measure.vB * mrow.scale));
          if (Math.min(dA, dB) <= GRAB_PX) fixed = dA < dB ? { tA: measure.tB, vA: measure.vB } : { tA: measure.tA, vA: measure.vA };
        }
        const row = fixed && mrow ? mrow : rowUnder(rows, y)!;
        caliper.current = { row, ...(fixed ?? { tA: at, vA: (y - row.base) / row.scale }), moved: false };
        touch.current = { kind: "measure", x0: x, y0: y, at, hold: 0, axis: "time", span: 0 };
        return;
      }
      const hold = window.setTimeout(() => {
        if (touch.current?.kind !== "tap") return;
        touch.current.kind = "done";
        navigator.vibrate?.(12);
        onPick(at, rowAt(y));
        onHold?.(at);
      }, HOLD_MS);
      touch.current = { kind: "tap", x0: x, y0: y, at, hold, axis: "time", span: 0 };
    } else if (fingers.current.size === 2 && g) {
      clearTimeout(g.hold);
      if (g.kind === "measure" && caliper.current?.moved) {
        g.kind = "done"; // a second finger ends the drag and leaves the caliper as it is
        guide.current = null;
        return;
      }
      const [a, b] = [...fingers.current.values()];
      g.axis = Math.abs(a.x - b.x) >= Math.abs(a.y - b.y) ? "time" : "amp";
      g.kind = "pinch";
      g.span = span(g.axis);
    }
  };
  const onPointerMove = (e: React.PointerEvent) => {
    const g = touch.current;
    if (e.pointerType !== "touch" || !g || !fingers.current.has(e.pointerId)) return;
    const r = wrap.current!.getBoundingClientRect();
    const x = e.clientX - r.left, y = e.clientY - r.top;
    fingers.current.set(e.pointerId, { x, y });
    if (g.kind === "measure" && caliper.current) {
      const c = caliper.current;
      if (!c.moved && Math.hypot(x - g.x0, y - g.y0) <= SLOP_PX) return;
      c.moved = true;
      const v = viewRef.current ?? view;
      const cx = Math.max(GUTTER, Math.min(r.width, x)), cy = Math.max(0, Math.min(geom.current.plotH, y));
      guide.current = { x: cx, y: cy };
      setMeasure({ label: c.row.label, tA: c.tA, vA: c.vA, tB: v.t + ((cx - GUTTER) / (r.width - GUTTER)) * v.timebase, vB: (cy - c.row.base) / c.row.scale });
    } else if (g.kind === "tap" && Math.hypot(x - g.x0, y - g.y0) > SLOP_PX) {
      clearTimeout(g.hold);
      g.kind = Math.abs(x - g.x0) > Math.abs(y - g.y0) ? "pan" : "done";
    } else if (g.kind === "pinch" && fingers.current.size === 2) {
      const ratio = span(g.axis) / g.span;
      if (ratio > 1.6 || ratio < 0.625) {
        onPinch?.(g.axis, ratio > 1 ? 1 : -1);
        g.span = span(g.axis); // each further stretch is another step
      }
    }
  };
  const onPointerUp = (e: React.PointerEvent) => {
    const g = touch.current;
    if (e.pointerType !== "touch") return;
    const last = fingers.current.get(e.pointerId);
    fingers.current.delete(e.pointerId);
    if (!g) return;
    clearTimeout(g.hold);
    if (g.kind === "tap" || (g.kind === "measure" && !caliper.current?.moved)) {
      setMeasure(null);
      onPick(g.at, rowAt(g.y0));
    } else if (g.kind === "pan" && last && Math.abs(last.x - g.x0) >= SWIPE_PX) {
      onSwipe?.(last.x < g.x0 ? 1 : -1);
    }
    if (g.kind === "measure" || guide.current) {
      caliper.current = null;
      guide.current = null;
      draw();
    }
    if (g.kind !== "pinch" || fingers.current.size === 0) g.kind = "done";
    if (fingers.current.size === 0) touch.current = null;
  };
  const onPointerCancel = (e: React.PointerEvent) => {
    fingers.current.delete(e.pointerId);
    if (touch.current) clearTimeout(touch.current.hold);
    caliper.current = null;
    if (guide.current) {
      guide.current = null;
      draw();
    }
    if (fingers.current.size === 0) touch.current = null;
    else if (touch.current) touch.current.kind = "done";
  };

  return (
    <div
      className="eeg" ref={wrap} onMouseDown={onMouseDown}
      onPointerDown={onPointerDown} onPointerMove={onPointerMove} onPointerUp={onPointerUp} onPointerCancel={onPointerCancel}
      onContextMenu={(e) => touch.current && e.preventDefault()}
    >
      <canvas ref={canvas} aria-label="EEG waveform display" role="img" />
    </div>
  );
}
