import { Check, Info, RotateCcw, ScanSearch, X } from "lucide-react";
import { useMemo, useState } from "react";
import { api, type Detection, type DetectionRun, type StudyDetail } from "../api";
import { fmtDuration, fmtTime, relTime } from "../time";
import { useToast } from "./ui";

type Show = "candidate" | "confirmed" | "dismissed";

/** Automated spike and seizure candidates, for the reader to confirm or dismiss. */
export default function DetectionsPanel({
  study,
  run,
  items,
  reload,
  onConfirmed,
  onJump,
  timeFormat,
}: {
  study: StudyDetail;
  run: DetectionRun | null;
  items: Detection[];
  reload: () => void;
  onConfirmed: () => void;
  onJump: (t: number) => void;
  timeFormat: "clock" | "elapsed";
}) {
  const toast = useToast();
  const [show, setShow] = useState<Show>("candidate");
  const [kind, setKind] = useState<"" | "spike" | "seizure">("");
  const [busy, setBusy] = useState<string | null>(null);
  const canAct = study.can_annotate;
  const running = run?.status === "running";

  const counts = useMemo(() => {
    const c = { candidate: 0, confirmed: 0, dismissed: 0 };
    for (const d of items) c[d.status]++;
    return c;
  }, [items]);
  const shown = items.filter((d) => d.status === show && (!kind || d.kind === kind));

  const start = async () => {
    try {
      await api.runDetections(study.id);
      reload();
    } catch (e) {
      toast((e as Error).message, "warn");
    }
  };
  const review = async (d: Detection, status: Detection["status"]) => {
    setBusy(d.id);
    try {
      const r = await api.reviewDetection(d.id, status);
      if (status === "confirmed") {
        onConfirmed();
        toast(r.warning ?? "Confirmed and added as a comment", r.warning ? "warn" : "info");
      }
      reload();
    } catch (e) {
      toast((e as Error).message, "warn");
    } finally {
      setBusy(null);
    }
  };

  return (
    <aside className="side">
      <div className="side-head">
        <h3>
          Candidates <span className="badge" style={{ marginLeft: 6 }}>{counts.candidate}</span>
        </h3>
        {canAct && (
          <button className="btn sm" disabled={running} onClick={start} title="Search the whole recording for spike and seizure candidates">
            <ScanSearch size={14} /> {run ? "Search again" : "Search"}
          </button>
        )}
      </div>
      <div className="det-note">
        <Info size={14} />
        <span>Automated screening aid, not validated for diagnosis. Each candidate needs a reader's decision: confirming adds a comment.</span>
      </div>
      {run && (
        <div className="det-run">
          {running ? (
            <>
              <div className="progress" role="progressbar" aria-valuenow={Math.round(run.progress * 100)} aria-valuemin={0} aria-valuemax={100}>
                <span style={{ width: `${Math.max(3, run.progress * 100)}%` }} />
              </div>
              <span className="faint">Searching… {Math.round(run.progress * 100)}%</span>
            </>
          ) : run.status === "failed" ? (
            <span className="err-text">{run.error ?? "The search failed."}</span>
          ) : (
            <span className="faint">
              Searched {fmtDuration(run.seconds_analyzed)} · {relTime(run.finished_at)} · started by {run.started_by}
            </span>
          )}
        </div>
      )}
      {!run && <div className="empty" style={{ padding: 24 }}>No search has been run on this study yet.</div>}
      {run && (
        <>
          <div className="chips det-chips">
            {(["candidate", "confirmed", "dismissed"] as const).map((s) => (
              <button key={s} className={`chip ${show === s ? "on" : ""}`} onClick={() => setShow(s)}>
                {s === "candidate" ? "Open" : s === "confirmed" ? "Confirmed" : "Dismissed"}
                <span className="chip-n">{counts[s]}</span>
              </button>
            ))}
            <select className="select sm" aria-label="Kind" value={kind} onChange={(e) => setKind(e.target.value as typeof kind)}>
              <option value="">All kinds</option>
              <option value="spike">Spikes</option>
              <option value="seizure">Seizures</option>
            </select>
          </div>
          <div className="side-body">
            {shown.length === 0 && <div className="empty" style={{ padding: 20 }}>{show === "candidate" && !running ? "Nothing left to review." : "None."}</div>}
            {shown.map((d) => (
              <div key={d.id} className={`det-row ${d.kind}`} onClick={() => onJump(d.onset)} role="button" tabIndex={0} onKeyDown={(e) => e.key === "Enter" && onJump(d.onset)}>
                <div className="det-top">
                  <span className={`det-kind ${d.kind}`}>{d.kind === "spike" ? "Spike?" : "Seizure?"}</span>
                  <span className="mono">{fmtTime(study, d.onset, timeFormat, d.kind === "spike" ? 2 : 0)}</span>
                  {d.duration > 0 && <span className="faint">{fmtDuration(d.duration)}</span>}
                  <span className="spacer" />
                  <span className="faint" title={d.kind === "spike" ? "How far the peak stands out from the channel's background (robust z-score)" : "Median rise in line length over the channels' own baseline"}>
                    {d.kind === "spike" ? `z ${d.score.toFixed(0)}` : `×${d.score.toFixed(1)}`}
                  </span>
                </div>
                <div className="det-ch mono">{d.channels.slice(0, 6).join(", ")}{d.channels.length > 6 ? ` +${d.channels.length - 6}` : ""}</div>
                {d.reviewed_by && <div className="faint" style={{ fontSize: 11.5 }}>{d.status === "confirmed" ? "Confirmed" : "Dismissed"} by {d.reviewed_by}</div>}
                {canAct && d.status !== "confirmed" && (
                  <div className="det-actions" onClick={(e) => e.stopPropagation()}>
                    {d.status === "candidate" ? (
                      <>
                        <button className="btn sm" disabled={busy === d.id} onClick={() => review(d, "confirmed")}><Check size={13} /> Confirm</button>
                        <button className="btn sm ghost" disabled={busy === d.id} onClick={() => review(d, "dismissed")}><X size={13} /> Dismiss</button>
                      </>
                    ) : (
                      <button className="btn sm ghost" disabled={busy === d.id} onClick={() => review(d, "candidate")}><RotateCcw size={13} /> Restore</button>
                    )}
                  </div>
                )}
              </div>
            ))}
          </div>
        </>
      )}
    </aside>
  );
}
