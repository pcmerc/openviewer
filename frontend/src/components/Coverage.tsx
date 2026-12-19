import { ScanEye } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, type Coverage } from "../api";
import { fmtDuration, relTime } from "../time";

export type Span = [number, number];

const DWELL_MS = 700; // a page counts once it has been on screen this long
const FLUSH_MS = 10_000;
const MIN_GAP = 1; // shorter leftovers between pages are not worth a jump

/** Sorted spans with overlaps and near-touching neighbours joined. */
export function mergeSpans(spans: Span[], join = 0.5): Span[] {
  const out: Span[] = [];
  for (const [a, b] of [...spans].sort((x, y) => x[0] - y[0])) {
    if (b <= a) continue;
    const last = out[out.length - 1];
    if (last && a <= last[1] + join) last[1] = Math.max(last[1], b);
    else out.push([a, b]);
  }
  return out;
}

/** The stretches not in `spans`. */
export function unreadGaps(spans: Span[], duration: number): Span[] {
  const gaps: Span[] = [];
  let at = 0;
  for (const [a, b] of spans) {
    if (a - at >= MIN_GAP) gaps.push([at, a]);
    at = Math.max(at, b);
  }
  if (duration - at >= MIN_GAP) gaps.push([at, duration]);
  return gaps;
}

/**
 * Keeps track of the pages this reader has had on screen and reports them to
 * the server now and then. A page counts when its data has loaded, the tab is
 * visible, and it has stayed up for a moment (or the recording is playing).
 */
export function useCoverage(studyId: string, o: { t: number; len: number; duration: number; playing: boolean; ready: boolean; enabled: boolean }) {
  const [cov, setCov] = useState<Coverage | null>(null);
  const [local, setLocal] = useState<Span[]>([]); // seen in this visit
  const pending = useRef<Span[]>([]); // not sent yet

  useEffect(() => {
    setCov(null);
    setLocal([]);
    pending.current = [];
    if (!o.enabled) return;
    let alive = true;
    api.coverage(studyId).then((c) => alive && setCov(c), () => {});
    return () => { alive = false; };
  }, [studyId, o.enabled]);

  const flush = useCallback((keepalive = false) => {
    const spans = mergeSpans(pending.current).slice(0, 500);
    if (!spans.length) return;
    pending.current = [];
    api.addCoverage(studyId, spans, keepalive).then(setCov, () => {
      pending.current.push(...spans); // try again with the next batch
    });
  }, [studyId]);

  useEffect(() => {
    if (!o.enabled) return;
    const iv = setInterval(() => flush(), FLUSH_MS);
    const leave = () => flush(true);
    window.addEventListener("pagehide", leave);
    return () => {
      clearInterval(iv);
      window.removeEventListener("pagehide", leave);
      flush(true);
    };
  }, [flush, o.enabled]);

  useEffect(() => {
    if (!o.enabled || !o.ready || o.len <= 0) return;
    const span: Span = [o.t, Math.min(o.duration, o.t + o.len)];
    const add = () => {
      if (document.visibilityState !== "visible") return;
      pending.current.push(span);
      setLocal((cur) => mergeSpans([...cur, span]));
    };
    if (o.playing) {
      add();
      return;
    }
    const timer = setTimeout(add, DWELL_MS);
    return () => clearTimeout(timer);
  }, [o.t, o.len, o.duration, o.playing, o.ready, o.enabled]);

  const mine = useMemo(() => mergeSpans([...((cov?.mine.spans ?? []) as Span[]).map((s) => [s[0], s[1]] as Span), ...local]), [cov, local]);
  const seconds = mine.reduce((n, [a, b]) => n + (b - a), 0);
  const reset = useCallback(async () => {
    pending.current = [];
    setLocal([]);
    setCov(await api.resetCoverage(studyId));
  }, [studyId]);
  return { mine, fraction: o.duration > 0 ? Math.min(1, seconds / o.duration) : 0, seconds, readers: cov?.readers ?? [], reset };
}

/** Where the next unread stretch starts, looking past the page on screen first. Null when nothing is left. */
export function nextUnread(mine: Span[], duration: number, t: number, len: number): number | null {
  const gaps = unreadGaps(mine, duration);
  if (!gaps.length) return null;
  // A gap that reaches past this page: its unread part starts where the gap does, or where this page ends.
  const ahead = gaps.find(([, b]) => b > t + len + 1e-6);
  return ahead ? Math.max(ahead[0], t + len) : gaps[0][0];
}

const pct = (f: number) => (f >= 0.995 ? "100%" : f > 0 && f < 0.01 ? "<1%" : `${Math.floor(f * 100)}%`);

/** How much of the recording has been on this reader's screen, with what is left and who else has read it. */
export function CoverageButton({ fraction, seconds, duration, readers, left, onNext, onReset }: {
  fraction: number;
  seconds: number;
  duration: number;
  readers: Coverage["readers"];
  left: number; // unread stretches
  onNext: () => void;
  onReset: () => void;
}) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => !box.current?.contains(e.target as Node) && setOpen(false);
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [open]);
  const others = readers.filter((r) => !r.me);
  return (
    <span className="anchor" ref={box}>
      <button
        className={`btn sm ghost coverage-btn ${open ? "active" : ""}`}
        title="How much of this recording has been on your screen"
        aria-label={`Read ${pct(fraction)}`}
        aria-expanded={open}
        onClick={() => setOpen((x) => !x)}
      >
        <ScanEye size={15} /> <span className="tnum">{pct(fraction)}</span>
      </button>
      {open && (
        <div className="popover coverage-pop" role="dialog" aria-label="Review coverage">
          <div className="coverage-bar"><span style={{ width: `${fraction * 100}%` }} /></div>
          <div>
            <b>{pct(fraction)}</b> of this recording has been on your screen
            <span className="faint"> · {fmtDuration(seconds)} of {fmtDuration(duration)}</span>
          </div>
          <div className="faint" style={{ fontSize: 12 }}>
            {left === 0 ? "Nothing is left unread." : `${left} unread stretch${left === 1 ? "" : "es"}, shown as gaps in the bar on the timeline.`}
            {" "}This records what was displayed. It does not mark the study reviewed.
          </div>
          <div className="coverage-actions">
            <button className="btn sm primary" disabled={left === 0} onClick={() => { onNext(); setOpen(false); }}>Next unread <kbd>U</kbd></button>
            <button className="btn sm ghost" disabled={seconds === 0} onClick={() => confirm("Forget what you have read of this recording and start over? Other readers are not affected.") && onReset()}>Start over</button>
          </div>
          {others.length > 0 && (
            <div className="coverage-others">
              <div className="faint">Other readers</div>
              {others.map((r, i) => (
                <div key={i}><span>{r.name}</span><span className="tnum">{pct(r.fraction)}</span><span className="faint">{r.at ? relTime(r.at) : ""}</span></div>
              ))}
            </div>
          )}
        </div>
      )}
    </span>
  );
}
