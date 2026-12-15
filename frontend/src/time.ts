import type { StudyDetail, StudySummary } from "./api";

/** Seconds since midnight at the start of recording (from [SampleTimes] or TestTime). */
export function recordingStartClock(study: Pick<StudyDetail, "sample_times" | "test_time" | "sampling_rate"> | StudySummary): number | null {
  const st = "sample_times" in study ? study.sample_times : [];
  if (st && st.length) {
    const [sample, secs] = st[0];
    return secs - sample / study.sampling_rate;
  }
  const m = /^(\d{1,2}):(\d{2})(?::(\d{2}(?:\.\d+)?))?/.exec(study.test_time || "");
  if (!m) return null;
  return +m[1] * 3600 + +m[2] * 60 + (m[3] ? +m[3] : 0);
}

/** Map a recording offset (s) to clock seconds since midnight, using [SampleTimes] sync points if present. */
export function clockAt(study: StudyDetail, t: number): number | null {
  const st = study.sample_times;
  if (st && st.length) {
    const s = t * study.sampling_rate;
    let i = 0;
    while (i + 1 < st.length && st[i + 1][0] <= s) i++;
    return st[i][1] + (s - st[i][0]) / study.sampling_rate;
  }
  const start = recordingStartClock(study);
  return start === null ? null : start + t;
}

function pad(n: number, w = 2) {
  return String(Math.floor(n)).padStart(w, "0");
}

export function fmtHMS(secs: number, decimals = 0): string {
  const neg = secs < 0;
  let s = Math.abs(secs);
  const h = Math.floor(s / 3600);
  s -= h * 3600;
  const m = Math.floor(s / 60);
  s -= m * 60;
  const sec = decimals ? s.toFixed(decimals).padStart(3 + decimals, "0") : pad(s);
  return `${neg ? "-" : ""}${pad(h)}:${pad(m)}:${sec}`;
}

export function fmtTime(study: StudyDetail, t: number, format: "clock" | "elapsed", decimals = 0): string {
  if (format === "clock") {
    const c = clockAt(study, t);
    if (c !== null) return fmtHMS(((c % 86400) + 86400) % 86400, decimals);
  }
  return fmtHMS(t, decimals);
}

export function fmtDuration(secs: number): string {
  const h = Math.floor(secs / 3600);
  const m = Math.floor((secs % 3600) / 60);
  if (h) return `${h}h ${m}m`;
  const s = Math.floor(secs % 60);
  return m ? `${m}m ${s}s` : `${s}s`;
}

export function relTime(iso: string | null): string {
  if (!iso) return "";
  const d = (Date.now() - new Date(iso).getTime()) / 1000;
  if (d < 60) return "just now";
  if (d < 3600) return `${Math.floor(d / 60)} min ago`;
  if (d < 86400) return `${Math.floor(d / 3600)} h ago`;
  return new Date(iso).toLocaleDateString();
}
