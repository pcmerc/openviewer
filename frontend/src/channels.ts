import type { ChannelLayout } from "./prefs";

export interface Row {
  i: number; // index into the montage's channels
  label: string;
  sens: number | null; // per-channel sensitivity override (µV/mm)
}

/** Channels to draw, in display order, after hiding and reordering. */
export function layoutRows(labels: string[], layout?: ChannelLayout): Row[] {
  const order = layout?.order ?? [];
  const hidden = new Set(layout?.hidden ?? []);
  const pos = new Map(order.map((l, k) => [l, k]));
  // Channels not in the saved order keep their montage order, after the ordered ones.
  const key = (r: Row) => pos.get(r.label) ?? order.length + r.i;
  return labels
    .map((label, i) => ({ i, label, sens: layout?.sens?.[label] ?? null }))
    .filter((r) => !hidden.has(r.label))
    .sort((a, b) => key(a) - key(b));
}

/** The montage's labels in the saved display order (hidden channels included). */
export function orderedLabels(labels: string[], layout?: ChannelLayout): string[] {
  return layoutRows(labels, layout ? { ...layout, hidden: [] } : undefined).map((r) => r.label);
}

export type ChannelGroup = "left" | "right" | "mid" | "other";

const ELECTRODE = /^(FP|AF|F|FC|FT|C|CP|T|TP|P|PO|O|A|M|SP|I|N)(\d+|Z)$/i;
const IGNORE = new Set(["AVG", "AV", "REF", "CAR", "GND"]);

/** Left (odd), right (even) or midline (z) for an EEG derivation; "other" for ECG, EOG and the like. */
export function channelGroup(label: string): ChannelGroup {
  const parts = label.replace(/^EEG\s+/i, "").split(/\s*-\s*/).map((p) => p.trim()).filter((p) => p && !IGNORE.has(p.toUpperCase()));
  if (!parts.length) return "other";
  const sides = new Set<ChannelGroup>();
  for (const p of parts) {
    const m = ELECTRODE.exec(p);
    if (!m) return "other";
    sides.add(/z/i.test(m[2]) ? "mid" : Number(m[2]) % 2 ? "left" : "right");
  }
  // A derivation across hemispheres (e.g. transverse F3-Fz-F4 links) reads as midline.
  return sides.size === 1 ? [...sides][0] : "mid";
}

const electrodes = (label: string) =>
  label.replace(/^EEG\s+/i, "").split(/\s*-\s*/).map((p) => p.trim().toUpperCase()).filter((p) => p && !IGNORE.has(p));
const same = (a: string, b: string) => a.replace(/\s+/g, "").toUpperCase() === b.replace(/\s+/g, "").toUpperCase();

/**
 * Which of the rows on screen a channel-specific mark belongs to.
 *
 * A mark names channels as they were shown when it was made (say "F7-T3").
 * In that montage the rows match by name. In another montage the mark goes on
 * the rows that use one of its electrodes, so a mark made on F7-T3 shows on
 * F7 and T3 in a referential montage. null: nothing here matches (or the mark
 * names no channels), and it applies to the whole page.
 */
export function markRows(channels: string[] | undefined, labels: string[]): Set<number> | null {
  if (!channels?.length) return null;
  const exact = new Set<number>();
  labels.forEach((l, k) => {
    if (channels.some((c) => same(c, l))) exact.add(k);
  });
  if (exact.size) return exact;
  const wanted = new Set(channels.flatMap(electrodes));
  const shared = new Set<number>();
  labels.forEach((l, k) => {
    if (electrodes(l).some((e) => wanted.has(e))) shared.add(k);
  });
  return shared.size ? shared : null;
}

/** "F7-T3, T3-T5", or "F7-T3 +3" when there are many. */
export function channelList(channels: string[] | undefined, max = 3): string {
  if (!channels?.length) return "";
  return channels.length <= max ? channels.join(", ") : `${channels.slice(0, max - 1).join(", ")} +${channels.length - (max - 1)}`;
}
