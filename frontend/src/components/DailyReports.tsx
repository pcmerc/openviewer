import { CalendarDays, ChevronDown, ChevronRight, CornerDownRight, ShieldAlert, ShieldCheck, Undo2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { api, ApiError, type DailyDay, type DailyReports as Daily, type ReportPhrases } from "../api";
import { fmtDuration, relTime } from "../time";
import { expandCode, nextField, phrasesFor } from "./Phrases";
import { useToast } from "./ui";

const SAVE_DELAY_MS = 1200;
const MAX_CHARS = 8000;

/** The day's date as the recording has it (no time zone: the files carry none). */
function localDate(d: DailyDay): Date | null {
  const m = d.start_at?.match(/^(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d)/);
  return m ? new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5]) : null;
}

export function dayName(d: DailyDay): string {
  return `Day ${d.index + 1}`;
}

export function dayDate(d: DailyDay, long = false): string {
  const at = localDate(d);
  if (!at) return "";
  return at.toLocaleDateString(undefined, long ? { day: "numeric", month: "short", year: "numeric" } : { weekday: "short", day: "numeric", month: "short" });
}

function seizureLine(d: DailyDay): string {
  const n = d.seizures.events;
  if (!n) return "No seizures marked.";
  return `${n} seizure${n === 1 ? "" : "s"} marked, ${fmtDuration(d.seizures.seconds)} in total.`;
}

/** The days' notes as lines for the final report's Findings. */
export function dailySummaries(daily: Daily): string {
  return daily.days
    .filter((d) => d.note?.text.trim())
    .map((d) => {
      const date = dayDate(d, true);
      return `${dayName(d)}${date ? ` (${date})` : ""}: ${d.note!.text.trim()}`;
    })
    .join("\n\n");
}

