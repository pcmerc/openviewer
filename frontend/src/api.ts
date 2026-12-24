// Thin, typed client for the OpenViewer API. All requests are same-origin and
// cookie-authenticated; state-changing requests carry the session CSRF token.

/** "trainee" comes with "user": a reader whose reports need an attending's co-signature. */
export type Role = "admin" | "dev" | "user" | "trainee";

export interface Me {
  sub: string;
  name: string;
  email: string;
  roles: Role[];
  groups: string[];
  needs_attending: boolean; // a trainee who, by the site's rules, can't mark studies reviewed or add addenda
  csrf_token: string;
  idle_timeout_minutes: number;
  mfa: {
    required: boolean; // signed in, but the second factor is still needed
    method: "idp" | "totp" | "recovery" | null; // how this session's second factor was given
    enrolled: boolean; // has an OpenViewer authenticator
    recovery_left: number;
    policy: MfaPolicy;
    mandatory: boolean; // the policy doesn't let this person turn it off
  };
}

/** Who needs a second factor: nobody, people who turned it on, those and administrators, everyone. */
export type MfaPolicy = "off" | "optional" | "admins" | "required";

export interface TraineeRules {
  require_attending: boolean;
  updated_at: string | null;
  updated_by: string | null;
}

export interface MfaPolicyInfo {
  policy: MfaPolicy;
  default: MfaPolicy; // OV_MFA_POLICY, used until an administrator chooses
  updated_at: string | null;
  updated_by: string | null;
  without_authenticator: number;
}

export interface StudyDocument {
  id: string;
  filename: string;
  content_type: string;
  size: number;
  uploaded_by: string;
  uploaded_at: string | null;
  can_delete: boolean;
}

export interface StudyDocuments {
  items: StudyDocument[];
  can_upload: boolean;
  max_mb: number;
  accepted: string;
}

export interface AdminUser {
  id: string;
  name: string;
  groups: string[];
  last_sign_in: string | null;
  authenticator: "enabled" | "pending" | null;
  locked: boolean;
  recovery_left: number;
  me: boolean;
}

export interface StudySummary {
  id: string;
  patient_studies?: number; // how many studies this patient (by MRN) has that you can see
  location: { id: string; name: string };
  status: string;
  patient_name: string;
  patient_id: string;
  test_date: string;
  test_time: string;
  duration_seconds: number;
  sampling_rate: number;
  channel_count: number;
  updated_at: string | null;
  last_growth_at: string | null;
  stage: "in_progress" | "complete" | null; // from the folder the study is in
  review: { state: ReviewState; by: string | null; at: string | null };
  assigned: { id: string; name: string; by: string | null; at: string | null } | null;
  report: ReportState | null; // interpretation report state
  priority: StudyPriority;
  videos: number; // video files recorded with the study that a browser can play
}

/** The stretches of a recording that have been on screen: [start, end] in seconds. */
export interface DailyNote {
  text: string;
  status: "draft" | "signed";
  rev: number;
  updated_by: string | null;
  updated_at: string | null;
  signed_by: string | null;
  signed_by_me: boolean;
  signed_at: string | null;
  integrity: "ok" | "mismatch" | null;
}
/** One day of a long recording, with the reader's note for it. */
export interface DailyDay {
  index: number;
  start: number; // seconds from the start of the recording
  end: number;
  start_at: string | null; // the recording's own clock, no time zone
  date: string | null;
  seizures: { events: number; seconds: number };
  comments: number;
  note: DailyNote | null;
  can: { write: boolean; sign: boolean; reopen: boolean };
}
export interface DailyReports {
  days: DailyDay[];
  boundary_hour: number;
  frozen: boolean; // the final report is signed
  can_edit: boolean;
  trainee: boolean;
}

export interface Coverage {
  duration: number;
  mine: { spans: [number, number][]; seconds: number; fraction: number };
  everyone: { spans: [number, number][]; fraction: number };
  readers: { name: string; me: boolean; fraction: number; at: string | null }[];
}

export type PriorityLevel = "routine" | "urgent" | "stat";

/** How soon a study should be read. "overdue": past its due time and not reviewed yet. */
export interface StudyPriority {
  level: PriorityLevel;
  due_at: string | null;
  overdue: boolean;
  by: string | null;
  at: string | null;
}

/** "submitted": a trainee sent the report to an attending for co-signature. */
export type ReportState = "draft" | "submitted" | "signed";

/** A video file recorded with a study. Times are seconds from the start of the recording. */
export interface StudyVideoFile {
  id: string;
  start: number | null; // null: no start time is known yet
  duration: number | null;
  camera: string;
  type: string;
  codec: string;
  source: "index" | "name" | "metadata" | "assumed" | "manual" | "";
  detected_start: number | null;
  aligned_by: string | null;
  aligned_at: string | null;
  converted?: boolean; // played from a copy the server converted to MP4
}

