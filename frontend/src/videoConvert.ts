import type { StudyVideos } from "./api";

/** The reader can start (or retry) converting this study's unplayable video now. */
export function canConvert(v: StudyVideos | null): boolean {
  return !!v && v.can_convert && v.unplayable.count > v.unplayable.converting;
}

/** What to say about video files browsers can't play; "" when there are none. */
export function unplayableText(v: StudyVideos): string {
  const u = v.unplayable;
  const n = u.count;
  if (!n) return "";
  const files = (k: number) => `${k} video file${k === 1 ? "" : "s"}`;
  const types = u.types.join(", ");
  if (!u.convert) {
    return `${files(n)} with this study can't be played in a browser (${types}). Video conversion is not set up on this server; convert to MP4 (H.264) or WebM.`;
  }
  if (u.converting) {
    return `Converting ${files(u.converting)} (${types}); each one appears when it is ready.${u.failed ? ` ${files(u.failed)} could not be converted.` : ""}`;
  }
  if (u.failed === n) return `${files(n)} could not be converted (${types}).`;
  return `${files(n)} with this study ${n === 1 ? "needs" : "need"} converting before ${n === 1 ? "it" : "they"} can be played (${types}).${v.can_convert ? "" : " A reader can convert them."}`;
}
