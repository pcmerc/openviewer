import { useEffect, useRef, useState } from "react";
import type { Annotation, Protocol, StudyDetail } from "../api";
import { fmtTime } from "../time";
import { protocolAt } from "./ProtocolPanel";
import { categoryColor, commentColor, PROTOCOL } from "./ui";

const PAD = 92;
const BASE_H = 58;
const ACT_H = 16; // activation band: hyperventilation, photic stimulation, eyes
const HYP_H = 40; // hypnogram
const HYP_ORDER = ["Awake", "REM", "N1", "N2", "N3"]; // top to bottom, as a hypnogram is drawn

export default function Timeline({
  study,
  duration,
  windowStart,
  windowLen,
  annotations,
  onSeek,
  timeFormat,
  videoSpans = [],
  protocol = null,
  read = null,
  pinned = null,
}: {
  study: StudyDetail;
  duration: number;
  windowStart: number;
  windowLen: number;
  annotations: Annotation[];
  onSeek: (t: number) => void;
  timeFormat: "clock" | "elapsed";
  videoSpans?: { start: number; end: number }[]; // stretches of the recording that have video
  protocol?: Protocol | null; // activation and sleep marks: adds a band and a hypnogram
  read?: [number, number][] | null; // stretches this reader has had on screen: drawn on the track
  pinned?: number | null; // split view: the start of the page pinned beside the current one
}) {
  const wrap = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const w = useRef(0);
  const dragging = useRef(false);
  const [tip, setTip] = useState<{ x: number; text: string } | null>(null);
  const hasAct = !!protocol && (protocol.hv.length > 0 || protocol.photic.length > 0 || protocol.eyes.length > 0);
  const hasHyp = !!protocol && protocol.stages.length > 0;
  const height = BASE_H + (hasAct ? ACT_H : 0) + (hasHyp ? HYP_H : 0);

  const draw = () => {
    const c = canvas.current;
    if (!c || !w.current) return;
    const h = height, W = w.current, dpr = window.devicePixelRatio || 1;
    c.width = W * dpr;
    c.height = h * dpr;
    c.style.width = `${W}px`;
    c.style.height = `${h}px`;
    const ctx = c.getContext("2d")!;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const cs = getComputedStyle(document.documentElement);
    const v = (n: string) => cs.getPropertyValue(n).trim();
    ctx.clearRect(0, 0, W, h);
    const plotW = W - PAD - 16;
    const dur = Math.max(duration, 1);
    const xOf = (t: number) => PAD + (t / dur) * plotW;
    // track
    ctx.fillStyle = v("--surface-3");
    ctx.beginPath();
    ctx.roundRect(PAD, 24, plotW, 8, 4);
    ctx.fill();
    if (read) {
      // what has been on screen: the gaps in it are what is left to read
      ctx.fillStyle = v("--accent");
      ctx.globalAlpha = 0.55;
      ctx.save();
      ctx.beginPath();
      ctx.roundRect(PAD, 24, plotW, 8, 4);
      ctx.clip();
      for (const [a, b] of read) ctx.fillRect(xOf(a), 24, Math.max(1, xOf(Math.min(b, dur)) - xOf(a)), 8);
      ctx.restore();
    } else {
      // progress
      ctx.fillStyle = v("--accent");
      ctx.globalAlpha = 0.35;
      ctx.beginPath();
      ctx.roundRect(PAD, 24, Math.max(0, xOf(windowStart) - PAD), 8, 4);
      ctx.fill();
    }
    ctx.globalAlpha = 1;
    // video coverage: a thin band under the track
    ctx.fillStyle = v("--video");
    for (const s of videoSpans) {
      const a = Math.max(0, s.start), b = Math.min(dur, Math.max(s.end, s.start));
      if (b < 0 || a > dur) continue;
      ctx.fillRect(xOf(a), 35, Math.max(2, xOf(b) - xOf(a)), 3);
    }
    // comments
    for (const a of annotations) {
      const x = xOf(a.onset);
      ctx.fillStyle = commentColor(a);
      ctx.beginPath();
      ctx.roundRect(x - 1.5, 14, 3, 28, 1.5);
      ctx.fill();
    }
    // split view: the pinned page, as an outline so it reads apart from the thumb
    if (pinned !== null) {
      const p0 = xOf(pinned), p1 = Math.max(p0 + 6, xOf(pinned + windowLen));
      ctx.strokeStyle = v("--accent");
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.roundRect(p0 - 1, 18, p1 - p0 + 2, 20, 5);
      ctx.stroke();
    }
    // thumb
    const x0 = xOf(windowStart), x1 = Math.max(x0 + 6, xOf(windowStart + windowLen));
    ctx.fillStyle = v("--text");
    ctx.beginPath();
    ctx.roundRect(x0 - 1, 18, x1 - x0 + 2, 20, 5);
    ctx.fill();
    // labels
    ctx.fillStyle = v("--text-3");
    ctx.font = `500 10.5px ${v("--mono")}`;
    ctx.textBaseline = "middle";
    ctx.textAlign = "right";
    ctx.fillText(fmtTime(study, 0, timeFormat), PAD - 12, 28);
    ctx.textAlign = "left";
    ctx.fillText(fmtTime(study, duration, timeFormat), PAD, 50);
    ctx.textAlign = "right";
    ctx.fillText(`${Math.round(duration / 60)} min`, PAD + plotW, 50);

    let y = BASE_H;
    const rowLabel = (text: string, cy: number) => {
      ctx.fillStyle = v("--text-3");
      ctx.font = `500 10.5px ${getComputedStyle(document.body).fontFamily || "sans-serif"}`;
      ctx.textAlign = "right";
      ctx.fillText(text, PAD - 12, cy);
    };
    if (protocol && hasAct) {
      rowLabel("Activation", y + 5);
      ctx.fillStyle = v("--surface-3");
      ctx.fillRect(PAD, y + 4.5, plotW, 1);
      const band = (a: number, b: number, color: string, open: boolean) => {
        const x = xOf(Math.min(a, dur));
        ctx.globalAlpha = open ? 0.5 : 1;
        ctx.fillStyle = color;
        ctx.beginPath();
        ctx.roundRect(x, y + 1, Math.max(3, xOf(Math.min(b, dur)) - x), 8, 3);
        ctx.fill();
        ctx.globalAlpha = 1;
      };
      for (const s of protocol.hv) band(s.start, s.end, categoryColor(PROTOCOL.hv), s.open);
      for (const s of protocol.photic) band(s.start, s.end, categoryColor(PROTOCOL.photic), s.open);
      // eyes: a hollow tick for open, a filled one for closed
      for (const e of protocol.eyes) {
        const x = Math.round(xOf(Math.min(e.t, dur))) + 0.5;
        ctx.strokeStyle = v("--text-2");
        ctx.fillStyle = v("--text-2");
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.arc(x, y + 5, 2.5, 0, Math.PI * 2);
        if (e.state === "closed") ctx.fill();
        ctx.stroke();
      }
      y += ACT_H;
    }
    if (protocol && hasHyp) {
      const top = y + 6, step = (HYP_H - 14) / (HYP_ORDER.length - 1);
      const yOf = (stage: string) => top + Math.max(0, HYP_ORDER.indexOf(stage)) * step;
      rowLabel("Awake", top);
      rowLabel("N3", top + step * 4);
      ctx.fillStyle = v("--surface-3");
      for (let i = 0; i < HYP_ORDER.length; i++) ctx.fillRect(PAD, Math.round(top + i * step), plotW, 1);
      const color = categoryColor(PROTOCOL.stage);
      ctx.strokeStyle = color;
      ctx.lineWidth = 1;
      ctx.globalAlpha = 0.6;
      ctx.beginPath();
      protocol.stages.forEach((s, i) => {
        const prev = protocol.stages[i - 1];
        if (!prev || Math.abs(prev.end - s.start) > 0.5) return;
        const x = Math.round(xOf(s.start)) + 0.5;
        ctx.moveTo(x, yOf(prev.stage));
        ctx.lineTo(x, yOf(s.stage));
      });
      ctx.stroke();
      ctx.globalAlpha = 1;
      for (const s of protocol.stages) {
        const x = xOf(s.start);
        ctx.fillStyle = s.stage === "REM" ? v("--warn") || "#f5b74e" : color;
        ctx.fillRect(x, yOf(s.stage) - 1.5, Math.max(2, xOf(Math.min(s.end, dur)) - x), 3);
      }
    }
  };

  useEffect(() => {
    const el = wrap.current!;
    const ro = new ResizeObserver(() => {
      w.current = Math.floor(el.getBoundingClientRect().width);
      draw();
    });
    ro.observe(el);
    return () => ro.disconnect();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(draw);

  const timeOf = (e: React.PointerEvent) => {
    const r = wrap.current!.getBoundingClientRect();
    const plotW = r.width - PAD - 16;
    return Math.min(1, Math.max(0, (e.clientX - r.left - PAD) / plotW)) * duration;
  };
  const seekFromEvent = (e: React.PointerEvent) => onSeek(timeOf(e) - windowLen / 2);
  // Hover readout: the time under the pointer and what the protocol marks say about it.
  const hover = (e: React.PointerEvent) => {
    if (e.pointerType !== "mouse") return;
    const at = timeOf(e);
    const parts = [fmtTime(study, at, timeFormat)];
    const now = protocolAt(protocol, at);
    if (now.stage) parts.push(now.stage === "Awake" ? "Awake" : `${now.stage} sleep`);
    if (now.hv) parts.push(now.hv.open ? "Hyperventilation (end not marked)" : "Hyperventilation");
    if (now.photic) parts.push(now.photic.rate ? `Photic ${now.photic.rate} Hz` : "Photic stimulation");
    const r = wrap.current!.getBoundingClientRect();
    setTip({ x: Math.min(r.width - 16, Math.max(PAD, e.clientX - r.left)), text: parts.join(" · ") });
  };

  return (
    <div
      className="timeline"
      style={{ height }}
      ref={wrap}
      role="slider"
      aria-label="Recording timeline"
      aria-valuemin={0}
      aria-valuemax={Math.round(duration)}
      aria-valuenow={Math.round(windowStart)}
      onPointerDown={(e) => {
        dragging.current = true;
        (e.target as Element).setPointerCapture(e.pointerId);
        seekFromEvent(e);
      }}
      onPointerMove={(e) => {
        if (dragging.current) seekFromEvent(e);
        hover(e);
      }}
      onPointerUp={() => (dragging.current = false)}
      onPointerCancel={() => (dragging.current = false)}
      onPointerLeave={() => setTip(null)}
    >
      <canvas ref={canvas} />
      {tip && <div className="timeline-tip" style={{ left: tip.x }}>{tip.text}</div>}
    </div>
  );
}