export interface StudyVideos {
  items: StudyVideoFile[];
  /** Files in a format browsers can't play, not converted (yet). */
  unplayable: {
    count: number;
    types: string[];
    convert: boolean; // the server can convert them
    converting: number; // queued or being converted now
    failed: number;
  };
  incomplete: number; // still being recorded, or unreadable
  can_align: boolean;
  can_convert: boolean;
}

export type ReviewState = "new" | "in_review" | "reviewed";

export interface StudyFilters {
  q: string;
  location: string;
  stage: "" | "in_progress" | "complete";
  review: "" | "needs_review" | "in_review" | "reviewed";
  sort: "recent" | "recorded_desc" | "recorded_asc" | "name" | "duration" | "priority";
  assigned: "" | "me" | "unassigned";
  report?: "" | "none" | ReportState;
  priority?: "" | "stat" | "urgent" | "expedited" | "overdue"; // expedited: STAT or urgent, still to read
  patient?: string; // exact MRN: one patient's studies
  limit?: number; // rows to return, at most 1000
  also?: string; // a study to return as well when it is not among those rows
}

export interface StudyList {
  items: StudySummary[];
  /** How many studies match, of which items holds the first ones. */
  total: number;
  also: StudySummary | null;
  locations: { id: string; name: string }[];
  counts: Partial<StudyCounts>;
}

export interface AppNotification {
  id: string;
  kind: "assigned" | "mention" | "signed" | "cosign" | "returned" | "stat";
  at: string;
  read: boolean;
  actor: string;
  onset: number | null; // seconds into the recording, for a mention whose comment still exists
  study: { id: string; patient_name: string; patient_id: string; test_date: string; location: string };
}

export type SearchScope = "comments" | "reports";
/** One place a search matched. "text" is the passage around the match. */
export type SearchHit =
  | { kind: "comment"; id: string; onset: number; category: string; text: string; channels?: string[]; by: string; origin: "app" | "file" }
  | { kind: "report"; section: string; text: string; status: ReportState; by: string }
  | { kind: "addendum"; text: string; by: string; at: string | null }
  | { kind: "daily"; day: number; start: number; text: string; status: "draft" | "signed"; by: string };
export interface SearchResult {
  terms: string[]; // the words the server looked for (for highlighting)
  items: { study: StudySummary; hits: SearchHit[]; count: number }[];
  total: number; // matching studies
  locations: { id: string; name: string }[];
}

export interface Dashboard {
  counts: Partial<{
    my_queue: number; unassigned: number; my_drafts: number; awaiting_signature: number; in_review: number; signed_7d: number;
    awaiting_cosign: number; cosign_for_me: number; my_submitted: number; returned_to_me: number;
    stat: number; overdue: number;
  }>;
  trainee: boolean;
  turnaround_hours: number | null; // median, arrival to signed report, last 30 days
  turnaround_n: number;
  oldest_waiting: { id: string; hours: number } | null;
  workload: { id: string; name: string; me: boolean; open: number; signed_30d: number }[];
}

export interface StudyCounts {
  in_progress: number;
  complete: number;
  needs_review: number;
  in_review: number;
  reviewed: number;
  mine: number;
  unassigned: number;
  report_draft: number;
  report_submitted: number;
  expedited: number;
  stat: number;
  overdue: number;
}

export interface StudyDetail extends StudySummary {
  total_samples: number;
  format: string;
  patient: { name: string; id: string; sex: string; birth_date: string };
  channels: string[];
  extra_signals: { label: string; unit: string; rate: number }[]; // recorded at another rate; shown under the EEG
  artifact_reduction: { available: boolean; ecg: boolean; min_channels: number };
  montages: { id: string; name: string; custom: boolean; shared?: boolean; editable?: boolean }[];
  electrodes: { name: string; label: string; eeg: boolean }[];
  sample_times: [number, number][];
  writeback_enabled: boolean;
  categories: string[];
  can_annotate: boolean;
  needs_attending: boolean; // see Me
  export_max_seconds: number;
}

export interface StudyReport extends StudySummary {
  format: string;
  patient: { name: string; id: string; sex: string; birth_date: string };
  channels: string[];
  sample_times: [number, number][];
  annotations: Annotation[];
  interpretation: Interpretation | null;
  daily: (Omit<DailyNote, "signed_by_me"> & { index: number; start: number; end: number; date: string | null })[]; // days that have a note
  generated_at: string;
  generated_by: string;
}

export type ReportSections = Record<"history" | "technique" | "findings" | "impression" | "correlation", string>;

