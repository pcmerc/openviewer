import { X } from "lucide-react";
import { useEffect, useRef } from "react";
import type { Protocol } from "../api";
import { FLASH_RATES, PROTOCOL, SLEEP_STAGES } from "./ui";

/** What the protocol marks say is going on at one time of the recording. */
export function protocolAt(p: Protocol | null, t: number) {
  const hv = p?.hv.find((h) => t >= h.start && (h.open || t < h.end)) ?? null;
  const photic = p?.photic.find((x) => t >= x.start && t < x.end) ?? null;
  const stage = p?.stages.find((s) => t >= s.start && t < s.end)?.stage ?? null;
  return { hv, photic, stage };
}

const STAGE_KEYS: Record<string, string> = { Awake: "W", N1: "1", N2: "2", N3: "3", REM: "R" };

/**
 * Buttons that mark activation procedures and sleep stages. Each adds an
 * ordinary comment in a reserved category, so it is written to the study
 * file with the other comments.
 */
export default function ProtocolPanel({
  protocol,
  at,
  atLabel,
  stageAt,
  onMark,
  onClose,
}: {
  protocol: Protocol | null;
  at: number; // where a mark would go now
  atLabel: string;
  stageAt: number; // where a sleep stage mark would go now
  onMark: (category: string, text: string, where?: "start") => void;
  onClose: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node) && !(e.target as Element).closest?.(".eeg, .timeline, .trends, .toolbar .seg")) onClose();
    };
    const id = setTimeout(() => document.addEventListener("mousedown", onDown));
    return () => {
      clearTimeout(id);
      document.removeEventListener("mousedown", onDown);
    };
  }, [onClose]);

  const now = protocolAt(protocol, at);
  const stageNow = protocolAt(protocol, stageAt).stage;
  const hvOn = !!now.hv;
  const lastPhotic = [...(protocol?.photic ?? [])].reverse().find((x) => x.start <= at);
  const photicOn = !!lastPhotic && (lastPhotic.open || at < lastPhotic.end);

  return (
    <div className="popover protocol-panel" ref={ref} role="dialog" aria-label="Activation and sleep marks">
      <div className="popover-head">
        <div>
          <strong>Activation and sleep</strong>
          <div className="faint" style={{ fontSize: 11.5 }}>Marks go at {atLabel}: the clicked time, or the middle of the page.</div>
        </div>
        <button className="btn ghost icon sm" aria-label="Close" onClick={onClose}><X size={15} /></button>
      </div>
      <div className="protocol-body">
        <div className="protocol-row">
          <span className="protocol-name">Hyperventilation</span>
          <button className={`btn sm ${hvOn ? "primary" : ""}`} onClick={() => onMark(PROTOCOL.hv, hvOn ? "End" : "Start")}>
            {hvOn ? "End" : "Start"} <kbd>H</kbd>
          </button>
          {hvOn && <span className="faint">running since this mark</span>}
        </div>
        <div className="protocol-row top">
          <span className="protocol-name">Photic stimulation</span>
          <div className="protocol-chips">
            {FLASH_RATES.map((r) => (
              <button
                key={r}
                className={`chip ${photicOn && lastPhotic?.rate === r ? "on" : ""}`}
                title={`Flashes at ${r} Hz start here`}
                onClick={() => onMark(PROTOCOL.photic, `${r} Hz`)}
              >
                {r}
              </button>
            ))}
            <span className="faint">Hz</span>
            <button className="btn sm" disabled={!photicOn} onClick={() => onMark(PROTOCOL.photic, "End")}>End</button>
          </div>
        </div>
        <div className="protocol-row">
          <span className="protocol-name">Eyes</span>
          <button className="btn sm" onClick={() => onMark(PROTOCOL.eyesOpen, "")}>Open <kbd>O</kbd></button>
          <button className="btn sm" onClick={() => onMark(PROTOCOL.eyesClosed, "")}>Closed <kbd>Shift O</kbd></button>
        </div>
        <div className="protocol-row top">
          <span className="protocol-name">Sleep stage</span>
          <div>
            <div className="seg" role="group" aria-label="Sleep stage">
              {SLEEP_STAGES.map((s) => (
                <button key={s} className={stageNow === s ? "on" : ""} title={`${s} from here until the next stage mark`} onClick={() => onMark(PROTOCOL.stage, s, "start")}>
                  {s} <kbd>{STAGE_KEYS[s]}</kbd>
                </button>
              ))}
            </div>
            <div className="faint protocol-hint">
              A stage lasts until the next stage mark. It goes at the clicked time, or the start of the page. The keys shown work while this panel is open.
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
