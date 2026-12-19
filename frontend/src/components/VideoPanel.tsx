import { Crosshair, Maximize2, SkipBack, SkipForward, TriangleAlert, Video, Volume2, VolumeX, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, type StudyDetail, type StudyVideoFile, type StudyVideos } from "../api";
import { unplayableText } from "../videoConvert";
import type { VideoBox } from "../prefs";
import { fmtHMS, fmtTime } from "../time";
import { useToast } from "./ui";

const FRAME = 1 / 30;
const MIN_W = 240, MIN_H = 170;

const SOURCES: Record<string, string> = {
  index: "Timing from the study's video index file",
  name: "Timing from the date and time in the file name",
  metadata: "Timing from the recording time stored in the video file",
  assumed: "No time found for this video: assumed to start with the recording",
  manual: "Aligned by hand",
};

/** A placed file: it has a start time on the EEG timeline. */
type Placed = StudyVideoFile & { start: number };

function fileLabel(f: StudyVideoFile, all: StudyVideoFile[]): string {
  return f.camera || `Video ${all.indexOf(f) + 1}`;
}

/**
 * The study's video in a floating window, locked to the EEG.
 *
 * The EEG is the clock: `timeRef` gives the recording time the video should
 * show, many times a second. Paused, the video is moved to that frame;
 * playing, it runs at the EEG's speed and is nudged back when it drifts.
 */
