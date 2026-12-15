import {
  ArrowLeft, BarChart3, ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight, Eye, EyeOff, Keyboard, MessageSquare, Pause, Play, Users,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, type Annotation, type StudyDetail, type Trends } from "../api";
import CommentsPanel from "../components/CommentsPanel";
import EegCanvas, { type EegView } from "../components/EegCanvas";
import Timeline from "../components/Timeline";
import TrendsPanel from "../components/TrendsPanel";
import { Ctl, initials, maskName } from "../components/ui";
import { useChunks } from "../components/useChunks";
import { HFFS, LFFS, SENSITIVITIES, SPEEDS, TIMEBASES, usePrefs } from "../prefs";
import { navigate } from "../router";
import { fmtTime } from "../time";

export default function Review({ id, initialTime }: { id: string; initialTime?: number }) {
  const [prefs, setPrefs] = usePrefs();
  const [study, setStudy] = useState<StudyDetail | null>(null);
  const [err, setErr] = useState("");
  const [annotations, setAnnotations] = useState<Annotation[]>([]);
  const [trends, setTrends] = useState<Trends | null>(null);
  const [t, setT] = useState(initialTime ?? 0);
  const [cursor, setCursor] = useState<number | null>(null);
  const [playing, setPlaying] = useState(false);
  const [showSide, setShowSide] = useState(true);
  const [plotWidth, setPlotWidth] = useState(1200);
  const [drawTick, setDrawTick] = useState(0);
  const composerRef = useRef<HTMLTextAreaElement>(null);

  const duration = study ? study.duration_seconds : 0;
  const tb = prefs.timebase;
  const clampT = useCallback((x: number) => Math.max(0, Math.min(x, Math.max(0, duration - tb))), [duration, tb]);

  // ----- data loading
  useEffect(() => {
    api.study(id).then(setStudy).catch((e) => setErr(e.status === 404 ? "This study doesn't exist or you don't have access to it." : e.message));
  }, [id]);

  const loadAnnotations = useCallback(
    (background = false) => api.annotations(id, background).then((r) => setAnnotations(r.items)).catch(() => {}),
    [id],
  );
  useEffect(() => {
    loadAnnotations();
  }, [loadAnnotations]);

  useEffect(() => {
    if (!study || !prefs.showTrends) return;
    let alive = true;
    api.trends(id).then((r) => alive && setTrends(r)).catch(() => alive && setTrends(null));
    return () => {
      alive = false;
    };
  }, [id, study?.duration_seconds, prefs.showTrends]); // eslint-disable-line react-hooks/exhaustive-deps

  // Multi-user sync: a cheap poll tells us when anyone changes comments, when a
  // live recording grows, and who else has this study open.
  const [viewers, setViewers] = useState<string[]>([]);
  const rev = useRef<number | null>(null);
  useEffect(() => {
    let alive = true;
    const poll = () =>
      api
        .live(id)
        .then((l) => {
          if (!alive) return;
          setViewers(l.viewers);
          if (rev.current !== null && l.annotations_rev !== rev.current) loadAnnotations(true);
          rev.current = l.annotations_rev;
          setStudy((cur) => (cur && l.duration_seconds > cur.duration_seconds + 0.5 ? { ...cur, duration_seconds: l.duration_seconds } : cur));
        })
        .catch(() => {});
    poll();
    const iv = setInterval(poll, 4000);
    return () => {
      alive = false;
      clearInterval(iv);
    };
  }, [id, loadAnnotations]);

  // Use the preferred montage if it applies to this recording, else the study's best one.
  const montage = study?.montages.some((m) => m.id === prefs.montage) ? prefs.montage : study?.montages[0]?.id ?? "referential";

  const maxPoints = Math.min(20000, Math.max(256, Math.ceil((plotWidth * (window.devicePixelRatio || 1)) / 256) * 256 * 2));
  const { get, version } = useChunks(id, { montage, lff: prefs.lff, hff: prefs.hff, notch: prefs.notch, chunk: tb, maxPoints });

  // Prefetch neighbours.
  useEffect(() => {
    const k = Math.floor(t / tb);
    get(k + 2);
    if (k > 0) get(k - 1);
  }, [t, tb, get, version]);

  // ----- playback (rAF updates the canvas directly; React state at ~8 Hz)
  const view: EegView = { t, timebase: tb, sensitivity: prefs.sensitivity, showGrid: prefs.showGrid, showCalibration: prefs.showCalibration, timeFormat: prefs.timeFormat };
  const viewRef = useRef<EegView>(view);
  viewRef.current = { ...view, t: playing ? viewRef.current.t : t };

  useEffect(() => {
    if (!playing) return;
    let raf = 0;
    let last = performance.now();
    let lastState = last;
    const step = (now: number) => {
      const dt = (now - last) / 1000;
      last = now;
      const v = viewRef.current;
      const k = Math.floor(v.t / v.timebase);
      // Wait for data rather than scrolling into blank space.
      if (get(k + 1) || (k + 1) * v.timebase >= duration) {
        v.t = Math.min(v.t + dt * prefs.playbackSpeed, Math.max(0, duration - v.timebase));
      }
      setDrawTick((x) => x + 1);
      if (now - lastState > 120) {
        lastState = now;
        setT(v.t);
      }
      if (v.t >= duration - v.timebase) {
        setPlaying(false);
        setT(v.t);
        return;
      }
      raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [playing, prefs.playbackSpeed, duration, get]);

  const seek = useCallback(
    (x: number) => {
      const nt = clampT(x);
      viewRef.current.t = nt;
      setT(nt);
    },
    [clampT],
  );

  // ----- keyboard
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement).tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      const cur = viewRef.current.t;
      if (e.key === "ArrowRight") seek(cur + (e.shiftKey ? 1 : tb));
      else if (e.key === "ArrowLeft") seek(cur - (e.shiftKey ? 1 : tb));
      else if (e.key === "Home") seek(0);
      else if (e.key === "End") seek(duration);
      else if (e.key === " ") setPlaying((p) => !p);
      else if (e.key === "ArrowUp") setPrefs({ sensitivity: SENSITIVITIES[Math.max(0, SENSITIVITIES.indexOf(prefs.sensitivity) - 1)] });
      else if (e.key === "ArrowDown") setPrefs({ sensitivity: SENSITIVITIES[Math.min(SENSITIVITIES.length - 1, SENSITIVITIES.indexOf(prefs.sensitivity) + 1)] });
      else if (e.key.toLowerCase() === "c") {
        setShowSide(true);
        setTimeout(() => composerRef.current?.focus(), 0);
      } else if (e.key.toLowerCase() === "n" || e.key.toLowerCase() === "p") {
        const sorted = [...annotations].sort((a, b) => a.onset - b.onset);
        const next = e.key.toLowerCase() === "n" ? sorted.find((a) => a.onset > cur + tb / 2 + 0.01) : [...sorted].reverse().find((a) => a.onset < cur + tb / 2 - 0.5);
        if (next) seek(next.onset - tb / 2);
      } else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [seek, tb, duration, prefs.sensitivity, setPrefs, annotations]);

  const montages = useMemo(() => study?.montages ?? [], [study]);

  if (err)
    return (
      <div className="page">
        <div className="page-inner">
          <div className="error-banner">{err}</div>
          <div>
            <button className="btn" onClick={() => navigate("/")}>
              <ArrowLeft size={16} /> Back to studies
            </button>
          </div>
        </div>
      </div>
    );
  if (!study) return <div className="review" />;

  const jump = (x: number) => seek(x - tb / 2);

  return (
    <div className="review">
      <div className="review-head">
        <button className="btn ghost icon" aria-label="Back to studies" onClick={() => navigate("/")}>
          <ArrowLeft size={18} />
        </button>
        <div className="pt">
          <div className="n">{maskName(study.patient_name, prefs.showPatientNames)}</div>
          <div className="s">
            MRN <span className="mono">{study.patient.id || "—"}</span> · {study.test_date} · {study.location.name} · {study.channels.length} ch @ {study.sampling_rate} Hz
          </div>
        </div>
        <button
          className="btn ghost icon sm"
          title={prefs.showPatientNames ? "Hide patient name" : "Show patient name"}
          aria-label="Toggle patient name"
          onClick={() => setPrefs({ showPatientNames: !prefs.showPatientNames })}
        >
          {prefs.showPatientNames ? <Eye size={15} /> : <EyeOff size={15} />}
        </button>
        <div className="spacer" />
        {viewers.length > 0 && (
          <div className="viewers" title={`Also viewing: ${viewers.join(", ")}`}>
            <Users size={14} />
            <div className="stack-avatars">
              {viewers.slice(0, 4).map((v) => (
                <span key={v} className="avatar">{initials(v)}</span>
              ))}
            </div>
            <span>{viewers.length === 1 ? `${viewers[0]} is also viewing` : `${viewers.length} others viewing`}</span>
          </div>
        )}
        <div className="clock" title="Current window">
          {fmtTime(study, t, prefs.timeFormat)}
          <span className="faint">/</span>
          <span className="faint">{fmtTime(study, duration, prefs.timeFormat)}</span>
        </div>
        <button className={`btn icon ${prefs.showTrends ? "active" : ""}`} title="Trends" aria-label="Toggle trends" onClick={() => setPrefs({ showTrends: !prefs.showTrends })}>
          <BarChart3 size={17} />
        </button>
        <button className={`btn icon ${showSide ? "active" : ""}`} title="Comments" aria-label="Toggle comments" onClick={() => setShowSide((s) => !s)}>
          <MessageSquare size={17} />
        </button>
      </div>

      <div className="toolbar">
        <div className="seg" role="group" aria-label="Playback">
          <button title="Start (Home)" onClick={() => seek(0)}><ChevronsLeft size={15} /></button>
          <button title="Previous page (←)" onClick={() => seek(t - tb)}><ChevronLeft size={15} /></button>
          <button className="on" title="Play/pause (Space)" onClick={() => setPlaying((p) => !p)} style={{ width: 40 }}>
            {playing ? <Pause size={15} /> : <Play size={15} />}
          </button>
          <button title="Next page (→)" onClick={() => seek(t + tb)}><ChevronRight size={15} /></button>
          <button title="End (End)" onClick={() => seek(duration)}><ChevronsRight size={15} /></button>
        </div>
        <Ctl label="Speed" value={prefs.playbackSpeed} options={SPEEDS} onChange={(v) => setPrefs({ playbackSpeed: v })} format={(v) => `${v}×`} />
        <div className="sep" />
        <Ctl label="Montage" value={montage} options={montages.map((m) => m.id)} onChange={(v) => setPrefs({ montage: v })} format={(v) => montages.find((m) => m.id === v)?.name ?? v} />
        <Ctl label="Time" value={tb} options={TIMEBASES} onChange={(v) => { setPrefs({ timebase: v }); seek(t); }} format={(v) => `${v} s`} title="Seconds per page" />
        <Ctl label="Sens" value={prefs.sensitivity} options={SENSITIVITIES} onChange={(v) => setPrefs({ sensitivity: v })} format={(v) => `${v} µV/mm`} title="Sensitivity (↑/↓)" />
        <div className="sep" />
        <Ctl label="LFF" value={prefs.lff} options={LFFS} onChange={(v) => setPrefs({ lff: v })} format={(v) => (v === null ? "Off" : `${v} Hz`)} title="Low-frequency filter" />
        <Ctl label="HFF" value={prefs.hff} options={HFFS} onChange={(v) => setPrefs({ hff: v })} format={(v) => (v === null ? "Off" : `${v} Hz`)} title="High-frequency filter" />
        <Ctl label="Notch" value={prefs.notch} options={[null, 50, 60]} onChange={(v) => setPrefs({ notch: v })} format={(v) => (v === null ? "Off" : `${v} Hz`)} />
        <div className="spacer" />
        <span
          className="btn ghost icon"
          tabIndex={0}
          aria-label="Keyboard shortcuts"
          title={"Keyboard shortcuts\n← / →  previous / next page\nShift + ← / →  1 second\nSpace  play / pause\n↑ / ↓  sensitivity\nN / P  next / previous comment\nC  new comment"}
        >
          <Keyboard size={16} />
        </span>
      </div>

      <div className="review-body">
        <div className="review-center">
          {prefs.showTrends && (
            <TrendsPanel trends={trends} windowStart={t} windowLen={tb} annotations={annotations} onSeek={jump} />
          )}
          <EegCanvas
            study={study}
            view={view}
            viewRef={viewRef}
            getChunk={get}
            version={version}
            annotations={annotations}
            cursor={cursor}
            onPick={setCursor}
            onSize={setPlotWidth}
            drawTick={drawTick}
          />
          <Timeline study={study} duration={duration} windowStart={t} windowLen={tb} annotations={annotations} onSeek={seek} timeFormat={prefs.timeFormat} />
        </div>
        {showSide && (
          <CommentsPanel
            study={study}
            annotations={annotations}
            reload={() => loadAnnotations()}
            cursor={cursor}
            windowStart={t}
            onJump={(x) => {
              setCursor(x);
              jump(x);
            }}
            composerRef={composerRef}
          />
        )}
      </div>
    </div>
  );
}