/** Standardized findings (ACNS terminology) and the seizure log. Codes come from AcnsVocab. */
export interface StructuredBackground {
  symmetry: string;
  asymmetry_side: string;
  pdr: string;
  pdr_hz: number | null;
  frequency: string;
  continuity: string;
  voltage: string;
  reactivity: string;
  variability: string;
  ap_gradient: string;
  sleep_transients: string;
  sporadic: string;
  sporadic_location: string;
}
export interface StructuredPattern {
  extent: string;
  kind: string;
  plus: string;
  location: string;
  frequency_hz: number | null;
  prevalence: string;
  duration: string;
  evolution: string;
  sharpness: string;
  stimulus_induced: boolean;
}
export interface SeizureEntry {
  start: number; // seconds from the start of the recording
  end: number | null;
  kind: string;
  location: string;
  clinical: string;
  annotation_id: string | null;
}
export interface StructuredFindings {
  background?: Partial<StructuredBackground>;
  patterns?: StructuredPattern[];
  seizures?: SeizureEntry[];
}
export interface AcnsVocab {
  vocab: Record<string, { code: string; label: string }[]>;
  background: { field: keyof StructuredBackground; vocab: string; label: string }[];
}

export interface Interpretation {
  status: ReportState;
  template: string | null;
  sections: ReportSections;
  structured: StructuredFindings;
  rev: number;
  created_by: string;
  created_at: string | null;
  updated_by: string;
  updated_at: string | null;
  signed_by: string | null;
  signed_at: string | null;
  hash: string | null;
  integrity: "verified" | "mismatch" | null;
  author: string | null; // the trainee who sent it for co-signature (kept on the signed report)
  submitted_at: string | null;
  reviewer: string | null; // the attending who was asked, while it waits
  returned: { by: string; at: string | null; note: string } | null; // sent back to the trainee
  attestation: string | null; // the attending's statement on a co-signed report
  addenda: { id: string; text: string; author: string; created_at: string | null }[];
}

export interface InterpretationState {
  report: Interpretation | null;
  can_edit: boolean; // a reader: may start a report
  can_add_addendum: boolean;
  trainee: boolean;
  /** What this person may do with the report as it is now. */
  can: { write: boolean; sign: boolean; submit: boolean; recall: boolean; return: boolean };
  attestation_default: string;
}

export interface ReportTemplate {
  id?: string;
  name: string;
  sections: ReportSections;
}

export interface ReportPhrase {
  code: string; // typed as .code in a report
  title: string;
  section: keyof ReportSections | ""; // "" offers it in every section
  text: string;
}

export interface ReportPhrases {
  shared: ReportPhrase[]; // managed by administrators
  mine: ReportPhrase[];
  max: number;
  max_chars: number;
}

export interface ReportTemplates {
  sections: { key: keyof ReportSections; label: string }[];
  items: ReportTemplate[];
  acns: AcnsVocab;
}

export interface Annotation {
  id: string;
  origin: "app" | "file";
  onset: number;
  duration: number;
  category: string;
  text: string;
  channels: string[]; // channel labels the mark is about; empty: the whole recording at that time
  author: string;
  created_at: string | null;
  updated_at: string | null;
  writeback_state: "pending" | "written" | "failed" | "disabled";
  editable: boolean;
}

export interface Spectrum {
  start: number;
  duration: number;
  freqs: number[];
  bands: Record<string, [number, number]>;
  channels: { label: string; psd: number[]; band_power: Record<string, number>; relative: Record<string, number>; peak_hz: number | null }[];
}

export interface ScalpMap {
  mode: "voltage" | "power";
  unit: string;
  band: string | null;
  t: number | null;
  start: number | null;
  duration: number | null;
  electrodes: { name: string; label: string; value: number }[];
}

export interface DetectionRun {
  status: "running" | "done" | "failed";
  progress: number;
  version: number;
  seconds_analyzed: number;
  started_by: string;
  started_at: string;
  finished_at: string | null;
  error: string | null;
}

export interface Detection {
  id: string;
  kind: "spike" | "seizure";
  onset: number;
  duration: number;
  channels: string[];
  score: number;
  status: "candidate" | "confirmed" | "dismissed";
  reviewed_by: string | null;
  reviewed_at: string | null;
  annotation_id: string | null;
}

/** One line of a montage, by channel name: minus null = as recorded, "AVG" = common average. */
export interface DerivationDef {
  plus: string;
  minus: string | null;
}

export interface CustomMontage {
  id: string;
  name: string;
  derivations: DerivationDef[];
  include_other: boolean;
  shared: boolean;
  owner_name: string;
  editable: boolean;
}

export type MontageInput = Pick<CustomMontage, "name" | "derivations" | "include_other" | "shared">;

/** A signal recorded at another rate than the EEG (SpO2, respiration), in its own unit. */
export interface ExtraData {
  label: string;
  unit: string;
  rate: number;
  start_sample: number; // at this signal's own rate
  n_samples: number;
  decimated: boolean;
  points: number;
  values: Float32Array;
}

