// Per-browser display preferences. Contains no PHI.
import { useEffect, useState } from "react";

/** Per-montage channel display: order, hidden channels and sensitivity overrides (µV/mm). */
export interface ChannelLayout {
  order: string[];
  hidden: string[];
  sens: Record<string, number>;
}

/** A named set of display settings, applied with one click (or keys 1–9). */
export interface ViewPreset {
  name: string;
  montage: string;
  timebase: number;
  sensitivity: number;
  lff: number | null;
  hff: number | null;
  notch: number | null;
}

export interface Prefs {
  theme: "dark" | "light" | "system";
  montage: string;
  timebase: number; // seconds per page
  sensitivity: number; // µV/mm
  lff: number | null;
  hff: number | null;
  notch: number | null;
  timeFormat: "clock" | "elapsed";
  showPatientNames: boolean;
  showGrid: boolean;
  showCalibration: boolean;
  showTrends: boolean;
  trendHidden: string[]; // trend rows turned off (see TREND_GROUPS)
  playbackSpeed: number;
  pageEvery: number; // auto-paging: seconds per page; 0 = smooth scrolling at playbackSpeed
  jumpCategory: string; // N / P go to the next comment of this category ("" = any comment)
  commentSort: "asc" | "desc";
  channelLayouts: Record<string, ChannelLayout>; // keyed by montage id
  hiddenSignals: string[]; // extra signals (SpO2, respiration...) not shown, by label
  studySort: "recent" | "recorded_desc" | "recorded_asc" | "name" | "duration" | "priority";
  viewPresets: ViewPreset[];
  savedFilters: SavedFilter[]; // named study-list filters, this browser only
  showDashboard: boolean;
  traceColors: "single" | "hemisphere"; // colour traces by left / right / midline
  trackCoverage: boolean; // keep track of the pages that have been on screen
  showVideo: boolean; // open the video window when a study has video
  videoMuted: boolean;
  videoBox: VideoBox;
}

/** The video window over the EEG: distance from the top right corner, and size (px). */
export interface VideoBox {
  x: number;
  y: number;
  w: number;
  h: number;
}

/** A named set of study-list filters. Never holds search text or an MRN, so no patient details. */
export interface SavedFilter {
  name: string;
  location: string;
  stage: "" | "in_progress" | "complete";
  review: "" | "needs_review" | "in_review" | "reviewed";
  assigned: "" | "me" | "unassigned";
  report: "" | "none" | "draft" | "submitted" | "signed";
  priority?: "" | "stat" | "urgent" | "expedited" | "overdue"; // absent in filters saved before priorities existed
}

export const DEFAULT_PREFS: Prefs = {
  theme: "dark",
  montage: "double_banana",
  timebase: 10,
  sensitivity: 7,
  lff: 1,
  hff: 70,
  notch: 60,
  timeFormat: "clock",
  showPatientNames: true,
  showGrid: true,
  showCalibration: true,
  showTrends: true,
  trendHidden: ["rhythm"],
  playbackSpeed: 1,
  pageEvery: 0,
  jumpCategory: "",
  commentSort: "asc",
  channelLayouts: {},
  hiddenSignals: [],
  studySort: "recent",
  viewPresets: [],
  savedFilters: [],
  showDashboard: true,
  traceColors: "single",
  trackCoverage: true,
  showVideo: true,
  videoMuted: true,
  videoBox: { x: 16, y: 12, w: 400, h: 270 },
};

const KEY = "ov.prefs.v1";
type L = (p: Prefs) => void;
const listeners = new Set<L>();

export function loadPrefs(): Prefs {
  try {
    const raw = localStorage.getItem(KEY);
    if (raw) return { ...DEFAULT_PREFS, ...JSON.parse(raw) };
  } catch {
    /* ignore corrupt prefs */
  }
  return { ...DEFAULT_PREFS };
}

let current = loadPrefs();

export function setPrefs(patch: Partial<Prefs>) {
  current = { ...current, ...patch };
  localStorage.setItem(KEY, JSON.stringify(current));
  listeners.forEach((l) => l(current));
}

export function resetPrefs() {
  localStorage.removeItem(KEY);
  current = { ...DEFAULT_PREFS };
  listeners.forEach((l) => l(current));
}

export function usePrefs(): [Prefs, (p: Partial<Prefs>) => void] {
  const [p, setP] = useState(current);
  useEffect(() => {
    listeners.add(setP);
    return () => {
      listeners.delete(setP);
    };
  }, []);
  return [p, setPrefs];
}

export const TIMEBASES = [1, 2, 5, 10, 15, 20, 30, 60];
export const SENSITIVITIES = [1, 2, 3, 5, 7, 10, 15, 20, 30, 50, 70, 100, 200];
export const LFFS: (number | null)[] = [null, 0.1, 0.3, 0.5, 1, 2, 5];
export const HFFS: (number | null)[] = [null, 15, 30, 35, 50, 70, 100];
export const SPEEDS = [0.5, 1, 2, 4, 8];
export const PAGE_INTERVALS = [1, 2, 3, 5, 10]; // auto-paging: seconds each page stays on screen
