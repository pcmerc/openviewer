import { AlertTriangle, Check, Clock, Columns2, FileText, Pencil, Plus, RotateCw, Rows3, Search, Trash2, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { api, type Annotation, type ApiError, type StudyDetail } from "../api";
import { channelList } from "../channels";
import { usePrefs } from "../prefs";
import { fmtTime } from "../time";
import { categoryColor, commentColor, useToast } from "./ui";

export default function CommentsPanel({
  study,
  annotations,
  reload,
  cursor,
  windowStart,
  onJump,
  onPin,
  composerRef,
  rows = [],
  pickedChannel = null,
}: {
  study: StudyDetail;
  annotations: Annotation[];
  reload: () => void;
  cursor: number | null;
  windowStart: number;
  onJump: (t: number) => void;
  onPin?: (t: number) => void; // show this comment's page beside the current one (split view)
  composerRef: React.RefObject<HTMLTextAreaElement | null>;
  rows?: string[]; // the channel rows on screen, for a comment about particular channels
  pickedChannel?: string | null; // the row last clicked on the EEG
}) {
  const [prefs] = usePrefs();
  const toast = useToast();
  const [filter, setFilter] = useState("");
  const [editing, setEditing] = useState<Annotation | null>(null);
  // No category until the reader picks one: a default would label plain notes
  // (and the study file) with a finding nobody chose.
  const [category, setCategory] = useState("");
  const [text, setText] = useState("");
  // Channels the comment is about. Empty: the whole recording at that time.
  const [channels, setChannels] = useState<string[]>([]);
  const [choosing, setChoosing] = useState(false);
  // Kept in the order of the rows on screen, whatever order they were picked in.
  const rowOrder = (c: string) => (rows.indexOf(c) < 0 ? rows.length : rows.indexOf(c));
  const toggleChannel = (c: string) =>
    setChannels((l) => (l.includes(c) ? l.filter((x) => x !== c) : [...l, c].sort((a, b) => rowOrder(a) - rowOrder(b))));
  // @mention suggestions: readers who can see this study, loaded on the first "@".
  const [readers, setReaders] = useState<{ id: string; name: string; me: boolean }[] | null>(null);
  const [mention, setMention] = useState<{ start: number; query: string } | null>(null);
  const [pick, setPick] = useState(0);
  const findMention = (value: string, caret: number) => {
    const m = /(^|\s)@([^@\s]{0,30}(?: [^@\s]{0,30})?)$/.exec(value.slice(0, caret));
    if (!m) return setMention(null);
    if (readers === null) {
      setReaders([]);
      api.readers(study.id).then((r) => setReaders(r.items)).catch(() => setReaders([]));
    }
    setMention({ start: caret - m[2].length - 1, query: m[2].toLowerCase() });
    setPick(0);
  };
  const suggestions = mention
    ? (readers ?? []).filter((r) => !r.me && r.name.toLowerCase().startsWith(mention.query)).slice(0, 6)
    : [];
  const insertMention = (name: string) => {
    if (!mention) return;
    const el = composerRef.current;
    const caret = el?.selectionStart ?? text.length;
    const next = `${text.slice(0, mention.start)}@${name} ${text.slice(caret)}`.slice(0, 500);
    setText(next);
    setMention(null);
    const pos = Math.min(next.length, mention.start + name.length + 2);
    requestAnimationFrame(() => {
      el?.focus();
      el?.setSelectionRange(pos, pos);
    });
  };
  const [duration, setDuration] = useState(0);
  const [busy, setBusy] = useState(false);
  const at = editing ? editing.onset : cursor ?? windowStart;
  const titleRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (editing) {
      setCategory(editing.category);
      setText(editing.text);
      setDuration(editing.duration);
      setChannels(editing.channels ?? []);
    }
  }, [editing]);

  const list = useMemo(() => {
    const f = filter.toLowerCase();
    const l = annotations.filter((a) => !f || `${a.category} ${a.text} ${a.author}`.toLowerCase().includes(f));
    return prefs.commentSort === "desc" ? [...l].reverse() : l;
  }, [annotations, filter, prefs.commentSort]);

  const failed = annotations.some((a) => a.writeback_state === "failed");

  const save = async () => {
    if (!text.trim() && !category) return;
    setBusy(true);
    try {
      const body = { onset: Math.max(0, at), duration, category, text: text.trim(), channels };
      const r = editing
        ? await api.updateAnnotation(editing.id, { ...body, expected_updated_at: editing.updated_at })
        : await api.createAnnotation(study.id, body);
      if (r.warning) toast(r.warning, "warn");
      else toast(editing ? "Comment updated" : study.writeback_enabled ? "Comment saved to study file" : "Comment saved");
      setText("");
      setCategory("");
      setDuration(0);
      setChannels([]);
      setChoosing(false);
      setEditing(null);
      reload();
    } catch (e) {
      toast((e as Error).message, "warn");
      if ((e as ApiError).status === 409) {
        setEditing(null);
        reload();
      }
    } finally {
      setBusy(false);
    }
  };

  const remove = async (a: Annotation) => {
    if (!confirm("Delete this comment? It will also be removed from the study file.")) return;
    try {
      const r = await api.deleteAnnotation(a.id, a.updated_at);
      if (r.warning) toast(r.warning, "warn");
      reload();
    } catch (e) {
      toast((e as Error).message, "warn");
      reload();
    }
  };

  const retry = async () => {
    const r = await api.syncAnnotations(study.id);
    toast(r.warning ?? "Comments written to study file", r.warning ? "warn" : "info");
    reload();
  };

  return (
    <aside className="side">
      <div className="side-head" ref={titleRef}>
        <h3>
          Comments <span className="badge" style={{ marginLeft: 6 }}>{annotations.length}</span>
        </h3>
        {failed && (
          <button className="btn sm" onClick={retry} title="Retry writing comments to the study file">
            <RotateCw size={13} /> Retry sync
          </button>
        )}
      </div>
      <div style={{ padding: "10px 12px 0" }}>
        <div className="search">
          <Search size={15} />
          <input className="input" placeholder="Filter comments" value={filter} onChange={(e) => setFilter(e.target.value)} />
        </div>
      </div>
      <div className="side-body comments">
        {list.length === 0 && <div className="empty">No comments</div>}
        {list.map((a) => (
          <div key={a.id} className="comment" onClick={() => onJump(a.onset)}>
            <div className="bar" style={{ background: commentColor(a) }} />
            <div style={{ minWidth: 0 }}>
              <div className="t">
                <span className="mono">{fmtTime(study, a.onset, prefs.timeFormat)}</span>
                {a.duration > 0 && <span>· {a.duration.toFixed(0)}s</span>}
                {a.origin === "file" ? (
                  <span title="From the study file (read-only)">
                    <FileText size={12} />
                  </span>
                ) : a.writeback_state === "written" ? (
                  <span title="Saved to study file" style={{ color: "var(--ok)" }}>
                    <Check size={12} />
                  </span>
                ) : a.writeback_state === "failed" ? (
                  <span title="Not yet written to study file" style={{ color: "var(--warn)" }}>
                    <AlertTriangle size={12} />
                  </span>
                ) : null}
              </div>
              <div className="c">
                {a.category && <b>{a.category}</b>}
                {a.category && a.text ? " — " : ""}
                {a.text}
              </div>
              {a.channels?.length > 0 && (
                <div className="comment-chans" title={`About ${a.channels.length === 1 ? "this channel" : "these channels"}: ${a.channels.join(", ")}`}>
                  <Rows3 size={11} /> {channelList(a.channels, 4)}
                </div>
              )}
              <div className="t" style={{ marginTop: 3 }}>{a.author}</div>
            </div>
            <div className="actions" onClick={(e) => e.stopPropagation()}>
              {onPin && (
                <button className="btn ghost icon sm" aria-label="Show beside the current page" title="Show this comment beside the current page (split view)" onClick={() => onPin(a.onset)}>
                  <Columns2 size={14} />
                </button>
              )}
              {a.editable && (<>
                <button className="btn ghost icon sm" aria-label="Edit comment" onClick={() => { setEditing(a); composerRef.current?.focus(); }}>
                  <Pencil size={14} />
                </button>
                <button className="btn ghost icon sm danger" aria-label="Delete comment" onClick={() => remove(a)}>
                  <Trash2 size={14} />
                </button>
              </>)}
            </div>
          </div>
        ))}
      </div>
      {study.can_annotate && (
        <div className="composer">
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
            <b style={{ fontSize: 13 }}>{editing ? "Edit comment" : "New comment"}</b>
            <span className="faint mono" style={{ fontSize: 12, display: "flex", gap: 5, alignItems: "center" }}>
              <Clock size={12} /> {fmtTime(study, at, prefs.timeFormat, 1)}
              {editing && (
                <button className="btn ghost icon sm" aria-label="Cancel edit" onClick={() => { setEditing(null); setText(""); setCategory(""); setDuration(0); setChannels([]); setChoosing(false); }}>
                  <X size={14} />
                </button>
              )}
            </span>
          </div>
          <div className="cat-chips">
            {study.categories.map((c) => (
              <button
                key={c}
                className={`chip ${category === c ? "on" : ""}`}
                style={category === c ? { background: categoryColor(c) + "26", color: categoryColor(c) } : undefined}
                onClick={() => setCategory(category === c ? "" : c)}
              >
                {c}
              </button>
            ))}
          </div>
          <textarea
            ref={composerRef}
            className="input"
            placeholder={cursor === null ? "Click the EEG to place the comment, then describe what you see…" : "Describe what you see…"}
            value={text}
            maxLength={500}
            onChange={(e) => {
              setText(e.target.value);
              findMention(e.target.value, e.target.selectionStart ?? e.target.value.length);
            }}
            onBlur={() => setTimeout(() => setMention(null), 150)}
            onKeyDown={(e) => {
              e.stopPropagation();
              if (suggestions.length) {
                if (e.key === "ArrowDown" || e.key === "ArrowUp") {
                  e.preventDefault();
                  setPick((i) => (i + (e.key === "ArrowDown" ? 1 : suggestions.length - 1)) % suggestions.length);
                  return;
                }
                if ((e.key === "Enter" && !e.metaKey && !e.ctrlKey) || e.key === "Tab") {
                  e.preventDefault();
                  insertMention(suggestions[Math.min(pick, suggestions.length - 1)].name);
                  return;
                }
                if (e.key === "Escape") {
                  setMention(null);
                  return;
                }
              }
              if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) save();
            }}
          />
          {suggestions.length > 0 && (
            <div className="mention-list" role="listbox" aria-label="Mention a reader">
              {suggestions.map((r, i) => (
                <button
                  key={r.id}
                  role="option"
                  aria-selected={i === pick}
                  className={i === pick ? "on" : ""}
                  onMouseDown={(e) => {
                    e.preventDefault();
                    insertMention(r.name);
                  }}
                >
                  @{r.name}
                </button>
              ))}
              <span className="faint">They'll get a notification.</span>
            </div>
          )}
          {(rows.length > 0 || channels.length > 0) && (
            <div className="chan-pick">
              <span className="faint">Channels</span>
              {channels.length === 0 && <span className="chan-all">All</span>}
              {channels.map((c) => (
                <button key={c} className="chip on chan-chip" title="Remove this channel from the comment" aria-label={`Remove ${c}`} onClick={() => toggleChannel(c)}>
                  {c} <X size={11} />
                </button>
              ))}
              {pickedChannel && !channels.includes(pickedChannel) && channels.length < 64 && (
                <button className="chip chan-chip" title="Make this a comment about the channel you clicked" aria-label={`Add ${pickedChannel}`} onClick={() => toggleChannel(pickedChannel)}>
                  <Plus size={11} /> {pickedChannel}
                </button>
              )}
              {rows.length > 0 && (
                <button className={`btn ghost sm ${choosing ? "active" : ""}`} aria-expanded={choosing} onClick={() => setChoosing((x) => !x)}>
                  {choosing ? "Done" : "Choose…"}
                </button>
              )}
            </div>
          )}
          {choosing && (
            <div className="chan-list" role="group" aria-label="Channels this comment is about">
              {rows.map((c) => (
                <label key={c}>
                  <input type="checkbox" checked={channels.includes(c)} onChange={() => toggleChannel(c)} /> {c}
                </label>
              ))}
              {channels.length > 0 && (
                <button className="btn ghost sm" onClick={() => setChannels([])}>All channels</button>
              )}
            </div>
          )}
          <div className="row" style={{ alignItems: "center" }}>
            <label className="faint" style={{ fontSize: 12 }} htmlFor="dur">Duration</label>
            <input
              id="dur"
              className="input"
              type="number"
              min={0}
              step={1}
              value={duration}
              onChange={(e) => setDuration(Math.max(0, Number(e.target.value) || 0))}
              onKeyDown={(e) => e.stopPropagation()}
              style={{ width: 76 }}
            />
            <span className="faint" style={{ fontSize: 12 }}>s</span>
            <span className="spacer" />
            <button className="btn primary" disabled={busy || (!text.trim() && !category)} onClick={save}>
              {editing ? "Update" : "Add comment"}
            </button>
          </div>
          {!study.writeback_enabled && (
            <div className="faint" style={{ fontSize: 12 }}>
              {study.format === "lay-dat"
                ? "Write-back to the study file is disabled for this location."
                : "Comments are stored in OpenViewer; the original recording file is not modified."}
            </div>
          )}
        </div>
      )}
    </aside>
  );
}