export interface WindowData {
  /** Artifact reduction, when it was asked for: whether it could be applied and the kinds removed in this window. */
  ar: { applied: boolean; kinds: string[] } | null;
  extra: ExtraData[];
  labels: string[];
  start_sample: number;
  n_samples: number;
  sampling_rate: number;
  total_samples: number;
  decimated: boolean;
  points: number;
  channels: Float32Array[];
}

export interface Trends {
  duration: number;
  epoch_seconds: number;
  times: number[];
  freqs: number[];
  spectrogram: Record<string, number[][]>;
  band_power: Record<string, Record<string, number[]>>;
  aeeg: Record<string, { min: number[]; max: number[] }>;
  ratios?: {
    adr?: Record<string, number[]>;
    suppression?: Record<string, number[]>;
    asymmetry?: { all?: number[] }; // -1 all the power on the left … +1 all on the right
  };
  /** dB above each side's own background, by frequency: where sustained rhythms are. */
  rhythmicity?: { freqs: number[]; data: Record<string, number[][]> };
}

/** How much of the recording readers marked as seizure (seizure log, seizure comments, confirmed candidates). */
export interface SeizureBurden {
  intervals: [number, number][];
  events: number;
  seconds: number;
  percent: number;
  worst_hour_seconds: number;
  bin_seconds: number;
  burden: number[]; // % of each bin
  sources: { log: number; comments: number; candidates: number };
}

/** Activation procedures and sleep stages worked out from the study's comments. */
export interface Protocol {
  hv: { start: number; end: number; open: boolean }[];
  photic: { start: number; end: number; rate: number | null; open: boolean }[];
  eyes: { t: number; state: "open" | "closed" }[];
  stages: { start: number; end: number; stage: string }[];
  stage_seconds: Record<string, number>;
  marks: number;
  text: string; // what was done, in plain language, for the report
  categories: string[];
  stage_names: string[];
}