/** A note for each day of a long recording, signed day by day ahead of the final report. */
export default function DailyReports({ studyId, daily, onChange, phrases, onSeek }: {
  studyId: string;
  daily: Daily;
  onChange: (d: Daily) => void;
  phrases: ReportPhrases | null;
  onSeek?: (t: number) => void;
}) {
  const days = daily.days;
  const signed = days.filter((d) => d.note?.status === "signed").length;
  const [open, setOpen] = useState(true);
  // Start on the first day that still needs a note or a signature.
  const [day, setDay] = useState<number | null>(() => (daily.frozen ? null : days.find((d) => d.note?.status !== "signed")?.index ?? null));
  if (days.length < 2) return null;
  return (
    <section className="daily" aria-label="Daily reports">
      <button className="daily-head" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
        <CalendarDays size={14} />
        <span>Daily reports</span>
        <span className="faint daily-count">{signed} of {days.length} signed</span>
      </button>
      {open && (
        <>
          {daily.frozen && <div className="faint daily-hint">The final report is signed, so the daily notes can no longer change.</div>}
          <ul className="daily-list">
            {days.map((d) => (
              <li key={d.index} className={day === d.index ? "open" : ""}>
                <div className="daily-row">
                  <button className="daily-day" aria-expanded={day === d.index} onClick={() => setDay((cur) => (cur === d.index ? null : d.index))}>
                    {day === d.index ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                    <b>{dayName(d)}</b>
                    <span className="muted">{[dayDate(d), fmtDuration(d.end - d.start)].filter(Boolean).join(" · ")}</span>
                  </button>
                  {d.seizures.events > 0 && <span className="badge err" title={seizureLine(d)}>{d.seizures.events} sz</span>}
                  {d.note?.status === "signed"
                    ? <span className={`badge ${d.note.integrity === "mismatch" ? "err" : "ok"}`}>Signed</span>
                    : d.note?.text.trim() ? <span className="badge">Draft</span> : null}
                  {onSeek && (
                    <button className="btn ghost icon sm" aria-label={`Go to the start of ${dayName(d)}`} title="Go to the start of this day" onClick={() => onSeek(d.start)}>
                      <CornerDownRight size={14} />
                    </button>
                  )}
                </div>
                {day === d.index && <DayNote key={`${studyId}-${d.index}`} studyId={studyId} day={d} trainee={daily.trainee} phrases={phrases} onChange={onChange} />}
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

function DayNote({ studyId, day, trainee, phrases, onChange }: {
  studyId: string; day: DailyDay; trainee: boolean; phrases: ReportPhrases | null; onChange: (d: Daily) => void;
}) {
  const toast = useToast();
  const note = day.note;
  const [text, setText] = useState(note?.text ?? "");
  const savedRef = useRef(note?.text ?? ""); // what the server holds at revRef
  const revRef = useRef<number | null>(note?.rev ?? null);
  const [saving, setSaving] = useState(false);
  const [busy, setBusy] = useState(false);
  const [conflict, setConflict] = useState<string | null>(null);
  const boxRef = useRef<HTMLTextAreaElement | null>(null);
  const selectRef = useRef<{ start: number; end: number } | null>(null);
  const dirty = text !== savedRef.current;
  const editable = day.can.write && !conflict;
  const id = `daily-${day.index}`;

  // A colleague's change is taken up unless this reader is in the middle of typing.
  useEffect(() => {
    const rev = note?.rev ?? null;
    if (rev === revRef.current) return;
    if (text !== savedRef.current) return; // the next save reports the conflict
    savedRef.current = note?.text ?? "";
    revRef.current = rev;
    setText(note?.text ?? "");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [note?.rev]);

  useEffect(() => {
    const el = boxRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(360, el.scrollHeight + 2)}px`;
    const s = selectRef.current;
    if (s) {
      selectRef.current = null;
      el.focus();
      el.setSelectionRange(s.start, s.end);
    }
  }, [text]);

  const save = async (sent: string, base: number | null) => {
    const d = await api.saveDaily(studyId, day.index, sent, base);
    savedRef.current = sent;
    revRef.current = d.days.find((x) => x.index === day.index)?.note?.rev ?? null;
    onChange(d);
  };

  // Save shortly after typing stops. A day with no note stays that way until there is something to keep.
  useEffect(() => {
    if (!editable || !dirty || saving || busy) return;
    if (revRef.current === null && !text.trim()) return;
    const timer = setTimeout(async () => {
      setSaving(true);
      try {
        await save(text, revRef.current);
      } catch (e) {
        if (e instanceof ApiError && e.status === 409) setConflict(e.message);
        else toast((e as Error).message, "warn");
      } finally {
        setSaving(false);
      }
    }, SAVE_DELAY_MS);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [text, editable, dirty, saving, busy]);

  // Closing the day or the panel: keep what is still pending.
  const pendingRef = useRef<{ text: string; rev: number | null } | null>(null);
  pendingRef.current = editable && dirty && !saving && (revRef.current !== null || text.trim()) ? { text, rev: revRef.current } : null;
  useEffect(() => () => {
    const p = pendingRef.current;
    if (p) api.saveDaily(studyId, day.index, p.text, p.rev).then(onChange, () => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [studyId, day.index]);

  const act = async (fn: () => Promise<Daily>, ok: string) => {
    setBusy(true);
    try {
      const d = await fn();
      const n = d.days.find((x) => x.index === day.index)?.note ?? null;
      savedRef.current = n?.text ?? "";
      revRef.current = n?.rev ?? null;
      setText(n?.text ?? "");
      setConflict(null);
      onChange(d);
      toast(ok, "info");
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) setConflict(e.message);
      else toast((e as Error).message, "warn");
    } finally {
      setBusy(false);
    }
  };
  const sign = () => {
    if (revRef.current === null) return;
    if (!confirm(`Sign the note for ${dayName(day)}? It is locked until you or an administrator reopens it.`)) return;
    act(() => api.signDaily(studyId, day.index, revRef.current!), `${dayName(day)} signed`);
  };
  const reopen = () => {
    if (revRef.current === null) return;
    act(() => api.reopenDaily(studyId, day.index, revRef.current!), `${dayName(day)} reopened. It is a draft again.`);
  };
  const reload = () => act(() => api.daily(studyId), "Loaded the latest version");

  const apply = (value: string, start: number, end: number) => {
    if (value.length > MAX_CHARS) {
      toast("That would make the note longer than 8,000 characters.", "warn");
      return;
    }
    selectRef.current = { start, end };
    setText(value);
  };
  const addCounts = () => {
    const line = seizureLine(day);
    const lead = text && !text.endsWith("\n") ? "\n" : "";
    apply(text + lead + line, (text + lead + line).length, (text + lead + line).length);
  };
  const onKey = (ev: React.KeyboardEvent<HTMLTextAreaElement>) => {
    const el = ev.currentTarget;
    if (ev.ctrlKey || ev.metaKey || ev.altKey) return;
    if (ev.key === "F2") {
      const f = nextField(el.value, el.selectionEnd);
      if (f) {
        ev.preventDefault();
        el.setSelectionRange(f.start, f.end);
      }
    } else if ((ev.key === " " || ev.key === "Tab") && !ev.shiftKey && el.selectionStart === el.selectionEnd) {
      // Daily notes read like findings, so they take the same phrases.
      const e = expandCode(el.value, el.selectionStart, phrasesFor(phrases, "findings"));
      if (e) {
        ev.preventDefault();
        apply(e.value, e.start, e.end);
      }
    }
  };

  const status = conflict ? "" : saving ? "Saving…" : dirty ? "Unsaved changes" : note?.updated_at ? `Saved ${relTime(note.updated_at)}${note.updated_by ? ` by ${note.updated_by}` : ""}` : "";

  return (
    <div className="daily-note">
      {conflict && (
        <div className="rp-conflict">
          <span>{conflict}</span>
          <span className="faint">Your text is still below if you want to copy it.</span>
          <button className="btn sm" onClick={reload}>Load the latest version</button>
        </div>
      )}
      {day.can.write ? (
        <>
          <textarea
            id={id}
            aria-label={`Note for ${dayName(day)}`}
            ref={boxRef}
            className="input rp-input"
            rows={3}
            maxLength={MAX_CHARS}
            placeholder="What this day showed: background, seizures, changes from the day before."
            value={text}
            readOnly={!!conflict}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={onKey}
          />
          <div className="daily-foot">
            <span className="faint rp-status" aria-live="polite">{status}</span>
            <button className="btn ghost sm" disabled={!!conflict} onClick={addCounts} title="Add the day's seizure count from the marks on the recording">Add counts</button>
            {!trainee && (
              <button className="btn primary sm" disabled={busy || saving || dirty || !!conflict || !day.can.sign}
                title={!text.trim() ? "Write the day's note first" : "Sign and lock this day's note"} onClick={sign}>
                Sign day
              </button>
            )}
          </div>
          {trainee && <div className="faint daily-hint">An attending signs the daily note.</div>}
        </>
      ) : (
        <>
          <div className="rp-text">{note?.text || <span className="faint">No note for this day.</span>}</div>
          {note?.status === "signed" && (
            <div className={`rp-signed ${note.integrity === "mismatch" ? "bad" : ""}`}>
              {note.integrity === "mismatch" ? <ShieldAlert size={16} /> : <ShieldCheck size={16} />}
              <div>
                <div>Signed by <b>{note.signed_by}</b>{note.signed_at && <> · {new Date(note.signed_at).toLocaleString()}</>}</div>
                {note.integrity === "mismatch" && <div>The text no longer matches what was signed. Tell an administrator.</div>}
              </div>
              {day.can.reopen && (
                <button className="btn sm" disabled={busy} onClick={reopen} title="Make this note a draft again">
                  <Undo2 size={14} /> Reopen
                </button>
              )}
            </div>
          )}
        </>
      )}
    </div>
  );
}
