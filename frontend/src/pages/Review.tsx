import {
  Activity, ArrowLeft, ArrowLeftRight, BarChart3, Blocks, Bookmark, Camera, ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight, Columns2, Download, Eye,
  EyeOff, FilePenLine, FileText, Keyboard, Link2, MessageSquare, Palette, Pause, Play, Rows3, ScanSearch, StepBack, StepForward, Users, Video, VideoOff, X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, type Annotation, type Detection, type DetectionRun, type ReviewState, type StudyDetail, type StudyVideos, type Trends } from "../api";
import AnalysisDialog from "../components/AnalysisDialog";
import ChannelsPanel from "../components/ChannelsPanel";
import DetectionsPanel from "../components/DetectionsPanel";
import ExportDialog from "../components/ExportDialog";
import ReportPanel from "../components/ReportPanel";
import CommentsPanel from "../components/CommentsPanel";
import EegCanvas, { type EegView, type SnapshotFn } from "../components/EegCanvas";
import MontageEditor from "../components/MontageEditor";
import ShortcutsDialog from "../components/ShortcutsDialog";
import SnapshotDialog from "../components/SnapshotDialog";
import Timeline from "../components/Timeline";
import TrendsPanel from "../components/TrendsPanel";
import VideoPanel from "../components/VideoPanel";
import ViewsPanel from "../components/ViewsPanel";
import { Ctl, initials, maskName, useToast } from "../components/ui";
import { useChunks } from "../components/useChunks";
import { HFFS, LFFS, PAGE_INTERVALS, SENSITIVITIES, SPEEDS, TIMEBASES, usePrefs, type ViewPreset } from "../prefs";
import { navigate } from "../router";
import { fmtTime, parseTimeInput } from "../time";

/** "12 min after" / "3 s before" the pinned page. */
function fmtGap(d: number): string {
  const a = Math.abs(d);
  const txt = a < 60 ? `${Math.round(a)} s` : a < 3600 ? `${Math.round(a / 60)} min` : `${(a / 3600).toFixed(1)} h`;
  return a < 0.5 ? "same time as pinned" : `${txt} ${d > 0 ? "after" : "before"} pinned`;
}