/** An earlier EEG of the same patient. */
export interface PriorStudy extends StudySummary {
  days_before: number;
  name_differs: boolean;
  signed_by: string | null;
  signed_at: string | null;
  has_findings: boolean;
}
export interface PriorReport {
  study: StudySummary & { days_before: number };
  report: {
    sections: ReportSections;
    findings_text: string;
    signed_by: string | null;
    signed_at: string | null;
    author: string | null;
    addenda: { text: string; author: string; created_at: string | null }[];
  } | null; // null: no signed report on that study
  comparable: boolean; // both reports have standardized findings
  changes: { what: string; before: string; after: string }[];
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

let csrfToken = "";
export function setCsrfToken(token: string) {
  csrfToken = token;
}

type Listener = () => void;
const unauthorizedListeners = new Set<Listener>();
export function onUnauthorized(fn: Listener) {
  unauthorizedListeners.add(fn);
  return () => {
    unauthorizedListeners.delete(fn);
  };
}

const mfaListeners = new Set<Listener>();
/** Called when the server says the session still needs its second factor. */
export function onMfaRequired(fn: Listener) {
  mfaListeners.add(fn);
  return () => {
    mfaListeners.delete(fn);
  };
}

async function request<T>(
  method: string, url: string, body?: unknown,
  opts: { background?: boolean; signal?: AbortSignal; headers?: Record<string, string>; keepalive?: boolean } = {},
): Promise<T> {
  const raw = body instanceof Blob; // a file, sent as it is
  const headers: Record<string, string> = { Accept: "application/json", ...opts.headers };
  if (body !== undefined) headers["Content-Type"] = raw ? "application/octet-stream" : "application/json";
  if (method !== "GET") headers["X-CSRF-Token"] = csrfToken;
  if (opts.background) headers["X-OV-Background"] = "1";
  const res = await fetch(url, {
    method,
    headers,
    body: body === undefined ? undefined : raw ? body : JSON.stringify(body),
    credentials: "same-origin",
    cache: "no-store",
    signal: opts.signal,
    keepalive: opts.keepalive, // lets a small request finish while the page is closing
  });
  if (res.status === 401) {
    unauthorizedListeners.forEach((fn) => fn());
  }
  if (!res.ok) {
    let msg = res.statusText;
    try {
      const j = await res.json();
      if (typeof j.detail === "string") msg = j.detail;
      // Validation errors: show the first message ("Value error, ..." from the server's checks).
      else if (Array.isArray(j.detail) && j.detail[0]?.msg) msg = String(j.detail[0].msg).replace(/^Value error, /, "");
    } catch {
      /* ignore */
    }
    if (res.status === 403 && msg === "mfa_required") mfaListeners.forEach((fn) => fn());
    throw new ApiError(res.status, msg);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

function qs(params: Record<string, string | number | boolean | null | undefined>) {
  const u = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== null && v !== undefined && v !== "") u.set(k, String(v));
  return u.toString();
}

function decodeChannels(b64: string, nCh: number, points: number): Float32Array[] {
  const bin = atob(b64);
  const buf = new ArrayBuffer(bin.length);
  const bytes = new Uint8Array(buf);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  const all = new Float32Array(buf);
  const out: Float32Array[] = [];
  for (let c = 0; c < nCh; c++) out.push(all.subarray(c * points, (c + 1) * points));
  return out;
}

export const api = {
  authConfig: () =>
    request<{
      mode: "sso" | "dev" | "unconfigured";
      providers: { id: string; label: string; login_path: string }[];
      idle_timeout_minutes: number;
      dev_groups?: string[];
      dev_admin_group?: string;
      dev_trainee_group?: string;
    }>("GET", "/auth/config"),
  jwtExchange: (token: string, state: string) =>
    request<{ return_to: string }>("POST", "/auth/jwt/exchange", { token, state }),
  me: () => request<Me>("GET", "/api/me"),
  devLogin: (username: string, groups: string[]) => request<void>("POST", "/auth/dev-login", { username, groups }),
  logout: () => request<{ logout_url: string }>("POST", "/auth/logout"),
  mfaSetup: () => request<{ secret: string; uri: string; issuer: string }>("POST", "/auth/mfa/setup"),
  mfaEnable: (code: string) => request<{ recovery_codes: string[] }>("POST", "/auth/mfa/enable", { code }),
  mfaVerify: (code: string) => request<{ ok: boolean; recovery_left: number }>("POST", "/auth/mfa/verify", { code }),
  mfaRecoveryCodes: (code: string) => request<{ recovery_codes: string[] }>("POST", "/auth/mfa/recovery-codes", { code }),
  adminUsers: () => request<{ items: AdminUser[] }>("GET", "/api/admin/users"),
  adminMfaReset: (user: string) => request<{ ok: boolean }>("POST", "/api/admin/mfa-reset", { user }),
  documents: (id: string) => request<StudyDocuments>("GET", `/api/studies/${encodeURIComponent(id)}/documents`),
  uploadDocument: (id: string, file: File) =>
    request<StudyDocument>("POST", `/api/studies/${encodeURIComponent(id)}/documents`, file, {
      headers: { "X-Filename": encodeURIComponent(file.name) },
    }),
  deleteDocument: (id: string, doc: string) =>
    request<void>("DELETE", `/api/studies/${encodeURIComponent(id)}/documents/${encodeURIComponent(doc)}`),
  documentUrl: (id: string, doc: string) => `/api/studies/${encodeURIComponent(id)}/documents/${encodeURIComponent(doc)}`,
  mfaDisable: (code: string) => request<{ ok: boolean }>("POST", "/auth/mfa/disable", { code }),
  adminTraineeRules: () => request<TraineeRules>("GET", "/api/admin/trainee-rules"),
  adminSetTraineeRules: (require_attending: boolean) => request<TraineeRules>("PUT", "/api/admin/trainee-rules", { require_attending }),
  adminMfaPolicy: () => request<MfaPolicyInfo>("GET", "/api/admin/mfa-policy"),
  adminSetMfaPolicy: (policy: MfaPolicy) => request<MfaPolicyInfo>("PUT", "/api/admin/mfa-policy", { policy }),

  studies: (f: StudyFilters, background = false) =>
    // In the body, not the address: it can hold a patient's name or MRN, and proxies log addresses.
    request<StudyList>(
      "POST",
      "/api/studies/list",
      Object.fromEntries(Object.entries(f).filter(([, v]) => v !== null && v !== undefined && v !== "")),
      { background },
    ),
  coverage: (id: string) => request<Coverage>("GET", `/api/studies/${encodeURIComponent(id)}/coverage`, undefined, { background: true }),
  addCoverage: (id: string, spans: [number, number][], keepalive = false) =>
    request<Coverage>("POST", `/api/studies/${encodeURIComponent(id)}/coverage`, { spans }, { background: true, keepalive }),
  resetCoverage: (id: string) => request<Coverage>("DELETE", `/api/studies/${encodeURIComponent(id)}/coverage`),
  setPriority: (id: string, level: PriorityLevel, due_at: string | null) =>
    request<StudySummary>("PUT", `/api/studies/${encodeURIComponent(id)}/priority`, { level, due_at }),
  report: (id: string) => request<StudyReport>("GET", `/api/studies/${encodeURIComponent(id)}/report`),
  /** URL of an EDF+ export; a plain link, so the browser streams the download. */
  exportUrl: (id: string, o: { start: number; duration: number; anonymize: boolean; comments: boolean }) =>
    `/api/studies/${encodeURIComponent(id)}/export.edf?${qs({ start: o.start.toFixed(3), duration: o.duration.toFixed(3), anonymize: o.anonymize, comments: o.comments })}`,
  spectrum: (id: string, p: { start: number; duration: number; montage: string; notch: number | null }) =>
    request<Spectrum>("GET", `/api/studies/${encodeURIComponent(id)}/spectrum?${qs({ ...p, start: p.start.toFixed(3), duration: p.duration.toFixed(3) })}`),
  scalpMap: (
    id: string,
    p: { mode: "voltage" | "power"; t?: number; start?: number; duration?: number; band?: string; lff: number | null; hff: number | null; notch: number | null },
  ) => request<ScalpMap>("GET", `/api/studies/${encodeURIComponent(id)}/map?${qs(p)}`),
  detections: (id: string, background = false) =>
    request<{ run: DetectionRun | null; items: Detection[] }>("GET", `/api/studies/${encodeURIComponent(id)}/detections`, undefined, { background }),
  runDetections: (id: string) => request<DetectionRun>("POST", `/api/studies/${encodeURIComponent(id)}/detections/run`),
  reviewDetection: (id: string, status: Detection["status"]) =>
    request<{ detection: Detection; annotation: Annotation | null; warning: string | null }>("PUT", `/api/detections/${encodeURIComponent(id)}`, { status }),
  interpretation: (id: string, background = false) =>
    request<InterpretationState>("GET", `/api/studies/${encodeURIComponent(id)}/interpretation`, undefined, { background }),
  videos: (id: string, background = false) =>
    request<StudyVideos>("GET", `/api/studies/${encodeURIComponent(id)}/videos`, undefined, { background }),
  /** Where a <video> element streams the file from (range requests, signed-in session). */
  videoUrl: (id: string, video: string) => `/api/studies/${encodeURIComponent(id)}/videos/${encodeURIComponent(video)}/stream`,
  /** Convert the study's unplayable video files to MP4, those nearest `near` (seconds) first. */
  convertVideos: (id: string, near: number | null) =>
    request<StudyVideos>("POST", `/api/studies/${encodeURIComponent(id)}/videos/convert`, { near }),
  alignVideo: (id: string, video: string, b: { start: number | null; apply_to_all: boolean }) =>
    request<StudyVideos>("PUT", `/api/studies/${encodeURIComponent(id)}/videos/${encodeURIComponent(video)}/align`, b),
  /** The report as a PDF; a plain link, so the browser downloads it. */
  interpretationPdfUrl: (id: string) => `/api/studies/${encodeURIComponent(id)}/interpretation/pdf`,
  saveInterpretation: (id: string, b: { sections: ReportSections; structured?: StructuredFindings; template?: string; base_rev: number | null }) =>
    request<InterpretationState>("PUT", `/api/studies/${encodeURIComponent(id)}/interpretation`, b),
  discardInterpretation: (id: string, rev: number) =>
    request<InterpretationState>("DELETE", `/api/studies/${encodeURIComponent(id)}/interpretation?${qs({ base_rev: rev })}`),
  signInterpretation: (id: string, rev: number, attestation = "") =>
    request<InterpretationState>("POST", `/api/studies/${encodeURIComponent(id)}/interpretation/sign`, { rev, attestation }),
  submitInterpretation: (id: string, rev: number, reviewer: string | null) =>
    request<InterpretationState>("POST", `/api/studies/${encodeURIComponent(id)}/interpretation/submit`, { rev, reviewer }),
  recallInterpretation: (id: string, rev: number) =>
    request<InterpretationState>("POST", `/api/studies/${encodeURIComponent(id)}/interpretation/recall`, { rev }),
  returnInterpretation: (id: string, rev: number, note: string) =>
    request<InterpretationState>("POST", `/api/studies/${encodeURIComponent(id)}/interpretation/return`, { rev, note }),
  addAddendum: (id: string, text: string) =>
    request<InterpretationState>("POST", `/api/studies/${encodeURIComponent(id)}/interpretation/addenda`, { text }),
  reportTemplates: () => request<ReportTemplates>("GET", "/api/report-templates"),
  saveReportTemplates: (items: ReportTemplate[]) =>
    request<ReportTemplates>("PUT", "/api/admin/report-templates", { items: items.map(({ name, sections }) => ({ name, sections })) }),
  daily: (id: string, background = false) =>
    request<DailyReports>("GET", `/api/studies/${encodeURIComponent(id)}/daily`, undefined, { background }),
  saveDaily: (id: string, day: number, text: string, base_rev: number | null) =>
    request<DailyReports>("PUT", `/api/studies/${encodeURIComponent(id)}/daily/${day}`, { text, base_rev }),
  signDaily: (id: string, day: number, rev: number) =>
    request<DailyReports>("POST", `/api/studies/${encodeURIComponent(id)}/daily/${day}/sign`, { rev }),
  reopenDaily: (id: string, day: number, rev: number) =>
    request<DailyReports>("POST", `/api/studies/${encodeURIComponent(id)}/daily/${day}/reopen`, { rev }),
  reportPhrases: () => request<ReportPhrases>("GET", "/api/report-phrases"),
  saveMyPhrases: (items: ReportPhrase[]) => request<ReportPhrases>("PUT", "/api/report-phrases", { items }),
  saveSharedPhrases: (items: ReportPhrase[]) => request<ReportPhrases>("PUT", "/api/admin/report-phrases", { items }),
  snapshot: (id: string, b: { action: "download" | "print"; identified: boolean }) =>
    request<void>("POST", `/api/studies/${encodeURIComponent(id)}/snapshot`, b),
  readers: (id: string) =>
    request<{ items: { id: string; name: string; me: boolean; trainee: boolean }[] }>("GET", `/api/studies/${encodeURIComponent(id)}/readers`),
  notifications: () => request<{ items: AppNotification[]; unread: number }>("GET", "/api/notifications"),
  unreadNotifications: () => request<{ unread: number }>("GET", "/api/notifications/unread", undefined, { background: true }),
  markNotificationsRead: (ids: string[] | null) => request<{ unread: number }>("POST", "/api/notifications/read", { ids }),
  // POST: the words searched for can name a patient and must not appear in a URL.
  search: (b: { q: string; scope: SearchScope[]; location: string; offset: number; limit: number }) =>
    request<SearchResult>("POST", "/api/search", b),
  seizureBurden: (id: string) =>
    request<SeizureBurden>("GET", `/api/studies/${encodeURIComponent(id)}/seizure-burden`, undefined, { background: true }),
  priors: (id: string) => request<{ items: PriorStudy[]; reason: string | null }>("GET", `/api/studies/${encodeURIComponent(id)}/priors`),
  priorReport: (id: string, priorId: string) =>
    request<PriorReport>("GET", `/api/studies/${encodeURIComponent(id)}/priors/${encodeURIComponent(priorId)}`),
  protocol: (id: string, background = true) =>
    request<Protocol>("GET", `/api/studies/${encodeURIComponent(id)}/protocol`, undefined, { background }),
  dashboard: (background = false) => request<Dashboard>("GET", "/api/dashboard", undefined, { background }),
  allReaders: () => request<{ items: { id: string; name: string; me: boolean }[] }>("GET", "/api/readers"),
  bulkAssign: (studies: string[], reader: string | null) =>
    request<{ updated: StudySummary[]; skipped: { id: string; reason: string }[] }>("POST", "/api/studies/bulk-assign", { studies, reader }),
  assign: (id: string, reader: string | null) => request<StudySummary>("PUT", `/api/studies/${encodeURIComponent(id)}/assign`, { reader }),
  setReview: (id: string, state: ReviewState) => request<StudySummary>("PUT", `/api/studies/${encodeURIComponent(id)}/review`, { state }),
  study: (id: string) => request<StudyDetail>("GET", `/api/studies/${encodeURIComponent(id)}`),
  trends: (id: string) => request<Trends>("GET", `/api/studies/${encodeURIComponent(id)}/trends`),
  async window(
    id: string,
    p: { start: number; duration: number; montage: string; lff: number | null; hff: number | null; notch: number | null; max_points: number; ar?: boolean },
    signal?: AbortSignal,
  ): Promise<WindowData> {
    const raw = await request<Omit<WindowData, "channels" | "extra"> & { data: string; extra?: (Omit<ExtraData, "values"> & { data: string })[] }>(
      "GET",
      `/api/studies/${encodeURIComponent(id)}/data?${qs(p)}`,
      undefined,
      { signal },
    );
    const { data, extra, ...rest } = raw;
    return {
      ...rest,
      channels: decodeChannels(data, raw.labels.length, raw.points),
      extra: (extra ?? []).map(({ data: d, ...e }) => ({ ...e, values: decodeChannels(d, 1, e.points)[0] ?? new Float32Array(0) })),
    };
  },

  annotations: (id: string, background = false) =>
    request<{ items: Annotation[] }>("GET", `/api/studies/${encodeURIComponent(id)}/annotations`, undefined, { background }),
  createAnnotation: (id: string, a: { onset: number; duration: number; category: string; text: string; channels?: string[] }) =>
    request<{ annotation: Annotation; warning: string | null }>("POST", `/api/studies/${encodeURIComponent(id)}/annotations`, a),
  live: (id: string) =>
    request<{ annotations_rev: number; duration_seconds: number; viewers: string[] }>("GET", `/api/studies/${encodeURIComponent(id)}/live`, undefined, { background: true }),
  updateAnnotation: (id: string, a: Partial<{ onset: number; duration: number; category: string; text: string; channels: string[]; expected_updated_at: string | null }>) =>
    request<{ annotation: Annotation; warning: string | null }>("PATCH", `/api/annotations/${encodeURIComponent(id)}`, a),
  deleteAnnotation: (id: string, expected: string | null) =>
    request<{ warning: string | null }>("DELETE", `/api/annotations/${encodeURIComponent(id)}?${qs({ expected_updated_at: expected })}`),
  syncAnnotations: (id: string) => request<{ warning: string | null }>("POST", `/api/studies/${encodeURIComponent(id)}/annotations/sync`),

  montages: () => request<{ items: CustomMontage[] }>("GET", "/api/montages"),
  montageDerivations: (studyId: string, montageId: string) =>
    request<{ derivations: DerivationDef[]; include_other: boolean }>(
      "GET",
      `/api/studies/${encodeURIComponent(studyId)}/montages/${encodeURIComponent(montageId)}`,
    ),
  createMontage: (m: MontageInput) => request<CustomMontage>("POST", "/api/montages", m),
  updateMontage: (id: string, m: MontageInput) => request<CustomMontage>("PUT", `/api/montages/${encodeURIComponent(id)}`, m),
  deleteMontage: (id: string) => request<{ ok: boolean }>("DELETE", `/api/montages/${encodeURIComponent(id)}`),
  categories: () => request<{ items: string[] }>("GET", "/api/categories"),
  saveCategories: (items: string[]) => request<{ items: string[] }>("PUT", "/api/admin/categories", { items }),
  adminStatus: (background = false) => request<AdminStatus>("GET", "/api/admin/status", undefined, { background }),
  adminProblems: (removed = false, background = false) =>
    request<ProblemList>("GET", `/api/admin/problems${removed ? "?removed=true" : ""}`, undefined, { background }),
  removeMissing: (ids: string[]) =>
    request<{ deleted: number; archived: number; skipped: number }>("POST", "/api/admin/problems/remove", { ids }),
  restoreMissing: (id: string) => request<{ ok: boolean }>("POST", `/api/admin/problems/${encodeURIComponent(id)}/restore`),
  relinkCandidates: (id: string, q: string) =>
    request<{ study: StudyFacts; items: RelinkCandidate[]; total: number }>("POST", `/api/admin/problems/${encodeURIComponent(id)}/candidates`, { q }),
  relinkMissing: (id: string, target_id: string, confirm_differences: boolean) =>
    request<{ id: string }>("POST", `/api/admin/problems/${encodeURIComponent(id)}/relink`, { target_id, confirm_differences }),
  rescan: () => request<void>("POST", "/api/admin/rescan"),
  audit: (filters: { actor?: string; action?: string; study_id?: string; before_id?: number }) =>
    request<{ items: AuditEvent[] }>("GET", `/api/admin/audit?${qs(filters)}`),
};

export interface AdminStatus {
  version: string;
  revision: string;
  scanner: { enabled: boolean; last_run: string | null; last_stats: Record<string, Record<string, number>> };
  locations: { id: string; name: string; path: string; groups: string[]; allow_comment_writeback: boolean; studies: Record<string, number>; writeback_pending: number }[];
}

/** A study that cannot be read or is no longer found. id and path are null for locations outside your groups. */
export interface ProblemStudy {
  id: string | null;
  location_id: string;
  location_name: string;
  status: "error" | "missing";
  reason: string | null;
  path: string | null;
  /** What OpenViewer holds for a missing study; {} when nothing. */
  work: SavedWork | null;
  updated_at: string | null;
  removed_at: string | null;
  removed_by: string | null;
}

export interface ProblemList {
  items: ProblemStudy[];
  total: number;
  /** Missing studies taken off the list whose saved work was kept. */
  removed_total: number;
}

export interface SavedWork {
  comments?: number;
  report?: "draft" | "submitted" | "signed";
  addenda?: number;
  daily_notes?: number;
  documents?: number;
  reviewed_events?: number;
  aligned_videos?: number;
  /** Review status, assignment or priority was set. */
  triage?: boolean;
}

export interface StudyFacts {
  id: string;
  path: string;
  patient_name: string;
  patient_id: string;
  test_date: string;
  test_time: string;
  duration_seconds: number;
}

export interface RelinkCandidate extends StudyFacts {
  /** What does not match the missing study: MRN, recording date, start time. */
  differs: string[];
  /** Why the two entries cannot be joined, if they can't. */
  conflict: string | null;
}

export interface AuditEvent {
  id: number;
  at: string;
  actor: string;
  actor_name: string;
  action: string;
  study_id: string | null;
  outcome: string;
  ip: string;
  detail: Record<string, unknown>;
}
