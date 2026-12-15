import { useEffect, useRef } from "react";
import type { Annotation, StudyDetail, WindowData } from "../api";
import { fmtTime } from "../time";
import { commentColor } from "./ui";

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
}

interface Props {
  study: StudyDetail;
  view: EegView;
  viewRef: React.RefObject<EegView>; // live view for rAF-driven playback
  getChunk: (k: number) => WindowData | undefined;
  version: number;
  annotations: Annotation[];
  cursor: number | null;
  onPick: (t: number) => void;
  onSize: (plotWidth: number) => void;
  drawTick: number;
}

function css(name: string) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

export default function EegCanvas({ study, view, viewRef, getChunk, version, annotations, cursor, onPick, onSize, drawTick }: Props) {
  const wrap = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const size = useRef({ w: 0, h: 0 });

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
    const v = viewRef.current ?? view;
    const { w, h } = size.current;
    const dpr = window.devicePixelRatio || 1;
    const ctx = c.getContext("2d")!;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const bg = css("--eeg-bg"), trace = css("--eeg-trace"), grid = css("--eeg-grid"), major = css("--eeg-grid-major"), label = css("--eeg-label");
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
    const n = Math.max(1, labels.length);
    const rowH = plotH / n;
    const scale = PX_PER_MM / v.sensitivity; // px per µV

    // labels + baselines
    ctx.font = `600 11.5px ${css("--font")}`;
    ctx.textBaseline = "middle";
    for (let i = 0; i < labels.length; i++) {
      const y = rowH * (i + 0.5);
      ctx.fillStyle = label;
      ctx.textAlign = "right";
      ctx.fillText(labels[i], GUTTER - 12, y);
    }
    ctx.strokeStyle = major;
    ctx.beginPath();
    ctx.moveTo(GUTTER + 0.5, 0);
    ctx.lineTo(GUTTER + 0.5, plotH);
    ctx.stroke();

    // traces
    ctx.save();
    ctx.beginPath();
    ctx.rect(GUTTER, 0, plotW, plotH);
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
      for (let ch = 0; ch < d.channels.length; ch++) {
        const arr = d.channels[ch];
        const base = rowH * (ch + 0.5);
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

    // comment markers
    ctx.font = `600 11px ${css("--font")}`;
    for (const a of annotations) {
      if (a.onset < t0 || a.onset > t1) continue;
      const x = Math.round(xOf(a.onset)) + 0.5;
      const col = commentColor(a);
      ctx.strokeStyle = col;
      ctx.lineWidth = 1.5;
      ctx.setLineDash([]);
      ctx.beginPath();
      ctx.moveTo(x, 0);
      ctx.lineTo(x, plotH);
      ctx.stroke();
      const text = (a.category || a.text).slice(0, 40);
      const tw = ctx.measureText(text).width + 14;
      ctx.fillStyle = col;
      ctx.beginPath();
      ctx.roundRect(x, 6, tw, 20, [0, 6, 6, 0]);
      ctx.fill();
      ctx.fillStyle = "#0b0f18";
      ctx.textAlign = "left";
      ctx.fillText(text, x + 7, 16.5);
    }

    // cursor
    if (cursor !== null && cursor >= t0 && cursor <= t1) {
      const x = Math.round(xOf(cursor)) + 0.5;
      ctx.strokeStyle = css("--accent");
      ctx.setLineDash([4, 4]);
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(x, 0);
      ctx.lineTo(x, plotH);
      ctx.stroke();
      ctx.setLineDash([]);
    }

    // time axis
    ctx.fillStyle = css("--bg-2");
    ctx.fillRect(0, plotH, w, AXIS);
    ctx.strokeStyle = css("--border");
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

    // calibration mark: 10 mm tall, 1 s wide
    if (v.showCalibration && labels.length) {
      const barH = 10 * PX_PER_MM;
      const x = w - 24 - pxPerSec;
      const y = plotH - 18;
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

    if (!labels.length) {
      ctx.fillStyle = label;
      ctx.font = `500 13px ${css("--font")}`;
      ctx.textAlign = "center";
      ctx.fillText("Loading waveforms…", GUTTER + plotW / 2, plotH / 2);
    }
  };

  useEffect(draw);
  useEffect(() => {
    draw();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [version, drawTick]);

  return (
    <div
      className="eeg"
      ref={wrap}
      onClick={(e) => {
        const r = wrap.current!.getBoundingClientRect();
        const x = e.clientX - r.left;
        if (x < GUTTER) return;
        const v = viewRef.current ?? view;
        onPick(v.t + ((x - GUTTER) / (r.width - GUTTER)) * v.timebase);
      }}
    >
      <canvas ref={canvas} aria-label="EEG waveform display" role="img" />
    </div>
  );
}
