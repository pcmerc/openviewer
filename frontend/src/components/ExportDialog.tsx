import { Download, X } from "lucide-react";
import { useState } from "react";
import { api, type StudyDetail } from "../api";
import { fmtDuration, fmtTime, parseTimeInput } from "../time";

type Range = "page" | "custom" | "all";

/** Export a stretch of the study as EDF+, anonymized by default. */
export default function ExportDialog({
  study,
  t,
  tb,
  duration,
  timeFormat,
  onClose,
}: {
  study: StudyDetail;
  t: number;
  tb: number;
  duration: number;
  timeFormat: "clock" | "elapsed";
  onClose: () => void;
}) {
  const max = study.export_max_seconds;
  const [range, setRange] = useState<Range>("page");
  const [from, setFrom] = useState(() => fmtTime(study, t, timeFormat));
  const [to, setTo] = useState(() => fmtTime(study, Math.min(duration, t + tb), timeFormat));
  const [anonymize, setAnonymize] = useState(true);
  const [comments, setComments] = useState(true);

  let start = 0;
  let len = 0;
  let problem: string | null = null;
  let trimmed = false;
  if (range === "page") {
    start = Math.max(0, Math.min(t, duration));
    len = Math.min(tb, duration - start);
  } else if (range === "all") {
    len = duration;
  } else {
    const a = parseTimeInput(study, from, timeFormat);
    const b = parseTimeInput(study, to, timeFormat);
    if (a === null || b === null) problem = "Enter both times.";
    else if (b <= a) problem = "The end must be after the start.";
    else {
      start = Math.max(0, a);
      len = Math.min(b, duration) - start;
      trimmed = a < 0 || b > duration + 0.5;
      if (len <= 0) problem = "That range is outside the recording.";
    }
  }
  if (!problem && len > max + 1e-6) problem = `Exports are limited to ${fmtDuration(max)} at a time.`;
  if (!problem && len <= 0) problem = "Nothing to export.";

  // int16 samples plus a little header and annotation overhead.
  const bytes = len * study.sampling_rate * (study.channels.length + 1) * 2;
  const size = bytes > 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : bytes > 1e6 ? `${(bytes / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1e3))} kB`;
  const href = problem ? undefined : api.exportUrl(study.id, { start, duration: len, anonymize, comments });

  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal card export-dialog" role="dialog" aria-labelledby="ex-title">
        <div className="modal-head">
          <h3 id="ex-title">Export EDF+</h3>
          <button className="btn ghost icon sm" aria-label="Close" onClick={onClose}><X size={16} /></button>
        </div>

        <div className="field">
          <label>Range</label>
          <label className="check">
            <input type="radio" name="ex-range" checked={range === "page"} onChange={() => setRange("page")} />
            This page ({fmtTime(study, t, timeFormat)}, {tb} s)
          </label>
          <label className="check range-custom">
            <input type="radio" name="ex-range" checked={range === "custom"} onChange={() => setRange("custom")} />
            From
            <input className="input sm" aria-label="Export from" value={from} onFocus={() => setRange("custom")} onChange={(e) => setFrom(e.target.value)} />
            to
            <input className="input sm" aria-label="Export to" value={to} onFocus={() => setRange("custom")} onChange={(e) => setTo(e.target.value)} />
          </label>
          <label className="check" title={duration > max ? `Longer than the ${fmtDuration(max)} export limit` : undefined}>
            <input type="radio" name="ex-range" disabled={duration > max} checked={range === "all"} onChange={() => setRange("all")} />
            Whole study ({fmtDuration(duration)})
          </label>
        </div>

        <label className="check">
          <input type="checkbox" checked={anonymize} onChange={(e) => setAnonymize(e.target.checked)} />
          Anonymize header (removes name, MRN, birth date and recording date)
        </label>
        <label className="check">
          <input type="checkbox" checked={comments} onChange={(e) => setComments(e.target.checked)} />
          Include comments as annotations
        </label>
        {anonymize && comments && (
          <div className="faint export-note">Comment text is exported as written. Check that it holds no identifying details.</div>
        )}

        <div className="modal-foot">
          <span className={problem ? "export-problem" : "faint"}>{problem ?? `About ${size} · ${fmtDuration(len)}${trimmed ? " (trimmed to the recording)" : ""}`}</span>
          <div className="spacer" />
          <button className="btn" onClick={onClose}>Cancel</button>
          <a
            className={`btn primary ${href ? "" : "disabled"}`}
            aria-disabled={!href}
            href={href}
            download
            onClick={(e) => {
              if (!href) e.preventDefault();
              else setTimeout(onClose, 300);
            }}
          >
            <Download size={16} /> Download
          </a>
        </div>
      </div>
    </div>
  );
}