export default function Review({ id, initialTime, initialPanel }: { id: string; initialTime?: number; initialPanel?: "report" }) {
  const [prefs, setPrefs] = usePrefs();
  const [study, setStudy] = useState<StudyDetail | null>(null);
  const [err, setErr] = useState("");
  const [annotations, setAnnotations] = useState<Annotation[]>([]);
  const [trends, setTrends] = useState<Trends | null>(null);
  const [t, setT] = useState(initialTime ?? 0);
  const [cursor, setCursor] = useState<number | null>(null);
  const [playing, setPlaying] = useState(false);
  const [showSide, setShowSide] = useState(true);
  const [sideTab, setSideTab] = useState<"comments" | "candidates" | "report">(initialPanel ?? "comments");
  const [det, setDet] = useState<{ run: DetectionRun | null; items: Detection[] }>({ run: null, items: [] });
  const [measured, setMeasured] = useState<{ tA: number; tB: number } | null>(null);
  const [analysis, setAnalysis] = useState(false);
  const [plotWidth, setPlotWidth] = useState(1200);
  const [drawTick, setDrawTick] = useState(0);
  const composerRef = useRef<HTMLTextAreaElement>(null);
  const [labels, setLabels] = useState<string[]>([]);
  const [showChannels, setShowChannels] = useState(false);
  const [goto, setGoto] = useState<string | null>(null);
  const [editMontage, setEditMontage] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [showViews, setShowViews] = useState(false);
  const [compareT, setCompareT] = useState<number | null>(null); // split view: the pinned page's start
  const [snapshot, setSnapshot] = useState(false);
  const snapMain = useRef<SnapshotFn | null>(null);
  const snapCompare = useRef<SnapshotFn | null>(null);
  const [montageRev, setMontageRev] = useState(0);
  const [showKeys, setShowKeys] = useState(false);
  const [videos, setVideos] = useState<StudyVideos | null>(null);
  const toast = useToast();
  const loadDetections = useCallback(
    (background = false) => api.detections(id, background).then(setDet).catch(() => {}),
    [id],
  );
  useEffect(() => {
    loadDetections();
  }, [loadDetections]);
  // While a search runs, follow its progress.
  useEffect(() => {
    if (det.run?.status !== "running") return;
    const iv = setInterval(() => loadDetections(true), 2000);
    return () => clearInterval(iv);
  }, [det.run?.status, loadDetections]);
  const openCandidates = useMemo(() => det.items.filter((d) => d.status === "candidate"), [det.items]);
  const setReview = (state: ReviewState) =>
    api
      .setReview(id, state)
      .then((r) => {
        setStudy((cur) => (cur ? { ...cur, review: r.review } : cur));
        if (state === "reviewed") toast("Study marked as reviewed");
      })
      .catch((e) => toast((e as Error).message, "warn"));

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

  // Video recorded with the study; looked for again as a live recording grows.
  const videoEpoch = Math.floor((study?.duration_seconds ?? 0) / 60);
  useEffect(() => {
    if (!study) return;
    let alive = true;
    api.videos(id, videoEpoch > 0).then((r) => alive && setVideos(r)).catch(() => {});
    return () => {
      alive = false;
    };
  }, [id, !study, videoEpoch]); // eslint-disable-line react-hooks/exhaustive-deps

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
  const { get, version } = useChunks(id, { montage, lff: prefs.lff, hff: prefs.hff, notch: prefs.notch, chunk: tb, maxPoints, rev: montageRev });

  // After saving or deleting a montage: refresh the study's montage list and redraw.
  const montagesChanged = (selectId?: string) => {
    api.study(id).then((s) => setStudy((cur) => (cur ? { ...cur, montages: s.montages } : s))).catch(() => {});
    if (selectId) setPrefs({ montage: selectId });
    setMontageRev((r) => r + 1);
    setEditMontage(false);
  };

  // Prefetch neighbours.
  useEffect(() => {
    const k = Math.floor(t / tb);
    get(k + 2);
    if (k > 0) get(k - 1);
  }, [t, tb, get, version]);

  // ----- playback (rAF updates the canvas directly; React state at ~8 Hz)
  const view: EegView = {
    t, timebase: tb, sensitivity: prefs.sensitivity, showGrid: prefs.showGrid, showCalibration: prefs.showCalibration, timeFormat: prefs.timeFormat,
    traceColors: prefs.traceColors,
  };
  const viewRef = useRef<EegView>(view);
  viewRef.current = { ...view, t: playing ? viewRef.current.t : t };
  const compareView: EegView = { ...view, t: compareT ?? 0 };
  const compareRef = useRef<EegView>(compareView);
  compareRef.current = compareView;

  useEffect(() => {
    if (!playing || prefs.pageEvery) return;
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
  }, [playing, prefs.playbackSpeed, prefs.pageEvery, duration, get]);

  // ----- video: which moment of the recording the video window shows.
  // Paused: the time clicked on this page, else the start of the page. Scrolling: a fixed
  // point of the moving page. Auto-paging: a line sweeping across each page.
  const hasVideo = !!videos && videos.items.length > 0;
  // Files that are there but can't be offered: the button explains why instead of opening a window.
  const videoProblem = !videos || hasVideo ? "" : [
    videos.unplayable.count ? `${videos.unplayable.count} video file${videos.unplayable.count === 1 ? "" : "s"} with this study can't be played in a browser (${videos.unplayable.types.join(", ")}). Convert to MP4 (H.264) or WebM.` : "",
    videos.incomplete ? `${videos.incomplete} video file${videos.incomplete === 1 ? " is" : "s are"} still being recorded or can't be read.` : "",
  ].filter(Boolean).join(" ");
  const videoOpen = hasVideo && prefs.showVideo;
  const videoAnchor = useRef(0);
  const pageShown = useRef(performance.now());
  const videoTime = useRef<() => number>(() => 0);
  videoTime.current = () => {
    const v = viewRef.current;
    let x = v.t;
    if (playing) {
      x += prefs.pageEvery
        ? Math.min(v.timebase, ((performance.now() - pageShown.current) / 1000) * (v.timebase / prefs.pageEvery))
        : videoAnchor.current;
    } else if (cursor !== null && cursor >= v.t && cursor <= v.t + v.timebase) x = cursor;
    return Math.min(x, Math.max(0, duration));
  };
  const videoOpenRef = useRef(videoOpen);
  videoOpenRef.current = videoOpen;
  useEffect(() => {
    if (!playing) return;
    const v = viewRef.current;
    videoAnchor.current = cursor !== null && cursor >= v.t && cursor <= v.t + v.timebase ? cursor - v.t : 0;
    pageShown.current = performance.now();
    const at = videoTime.current;
    return () => {
      // Stopping: leave the cursor on the moment the video had reached, so it stays on that frame.
      if (!videoOpenRef.current) return;
      const x = at();
      setCursor(x > viewRef.current.t + 0.01 ? x : null);
    };
  }, [playing]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    pageShown.current = performance.now();
  }, [t]);
  // The sweeping line needs redrawing between page turns.
  useEffect(() => {
    if (!videoOpen || !playing || !prefs.pageEvery) return;
    let raf = requestAnimationFrame(function loop() {
      setDrawTick((x) => x + 1);
      raf = requestAnimationFrame(loop);
    });
    return () => cancelAnimationFrame(raf);
  }, [videoOpen, playing, prefs.pageEvery]);
  const videoSpans = useMemo(
    () => (videos?.items ?? []).filter((f) => f.start !== null).map((f) => ({ start: f.start as number, end: (f.start as number) + (f.duration ?? 0) })),
    [videos],
  );

  const seek = useCallback(
    (x: number) => {
      const nt = clampT(x);
      viewRef.current.t = nt;
      setT(nt);
    },
    [clampT],
  );

  // Auto-paging: each page stays on screen for pageEvery seconds, and waits for its data.
  useEffect(() => {
    if (!playing || !prefs.pageEvery) return;
    let timer = 0;
    const tick = () => {
      const v = viewRef.current;
      if (v.t >= Math.max(0, duration - v.timebase) - 1e-6) {
        setPlaying(false);
        return;
      }
      if (!get(Math.floor(v.t / v.timebase + 1e-6) + 1)) {
        timer = window.setTimeout(tick, 200);
        return;
      }
      seek(v.t + v.timebase);
      timer = window.setTimeout(tick, prefs.pageEvery * 1000);
    };
    timer = window.setTimeout(tick, prefs.pageEvery * 1000);
    return () => clearTimeout(timer);
  }, [playing, prefs.pageEvery, duration, get, seek]);

  // Centre the next (dir 1) or previous (dir -1) comment in the window,
  // only counting the category chosen for N / P, if any.
  const gotoComment = useCallback(
    (dir: 1 | -1) => {
      const cur = viewRef.current.t;
      const sorted = annotations.filter((a) => !prefs.jumpCategory || a.category === prefs.jumpCategory).sort((a, b) => a.onset - b.onset);
      const next = dir === 1 ? sorted.find((a) => a.onset > cur + tb / 2 + 0.01) : [...sorted].reverse().find((a) => a.onset < cur + tb / 2 - 0.5);
      if (next) seek(next.onset - tb / 2);
      else if (prefs.jumpCategory) toast(`No ${dir === 1 ? "later" : "earlier"} ${prefs.jumpCategory} comment`);
      return !!next;
    },
    [annotations, seek, tb, prefs.jumpCategory, toast],
  );

  // One-key event marking: a comment with only a category, at the clicked
  // time if it is on this page, else the middle of the page.
  const mark = useCallback(
    async (category: string) => {
      if (!study) return;
      if (!study.can_annotate) {
        toast("You can't add comments to this study.", "warn");
        return;
      }
      const v = viewRef.current;
      const at = cursor !== null && cursor >= v.t && cursor <= v.t + v.timebase ? cursor : v.t + v.timebase / 2;
      try {
        const r = await api.createAnnotation(id, { onset: Math.max(0, at), duration: 0, category, text: "" });
        if (r.warning) toast(r.warning, "warn");
        else toast(`${category} marked at ${fmtTime(study, at, prefs.timeFormat)}`);
        loadAnnotations();
      } catch (e) {
        toast((e as Error).message, "warn");
      }
    },
    [study, cursor, id, prefs.timeFormat, toast, loadAnnotations],
  );

  const applyView = useCallback(
    (v: ViewPreset) => {
      const ok = !!study?.montages.some((m) => m.id === v.montage);
      setPrefs({ ...(ok ? { montage: v.montage } : {}), timebase: v.timebase, sensitivity: v.sensitivity, lff: v.lff, hff: v.hff, notch: v.notch });
      toast(ok ? `View: ${v.name}` : `View: ${v.name} (montage not available for this study)`);
    },
    [study, setPrefs, toast],
  );

  // A link to this study at the comment cursor, or else at the current page.
  const copyLink = useCallback(async () => {
    const at = cursor ?? viewRef.current.t;
    const url = `${location.origin}/review/${id}?t=${Math.max(0, at).toFixed(1)}`;
    try {
      await navigator.clipboard.writeText(url);
      toast(`Link copied: ${study ? fmtTime(study, at, prefs.timeFormat) : ""}. Only people with access to this study can open it.`);
    } catch {
      window.prompt("Copy this link", url);
    }
  }, [cursor, id, study, prefs.timeFormat, toast]);

  // ----- keyboard
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement).tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      const cur = viewRef.current.t;
      const markKey = /^Digit([1-9])$/.exec(e.code);
      if (e.shiftKey && markKey && !e.ctrlKey && !e.metaKey && !e.altKey) {
        const category = study?.categories[Number(markKey[1]) - 1];
        if (!category) return;
        mark(category);
      } else if (e.key === "?") setShowKeys((x) => !x);
      else if (e.key === "ArrowRight" || e.key === "PageDown") seek(cur + (e.shiftKey ? 1 : tb));
      else if (e.key === "ArrowLeft" || e.key === "PageUp") seek(cur - (e.shiftKey ? 1 : tb));
      else if (e.key === "Home") seek(0);
      else if (e.key === "End") seek(duration);
      else if (e.key === " ") setPlaying((p) => !p);
      else if (e.key === "ArrowUp") setPrefs({ sensitivity: SENSITIVITIES[Math.max(0, SENSITIVITIES.indexOf(prefs.sensitivity) - 1)] });
      else if (e.key === "ArrowDown") setPrefs({ sensitivity: SENSITIVITIES[Math.min(SENSITIVITIES.length - 1, SENSITIVITIES.indexOf(prefs.sensitivity) + 1)] });
      else if (e.key.toLowerCase() === "c") {
        setShowSide(true);
        setSideTab("comments");
        setTimeout(() => composerRef.current?.focus(), 0);
      } else if (e.key.toLowerCase() === "n" || e.key.toLowerCase() === "p") {
        gotoComment(e.key.toLowerCase() === "n" ? 1 : -1);
      } else if (e.key.toLowerCase() === "g") {
        setGoto("");
      } else if (e.key.toLowerCase() === "v" && !e.ctrlKey && !e.metaKey && !e.altKey && hasVideo) {
        setPrefs({ showVideo: !prefs.showVideo });
      } else if (/^[1-9]$/.test(e.key) && !e.ctrlKey && !e.metaKey && !e.altKey && prefs.viewPresets[Number(e.key) - 1]) {
        applyView(prefs.viewPresets[Number(e.key) - 1]);
      } else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [seek, tb, duration, prefs.sensitivity, prefs.viewPresets, prefs.showVideo, hasVideo, setPrefs, gotoComment, applyView, mark, study]);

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
        <select
          className={`select sm review-select ${study.review.state}`}
          aria-label="Review state"
          title={study.review.by ? `${study.review.state === "reviewed" ? "Reviewed" : "In review"} by ${study.review.by}` : "Shared review state"}
          value={study.review.state}
          disabled={!study.can_annotate}
          onChange={(e) => setReview(e.target.value as ReviewState)}
        >
          <option value="new">Not reviewed</option>
          <option value="in_review">In review</option>
          <option value="reviewed">Reviewed ✓</option>
        </select>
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
        {goto === null ? (
          <button className="clock clock-btn" title="Go to time (G)" onClick={() => setGoto("")}>
            {fmtTime(study, t, prefs.timeFormat)}
            <span className="faint">/</span>
            <span className="faint">{fmtTime(study, duration, prefs.timeFormat)}</span>
            <span className="page">
              page {Math.floor(t / tb + 1e-6) + 1} of {Math.max(1, Math.ceil(duration / tb - 1e-6))}
            </span>
          </button>
        ) : (
          <form
            className="clock"
            onSubmit={(e) => {
              e.preventDefault();
              const x = parseTimeInput(study, goto, prefs.timeFormat);
              if (x === null) return;
              seek(x);
              setGoto(null);
            }}
          >
            <input
              autoFocus
              aria-label="Go to time"
              placeholder={prefs.timeFormat === "clock" ? "hh:mm:ss" : "hh:mm:ss or s"}
              value={goto}
              onChange={(e) => setGoto(e.target.value)}
              onBlur={() => setGoto(null)}
              onKeyDown={(e) => e.key === "Escape" && setGoto(null)}
              className={goto && parseTimeInput(study, goto, prefs.timeFormat) === null ? "bad" : ""}
            />
            <span className="faint">{prefs.timeFormat === "clock" ? "clock time" : "elapsed"}</span>
          </form>
        )}
        <button className="btn icon" title="Copy a link to this time (the comment cursor, or else this page)" aria-label="Copy link to this time" onClick={copyLink}>
          <Link2 size={17} />
        </button>
        <button className="btn icon" title="Analysis: spectrum and scalp map of this page or a measured stretch" aria-label="Analysis" onClick={() => setAnalysis(true)}>
          <Activity size={17} />
        </button>
        <button className="btn icon" title="Snapshot of the EEG on screen, with scale bars" aria-label="Snapshot" onClick={() => setSnapshot(true)}>
          <Camera size={17} />
        </button>
        {hasVideo && (
          <button className={`btn icon ${videoOpen ? "active" : ""}`} title="Video, in step with the EEG (V)" aria-label="Toggle video" onClick={() => setPrefs({ showVideo: !prefs.showVideo })}>
            <Video size={17} />
            {videos!.items.some((f) => f.start === null) && <span className="icon-dot" />}
          </button>
        )}
        {videoProblem && (
          <button className="btn icon" title={videoProblem} aria-label="Video can't be played" onClick={() => toast(videoProblem, "warn")}>
            <VideoOff size={17} />
          </button>
        )}
        <button className="btn icon" title="Study report" aria-label="Study report" onClick={() => navigate(`/report/${study.id}`)}>
          <FileText size={17} />
        </button>
        <button className="btn icon" title="Export EDF+" aria-label="Export EDF+" disabled={!study.can_annotate} onClick={() => setExporting(true)}>
          <Download size={17} />
        </button>
        <button className={`btn icon ${prefs.showTrends ? "active" : ""}`} title="Trends" aria-label="Toggle trends" onClick={() => setPrefs({ showTrends: !prefs.showTrends })}>
          <BarChart3 size={17} />
        </button>
        <button
          className={`btn icon ${showSide && sideTab === "candidates" ? "active" : ""}`}
          title="Automated spike and seizure candidates"
          aria-label="Toggle candidates"
          onClick={() => {
            setSideTab("candidates");
            setShowSide((s) => !(s && sideTab === "candidates"));
          }}
        >
          <ScanSearch size={17} />
          {openCandidates.length > 0 && <span className="icon-count">{openCandidates.length > 99 ? "99+" : openCandidates.length}</span>}
        </button>
        <button
          className={`btn icon ${showSide && sideTab === "comments" ? "active" : ""}`}
          title="Comments"
          aria-label="Toggle comments"
          onClick={() => {
            setSideTab("comments");
            setShowSide((s) => !(s && sideTab === "comments"));
          }}
        >
          <MessageSquare size={17} />
        </button>
        <button
          className={`btn icon ${showSide && sideTab === "report" ? "active" : ""}`}
          title={study.report === "signed" ? "Report (signed)" : study.report === "submitted" ? "Report (awaiting co-signature)" : study.report === "draft" ? "Report (draft)" : "Write the report"}
          aria-label="Toggle report"
          onClick={() => {
            setSideTab("report");
            setShowSide((s) => !(s && sideTab === "report"));
          }}
        >
          <FilePenLine size={17} />
          {(study.report === "draft" || study.report === "submitted") && <span className="icon-dot" />}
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
        <div className="seg" role="group" aria-label="Comments">
          <button title="Previous comment (P)" aria-label="Previous comment" disabled={!annotations.length} onClick={() => gotoComment(-1)}><StepBack size={15} /></button>
          <button title="Next comment (N)" aria-label="Next comment" disabled={!annotations.length} onClick={() => gotoComment(1)}><StepForward size={15} /></button>
        </div>
        <div className="ctl jump-select" title="Which comments N / P and the arrows go to">
          <select aria-label="Comments N and P go to" value={prefs.jumpCategory} onChange={(e) => setPrefs({ jumpCategory: e.target.value })}>
            <option value="">All comments</option>
            {[...new Set([...study.categories, ...(prefs.jumpCategory ? [prefs.jumpCategory] : [])])].map((c) => (
              <option key={c} value={c}>{c}</option>
            ))}
          </select>
        </div>
        <Ctl
          label="Play"
          value={prefs.pageEvery ? `p${prefs.pageEvery}` : `s${prefs.playbackSpeed}`}
          options={[...SPEEDS.map((v) => `s${v}`), ...PAGE_INTERVALS.map((v) => `p${v}`)]}
          onChange={(v) => setPrefs(v[0] === "p" ? { pageEvery: Number(v.slice(1)) } : { pageEvery: 0, playbackSpeed: Number(v.slice(1)) })}
          format={(v) => (v[0] === "p" ? `Page every ${v.slice(1)} s` : `Scroll ${v.slice(1)}×`)}
          title="Space plays: scroll smoothly, or turn a page every few seconds"
        />
        <div className="sep" />
        <div className="anchor">
          <button className={`btn sm ${showViews ? "active" : ""}`} title="Saved views (keys 1–9)" onClick={() => setShowViews((x) => !x)}>
            <Bookmark size={14} /> Views
          </button>
          {showViews && (
            <ViewsPanel
              views={prefs.viewPresets}
              current={{ montage, timebase: tb, sensitivity: prefs.sensitivity, lff: prefs.lff, hff: prefs.hff, notch: prefs.notch }}
              montageName={(mid) => montages.find((m) => m.id === mid)?.name ?? null}
              onApply={applyView}
              onChange={(v) => setPrefs({ viewPresets: v })}
              onClose={() => setShowViews(false)}
            />
          )}
        </div>
        <Ctl
          label="Montage"
          value={montage}
          options={montages.map((m) => m.id)}
          onChange={(v) => setPrefs({ montage: v })}
          format={(v) => {
            const m = montages.find((x) => x.id === v);
            return m ? (m.custom ? `${m.name} · ${m.shared ? "shared" : "mine"}` : m.name) : v;
          }}
        />
        <button className="btn icon sm" title="Montage editor: build or change a montage" aria-label="Montage editor" disabled={!study.can_annotate} onClick={() => setEditMontage(true)}>
          <Blocks size={15} />
        </button>
        <div className="anchor">
          <button
            className={`btn sm ${showChannels ? "active" : ""}`}
            title="Show, hide, reorder and scale channels"
            disabled={!labels.length}
            onClick={() => setShowChannels((x) => !x)}
          >
            <Rows3 size={14} /> Channels
            {prefs.channelLayouts[montage]?.hidden.length ? <span className="badge">{prefs.channelLayouts[montage].hidden.length} hidden</span> : null}
          </button>
          {showChannels && (
            <ChannelsPanel
              labels={labels}
              layout={prefs.channelLayouts[montage]}
              montageName={montages.find((m) => m.id === montage)?.name ?? montage}
              onChange={(l) => {
                const next = { ...prefs.channelLayouts };
                if (l) next[montage] = l;
                else delete next[montage];
                setPrefs({ channelLayouts: next });
              }}
              onClose={() => setShowChannels(false)}
            />
          )}
        </div>
        <button
          className={`btn icon sm ${compareT !== null ? "active" : ""}`}
          title={compareT !== null ? "Close the split view" : "Split view: pin this page beside the EEG to compare with another time"}
          aria-label="Split view"
          onClick={() => setCompareT((c) => (c === null ? t : null))}
        >
          <Columns2 size={15} />
        </button>
        <button
          className={`btn icon sm ${prefs.traceColors === "hemisphere" ? "active" : ""}`}
          title={prefs.traceColors === "hemisphere" ? "Colours: left blue, right red, midline neutral, other green (click for one colour)" : "Colour channels by left / right / midline"}
          aria-label="Colour channels by hemisphere"
          onClick={() => setPrefs({ traceColors: prefs.traceColors === "hemisphere" ? "single" : "hemisphere" })}
        >
          <Palette size={15} />
        </button>
        <Ctl label="Time" value={tb} options={TIMEBASES} onChange={(v) => { setPrefs({ timebase: v }); seek(t); }} format={(v) => `${v} s`} title="Seconds per page" />
        <Ctl label="Sens" value={prefs.sensitivity} options={SENSITIVITIES} onChange={(v) => setPrefs({ sensitivity: v })} format={(v) => `${v} µV/mm`} title="Sensitivity (↑/↓)" />
        <div className="sep" />
        <Ctl label="LFF" value={prefs.lff} options={LFFS} onChange={(v) => setPrefs({ lff: v })} format={(v) => (v === null ? "Off" : `${v} Hz`)} title="Low-frequency filter" />
        <Ctl label="HFF" value={prefs.hff} options={HFFS} onChange={(v) => setPrefs({ hff: v })} format={(v) => (v === null ? "Off" : `${v} Hz`)} title="High-frequency filter" />
        <Ctl label="Notch" value={prefs.notch} options={[null, 50, 60]} onChange={(v) => setPrefs({ notch: v })} format={(v) => (v === null ? "Off" : `${v} Hz`)} />
        <div className="spacer" />
        <button className="btn ghost icon" aria-label="Keyboard shortcuts" title="Keyboard shortcuts (?)" onClick={() => setShowKeys(true)}>
          <Keyboard size={16} />
        </button>
      </div>

      {showKeys && <ShortcutsDialog categories={study.categories} canMark={study.can_annotate} onClose={() => setShowKeys(false)} />}

      {analysis && (
        <AnalysisDialog
          study={study}
          montage={montage}
          page={{ start: t, duration: Math.min(tb, Math.max(1, duration - t)) }}
          measured={measured ? { start: measured.tA, duration: measured.tB - measured.tA } : null}
          cursor={cursor}
          filters={{ lff: prefs.lff, hff: prefs.hff, notch: prefs.notch }}
          timeFormat={prefs.timeFormat}
          onClose={() => setAnalysis(false)}
        />
      )}

      {snapshot && (
        <SnapshotDialog
          study={study}
          panes={compareT !== null ? [{ snap: snapCompare.current, t: compareT, title: "Pinned" }, { snap: snapMain.current, t, title: "Current" }] : [{ snap: snapMain.current, t }]}
          montageName={montages.find((m) => m.id === montage)?.name ?? montage}
          settings={{ timebase: tb, sensitivity: prefs.sensitivity, lff: prefs.lff, hff: prefs.hff, notch: prefs.notch }}
          timeFormat={prefs.timeFormat}
          onClose={() => setSnapshot(false)}
        />
      )}

      {exporting && (
        <ExportDialog study={study} t={t} tb={tb} duration={duration} timeFormat={prefs.timeFormat} onClose={() => setExporting(false)} />
      )}

      {editMontage && (
        <MontageEditor
          study={study}
          montageId={montage}
          onSaved={(mid) => montagesChanged(mid)}
          onDeleted={() => montagesChanged(study.montages.find((m) => !m.custom)?.id)}
          onClose={() => setEditMontage(false)}
        />
      )}

      <div className="review-body">
        <div className="review-center">
          {prefs.showTrends && (
            <TrendsPanel trends={trends} windowStart={t} windowLen={tb} annotations={annotations} onSeek={jump} />
          )}
          <div className={`eeg-split ${compareT !== null ? "on" : ""}`}>
            {compareT !== null && (
              <div className="eeg-pane">
                <div className="pane-strip">
                  <b>Pinned</b>
                  <span className="mono">{fmtTime(study, compareT, prefs.timeFormat)}</span>
                  <span className="spacer" />
                  <button className="btn ghost icon sm" title="Previous page" aria-label="Pinned: previous page" onClick={() => setCompareT((c) => Math.max(0, (c ?? 0) - tb))}><ChevronLeft size={14} /></button>
                  <button className="btn ghost icon sm" title="Next page" aria-label="Pinned: next page" onClick={() => setCompareT((c) => Math.min(Math.max(0, duration - tb), (c ?? 0) + tb))}><ChevronRight size={14} /></button>
                  <button className="btn ghost icon sm" title="Swap: pin the current page and go to the pinned one" aria-label="Swap pinned and current" onClick={() => { const c = compareT; setCompareT(t); seek(c); }}><ArrowLeftRight size={14} /></button>
                  <button className="btn ghost icon sm" title="Close split view" aria-label="Close split view" onClick={() => setCompareT(null)}><X size={14} /></button>
                </div>
                <EegCanvas
                  study={study}
                  view={compareView}
                  viewRef={compareRef}
                  getChunk={get}
                  version={version}
                  annotations={annotations}
                  cursor={cursor}
                  onPick={setCursor}
                  onSize={() => {}}
                  drawTick={drawTick}
                  layout={prefs.channelLayouts[montage]}
                  snapRef={snapCompare}
                  detections={openCandidates}
                />
              </div>
            )}
            <div className="eeg-pane">
              {compareT !== null && (
                <div className="pane-strip">
                  <b>Current</b>
                  <span className="mono">{fmtTime(study, t, prefs.timeFormat)}</span>
                  <span className="faint">{fmtGap(t - compareT)}</span>
                </div>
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
                layout={prefs.channelLayouts[montage]}
                onLabels={setLabels}
                snapRef={snapMain}
                detections={openCandidates}
                onMeasure={setMeasured}
                videoTime={videoOpen ? videoTime : undefined}
              />
            </div>
            {videoOpen && videos && (
              <VideoPanel
                study={study}
                data={videos}
                timeRef={videoTime}
                playing={playing}
                rate={prefs.pageEvery ? tb / prefs.pageEvery : prefs.playbackSpeed}
                cursor={cursor !== null && cursor >= t && cursor <= t + tb ? cursor : null}
                timeFormat={prefs.timeFormat}
                muted={prefs.videoMuted}
                box={prefs.videoBox}
                onBox={(b) => setPrefs({ videoBox: b })}
                onMuted={(m) => setPrefs({ videoMuted: m })}
                onJump={(x) => {
                  setCursor(x);
                  seek(x);
                }}
                onPause={() => setPlaying(false)}
                onChanged={setVideos}
                onClose={() => setPrefs({ showVideo: false })}
              />
            )}
          </div>
          <Timeline study={study} duration={duration} windowStart={t} windowLen={tb} annotations={annotations} onSeek={seek} timeFormat={prefs.timeFormat} videoSpans={videoSpans} />
        </div>
        {showSide && sideTab === "candidates" && (
          <DetectionsPanel
            study={study}
            run={det.run}
            items={det.items}
            reload={() => loadDetections(true)}
            onConfirmed={() => loadAnnotations(true)}
            onJump={(x) => jump(x)}
            timeFormat={prefs.timeFormat}
          />
        )}
        {showSide && sideTab === "report" && (
          <ReportPanel
            study={study}
            annotations={annotations}
            timeFormat={prefs.timeFormat}
            onSigned={() =>
              api.study(id).then((s) => setStudy((cur) => (cur ? { ...cur, review: s.review, report: s.report } : cur)), () => {})
            }
            onStatus={(r) => setStudy((cur) => (cur && cur.report !== r ? { ...cur, report: r } : cur))}
          />
        )}
        {showSide && sideTab === "comments" && (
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
