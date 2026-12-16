import { Download, Printer, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { api, type StudyDetail } from "../api";
import { fmtTime } from "../time";
import type { SnapshotFn } from "./EegCanvas";
import { useToast } from "./ui";

export interface SnapshotPane {
  snap: SnapshotFn | null;
  t: number;
  title?: string; // e.g. "Pinned" in split view
}

const fmtF = (v: number | null) => (v === null ? "off" : `${v} Hz`);

/** A picture of the EEG on screen with scale bars and the display settings, to download or print. */
export default function SnapshotDialog({
  study,
  panes,
  montageName,
  settings,
  timeFormat,
  onClose,
}: {
  study: StudyDetail;
  panes: SnapshotPane[];
  montageName: string;
  settings: { timebase: number; sensitivity: number; lff: number | null; hff: number | null; notch: number | null };
  timeFormat: "clock" | "elapsed";
  onClose: () => void;
}) {
  const toast = useToast();
  const [print, setPrint] = useState(true);
  const [identified, setIdentified] = useState(false);

  const url = useMemo(() => {
    const scale = 2;
    const shots = panes.map((p) => p.snap?.({ print, scale }) ?? null);
    if (shots.some((s) => !s)) return null;
    const gap = 12 * scale;
    const headH = (identified ? 66 : 48) * scale;
    const width = shots.reduce((a, s) => a + s!.width, 0) + gap * (shots.length - 1);
    const height = headH + Math.max(...shots.map((s) => s!.height)) + (panes.length > 1 ? 22 * scale : 0);
    const out = document.createElement("canvas");
    out.width = width;
    out.height = height;
    const ctx = out.getContext("2d")!;
    ctx.fillStyle = print ? "#ffffff" : getComputedStyle(document.documentElement).getPropertyValue("--bg").trim() || "#0b0f18";
    ctx.fillRect(0, 0, width, height);
    const ink = print ? "#111111" : "#e6ebf5";
    const dim = print ? "#555555" : "#9aa5bd";
    const font = getComputedStyle(document.documentElement).getPropertyValue("--font").trim() || "sans-serif";
    ctx.textBaseline = "top";
    let y = 10 * scale;
    if (identified) {
      ctx.fillStyle = ink;
      ctx.font = `600 ${15 * scale}px ${font}`;
      ctx.fillText(`${study.patient_name || "Unnamed patient"} · MRN ${study.patient.id || "—"}`, 12 * scale, y);
      y += 20 * scale;
    }
    ctx.fillStyle = identified ? dim : ink;
    ctx.font = `${identified ? 500 : 600} ${13 * scale}px ${font}`;
    const ranges = panes.map((p) => `${p.title ? `${p.title}: ` : ""}${fmtTime(study, p.t, timeFormat)} – ${fmtTime(study, p.t + settings.timebase, timeFormat)}`).join("   ");
    ctx.fillText(`${identified ? `${study.test_date} · ` : `Study ${study.id.slice(0, 8)} · `}${ranges}`, 12 * scale, y);
    y += 18 * scale;
    ctx.fillStyle = dim;
    ctx.font = `500 ${12 * scale}px ${font}`;
    ctx.fillText(
      `${montageName} · ${settings.sensitivity} µV/mm · ${settings.timebase} s/page · LFF ${fmtF(settings.lff)} · HFF ${fmtF(settings.hff)} · notch ${fmtF(settings.notch)} · ${study.sampling_rate} Hz`,
      12 * scale,
      y,
    );
    let x = 0;
    const top = headH + (panes.length > 1 ? 22 * scale : 0);
    shots.forEach((s, i) => {
      if (panes.length > 1) {
        ctx.fillStyle = ink;
        ctx.font = `600 ${12 * scale}px ${font}`;
        ctx.fillText(panes[i].title ?? "", x + 12 * scale, headH + 4 * scale);
      }
      ctx.drawImage(s!, x, top);
      x += s!.width + gap;
    });
    return out.toDataURL("image/png");
    // Drawn when the dialog opens and when an option changes, not on every re-render behind it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [print, identified]);

  // Printing shows only the snapshot (see .print-snapshot in styles.css).
  useEffect(() => () => document.body.classList.remove("printing-snapshot"), []);

  const record = (action: "download" | "print") => api.snapshot(study.id, { action, identified }).catch(() => {});
  const name = `openviewer-${study.id.slice(0, 8)}-${Math.floor(panes[panes.length - 1]?.t ?? 0)}s.png`;

  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal card snapshot-dialog" role="dialog" aria-labelledby="sn-title">
        <div className="modal-head">
          <h3 id="sn-title">Snapshot</h3>
          <button className="btn ghost icon sm" aria-label="Close" onClick={onClose}><X size={16} /></button>
        </div>
        {url ? <img className="snapshot-preview" src={url} alt="Snapshot preview" /> : <div className="empty">The EEG is not ready yet.</div>}
        <label className="check">
          <input type="checkbox" checked={print} onChange={(e) => setPrint(e.target.checked)} />
          White background (for printing)
        </label>
        <label className="check">
          <input type="checkbox" checked={identified} onChange={(e) => setIdentified(e.target.checked)} />
          Include patient name, MRN and date
        </label>
        <div className="faint" style={{ fontSize: 12 }}>
          Scale bars (amplitude and 1 s) and the display settings are always included. Downloads and prints are recorded in the audit log.
        </div>
        <div className="modal-foot">
          <div className="spacer" />
          <button
            className="btn"
            disabled={!url}
            onClick={() => {
              record("print");
              document.body.classList.add("printing-snapshot");
              setTimeout(() => {
                window.print();
                document.body.classList.remove("printing-snapshot");
              }, 50);
            }}
          >
            <Printer size={16} /> Print
          </button>
          <a
            className={`btn primary ${url ? "" : "disabled"}`}
            href={url ?? undefined}
            download={name}
            onClick={(e) => {
              if (!url) return e.preventDefault();
              record("download");
              toast("Snapshot downloaded");
            }}
          >
            <Download size={16} /> Download PNG
          </a>
        </div>
        {url && <img className="print-snapshot" src={url} alt="" />}
      </div>
    </div>
  );
}
