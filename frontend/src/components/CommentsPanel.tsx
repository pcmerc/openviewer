import { AlertTriangle, Check, Clock, FileText, Pencil, RotateCw, Search, Trash2, X } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { api, type Annotation, type ApiError, type StudyDetail } from "../api";
import { usePrefs } from "../prefs";
import { fmtTime } from "../time";
import { CATEGORY_COLORS, commentColor, useToast } from "./ui";

export default function CommentsPanel({
  study,
  annotations,
  reload,
  cursor,
  windowStart,
  onJump,
  composerRef,
}: {
  study: StudyDetail;
  annotations: Annotation[];
  reload: () => void;
  cursor: number | null;
  windowStart: number;
  onJump: (t: number) => void;
  composerRef: React.RefObject<HTMLTextAreaElement | null>;
}) {
  const [prefs] = usePrefs();
  const toast = useToast();
  const [filter, setFilter] = useState("");
  const [editing, setEditing] = useState<Annotation | null>(null);
  // No category until the reader picks one: a default would label plain notes
  // (and the study file) with a finding nobody chose.
  const [category, setCategory] = useState("");
  const [text, setText] = useState("");
  const [duration, setDuration] = useState(0);
  const [busy, setBusy] = useState(false);
  const at = editing ? editing.onset : cursor ?? windowStart;
  const titleRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (editing) {
      setCategory(editing.category);
      setText(editing.text);
      setDuration(editing.duration);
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
      const body = { onset: Math.max(0, at), duration, category, text: text.trim() };
      const r = editing
        ? await api.updateAnnotation(editing.id, { ...body, expected_updated_at: editing.updated_at })
        : await api.createAnnotation(study.id, body);
      if (r.warning) toast(r.warning, "warn");
      else toast(editing ? "Comment updated" : study.writeback_enabled ? "Comment saved to study file" : "Comment saved");
      setText("");
      setCategory("");
      setDuration(0);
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
              <div className="t" style={{ marginTop: 3 }}>{a.author}</div>
            </div>
            {a.editable ? (
              <div className="actions" onClick={(e) => e.stopPropagation()}>
                <button className="btn ghost icon sm" aria-label="Edit comment" onClick={() => { setEditing(a); composerRef.current?.focus(); }}>
                  <Pencil size={14} />
                </button>
                <button className="btn ghost icon sm danger" aria-label="Delete comment" onClick={() => remove(a)}>
                  <Trash2 size={14} />
                </button>
              </div>
            ) : (
              <div />
            )}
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
                <button className="btn ghost icon sm" aria-label="Cancel edit" onClick={() => { setEditing(null); setText(""); setCategory(""); setDuration(0); }}>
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
                style={category === c ? { background: CATEGORY_COLORS[c] + "26", color: CATEGORY_COLORS[c] } : undefined}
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
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              e.stopPropagation();
              if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) save();
            }}
          />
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
