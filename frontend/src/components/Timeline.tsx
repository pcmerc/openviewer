import { useEffect, useRef } from "react";
import type { Annotation, StudyDetail } from "../api";
import { fmtTime } from "../time";
import { commentColor } from "./ui";

const PAD = 92;

export default function Timeline({
  study,
  duration,
  windowStart,
  windowLen,
  annotations,
  onSeek,
  timeFormat,
  videoSpans = [],
}: {
  study: StudyDetail;
  duration: number;
  windowStart: number;
  windowLen: number;
  annotations: Annotation[];
  onSeek: (t: number) => void;
  timeFormat: "clock" | "elapsed";
  videoSpans?: { start: number; end: number }[]; // stretches of the recording that have video
}) {
  const wrap = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const w = useRef(0);
  const dragging = useRef(false);

  const draw = () => {
    const c = canvas.current;
    if (!c || !w.current) return;
    const h = 58, W = w.current, dpr = window.devicePixelRatio || 1;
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
    // progress
    ctx.fillStyle = v("--accent");
    ctx.globalAlpha = 0.35;
    ctx.beginPath();
    ctx.roundRect(PAD, 24, Math.max(0, xOf(windowStart) - PAD), 8, 4);
    ctx.fill();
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

  const seekFromEvent = (e: React.PointerEvent) => {
    const r = wrap.current!.getBoundingClientRect();
    const plotW = r.width - PAD - 16;
    const f = Math.min(1, Math.max(0, (e.clientX - r.left - PAD) / plotW));
    onSeek(f * duration - windowLen / 2);
  };

  return (
    <div
      className="timeline"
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
      onPointerMove={(e) => dragging.current && seekFromEvent(e)}
      onPointerUp={() => (dragging.current = false)}
    >
      <canvas ref={canvas} />
    </div>
  );
}
