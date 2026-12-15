import { createContext, useCallback, useContext, useState, type ReactNode } from "react";

export function initials(name: string): string {
  // Usernames such as "dr.chen" or "j_doe@site": use the separated parts.
  if (!name.includes(",") && !name.includes(" ") && /[._@-]/.test(name)) {
    const bits = name.split("@")[0].split(/[._-]+/).filter(Boolean);
    return ((bits[0]?.[0] ?? "") + (bits[1]?.[0] ?? "")).toUpperCase() || "?";
  }
  const parts = name.replace(/[^A-Za-z ,]/g, "").split(/[ ,]+/).filter(Boolean);
  if (!parts.length) return "?";
  // "Last, First" -> FL
  const [last, first] = name.includes(",") ? [parts[0], parts[1] ?? ""] : [parts[parts.length - 1], parts[0]];
  return ((first?.[0] ?? "") + (last?.[0] ?? "")).toUpperCase() || "?";
}

/** Mask a patient name when the user has turned off name display (shoulder-surfing protection). */
export function maskName(name: string, show: boolean): string {
  if (show) return name || "Unnamed patient";
  return initials(name).split("").join(". ") + ".";
}

export function Switch({ checked, onChange, label }: { checked: boolean; onChange: (v: boolean) => void; label: string }) {
  return (
    <label className="switch" aria-label={label}>
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      <span />
    </label>
  );
}

export function Ctl<T extends string | number | null>({
  label,
  icon,
  value,
  options,
  onChange,
  format,
  title,
}: {
  label: string;
  icon?: ReactNode;
  value: T;
  options: T[];
  onChange: (v: T) => void;
  format: (v: T) => string;
  title?: string;
}) {
  const idx = Math.max(0, options.indexOf(value));
  return (
    <div className="ctl" title={title}>
      <span className="ctl-label">
        {icon}
        {label}
      </span>
      <select aria-label={label} value={idx} onChange={(e) => onChange(options[Number(e.target.value)])}>
        {options.map((o, i) => (
          <option key={i} value={i}>
            {format(o)}
          </option>
        ))}
      </select>
    </div>
  );
}

interface Toast {
  id: number;
  text: string;
  kind: "info" | "warn";
}
const ToastCtx = createContext<(text: string, kind?: "info" | "warn") => void>(() => {});
export const useToast = () => useContext(ToastCtx);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const push = useCallback((text: string, kind: "info" | "warn" = "info") => {
    const id = Math.random();
    setToasts((t) => [...t, { id, text, kind }]);
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), kind === "warn" ? 7000 : 3200);
  }, []);
  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div className="toasts" role="status" aria-live="polite">
        {toasts.map((t) => (
          <div key={t.id} className={`toast ${t.kind}`}>
            {t.text}
          </div>
        ))}
      </div>
    </ToastCtx.Provider>
  );
}

export const CATEGORY_COLORS: Record<string, string> = {
  "Possible seizure": "#f5b74e",
  Seizure: "#ff6b6b",
  Spike: "#c084fc",
  "Sharp wave": "#a78bfa",
  Artifact: "#7c8aa5",
  Event: "#38bdf8",
  Note: "#5b8cff",
  "": "#5b8cff",
};
export const fileCommentColor = "#3ccf91";
// Categories added by an admin get a stable colour from their name.
const EXTRA_COLORS = ["#f472b6", "#fb923c", "#facc15", "#2dd4bf", "#60a5fa", "#e879f9", "#94a3b8"];
export function categoryColor(category: string): string {
  if (category in CATEGORY_COLORS) return CATEGORY_COLORS[category];
  let h = 0;
  for (const ch of category) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return EXTRA_COLORS[h % EXTRA_COLORS.length];
}
export function commentColor(a: { origin: string; category: string }) {
  return a.origin === "file" ? fileCommentColor : categoryColor(a.category);
}
