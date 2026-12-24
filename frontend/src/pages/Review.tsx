import {
  Activity, ArrowLeft, ArrowLeftRight, BarChart3, Blocks, Bookmark, Camera, ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight, Columns2, Download, Eye,
  EyeOff, FilePenLine, FileText, Keyboard, LayoutGrid, Link2, LoaderCircle, Link2Off, Maximize2, MessageSquare, Minimize2, Palette, Pause, Play, Rows3, Ruler, ScanSearch, Eraser, StepBack, StepForward, Users, Video, VideoOff, X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { canConvert, unplayableText } from "../videoConvert";
import { api, type Annotation, type Detection, type DetectionRun, type Protocol, type ReviewState, type StudyDetail, type SeizureBurden, type StudyVideos, type Trends } from "../api";
import AnalysisDialog from "../components/AnalysisDialog";
import ChannelsPanel from "../components/ChannelsPanel";
import DetectionsPanel from "../components/DetectionsPanel";
import EventReview from "../components/EventReview";
import ExportDialog from "../components/ExportDialog";
import ReportPanel from "../components/ReportPanel";
import CommentsPanel from "../components/CommentsPanel";
import EegCanvas, { type EegView, type SnapshotFn } from "../components/EegCanvas";
import MontageEditor from "../components/MontageEditor";
import ProtocolPanel, { protocolAt } from "../components/ProtocolPanel";
import ShortcutsDialog from "../components/ShortcutsDialog";
import SnapshotDialog from "../components/SnapshotDialog";
import Timeline from "../components/Timeline";
import TrendsPanel from "../components/TrendsPanel";
import VideoPanel from "../components/VideoPanel";
import ViewsPanel from "../components/ViewsPanel";
import { Ctl, initials, maskName, PROTOCOL, useToast } from "../components/ui";
import { useChunks } from "../components/useChunks";
import { layoutRows } from "../channels";
import { HFFS, LFFS, PAGE_INTERVALS, SENSITIVITIES, SPEEDS, TIMEBASES, usePrefs, type ViewPreset } from "../prefs";
import { navigate } from "../router";
import { CoverageButton, nextUnread, unreadGaps, useCoverage } from "../components/Coverage";
import { PriorityBadge } from "./Studies";
import { fmtTime, parseTimeInput } from "../time";

const NARROW_PX = 900; // matches the stylesheet: below this the side panel is a drawer
// Sleep stage keys (the marking keys work only while the Activation panel is open).
const STAGE_KEYS: Record<string, string> = { w: "Awake", "1": "N1", "2": "N2", "3": "N3", r: "REM" };

/** "12 min after" / "3 s before" the pinned page. */
function fmtGap(d: number): string {
  const a = Math.abs(d);
  const txt = a < 60 ? `${Math.round(a)} s` : a < 3600 ? `${Math.round(a / 60)} min` : `${(a / 3600).toFixed(1)} h`;
  return a < 0.5 ? "same time as pinned" : `${txt} ${d > 0 ? "after" : "before"} pinned`;
}

export default function Review({ id, initialTime, initialPanel, initialPin }: { id: string; initialTime?: number; initialPanel?: "report"; initialPin?: number }) {
  const [prefs, setPrefs] = usePrefs();
  const [study, setStudy] = useState<StudyDetail | null>(null);
  const [err, setErr] = useState("");
  const [annotations, setAnnotations] = useState<Annotation[]>([]);
  const [trends, setTrends] = useState<Trends | null>(null);
  const [burden, setBurden] = useState<SeizureBurden | null>(null);
  const [protocol, setProtocol] = useState<Protocol | null>(null);
  const [showProtocol, setShowProtocol] = useState(false);
  const [showEvents, setShowEvents] = useState(false);
  const [reportTick, setReportTick] = useState(0); // the report was saved: its seizure log may have changed
  const [t, setT] = useState(initialTime ?? 0);
  const [cursor, setCursor] = useState<number | null>(null);
  // The channel row last clicked, offered in the comment box for a mark about that channel.
  const [pickedChannel, setPickedChannel] = useState<string | null>(null);
  const pickAt = useCallback((x: number, label?: string) => {
    setCursor(x);
    setPickedChannel(label ?? null);
  }, []);
  const [playing, setPlaying] = useState(false);
  // On a narrow screen the side panel lies over the EEG, so it starts closed there.
  const [showSide, setShowSide] = useState(() => !!initialPanel || window.innerWidth > NARROW_PX);
  const [focus, setFocus] = useState(false); // only the EEG: no header or toolbar
  const [sideTab, setSideTab] = useState<"comments" | "candidates" | "report">(initialPanel ?? "comments");
  const [det, setDet] = useState<{ run: DetectionRun | null; items: Detection[] }>({ run: null, items: [] });
  const [measured, setMeasured] = useState<{ tA: number; tB: number } | null>(null);
  // On a touch screen a one-finger drag turns the page; with this on it measures instead.
  const [measuring, setMeasuring] = useState(false);
  // Artifact reduction. Not a saved setting: it is off again for every study that is opened,
  // so nobody reads a cleaned-up recording without having asked for it.
  const [ar, setAr] = useState(false);
  const touchScreen = typeof navigator !== "undefined" && navigator.maxTouchPoints > 0;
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
  const [compareT, setCompareT] = useState<number | null>(initialPin ?? null); // split view: the pinned page's start
  const [linked, setLinked] = useState(false); // split view: the pinned page moves with the current one, keeping the gap
  const [snapshot, setSnapshot] = useState(false);
  const snapMain = useRef<SnapshotFn | null>(null);
  const snapCompare = useRef<SnapshotFn | null>(null);
  // An earlier EEG of the same patient, shown beside this one.
  const [prior, setPrior] = useState<{ study: StudyDetail; annotations: Annotation[]; t: number } | null>(null);
  const [montageRev, setMontageRev] = useState(0);
  const [showKeys, setShowKeys] = useState(false);
  const [videos, setVideos] = useState<StudyVideos | null>(null);
  const toast = useToast();
  const arAvailable = !!study?.artifact_reduction?.available;
  const toggleAr = useCallback(() => {
    if (!study) return;
    if (!study.artifact_reduction?.available) {
      toast(`Artifact reduction needs at least ${study.artifact_reduction?.min_channels ?? 8} EEG channels.`, "warn");
      return;
    }
    setAr((on) => {
      toast(on ? "Artifact reduction off: the EEG as recorded" : "Artifact reduction on. It can remove real activity: check anything that matters with it off.");
      return !on;
    });
  }, [study, toast]);
  useEffect(() => setAr(false), [id]);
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

  // Seizure burden follows what is marked: seizure comments, confirmed candidates and the report's seizure log.
  const burdenSig = useMemo(
    () => annotations.filter((a) => a.duration > 0).map((a) => `${a.id}:${a.onset}:${a.duration}:${a.category}`).join("|")
      + "#" + det.items.filter((d) => d.kind === "seizure" && d.status === "confirmed").map((d) => d.id).join("|"),
    [annotations, det.items],
  );
  useEffect(() => {
    if (!study || !prefs.showTrends) return;
    let alive = true;
    api.seizureBurden(id).then((r) => alive && setBurden(r), () => {});
    return () => {
      alive = false;
    };
  }, [id, study?.duration_seconds, prefs.showTrends, burdenSig, reportTick]); // eslint-disable-line react-hooks/exhaustive-deps

  // Activation and sleep marks are comments; the stretches are worked out by the server.
  const protocolSig = useMemo(() => annotations.map((a) => `${a.id}:${a.onset}:${a.duration}:${a.updated_at ?? ""}`).join("|"), [annotations]);
  useEffect(() => {
    if (!study) return;
    if (!annotations.length) {
      setProtocol(null);
      return;
    }
    let alive = true;
    api.protocol(id).then((r) => alive && setProtocol(r), () => {});
    return () => {
      alive = false;
    };
  }, [id, study?.duration_seconds, protocolSig]); // eslint-disable-line react-hooks/exhaustive-deps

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
  // The channel rows on screen, in display order: what a channel-specific comment can name.
  const rowLabels = useMemo(
    () => [
      ...layoutRows(labels, prefs.channelLayouts[montage]).map((r) => r.label),
      ...(study?.extra_signals ?? []).map((s) => s.label).filter((l) => !prefs.hiddenSignals.includes(l)),
    ],
    [labels, prefs.channelLayouts, montage, study, prefs.hiddenSignals],
  );

  const maxPoints = Math.min(20000, Math.max(256, Math.ceil((plotWidth * (window.devicePixelRatio || 1)) / 256) * 256 * 2));
  const { get, version } = useChunks(id, { montage, lff: prefs.lff, hff: prefs.hff, notch: prefs.notch, chunk: tb, maxPoints, rev: montageRev, ar });

  // The earlier recording uses the same montage when it has those channels, else its own best one.
  const priorMontage = prior ? (prior.study.montages.some((m) => m.id === montage) ? montage : prior.study.montages[0]?.id ?? "referential") : montage;
  const priorChunks = useChunks(prior?.study.id ?? id, { montage: priorMontage, lff: prefs.lff, hff: prefs.hff, notch: prefs.notch, chunk: tb, maxPoints, rev: montageRev });
  const openPrior = useCallback(
    (priorId: string | null) => {
      if (!priorId) {
        setPrior(null);
        return;
      }
      Promise.all([api.study(priorId), api.annotations(priorId)]).then(
        ([s, a]) => {
          setCompareT(null);
          setPrior({ study: s, annotations: a.items, t: 0 });
        },
        (e) => toast((e as Error).message, "warn"),
      );
    },
    [toast],
  );
  useEffect(() => setPrior(null), [id]);

  // After saving or deleting a montage: refresh the study's montage list and redraw.
  const montagesChanged = (selectId?: string) => {
    api.study(id).then((s) => setStudy((cur) => (cur ? { ...cur, montages: s.montages } : s))).catch(() => {});
    if (selectId) setPrefs({ montage: selectId });
    setMontageRev((r) => r + 1);
    setEditMontage(false);
  };

  // Prefetch neighbours, once a page has been on screen for a moment (not while dragging along the timeline).
  const nearK = Math.floor(t / tb);
  useEffect(() => {
    const timer = setTimeout(() => {
      get(nearK + 2);
      if (nearK > 0) get(nearK - 1);
    }, 150);
    return () => clearTimeout(timer);
  }, [nearK, get, version]);

  // ----- review coverage: the pages that have been on this reader's screen
  const pageK = Math.floor(t / tb + 1e-6);
  const pageReady = !!study && !!get(pageK) && (Math.abs(t - pageK * tb) < 1e-6 || !!get(pageK + 1) || (pageK + 1) * tb >= duration);
  const coverage = useCoverage(id, { t, len: tb, duration, playing, ready: pageReady, enabled: prefs.trackCoverage && !!study });
  const unread = useMemo(() => unreadGaps(coverage.mine, duration), [coverage.mine, duration]);
  const goUnread = () => {
    const at = nextUnread(coverage.mine, duration, viewRef.current.t, tb);
    if (at === null) toast("Every part of this recording has been on your screen.");
    else seek(at);
  };

  // ----- playback (rAF updates the canvas directly; React state at ~8 Hz)
  const view: EegView = {
    t, timebase: tb, sensitivity: prefs.sensitivity, showGrid: prefs.showGrid, showCalibration: prefs.showCalibration, timeFormat: prefs.timeFormat,
    traceColors: prefs.traceColors,
  };
  const viewRef = useRef<EegView>(view);
  viewRef.current = { ...view, t: playing ? viewRef.current.t : t };
  const compareView: EegView = { ...view, t: compareT ?? 0 };
  const compareRef = useRef<EegView>(compareView);
  const linkOn = linked && compareT !== null;
  compareRef.current = { ...compareView, t: playing && linkOn ? compareRef.current.t : compareT ?? 0 };
  const linkRef = useRef(linkOn);
  linkRef.current = linkOn;
  const pinRef = useRef(compareT);
  pinRef.current = compareT;
  const priorView: EegView = { ...view, t: prior?.t ?? 0 };
  const priorRef = useRef<EegView>(priorView);
  priorRef.current = priorView;
  const priorMax = prior ? Math.max(0, prior.study.duration_seconds - tb) : 0;
  const seekPrior = (x: number) => setPrior((cur) => (cur ? { ...cur, t: Math.min(Math.max(0, cur.study.duration_seconds - tb), Math.max(0, Math.round(x / tb) * tb)) } : cur));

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
      const before = v.t;
      if (get(k + 1) || (k + 1) * v.timebase >= duration) {
        v.t = Math.min(v.t + dt * prefs.playbackSpeed, Math.max(0, duration - v.timebase));
      }
      // A linked split view scrolls with it, keeping the gap.
      const c = compareRef.current;
      if (linkRef.current) c.t = Math.max(0, Math.min(c.t + (v.t - before), Math.max(0, duration - v.timebase)));
      setDrawTick((x) => x + 1);
      if (now - lastState > 120) {
        lastState = now;
        setT(v.t);
        if (linkRef.current) setCompareT(c.t);
      }
      if (v.t >= duration - v.timebase) {
        setPlaying(false);
        setT(v.t);
        if (linkRef.current) setCompareT(c.t);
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
  // With a study that has playable video the window says the same; the button stays while files can be converted.
  const convertible = canConvert(videos);
  const converting = videos?.unplayable.converting ?? 0;
  const videoProblem = !videos || (hasVideo && !convertible && !converting) ? "" : [
    unplayableText(videos),
    videos.incomplete && !hasVideo ? `${videos.incomplete} video file${videos.incomplete === 1 ? " is" : "s are"} still being recorded or can't be read.` : "",
  ].filter(Boolean).join(" ");
  const convertVideos = useCallback(() => {
    api.convertVideos(id, cursor ?? t)
      .then((r) => {
        setVideos(r);
        if (r.unplayable.converting) toast("Converting video. Each file appears when it is ready; you can keep reading.", "info");
      })
      .catch((e) => toast(e instanceof Error ? e.message : "Could not start converting the video", "warn"));
  }, [id, cursor, t, toast]);
  // While files are being converted, look again every few seconds.
  useEffect(() => {
    if (!converting) return;
    let alive = true;
    const timer = window.setTimeout(() => {
      api.videos(id, true)
        .then((r) => {
          if (!alive) return;
          setVideos(r);
          if (!r.unplayable.converting) {
            if (r.unplayable.failed) toast(`${r.unplayable.failed} video file${r.unplayable.failed === 1 ? "" : "s"} could not be converted.`, "warn");
            else toast("Video converted.");
          }
        })
        .catch(() => alive && setVideos((v) => (v ? { ...v } : v))); // try again
    }, 4000);
    return () => {
      alive = false;
      window.clearTimeout(timer);
    };
  }, [id, videos, converting, toast]);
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
      const d = nt - viewRef.current.t;
      if (linkRef.current && d) setCompareT((c) => (c === null ? c : clampT(c + d)));
      viewRef.current.t = nt;
      setT(nt);
    },
    [clampT],
  );
  // ----- split view: a pinned page beside the current one
  const pinAt = useCallback(
    (x: number) => {
      setPrior(null);
      setCompareT(clampT(x));
    },
    [clampT],
  );
  const toggleSplit = useCallback(() => {
    setPrior(null);
    setCompareT((c) => (c === null ? viewRef.current.t : null));
  }, []);
  // The two pages change places (the link, if on, does not shift them).
  const swapPinned = useCallback(() => {
    const c = pinRef.current;
    if (c === null) return;
    setCompareT(viewRef.current.t);
    viewRef.current.t = c;
    setT(c);
  }, []);
  // A pinned page past the end (a link to a longer view, or a longer page now) comes back into the recording.
  useEffect(() => {
    if (duration > 0) setCompareT((c) => (c === null || c === clampT(c) ? c : clampT(c)));
  }, [duration, clampT]);
  const pagePinned = useCallback((dir: 1 | -1) => setCompareT((c) => (c === null ? c : clampT(c + dir * tb))), [clampT, tb]);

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

  // Where a one-key mark goes: the clicked time if it is on this page, else
  // the middle of the page (or its start, for marks that begin a state).
  const markTime = useCallback(
    (where?: "start") => {
      const v = viewRef.current;
      if (cursor !== null && cursor >= v.t && cursor <= v.t + v.timebase) return cursor;
      return Math.max(0, where === "start" ? v.t : v.t + v.timebase / 2);
    },
    [cursor],
  );
  // One-key event marking: a comment with only a category (and, for
  // activation and sleep marks, a word such as "Start" or "N2").
  const mark = useCallback(
    async (category: string, text = "", where?: "start") => {
      if (!study) return;
      if (!study.can_annotate) {
        toast("You can't add comments to this study.", "warn");
        return;
      }
      const at = markTime(where);
      try {
        const r = await api.createAnnotation(id, { onset: Math.max(0, at), duration: 0, category, text });
        if (r.warning) toast(r.warning, "warn");
        else toast(`${category}${text ? `: ${text}` : ""} marked at ${fmtTime(study, at, prefs.timeFormat)}`);
        loadAnnotations();
      } catch (e) {
        toast((e as Error).message, "warn");
      }
    },
    [study, markTime, id, prefs.timeFormat, toast, loadAnnotations],
  );
  // H starts hyperventilation, or ends it if it is running at the mark time.
  const markHv = useCallback(
    () => mark(PROTOCOL.hv, protocolAt(protocol, markTime()).hv ? "End" : "Start"),
    [mark, protocol, markTime],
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
    const pin = compareT !== null ? `&pin=${compareT.toFixed(1)}` : "";
    const url = `${location.origin}/review/${id}?t=${Math.max(0, at).toFixed(1)}${pin}`;
    try {
      await navigator.clipboard.writeText(url);
      toast(`Link copied: ${study ? fmtTime(study, at, prefs.timeFormat) : ""}. Only people with access to this study can open it.`);
    } catch {
      window.prompt("Copy this link", url);
    }
  }, [cursor, id, study, prefs.timeFormat, toast, compareT]);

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
      else if (!e.ctrlKey && !e.metaKey && !e.altKey && showProtocol && study?.can_annotate && STAGE_KEYS[e.key.toLowerCase()]) mark(PROTOCOL.stage, STAGE_KEYS[e.key.toLowerCase()], "start");
      else if (!e.ctrlKey && !e.metaKey && !e.altKey && e.key.toLowerCase() === "m" && study?.can_annotate) setShowProtocol((x) => !x);
      // Like the stage keys, these only mark while the panel is open, so a stray key never writes a comment.
      else if (!e.ctrlKey && !e.metaKey && !e.altKey && showProtocol && e.key.toLowerCase() === "h" && study?.can_annotate) markHv();
      else if (!e.ctrlKey && !e.metaKey && !e.altKey && showProtocol && e.key.toLowerCase() === "o" && study?.can_annotate) mark(e.shiftKey ? PROTOCOL.eyesClosed : PROTOCOL.eyesOpen);
      else if (e.key === "Escape" && showProtocol) setShowProtocol(false);
      else if (!e.ctrlKey && !e.metaKey && !e.altKey && e.key.toLowerCase() === "f") setFocus((x) => !x);
      else if (!e.ctrlKey && !e.metaKey && !e.altKey && e.key.toLowerCase() === "a") toggleAr();
      else if (!e.ctrlKey && !e.metaKey && !e.altKey && e.key.toLowerCase() === "e") setShowEvents(true);
      else if (!e.ctrlKey && !e.metaKey && !e.altKey && e.key.toLowerCase() === "s") (e.shiftKey ? swapPinned : toggleSplit)();
      else if (!e.ctrlKey && !e.metaKey && !e.altKey && (e.key === "[" || e.key === "]") && compareT !== null) pagePinned(e.key === "]" ? 1 : -1);
      else if (!e.ctrlKey && !e.metaKey && !e.altKey && e.key.toLowerCase() === "u" && prefs.trackCoverage) goUnread();
      else if (e.key === "Escape" && focus) setFocus(false);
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
  }, [seek, tb, duration, prefs.sensitivity, prefs.viewPresets, prefs.showVideo, hasVideo, setPrefs, gotoComment, applyView, mark, markHv, showProtocol, focus, study, coverage.mine, prefs.trackCoverage, toggleSplit, swapPinned, pagePinned, compareT, toggleAr]);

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
  // Focus view also hides the app's top bar.
  useEffect(() => {
    document.body.classList.toggle("ov-focus", focus);
    return () => document.body.classList.remove("ov-focus");
  }, [focus]);

  if (!study) return <div className="review" />;

  const jump = (x: number) => seek(x - tb / 2);

  return (
    <div className={`review ${focus ? "focus" : ""}`}>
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
        <span className="review-priority"><PriorityBadge s={study} /></span>
        <div className="spacer" />
        {prefs.trackCoverage && (
          <CoverageButton
            fraction={coverage.fraction} seconds={coverage.seconds} duration={duration} readers={coverage.readers} left={unread.length}
            onNext={goUnread} onReset={() => coverage.reset().catch((e) => toast((e as Error).message, "warn"))}
          />
        )}
        <select
          className={`select sm review-select ${study.review.state}`}
          aria-label="Review state"
          title={study.needs_attending && study.review.state === "reviewed" ? "Reviewed. An attending can reopen it." : study.review.by ? `${study.review.state === "reviewed" ? "Reviewed" : "In review"} by ${study.review.by}` : "Shared review state"}
          value={study.review.state}
          disabled={!study.can_annotate || (study.needs_attending && study.review.state === "reviewed")}
          onChange={(e) => setReview(e.target.value as ReviewState)}
        >
          <option value="new">Not reviewed</option>
          <option value="in_review">In review</option>
          <option value="reviewed" disabled={study.needs_attending}>Reviewed ✓{study.needs_attending && study.review.state !== "reviewed" ? " (attending)" : ""}</option>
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
        {touchScreen && (
          <button
            className={`btn icon ${measuring ? "active" : ""}`} aria-pressed={measuring} aria-label="Measure by touch"
            title={measuring ? "Measuring: drag on a channel for time, frequency and amplitude. Drag a corner to adjust it. Tap here to go back to swiping." : "Measure: drag on a channel with one finger for time, frequency and amplitude"}
            onClick={() => setMeasuring((m) => !m)}
          >
            <Ruler size={17} />
          </button>
        )}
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
          <button
            className="btn icon"
            title={videoProblem + (convertible && !converting ? (videos!.unplayable.failed ? " Click to try again." : " Click to convert.") : "")}
            aria-label={converting ? "Converting video" : convertible ? "Convert video" : "Video can't be played"}
            onClick={() => (convertible && !converting ? convertVideos() : toast(videoProblem, converting ? "info" : "warn"))}
          >
            {converting ? <LoaderCircle size={17} className="spin" /> : <VideoOff size={17} />}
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
          className={`btn icon ${showEvents ? "active" : ""}`}
          title="Event review: every marked event and open candidate as a small clip (E)"
          aria-label="Event review"
          onClick={() => setShowEvents(true)}
        >
          <LayoutGrid size={17} />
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
        {study.can_annotate && (
          <div className="anchor">
            <button className={`btn sm ${showProtocol ? "active" : ""}`} title="Mark hyperventilation, photic stimulation, eyes open or closed, and sleep stages (M)" onClick={() => setShowProtocol((x) => !x)}>
              <Activity size={14} /> Activation
            </button>
            {showProtocol && (
              <ProtocolPanel
                protocol={protocol}
                at={markTime()}
                atLabel={fmtTime(study, markTime(), prefs.timeFormat)}
                stageAt={markTime("start")}
                onMark={mark}
                onClose={() => setShowProtocol(false)}
              />
            )}
          </div>
        )}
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
              signals={study.extra_signals}
              hiddenSignals={prefs.hiddenSignals}
              onSignals={(hidden) => setPrefs({ hiddenSignals: hidden })}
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
          title={compareT !== null ? "Close the split view (S)" : "Split view: pin this page beside the EEG to compare with another time (S)"}
          aria-label="Split view"
          aria-pressed={compareT !== null}
          onClick={toggleSplit}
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
        <button
          className={`btn ar-btn ${ar ? "active" : ""}`} aria-pressed={ar} aria-label="Artifact reduction" disabled={!study}
          title={
            !arAvailable
              ? `Artifact reduction needs at least ${study?.artifact_reduction?.min_channels ?? 8} EEG channels`
              : ar
                ? "Artifact reduction is on: eye movement, muscle and heartbeat are taken out of what is drawn. It can also take out real activity. Click to see the EEG as recorded (A)."
                : `Artifact reduction: take eye movement, muscle${study?.artifact_reduction?.ecg ? " and heartbeat" : ""} out of what is drawn. An aid, not a validated tool; the recording is not changed (A).`
          }
          onClick={toggleAr}
        >
          <Eraser size={14} /> AR{ar ? " on" : ""}
        </button>
        <div className="spacer" />
        <button className="btn ghost icon" aria-label="Focus view" title="Focus view: only the EEG, no header or toolbar (F)" onClick={() => setFocus(true)}>
          <Maximize2 size={16} />
        </button>
        <button className="btn ghost icon" aria-label="Keyboard shortcuts" title="Keyboard shortcuts and touch gestures (?)" onClick={() => setShowKeys(true)}>
          <Keyboard size={16} />
        </button>
      </div>

      {showEvents && (
        <EventReview
          study={study}
          annotations={annotations}
          detections={det.items}
          display={{ montage, lff: prefs.lff, hff: prefs.hff, notch: prefs.notch, sensitivity: prefs.sensitivity, layout: prefs.channelLayouts[montage] }}
          timeFormat={prefs.timeFormat}
          onJump={jump}
          onChanged={() => {
            loadAnnotations(true);
            loadDetections(true);
          }}
          onClose={() => setShowEvents(false)}
        />
      )}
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
        {focus && (
          <button className="btn sm focus-exit" title="Show the header and toolbar again (F or Esc)" onClick={() => setFocus(false)}>
            <Minimize2 size={14} /> Toolbars
          </button>
        )}
        {showSide && (
          <button className="btn icon sm side-close" aria-label="Close the side panel" onClick={() => setShowSide(false)}><X size={15} /></button>
        )}
        <div className="review-center">
          {prefs.showTrends && (
            <TrendsPanel
              trends={trends} windowStart={t} windowLen={tb} annotations={annotations} onSeek={jump}
              burden={burden} hidden={prefs.trendHidden} onHidden={(h) => setPrefs({ trendHidden: h })}
              timeLabel={(x) => fmtTime(study, x, prefs.timeFormat)}
            />
          )}
          <div className={`eeg-split ${compareT !== null || prior ? "on" : ""}`}>
            {prior && (
              <div className="eeg-pane">
                <div className="pane-strip">
                  <b>Earlier EEG</b>
                  <span>{prior.study.test_date}</span>
                  <span className="mono">{fmtTime(prior.study, prior.t, prefs.timeFormat)}</span>
                  <input
                    className="pane-scrub" type="range" aria-label="Earlier EEG: position" min={0} max={priorMax} step={tb}
                    value={Math.min(prior.t, priorMax)} onChange={(e) => seekPrior(Number(e.target.value))}
                  />
                  {priorMontage !== montage && <span className="badge warn" title="That recording doesn't have the channels of the current montage">{prior.study.montages.find((m) => m.id === priorMontage)?.name ?? priorMontage}</span>}
                  <button className="btn ghost icon sm" title="Previous page" aria-label="Earlier EEG: previous page" onClick={() => seekPrior(prior.t - tb)}><ChevronLeft size={14} /></button>
                  <button className="btn ghost icon sm" title="Next page" aria-label="Earlier EEG: next page" onClick={() => seekPrior(prior.t + tb)}><ChevronRight size={14} /></button>
                  <button className="btn ghost icon sm" title="Close the earlier EEG" aria-label="Close the earlier EEG" onClick={() => setPrior(null)}><X size={14} /></button>
                </div>
                <EegCanvas
                  study={prior.study}
                  view={priorView}
                  viewRef={priorRef}
                  getChunk={priorChunks.get}
                  version={priorChunks.version}
                  annotations={prior.annotations}
                  cursor={null}
                  onPick={() => {}}
                  onSize={() => {}}
                  drawTick={drawTick}
                  layout={priorMontage === montage ? prefs.channelLayouts[montage] : undefined}
                  hiddenSignals={prefs.hiddenSignals}
                  detections={[]}
                />
              </div>
            )}
            {compareT !== null && (
              <div className="eeg-pane">
                <div className="pane-strip">
                  <b>Pinned</b>
                  <span className="mono">{fmtTime(study, compareT, prefs.timeFormat)}</span>
                  <input
                    className="pane-scrub" type="range" aria-label="Pinned: position" min={0} max={Math.max(0, duration - tb)} step={tb}
                    value={Math.min(compareT, Math.max(0, duration - tb))} onChange={(e) => setCompareT(clampT(Number(e.target.value)))}
                  />
                  <button className={`btn ghost icon sm ${linked ? "active" : ""}`} aria-pressed={linked} aria-label="Link the pinned page to the current one"
                    title={linked ? "Linked: the pinned page moves with the current one, keeping the gap. Click to unlink." : "Link: move the pinned page with the current one, keeping the gap"}
                    onClick={() => setLinked((x) => !x)}>
                    {linked ? <Link2 size={14} /> : <Link2Off size={14} />}
                  </button>
                  <button className="btn ghost icon sm" title="Previous page ( [ )" aria-label="Pinned: previous page" onClick={() => pagePinned(-1)}><ChevronLeft size={14} /></button>
                  <button className="btn ghost icon sm" title="Next page ( ] )" aria-label="Pinned: next page" onClick={() => pagePinned(1)}><ChevronRight size={14} /></button>
                  <button className="btn ghost icon sm" title="Swap: pin the current page and go to the pinned one (Shift + S)" aria-label="Swap pinned and current" onClick={swapPinned}><ArrowLeftRight size={14} /></button>
                  <button className="btn ghost icon sm" title="Close split view (S)" aria-label="Close split view" onClick={() => setCompareT(null)}><X size={14} /></button>
                </div>
                <EegCanvas
                  study={study}
                  view={compareView}
                  viewRef={compareRef}
                  getChunk={get}
                  version={version}
                  annotations={annotations}
                  cursor={cursor}
                  onPick={pickAt}
                  onSize={() => {}}
                  drawTick={drawTick}
                  layout={prefs.channelLayouts[montage]}
                  snapRef={snapCompare}
                  hiddenSignals={prefs.hiddenSignals}
                  detections={openCandidates}
                />
              </div>
            )}
            <div className="eeg-pane">
              {prior && (
                <div className="pane-strip">
                  <b>This EEG</b>
                  <span>{study.test_date}</span>
                  <span className="mono">{fmtTime(study, t, prefs.timeFormat)}</span>
                </div>
              )}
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
                onPick={pickAt}
                onSize={setPlotWidth}
                drawTick={drawTick}
                layout={prefs.channelLayouts[montage]}
                onLabels={setLabels}
                snapRef={snapMain}
                hiddenSignals={prefs.hiddenSignals}
                detections={openCandidates}
                onMeasure={setMeasured}
                measuring={measuring}
                videoTime={videoOpen ? videoTime : undefined}
                onSwipe={(dir) => seek(viewRef.current.t + dir * tb)}
                onPinch={(axis, dir) => {
                  // Fingers apart zooms in: fewer seconds per page, or taller traces.
                  if (axis === "time") {
                    const next = TIMEBASES[Math.min(TIMEBASES.length - 1, Math.max(0, TIMEBASES.indexOf(tb) - dir))];
                    if (next !== tb) {
                      setPrefs({ timebase: next });
                      seek(viewRef.current.t);
                      toast(`${next} s per page`);
                    }
                  } else {
                    const next = SENSITIVITIES[Math.min(SENSITIVITIES.length - 1, Math.max(0, SENSITIVITIES.indexOf(prefs.sensitivity) - dir))];
                    if (next !== prefs.sensitivity) {
                      setPrefs({ sensitivity: next });
                      toast(`${next} µV/mm`);
                    }
                  }
                }}
                onHold={() => {
                  if (!study.can_annotate) return;
                  setShowSide(true);
                  setSideTab("comments");
                  setTimeout(() => composerRef.current?.focus(), 80); // after the panel has been drawn
                }}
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
                onConvert={convertible && !converting ? convertVideos : undefined}
                onClose={() => setPrefs({ showVideo: false })}
              />
            )}
          </div>
          <Timeline study={study} duration={duration} windowStart={t} windowLen={tb} annotations={annotations} onSeek={seek} timeFormat={prefs.timeFormat} videoSpans={videoSpans} protocol={protocol} read={prefs.trackCoverage ? coverage.mine : null} pinned={compareT} />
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
            onSaved={() => setReportTick((n) => n + 1)}
            priorBeside={prior?.study.id ?? null}
            onPriorBeside={openPrior}
            onSeek={(x) => seek(x)}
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
            onPin={(x) => pinAt(x - tb / 2)}
            composerRef={composerRef}
            rows={rowLabels}
            pickedChannel={pickedChannel}
          />
        )}
      </div>
    </div>
  );
}