export default function VideoPanel({
  study, data, timeRef, playing, rate, cursor, timeFormat, muted, box, onBox, onMuted, onJump, onPause, onChanged, onConvert, onClose,
}: {
  study: StudyDetail;
  data: StudyVideos;
  timeRef: React.RefObject<() => number>; // recording time (s) the video should show now
  playing: boolean;
  rate: number; // recording seconds per second while playing
  cursor: number | null; // the time clicked on the EEG, for alignment
  timeFormat: "clock" | "elapsed";
  muted: boolean;
  box: VideoBox;
  onBox: (b: VideoBox) => void;
  onMuted: (m: boolean) => void;
  onJump: (t: number) => void;
  onPause: () => void;
  onChanged: (d: StudyVideos) => void;
  /** Start converting the files browsers can't play; absent when there is nothing to start. */
  onConvert?: () => void;
  onClose: () => void;
}) {
  const toast = useToast();
  const el = useRef<HTMLVideoElement>(null);
  const wrap = useRef<HTMLDivElement>(null);
  const [current, setCurrent] = useState<StudyVideoFile | null>(null);
  const [options, setOptions] = useState<Placed[]>([]); // files that cover this moment (cameras)
  const [camera, setCamera] = useState(""); // preferred camera, by label or file
  const [failed, setFailed] = useState("");
  const [aligning, setAligning] = useState<StudyVideoFile | null>(null);
  const [applyAll, setApplyAll] = useState(true);
  const [videoNow, setVideoNow] = useState(0); // the video's own position, while aligning
  const [showUnplaced, setShowUnplaced] = useState(false);
  const [saving, setSaving] = useState(false);
  const [host, setHost] = useState({ w: 0, h: 0 }); // the EEG area the window floats over

  const placed = useMemo(() => data.items.filter((f): f is Placed => f.start !== null), [data.items]);
  const unplaced = useMemo(() => data.items.filter((f) => f.start === null), [data.items]);
  const ended = useRef<Record<string, number>>({}); // real length of files whose header didn't say
  const live = useRef({ placed, playing, rate, camera, aligning });
  live.current = { placed, playing, rate, camera, aligning };
  const shown = useRef<string | null>(null);
  const optionKey = useRef("");

  const keyOf = (f: StudyVideoFile) => f.camera || `#${f.id}`;

  // ----- keep the video on the EEG's time
  useEffect(() => {
    let raf = 0;
    let lastVt = NaN, movedAt = performance.now();
    const tick = (now: number) => {
      raf = requestAnimationFrame(tick);
      const v = el.current;
      const s = live.current;
      if (!v || s.aligning) return;
      const vt = timeRef.current ? timeRef.current() : 0;
      if (vt !== lastVt) {
        lastVt = vt;
        movedAt = now;
      }
      const covering = s.placed.filter((f) => vt >= f.start && vt < f.start + (f.duration ?? ended.current[f.id] ?? Infinity));
      const key = covering.map((f) => f.id).join(",");
      if (key !== optionKey.current) {
        optionKey.current = key;
        setOptions(covering);
      }
      // The chosen camera if it has a file here, else the file that started last.
      const f = covering.find((x) => keyOf(x) === s.camera) ?? covering.reduce<Placed | null>((a, b) => (a && a.start >= b.start ? a : b), null);
      if ((f?.id ?? null) !== shown.current) {
        shown.current = f?.id ?? null;
        setCurrent(f);
        setFailed("");
        if (f) v.src = api.videoUrl(study.id, f.id);
        else v.removeAttribute("src");
        v.load();
        return;
      }
      if (!f || v.readyState < 1) return;
      const want = vt - f.start;
      if (Number.isFinite(v.duration) && want > v.duration + 0.25) {
        ended.current[f.id] = v.duration; // the file is shorter than expected: nothing to show here
        return;
      }
      const stalled = now - movedAt > 250; // the EEG is waiting for data, or has reached the end
      const canPlay = s.rate >= 0.07 && s.rate <= 16;
      if (!s.playing || stalled || !canPlay) {
        if (!v.paused) v.pause();
        if (!v.seeking && Math.abs(v.currentTime - want) > (s.playing ? 0.2 : 0.03)) v.currentTime = Math.max(0, want);
        return;
      }
      const drift = v.currentTime - want;
      if (Math.abs(drift) > Math.max(0.4, 0.3 * s.rate)) {
        if (!v.seeking) v.currentTime = Math.max(0, want);
      } else {
        // Ease back in step rather than jumping.
        const trim = 1 - Math.max(-0.5, Math.min(0.5, drift)) * 0.4;
        const r = Math.max(0.0625, Math.min(16, s.rate * trim));
        if (Math.abs(v.playbackRate - r) > 0.005) v.playbackRate = r;
      }
      if (v.paused && !v.seeking) v.play().catch(() => {});
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [study.id, timeRef]);

  useEffect(() => {
    if (el.current) el.current.muted = muted;
  }, [muted, current]);

  // A hidden tab stops the EEG; stop the video with it.
  useEffect(() => {
    const onHide = () => document.hidden && el.current?.pause();
    document.addEventListener("visibilitychange", onHide);
    return () => document.removeEventListener("visibilitychange", onHide);
  }, []);

  // ----- alignment: the video runs free, and one of its frames is matched to the EEG cursor
  const startAlign = (f: StudyVideoFile) => {
    onPause();
    setShowUnplaced(false);
    setApplyAll(f.start !== null && placed.length > 1);
    setAligning(f);
    const v = el.current;
    if (!v) return;
    v.pause();
    if (shown.current !== f.id) {
      shown.current = f.id;
      setCurrent(f);
      setFailed("");
      v.src = api.videoUrl(study.id, f.id);
      v.load();
    }
    setVideoNow(v.currentTime || 0);
  };
  const stopAlign = () => {
    setAligning(null);
    shown.current = "?"; // let the sync loop choose again
    optionKey.current = "?";
  };
  const step = (d: number) => {
    const v = el.current;
    if (!v) return;
    v.pause();
    v.currentTime = Math.max(0, Math.min(Number.isFinite(v.duration) ? v.duration : Infinity, v.currentTime + d));
  };
  const newStart = aligning && cursor !== null ? cursor - videoNow : null;
  const save = async (start: number | null) => {
    if (!aligning) return;
    setSaving(true);
    try {
      const d = await api.alignVideo(study.id, aligning.id, { start, apply_to_all: start === null ? false : applyAll });
      onChanged(d);
      toast(start === null ? "Video timing put back to what was detected" : "Video aligned for everyone");
      stopAlign();
    } catch (e) {
      toast((e as Error).message, "warn");
    } finally {
      setSaving(false);
    }
  };

  // ----- window: drag by the header, resize by the corner; always kept inside the EEG area
  useEffect(() => {
    const parent = wrap.current?.parentElement;
    if (!parent) return;
    const ro = new ResizeObserver(() => {
      const r = parent.getBoundingClientRect();
      setHost({ w: Math.floor(r.width), h: Math.floor(r.height) });
    });
    ro.observe(parent);
    return () => ro.disconnect();
  }, []);
  const fit = host.w
    ? (() => {
        const w = Math.max(Math.min(MIN_W, host.w - 8), Math.min(box.w, host.w - 8));
        const h = Math.max(Math.min(MIN_H, host.h - 8), Math.min(box.h, host.h - 8));
        return { w, h, x: Math.max(0, Math.min(box.x, host.w - w - 4)), y: Math.max(0, Math.min(box.y, host.h - h - 4)) };
      })()
    : box;
  const drag = useCallback(
    (e: React.PointerEvent, mode: "move" | "size") => {
      if ((e.target as HTMLElement).closest("button, select, input, label")) return;
      const host = wrap.current?.parentElement?.getBoundingClientRect();
      if (!host) return;
      e.preventDefault();
      const x0 = e.clientX, y0 = e.clientY, b0 = fit;
      const move = (ev: PointerEvent) => {
        const dx = ev.clientX - x0, dy = ev.clientY - y0;
        if (mode === "move") {
          onBox({
            ...b0,
            x: Math.max(0, Math.min(host.width - b0.w - 4, b0.x - dx)),
            y: Math.max(0, Math.min(host.height - b0.h - 4, b0.y + dy)),
          });
        } else {
          // The window is anchored at its top right, so its left edge is the one that moves.
          onBox({ ...b0, w: Math.max(MIN_W, Math.min(host.width - b0.x - 4, b0.w - dx)), h: Math.max(MIN_H, Math.min(host.height - b0.y - 4, b0.h + dy)) });
        }
      };
      const up = () => {
        window.removeEventListener("pointermove", move);
        window.removeEventListener("pointerup", up);
      };
      window.addEventListener("pointermove", move);
      window.addEventListener("pointerup", up);
    },
    [fit.x, fit.y, fit.w, fit.h, onBox], // eslint-disable-line react-hooks/exhaustive-deps
  );

  const vt = timeRef.current ? timeRef.current() : 0;
  const next = placed.find((f) => f.start > vt);
  const prev = [...placed].reverse().find((f) => f.start + (f.duration ?? 0) <= vt);
  const none = !current && !aligning;
  const problems = [
    unplayableText(data),
    data.incomplete ? `${data.incomplete} video file${data.incomplete === 1 ? " is" : "s are"} still being recorded or can't be read.` : "",
  ].filter(Boolean);

  return (
    <div className={`video-panel ${aligning ? "aligning" : ""}`} ref={wrap} style={{ right: fit.x, top: aligning ? 4 : fit.y, width: fit.w, height: aligning ? undefined : fit.h, minHeight: aligning ? fit.h : undefined }}>
      <div className="vp-head" onPointerDown={(e) => drag(e, "move")}>
        <Video size={14} />
        <b>{aligning ? "Align video" : current ? fileLabel(current, data.items) : "Video"}</b>
        {!aligning && options.length > 1 && (
          <select
            className="select sm"
            aria-label="Camera"
            value={current ? keyOf(current) : ""}
            onChange={(e) => {
              setCamera(e.target.value);
              shown.current = "?";
            }}
          >
            {options.map((f) => <option key={f.id} value={keyOf(f)}>{fileLabel(f, data.items)}</option>)}
          </select>
        )}
        {!aligning && current && <span className="faint vp-src" title={SOURCES[current.source] + (current.aligned_by ? ` by ${current.aligned_by}` : "")}>{current.source === "manual" ? "aligned" : current.source === "assumed" ? "timing assumed" : ""}</span>}
        <span className="spacer" />
        {!aligning && unplaced.length > 0 && (
          <button className="btn ghost sm vp-warn" title="Videos with no known start time" onClick={() => setShowUnplaced((x) => !x)}>
            <TriangleAlert size={13} /> {unplaced.length} not placed
          </button>
        )}
        {!aligning && data.can_align && current && (
          <button className="btn ghost icon sm" title="Align the video with the EEG" aria-label="Align video" onClick={() => startAlign(current)}>
            <Crosshair size={14} />
          </button>
        )}
        <button className="btn ghost icon sm" title={muted ? "Sound on" : "Sound off"} aria-label={muted ? "Sound on" : "Sound off"} onClick={() => onMuted(!muted)}>
          {muted ? <VolumeX size={14} /> : <Volume2 size={14} />}
        </button>
        <button className="btn ghost icon sm" title="Full screen" aria-label="Video full screen" disabled={!current} onClick={() => el.current?.requestFullscreen?.().catch(() => {})}>
          <Maximize2 size={14} />
        </button>
        <button className="btn ghost icon sm" title="Close video (V)" aria-label="Close video" onClick={aligning ? stopAlign : onClose}>
          <X size={14} />
        </button>
      </div>

      {showUnplaced && !aligning && (
        <div className="vp-list">
          <div className="faint">These videos carry no start time. {data.can_align ? "Open one and match a frame to the EEG to place it." : "A reader can place them."}</div>
          {unplaced.map((f) => (
            <div key={f.id} className="vp-row">
              <span>{fileLabel(f, data.items)}</span>
              <span className="faint mono">{f.duration ? fmtHMS(f.duration) : ""}</span>
              <span className="spacer" />
              {data.can_align && <button className="btn sm" onClick={() => startAlign(f)}>Place</button>}
            </div>
          ))}
        </div>
      )}

      <div className="vp-body">
        <video
          ref={el}
          playsInline
          preload="auto"
          muted={muted}
          controls={!!aligning}
          controlsList="nodownload noremoteplayback"
          disablePictureInPicture
          aria-label="Study video"
          onError={() => shown.current && shown.current !== "?" && setFailed(current?.codec ? `This browser can't play this video (${current.codec}).` : "This video can't be played.")}
          onTimeUpdate={(e) => aligning && setVideoNow(e.currentTarget.currentTime)}
          onSeeked={(e) => aligning && setVideoNow(e.currentTarget.currentTime)}
          onContextMenu={(e) => e.preventDefault()}
          style={{ visibility: none || failed ? "hidden" : "visible" }}
        />
        {failed && <div className="vp-msg"><TriangleAlert size={16} /> {failed}</div>}
        {none && !failed && (
          <div className="vp-msg">
            <div>{placed.length ? "No video at this time." : unplaced.length ? "This study's videos are not placed on the timeline yet." : "No playable video."}</div>
            {(prev || next) && (
              <div className="vp-jumps">
                {prev && <button className="btn sm" onClick={() => onJump(prev.start + Math.max(0, (prev.duration ?? 1) - 1))}><SkipBack size={13} /> Previous</button>}
                {next && <button className="btn sm" onClick={() => onJump(next.start)}>Next at {fmtTime(study, next.start, timeFormat)} <SkipForward size={13} /></button>}
              </div>
            )}
            {problems.map((p) => <div key={p} className="faint vp-problem">{p}</div>)}
            {onConvert && <button className="btn sm" onClick={onConvert}>{data.unplayable.failed ? "Try converting again" : "Convert video"}</button>}
          </div>
        )}
      </div>

      {aligning && (
        <div className="vp-align">
          <div className="faint">
            Find a moment you can see in both, such as a clap or the start of a movement. Click it on the EEG, stop the video on the same moment, then save.
          </div>
          <div className="vp-steps">
            <button className="btn sm" onClick={() => step(-1)}>−1 s</button>
            <button className="btn sm" onClick={() => step(-FRAME)}>−1 frame</button>
            <span className="mono">{fmtHMS(videoNow, 2)}</span>
            <button className="btn sm" onClick={() => step(FRAME)}>+1 frame</button>
            <button className="btn sm" onClick={() => step(1)}>+1 s</button>
          </div>
          <div className="vp-status">
            {cursor === null ? (
              <span className="vp-need">Click the matching moment on the EEG.</span>
            ) : (
              <span>
                EEG <span className="mono">{fmtTime(study, cursor, timeFormat, 1)}</span>
                {aligning.start !== null && newStart !== null && (
                  <> · moves the video <b>{Math.abs(newStart - aligning.start) < 0.005 ? "0 s" : `${newStart > aligning.start ? "+" : "−"}${Math.abs(newStart - aligning.start).toFixed(2)} s`}</b></>
                )}
                {aligning.start === null && newStart !== null && (
                  <> · the video will start at <b className="mono">{newStart < 0 ? `${Math.abs(newStart).toFixed(1)} s before the recording` : fmtTime(study, newStart, timeFormat, 1)}</b></>
                )}
              </span>
            )}
          </div>
          {aligning.start !== null && placed.length > 1 && (
            <label className="vp-check">
              <input type="checkbox" checked={applyAll} onChange={(e) => setApplyAll(e.target.checked)} /> Move this study's other videos by the same amount
            </label>
          )}
          <div className="vp-actions">
            {aligning.source === "manual" && (
              <button className="btn ghost sm" disabled={saving} title={aligning.detected_start === null ? "This video has no detected time: it becomes unplaced" : "Use the detected time again"} onClick={() => save(null)}>
                Undo alignment
              </button>
            )}
            <span className="spacer" />
            <button className="btn sm" onClick={stopAlign}>Cancel</button>
            <button className="btn primary sm" disabled={newStart === null || saving} onClick={() => save(newStart)}>Save for everyone</button>
          </div>
        </div>
      )}
      {!aligning && <div className="vp-grip" onPointerDown={(e) => drag(e, "size")} title="Drag to resize" />}
    </div>
  );
}
