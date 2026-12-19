import { Check, CornerDownRight, LayoutGrid, Trash2, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { api, type Annotation, type Detection, type StudyDetail, type WindowData } from "../api";
import { channelList } from "../channels";
import { layoutRows } from "../channels";
import type { ChannelLayout } from "../prefs";
import { fmtDuration, fmtTime } from "../time";
import { commentColor, markLabel, useToast } from "./ui";

const CLIP_LENGTHS = [5, 10, 20];
const LEAD = 0.3; // the event starts this far into the clip, so what follows it is visible
const CLIP_POINTS = 512;
const MAX_CLIPS = 300;
const PX_PER_MM = 96 / 25.4;
const CANDIDATE_COLOR = "#fbb315";

interface Item {
  key: string;
  source: "comment" | "candidate";
  onset: number;
  duration: number;
  label: string;
  text: string;
  who: string;
  color: string;
  annotation?: Annotation;
  detection?: Detection;
}

export interface ClipDisplay {
  montage: string;
  lff: number | null;
  hff: number | null;
  notch: number | null;
  sensitivity: number;
  layout?: ChannelLayout; // channel order, hidden channels and per-channel sensitivity of the review screen
}

// A few clips load at a time, so opening a long list does not flood the server.
const MAX_LOADING = 3;
let loading = 0;
const waiting: (() => void)[] = [];
function slot(): Promise<() => void> {
  const release = () => {
    loading--;
    waiting.shift()?.();
  };
  return new Promise((resolve) => {
    const go = () => {
      loading++;
      resolve(release);
    };
    if (loading < MAX_LOADING) go();
    else waiting.push(go);
  });
}

/** One event as a small strip of EEG, drawn once it scrolls into view. */
function Clip({ study, item, seconds, display }: { study: StudyDetail; item: Item; seconds: number; display: ClipDisplay }) {
  const wrap = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [seen, setSeen] = useState(false);
  const [data, setData] = useState<WindowData | null>(null);
  const [failed, setFailed] = useState(false);
  const start = Math.max(0, Math.min(Math.max(0, study.duration_seconds - seconds), item.onset - seconds * LEAD));

  useEffect(() => {
    const io = new IntersectionObserver((e) => e.some((x) => x.isIntersecting) && setSeen(true), { rootMargin: "200px" });
    io.observe(wrap.current!);
    return () => io.disconnect();
  }, []);

  useEffect(() => {
    if (!seen) return;
    const ac = new AbortController();
    setData(null);
    setFailed(false);
    slot().then((r) => {
      if (ac.signal.aborted) return r();
      api
        .window(study.id, { start, duration: seconds, montage: display.montage, lff: display.lff, hff: display.hff, notch: display.notch, max_points: CLIP_POINTS }, ac.signal)
        .then(setData, () => !ac.signal.aborted && setFailed(true))
        .finally(r);
    });
    return () => ac.abort(); // if it is still queued, it gives its turn back when that comes
  }, [seen, study.id, start, seconds, display.montage, display.lff, display.hff, display.notch]);

  useEffect(() => {
    const c = canvas.current, el = wrap.current;
    if (!c || !el) return;
    const draw = () => {
      const w = Math.floor(el.clientWidth), h = Math.floor(el.clientHeight), dpr = window.devicePixelRatio || 1;
      if (!w || !h) return;
      c.width = w * dpr;
      c.height = h * dpr;
      c.style.width = `${w}px`;
      c.style.height = `${h}px`;
      const ctx = c.getContext("2d")!;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      const cs = getComputedStyle(document.documentElement);
      const v = (n: string) => cs.getPropertyValue(n).trim();
      ctx.fillStyle = v("--eeg-bg");
      ctx.fillRect(0, 0, w, h);
      const xOf = (t: number) => ((t - start) / seconds) * w;
      // the event: a band for its length, a line at its start
      if (item.duration > 0) {
        ctx.globalAlpha = 0.14;
        ctx.fillStyle = item.color;
        ctx.fillRect(xOf(item.onset), 0, Math.max(1, xOf(item.onset + item.duration) - xOf(item.onset)), h);
        ctx.globalAlpha = 1;
      }
      // one-second ticks
      ctx.fillStyle = v("--eeg-grid-major");
      for (let s = Math.ceil(start); s < start + seconds; s++) ctx.fillRect(Math.round(xOf(s)), 0, 1, h);
      if (data) {
        const rows = layoutRows(data.labels, display.layout);
        const rowH = h / Math.max(1, rows.length);
        // The same sensitivity as the main display, shrunk with the row height. A
        // trace is held within two rows of its own, so an ECG spike or an electrode
        // pop does not run across the whole clip.
        const shrink = Math.min(1, rowH / 24), reach = rowH * 2;
        ctx.strokeStyle = v("--eeg-trace");
        ctx.lineWidth = 0.8;
        ctx.save();
        ctx.beginPath();
        ctx.rect(0, 0, w, h);
        ctx.clip();
        rows.forEach((r, k) => {
          const y = data.channels[r.i], base = rowH * (k + 0.5), n = y.length;
          const scale = (PX_PER_MM / (r.sens ?? display.sensitivity)) * shrink;
          ctx.beginPath();
          for (let j = 0; j < n; j++) {
            const px = (j / Math.max(1, n - 1)) * (w * Math.min(1, (data.n_samples / data.sampling_rate) / seconds));
            const py = base + Math.max(-reach, Math.min(reach, y[j] * scale)); // negative up, as in the recording
            if (j) ctx.lineTo(px, py);
            else ctx.moveTo(px, py);
          }
          ctx.stroke();
        });
        ctx.restore();
      }
      ctx.fillStyle = item.color;
      ctx.fillRect(Math.round(xOf(item.onset)), 0, 2, h);
    };
    draw();
    const ro = new ResizeObserver(draw);
    ro.observe(el);
    return () => ro.disconnect();
  }, [data, item.onset, item.duration, item.color, start, seconds, display.layout, display.sensitivity]);

  return (
    <div className="clip" ref={wrap}>
      <canvas ref={canvas} role="img" aria-label={`EEG around ${item.label}`} />
      {!data && <span className="clip-note">{failed ? "Couldn't load this clip" : seen ? "Loading…" : ""}</span>}
    </div>
  );
}

/**
 * Every marked event and open candidate as a small strip of EEG, so a reader
 * can check them one after another: open one in the recording, relabel or
 * delete a comment of their own, confirm or dismiss a candidate.
 */
export default function EventReview({
  study,
  annotations,
  detections,
  display,
  timeFormat,
  onJump,
  onChanged,
  onClose,
}: {
  study: StudyDetail;
  annotations: Annotation[];
  detections: Detection[];
  display: ClipDisplay;
  timeFormat: "clock" | "elapsed";
  onJump: (t: number) => void;
  onChanged: () => void; // a comment or candidate changed: reload both
  onClose: () => void;
}) {
  const toast = useToast();
  const [source, setSource] = useState<"all" | "comment" | "candidate">("all");
  const [category, setCategory] = useState("");
  const [seconds, setSeconds] = useState(10);
  const [sel, setSel] = useState(0);
  const [busy, setBusy] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);
  const grid = useRef<HTMLDivElement>(null);

  const all = useMemo<Item[]>(() => {
    const out: Item[] = annotations.map((a) => ({
      key: `a:${a.id}`, source: "comment", onset: a.onset, duration: a.duration, label: markLabel(a) || "Comment",
      text: [a.category && markLabel(a) === a.category ? a.text : "", a.channels?.length ? `[${channelList(a.channels)}]` : ""].filter(Boolean).join(" "), who: a.author, color: commentColor(a), annotation: a,
    }));
    for (const d of detections) {
      if (d.status !== "candidate") continue;
      out.push({
        key: `d:${d.id}`, source: "candidate", onset: d.onset, duration: d.duration,
        label: d.kind === "seizure" ? "Seizure candidate" : "Spike candidate",
        text: d.channels.slice(0, 4).join(", "), who: "", color: CANDIDATE_COLOR, detection: d,
      });
    }
    return out.sort((x, y) => x.onset - y.onset);
  }, [annotations, detections]);
  const categories = useMemo(() => [...new Set(annotations.map((a) => a.category).filter(Boolean))].sort(), [annotations]);
  const filtered = all.filter((i) => (source === "all" || i.source === source) && (!category || i.annotation?.category === category));
  const shown = filtered.slice(0, MAX_CLIPS);
  const counts = { comment: all.filter((i) => i.source === "comment").length, candidate: all.filter((i) => i.source === "candidate").length };
  const cur = shown[Math.min(sel, shown.length - 1)];

  const open = (i: Item) => {
    onJump(i.onset);
    onClose();
  };
  const act = async (key: string, what: () => Promise<{ warning?: string | null } | unknown>, done: string) => {
    setBusy(key);
    try {
      const r = (await what()) as { warning?: string | null } | undefined;
      toast(r?.warning || done, r?.warning ? "warn" : "info");
      onChanged();
    } catch (e) {
      toast((e as Error).message, "warn");
      onChanged(); // someone else may have changed it: show the current state
    } finally {
      setBusy(null);
      setConfirmDelete(null);
    }
  };
  const review = (i: Item, status: "confirmed" | "dismissed") =>
    act(i.key, () => api.reviewDetection(i.detection!.id, status), status === "confirmed" ? "Confirmed and added as a comment" : "Dismissed");
  const relabel = (i: Item, c: string) =>
    act(i.key, () => api.updateAnnotation(i.annotation!.id, { category: c, expected_updated_at: i.annotation!.updated_at }), c ? `Now marked ${c}` : "Category removed");
  const remove = (i: Item) => act(i.key, () => api.deleteAnnotation(i.annotation!.id, i.annotation!.updated_at), "Comment deleted");

  // Keys work on the highlighted clip. Nothing reaches the review screen behind this dialog.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      e.stopImmediatePropagation();
      const tag = (e.target as HTMLElement).tagName;
      if (e.key === "Escape") return onClose();
      if (tag === "SELECT" || tag === "INPUT" || tag === "TEXTAREA" || e.ctrlKey || e.metaKey || e.altKey) return;
      const cols = Math.max(1, Math.round((grid.current?.clientWidth ?? 1) / (grid.current?.firstElementChild?.clientWidth || 1)));
      const move = (d: number) => {
        e.preventDefault();
        setSel((s) => Math.min(shown.length - 1, Math.max(0, Math.min(s, shown.length - 1) + d)));
      };
      if (e.key === "ArrowRight") move(1);
      else if (e.key === "ArrowLeft") move(-1);
      else if (e.key === "ArrowDown") move(cols);
      else if (e.key === "ArrowUp") move(-cols);
      else if (e.key === "Enter" && cur) {
        e.preventDefault();
        open(cur);
      } else if (cur?.detection && study.can_annotate && !busy && e.key.toLowerCase() === "y") review(cur, "confirmed");
      else if (cur?.detection && study.can_annotate && !busy && e.key.toLowerCase() === "x") review(cur, "dismissed");
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  });
  useEffect(() => {
    grid.current?.querySelector(".clip-card.sel")?.scrollIntoView({ block: "nearest" });
  }, [sel]);

  return (
    <div className="overlay" onClick={onClose}>
      <div className="card modal events" role="dialog" aria-modal="true" aria-label="Event review" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <LayoutGrid size={18} />
          <h3>Event review <span className="badge">{filtered.length}</span></h3>
          <button className="btn ghost icon sm" aria-label="Close" onClick={onClose}><X size={16} /></button>
        </div>
        <div className="events-bar">
          <div className="seg" role="group" aria-label="Show">
            <button className={source === "all" ? "on" : ""} onClick={() => { setSource("all"); setSel(0); }}>All</button>
            <button className={source === "comment" ? "on" : ""} onClick={() => { setSource("comment"); setSel(0); }}>Comments {counts.comment}</button>
            <button className={source === "candidate" ? "on" : ""} onClick={() => { setSource("candidate"); setCategory(""); setSel(0); }}>Candidates {counts.candidate}</button>
          </div>
          <select className="select sm" aria-label="Category" value={category} disabled={source === "candidate"} onChange={(e) => { setCategory(e.target.value); setSel(0); }}>
            <option value="">All categories</option>
            {categories.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
          <select className="select sm" aria-label="Clip length" value={seconds} onChange={(e) => setSeconds(Number(e.target.value))}>
            {CLIP_LENGTHS.map((s) => <option key={s} value={s}>{s} s clips</option>)}
          </select>
          <span className="faint events-hint">Arrows move · Enter opens it in the recording{counts.candidate > 0 && study.can_annotate ? " · Y confirms, X dismisses a candidate" : ""}</span>
        </div>
        {shown.length === 0 ? (
          <p className="muted events-empty">
            {all.length === 0 ? "Nothing is marked on this recording yet. Comments and open spike or seizure candidates appear here." : "Nothing matches these filters."}
          </p>
        ) : (
          <div className="events-grid" ref={grid}>
            {shown.map((i, n) => (
              <div key={i.key} className={`clip-card ${cur?.key === i.key ? "sel" : ""}`} onClick={() => setSel(n)}>
                <button className="clip-open" title="Open in the recording" onClick={() => open(i)}>
                  <Clip study={study} item={i} seconds={seconds} display={display} />
                </button>
                <div className="clip-meta">
                  <span className="clip-dot" style={{ background: i.color }} />
                  <b>{i.label}</b>
                  <span className="mono faint">{fmtTime(study, i.onset, timeFormat)}{i.duration > 0 ? ` · ${fmtDuration(i.duration)}` : ""}</span>
                </div>
                <div className="clip-text faint" title={i.text}>{i.text || "\u00a0"}</div>
                <div className="clip-actions">
                  <span className="faint clip-who">{i.who}</span>
                  {i.detection && study.can_annotate && (
                    <>
                      <button className="btn sm" disabled={busy === i.key} onClick={() => review(i, "dismissed")}><X size={14} /> Dismiss</button>
                      <button className="btn sm primary" disabled={busy === i.key} onClick={() => review(i, "confirmed")}><Check size={14} /> Confirm</button>
                    </>
                  )}
                  {i.annotation?.editable && (
                    <>
                      <select
                        className="select sm" aria-label="Category of this comment" disabled={busy === i.key} value={i.annotation.category}
                        onChange={(e) => relabel(i, e.target.value)}
                      >
                        <option value="">No category</option>
                        {[...new Set([...study.categories, i.annotation.category].filter(Boolean))].map((c) => <option key={c} value={c}>{c}</option>)}
                      </select>
                      {confirmDelete === i.key ? (
                        <button className="btn sm danger" disabled={busy === i.key} onClick={() => remove(i)}>Delete?</button>
                      ) : (
                        <button className="btn ghost icon sm" aria-label="Delete comment" title="Delete this comment" onClick={() => setConfirmDelete(i.key)}><Trash2 size={14} /></button>
                      )}
                    </>
                  )}
                  <button className="btn ghost icon sm" aria-label="Open in the recording" title="Open in the recording (Enter)" onClick={() => open(i)}><CornerDownRight size={14} /></button>
                </div>
              </div>
            ))}
          </div>
        )}
        {filtered.length > MAX_CLIPS && <p className="faint">Showing the first {MAX_CLIPS} of {filtered.length}. Narrow the list with the filters above.</p>}
      </div>
    </div>
  );
}
