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
